// The request helpers of lib/checks.js: k6 run tests/checks.test.js (no network).

import { cases, same, testOptions, throws } from './assert.js';
import {
  JSON_HEADERS,
  MAX_ERROR_RATE,
  P95_MS,
  TREND_STATS,
  baseUrl,
  fill,
  gateThresholds,
  jsonBody,
  params,
  url,
  vusFrom,
} from '../lib/checks.js';

export const options = testOptions;

export default function () {
  cases({
    'the summary keeps the median, p90, p95 and p99': () =>
      ['med', 'p(90)', 'p(95)', 'p(99)'].every((stat) => TREND_STATS.includes(stat)),
    'the gate is 300 ms and 1%': () => P95_MS === 300 && MAX_ERROR_RATE === 0.01,
    'the base URL has no trailing slash': () => !baseUrl().endsWith('/'),
    'a path goes under the base URL': () => url('/api/v1/people') === `${baseUrl()}/api/v1/people`,
    'a template is filled with its values': () =>
      fill('/api/v1/approvals/{approval_id}/decide', { approval_id: 'a b' }) === '/api/v1/approvals/a%20b/decide',
    'a template without its value is refused': () => throws(() => fill('/people/{employee_id}', {}), 'no value'),
    'a request names its route and keeps other tags': () =>
      same(params('/api/v1/people/{employee_id}', { A: '1' }, { step: '20' }), {
        headers: { A: '1' },
        tags: { step: '20', name: '/api/v1/people/{employee_id}' },
      }),
    'extra request parameters are kept': () => params('/x', {}, {}, { timeout: '120s' }).timeout === '120s',
    'the route tag cannot be replaced by an id': () => params('/x', {}, { name: 'id-123' }).tags.name === '/x',
    'the gate covers every request, or one scenario': () =>
      same(gateThresholds(), { http_req_duration: ['p(95)<300'], http_req_failed: ['rate<0.01'] }) &&
      same(Object.keys(gateThresholds('browse')), [
        'http_req_duration{scenario:browse}',
        'http_req_failed{scenario:browse}',
      ]),
    'VUS falls back to the default': () => vusFrom(undefined, 50) === 50 && vusFrom('', 5) === 5,
    'VUS is read as a whole number': () => vusFrom('20', 50) === 20,
    'VUS that is not a whole number of at least 1 is refused': () =>
      ['0', '-3', '2.5', 'ten'].every((value) => throws(() => vusFrom(value, 50), 'VUS must be')),
    'a JSON body is JSON': () => jsonBody({ action: 'in' }) === '{"action":"in"}',
    'JSON bodies say so': () => JSON_HEADERS['Content-Type'] === 'application/json',
  });
}
