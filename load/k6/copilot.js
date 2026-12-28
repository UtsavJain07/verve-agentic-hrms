// copilot: Vera's turns on the fake model beside the browse mix. VUS (default 5) people talk to
// Vera while BROWSE_VUS (default 50) browse, for 5 minutes by default (DURATION). A turn starts a
// conversation, streams its run to the end, sends one follow-up and streams that too; the people
// take turns, so no one comes near the 20 runs in 10 minutes each person may start. Gate: the
// browse requests still have p95 under 300 ms; the turn time is reported (`copilot_turn_ms`).

import http from 'k6/http';
import { check, sleep } from 'k6';
import { Trend } from 'k6/metrics';

import { authHeaders, everyone, loadTokens } from './lib/auth.js';
import { browseOnce, browserOf } from './lib/browse.js';
import {
  JSON_HEADERS,
  MAX_ERROR_RATE,
  TREND_STATS,
  expectStatus,
  fill,
  gateThresholds,
  jsonBody,
  jsonOf,
  params,
  url,
  vusFrom,
} from './lib/checks.js';
import { roundRobin, seededRandom, thinkSeconds } from './lib/mix.js';

const tokens = loadTokens();
const people = everyone(tokens);
const talkers = vusFrom(__ENV.VUS, 5);
const duration = __ENV.DURATION || '5m';
const seed = Number(__ENV.SEED || 1);
const ROUTES = Object.freeze({
  thread: '/api/v1/copilot/threads',
  run: '/api/v1/copilot/threads/{thread_id}/runs',
  events: '/api/v1/copilot/runs/{run_id}/events',
});
const QUESTIONS = Object.freeze([
  'How many days of casual leave do I have left?',
  'Who on my team is out this week?',
  'What does the leave policy say about carrying days forward?',
]);
const FOLLOW_UPS = Object.freeze(['And next week?', 'Thanks. Can you say that in one line?']);
const ENDED = Object.freeze(['run.completed', 'run.failed', 'run.cancelled', 'run.interrupted']);
// A run's stream ends after its last event; give it time on a busy stack.
const STREAM_TIMEOUT = '120s';
const turnTime = new Trend('copilot_turn_ms', true);

export const options = {
  scenarios: {
    browse: {
      executor: 'constant-vus',
      exec: 'browse',
      vus: vusFrom(__ENV.BROWSE_VUS, 50),
      duration,
    },
    copilot: { executor: 'constant-vus', exec: 'copilot', vus: talkers, duration },
  },
  thresholds: Object.assign(gateThresholds('browse'), {
    'http_req_failed{scenario:copilot}': [`rate<${MAX_ERROR_RATE}`],
  }),
  summaryTrendStats: TREND_STATS,
};

http.setResponseCallback(http.expectedStatuses(200, 201, 202));

let random;

export function browse() {
  random = random || seededRandom(seed * 7919 + __VU);
  browseOnce(browserOf(people, __VU), people, random);
}

export function copilot() {
  random = random || seededRandom(seed * 15485863 + __VU);
  // The talkers go through the headcount in turn, each VU on its own people.
  const person = roundRobin(tokens.employees, __VU - 1 + __ITER * talkers);
  const headers = authHeaders(person, JSON_HEADERS);
  const key = `load-${__VU}-${__ITER}-${Date.now()}`;

  const started = Date.now();
  const thread = http.post(
    url(ROUTES.thread),
    jsonBody({ message: roundRobin(QUESTIONS, __ITER) }),
    params(ROUTES.thread, Object.assign({ 'Idempotency-Key': `${key}-1` }, headers)),
  );
  expectStatus(thread, ROUTES.thread, 201);
  const first = jsonOf(thread);
  if (first === null || !first.run || !stream(person, first.run.id)) {
    return;
  }
  turnTime.add(Date.now() - started);
  sleep(thinkSeconds(random, 2, 4));

  const again = Date.now();
  const followUp = http.post(
    url(fill(ROUTES.run, { thread_id: first.thread.id })),
    jsonBody({ message: roundRobin(FOLLOW_UPS, __ITER) }),
    params(ROUTES.run, Object.assign({ 'Idempotency-Key': `${key}-2` }, headers)),
  );
  expectStatus(followUp, ROUTES.run, 202);
  const second = jsonOf(followUp);
  if (second !== null && stream(person, second.id)) {
    turnTime.add(Date.now() - again);
  }
  sleep(thinkSeconds(random, 3, 6));
}

// Reads a run's event stream to its end; true when the run's last event came.
function stream(person, runId) {
  const response = http.get(
    url(fill(ROUTES.events, { run_id: runId })),
    params(ROUTES.events, authHeaders(person, { Accept: 'text/event-stream' }), {}, {
      timeout: STREAM_TIMEOUT,
    }),
  );
  expectStatus(response, ROUTES.events, 200);
  const body = typeof response.body === 'string' ? response.body : '';
  return check(response, {
    [`${ROUTES.events} reached the run's end`]: () =>
      ENDED.some((event) => body.includes(`event: ${event}`)),
  });
}
