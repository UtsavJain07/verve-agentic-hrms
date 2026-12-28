// browse: people reading their pages. 50 VUs for 5 minutes by default (VUS, DURATION), each
// signed in as one person and sending the mix of lib/mix.js with 1 to 3 seconds between requests.
// The gate: p95 under 300 ms and under 1% of requests failing.

import http from 'k6/http';

import { everyone, loadTokens } from './lib/auth.js';
import { browseOnce, browserOf } from './lib/browse.js';
import { TREND_STATS, gateThresholds, vusFrom } from './lib/checks.js';
import { seededRandom } from './lib/mix.js';

const tokens = loadTokens();
const people = everyone(tokens);
const seed = Number(__ENV.SEED || 1);

export const options = {
  scenarios: {
    browse: {
      executor: 'constant-vus',
      vus: vusFrom(__ENV.VUS, 50),
      duration: __ENV.DURATION || '5m',
    },
  },
  thresholds: gateThresholds(),
  summaryTrendStats: TREND_STATS,
};

http.setResponseCallback(http.expectedStatuses(200));

let random;

export default function () {
  random = random || seededRandom(seed * 7919 + __VU);
  browseOnce(browserOf(people, __VU), people, random);
}
