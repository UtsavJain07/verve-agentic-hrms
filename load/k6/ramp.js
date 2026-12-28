// ramp: the browse mix from 10 VUs up, 10 more each step, to find where the API saturates. The
// top is VUS (default 200) and each step lasts DURATION (default 30s), so the ramp to 200 fits in
// 10 minutes, inside the sign-in tokens' 15. Every request is tagged with its step (`step`, the
// step's VUs), and each step after the first has the browse gate as thresholds of its own: the run
// stops at the first step whose p95 reaches 300 ms or whose failures reach 1%, and that step's
// figures are in the summary and the points. The first step warms the stack up (caches, the
// worker's start-up jobs) and is reported but not judged.

import http from 'k6/http';
import exec from 'k6/execution';

import { everyone, loadTokens } from './lib/auth.js';
import { browseOnce, browserOf } from './lib/browse.js';
import { MAX_ERROR_RATE, P95_MS, TREND_STATS, vusFrom } from './lib/checks.js';
import { rampStages, rampSteps, seconds, seededRandom, stepTag } from './lib/mix.js';

const tokens = loadTokens();
const people = everyone(tokens);
const START = 10;
const INCREMENT = 10;
const top = vusFrom(__ENV.VUS, 200);
const stepSeconds = seconds(__ENV.DURATION || '30s');
const seed = Number(__ENV.SEED || 1);
// A step is judged once it has run for a while, not on its first requests.
const SETTLE = `${Math.max(1, Math.floor(stepSeconds / 3))}s`;

function stepThresholds() {
  const thresholds = {};
  for (const vus of rampSteps(START, top, INCREMENT).slice(1)) {
    thresholds[`http_req_duration{step:${vus}}`] = [
      { threshold: `p(95)<${P95_MS}`, abortOnFail: true, delayAbortEval: SETTLE },
    ];
    thresholds[`http_req_failed{step:${vus}}`] = [
      { threshold: `rate<${MAX_ERROR_RATE}`, abortOnFail: true, delayAbortEval: SETTLE },
    ];
  }
  return thresholds;
}

export const options = {
  scenarios: {
    ramp: {
      executor: 'ramping-vus',
      startVUs: START,
      stages: rampStages(START, top, INCREMENT, stepSeconds),
      gracefulRampDown: '0s',
    },
  },
  thresholds: stepThresholds(),
  summaryTrendStats: TREND_STATS,
};

http.setResponseCallback(http.expectedStatuses(200));

let random;

export default function () {
  random = random || seededRandom(seed * 7919 + __VU);
  const elapsed = Date.now() - exec.scenario.startTime;
  browseOnce(browserOf(people, __VU), people, random, stepTag(elapsed, START, top, INCREMENT, stepSeconds));
}
