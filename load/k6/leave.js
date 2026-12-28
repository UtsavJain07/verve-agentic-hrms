// leave: people applying for leave and their managers deciding. 20 VUs for 3 minutes by default
// (VUS, DURATION). Each iteration takes a pair from the tokens file (a person and their manager,
// the person whose employee_id is their manager_id): the person previews a day of leave without
// pay and applies for it; the manager finds the request among their pending approvals and rejects
// it, which frees the day for the next round. A request already decided answers 409, as does a day
// the person already asked for: both are the API's answers, not failures. Gate: under 1% failing.

import http from 'k6/http';
import { sleep } from 'k6';
import { Counter, Trend } from 'k6/metrics';

import { authHeaders, leavePairs, loadTokens } from './lib/auth.js';
import {
  JSON_HEADERS,
  MAX_ERROR_RATE,
  TREND_STATS,
  expectStatus,
  fill,
  jsonBody,
  jsonOf,
  params,
  url,
  vusFrom,
} from './lib/checks.js';
import { addDays, roundRobin, seededRandom, thinkSeconds } from './lib/mix.js';

const tokens = loadTokens();
const pairs = leavePairs(tokens);
const vus = vusFrom(__ENV.VUS, 20);
const seed = Number(__ENV.SEED || 1);
const ROUTES = Object.freeze({
  types: '/api/v1/leave/types',
  preview: '/api/v1/leave/requests/preview',
  apply: '/api/v1/leave/requests',
  approvals: '/api/v1/approvals',
  decide: '/api/v1/approvals/{approval_id}/decide',
});
// Leave without pay may go below zero, so repeated requests never run out of balance.
const LEAVE_CODE = 'LOP';
// The days asked for start this far ahead; each pair has its own day among the next weeks.
const DAYS_AHEAD = 42;
const SPREAD_DAYS = 28;
const DAY_TRIES = 5;
const skipped = new Counter('leave_skipped');
const decided = new Counter('leave_decided');
const roundTrip = new Trend('leave_round_trip_ms', true);

export const options = {
  scenarios: {
    leave: { executor: 'constant-vus', vus, duration: __ENV.DURATION || '3m' },
  },
  thresholds: { http_req_failed: [`rate<${MAX_ERROR_RATE}`] },
  summaryTrendStats: TREND_STATS,
};

http.setResponseCallback(http.expectedStatuses(200, 201, 409));

export function setup() {
  if (pairs.length === 0) {
    throw new Error('the tokens file has no person whose manager also has a token');
  }
  const reader = tokens.personas.meera;
  const response = http.get(url(ROUTES.types), params(ROUTES.types, authHeaders(reader)));
  expectStatus(response, ROUTES.types, 200);
  const types = jsonOf(response) || [];
  const unpaid = types.find((type) => type.code === LEAVE_CODE);
  if (unpaid === undefined) {
    throw new Error(`no leave type ${LEAVE_CODE}`);
  }
  const today = new Date().toISOString().slice(0, 10);
  return { leaveTypeId: unpaid.id, firstDay: addDays(today, DAYS_AHEAD) };
}

let random;

export default function (data) {
  random = random || seededRandom(seed * 104729 + __VU);
  const index = __VU - 1 + __ITER * vus;
  const pair = roundRobin(pairs, index);
  const started = Date.now();
  const request = apply(pair.employee, data, index % pairs.length);
  if (request === null) {
    skipped.add(1);
    return;
  }
  sleep(thinkSeconds(random, 0.5, 1.5));
  if (decide(pair.manager, request)) {
    decided.add(1);
    roundTrip.add(Date.now() - started);
  } else {
    skipped.add(1);
  }
  sleep(thinkSeconds(random, 1, 2));
}

// Previews the pair's day (or the next ones, past a weekend or holiday) and applies for it.
function apply(person, data, pairIndex) {
  const headers = authHeaders(person, JSON_HEADERS);
  for (let attempt = 0; attempt < DAY_TRIES; attempt += 1) {
    const day = addDays(data.firstDay, (pairIndex % SPREAD_DAYS) + attempt);
    const range = { leave_type_id: data.leaveTypeId, start_date: day, end_date: day };
    const preview = http.post(url(ROUTES.preview), jsonBody(range), params(ROUTES.preview, headers));
    expectStatus(preview, ROUTES.preview, 200);
    const cost = jsonOf(preview);
    if (cost === null || !cost.can_apply || Number(cost.days) <= 0) {
      continue;
    }
    const body = Object.assign({ reason: 'A day off during the load test' }, range);
    const key = `load-${__VU}-${__ITER}-${attempt}-${Date.now()}`;
    const applied = http.post(
      url(ROUTES.apply),
      jsonBody(body),
      params(ROUTES.apply, Object.assign({ 'Idempotency-Key': key }, headers)),
    );
    expectStatus(applied, ROUTES.apply, [201, 409]);
    return applied.status === 201 ? jsonOf(applied) : null;
  }
  return null;
}

// Finds the request among the manager's pending approvals and rejects it.
function decide(manager, request) {
  const listed = http.get(
    url(`${ROUTES.approvals}?mine=true&status=pending&limit=100`),
    params(ROUTES.approvals, authHeaders(manager)),
  );
  expectStatus(listed, ROUTES.approvals, 200);
  const page = jsonOf(listed);
  const approval = page && page.items ? page.items.find((item) => item.subject_id === request.id) : undefined;
  if (approval === undefined) {
    return false;
  }
  const path = fill(ROUTES.decide, { approval_id: approval.id });
  const headers = authHeaders(manager, Object.assign({ 'If-Match': `"${approval.version}"` }, JSON_HEADERS));
  const response = http.post(
    url(path),
    jsonBody({ decision: 'reject', note: 'Load test: the day is freed again.' }),
    params(ROUTES.decide, headers),
  );
  expectStatus(response, ROUTES.decide, [200, 409]);
  return response.status === 200;
}
