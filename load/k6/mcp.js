// mcp: an MCP client's calls. 10 VUs for 3 minutes by default (VUS, DURATION); each VU holds one
// of the run's personal access tokens (scope hr.read; the tokens file spreads them over at least
// five managers, HR people or admins, at most two each) and, in turn, lists the tools and asks for
// its holder's team calendar. Each VU paces itself to at most 50 calls a minute, under the 60 a
// token may make; two tokens of one person stay under the 120 a person may make. Gate: under 1%
// failing.

import http from 'k6/http';
import { check, sleep } from 'k6';

import { authHeaders, loadTokens } from './lib/auth.js';
import { MAX_ERROR_RATE, TREND_STATS, expectStatus, jsonBody, jsonOf, params, url, vusFrom } from './lib/checks.js';
import { roundRobin } from './lib/mix.js';

const tokens = loadTokens();
const ROUTE = '/mcp';
const CALLS_PER_MINUTE = 50;
const CALLS_PER_ITERATION = 2;
const ITERATION_SECONDS = (60 / CALLS_PER_MINUTE) * CALLS_PER_ITERATION;
const HEADERS = Object.freeze({
  'Content-Type': 'application/json',
  Accept: 'application/json, text/event-stream',
});

export const options = {
  scenarios: {
    mcp: { executor: 'constant-vus', vus: vusFrom(__ENV.VUS, 10), duration: __ENV.DURATION || '3m' },
  },
  thresholds: { http_req_failed: [`rate<${MAX_ERROR_RATE}`] },
  summaryTrendStats: TREND_STATS,
};

http.setResponseCallback(http.expectedStatuses(200));

// One JSON-RPC request; the `name` tag also names the method, so each groups on its own.
function call(holder, id, method, rpcParams) {
  const name = `${ROUTE} ${method}`;
  const response = http.post(
    url(ROUTE),
    jsonBody({ jsonrpc: '2.0', id, method, params: rpcParams }),
    params(name, authHeaders(holder, HEADERS)),
  );
  expectStatus(response, name, 200);
  const body = jsonOf(response);
  check(body, {
    [`${name} has a result`]: (reply) => reply !== null && reply.result !== undefined && reply.error === undefined,
  });
  return body;
}

export default function () {
  const started = Date.now();
  const holder = roundRobin(tokens.pats, __VU - 1);
  const listed = call(holder, 1, 'tools/list', {});
  check(listed, {
    'tools/list offers team_calendar': (reply) =>
      reply !== null && !!reply.result && (reply.result.tools || []).some((tool) => tool.name === 'team_calendar'),
  });
  const today = new Date().toISOString().slice(0, 10);
  const calendar = call(holder, 2, 'tools/call', {
    name: 'team_calendar',
    arguments: { start_date: today },
  });
  check(calendar, {
    'team_calendar answered': (reply) => reply !== null && !!reply.result && reply.result.isError !== true,
  });
  sleep(Math.max(0, ITERATION_SECONDS - (Date.now() - started) / 1000));
}
