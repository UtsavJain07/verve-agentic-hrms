// clockin: the 09:30 burst. Every person of the headcount clocks in once, the arrivals spread
// evenly over 60 seconds by default (DURATION), with up to VUS (default 50) requests in flight.
// A person already clocked in today gets 409, which is the API's answer and no failure; they are
// counted apart. Gate: under 1% of requests failing; the p95 is reported.

import http from 'k6/http';
import exec from 'k6/execution';
import { Counter } from 'k6/metrics';

import { authHeaders, loadTokens } from './lib/auth.js';
import {
  JSON_HEADERS,
  MAX_ERROR_RATE,
  TREND_STATS,
  expectStatus,
  jsonBody,
  params,
  url,
  vusFrom,
} from './lib/checks.js';

const tokens = loadTokens();
const ROUTE = '/api/v1/attendance/clock';
const duration = __ENV.DURATION || '60s';
const inFlight = vusFrom(__ENV.VUS, 50);
const alreadyIn = new Counter('clockin_already_in');

export const options = {
  scenarios: {
    clockin: {
      executor: 'constant-arrival-rate',
      rate: tokens.employees.length,
      timeUnit: duration,
      duration,
      preAllocatedVUs: inFlight,
      maxVUs: inFlight,
    },
  },
  thresholds: { http_req_failed: [`rate<${MAX_ERROR_RATE}`] },
  summaryTrendStats: TREND_STATS,
};

http.setResponseCallback(http.expectedStatuses(200, 409));

export default function () {
  const index = exec.scenario.iterationInTest;
  if (index >= tokens.employees.length) {
    return;
  }
  const person = tokens.employees[index];
  const response = http.post(
    url(ROUTE),
    jsonBody({ action: 'in' }),
    params(ROUTE, authHeaders(person, JSON_HEADERS)),
  );
  expectStatus(response, ROUTE, [200, 409]);
  if (response.status === 409) {
    alreadyIn.add(1);
  }
}
