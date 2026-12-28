// The scenarios' shared options, request parameters and checks.
//
// Every request carries a `name` tag with its route template (never an id), so per-route figures
// group in k6's points; k6's own `status` tag stays. A scenario declares the statuses it expects
// with `http.setResponseCallback`, so `http_req_failed` counts only real failures.

import { check } from 'k6';

// The summary export holds the median, p90, p95 and p99 of every trend.
export const TREND_STATS = Object.freeze(['avg', 'min', 'med', 'max', 'p(90)', 'p(95)', 'p(99)']);
// The browse gate: p95 under 300 ms and under 1% of requests failing.
export const P95_MS = 300;
export const MAX_ERROR_RATE = 0.01;

// The API's base URL, from the environment (compose sets http://api:8000).
export function baseUrl() {
  const base = __ENV.BASE_URL || 'http://localhost:8000';
  return base.replace(/\/+$/, '');
}

export function url(path) {
  return `${baseUrl()}${path}`;
}

// A route template with its parameters filled in: fill('/people/{id}', {id: 'x'}).
export function fill(template, values) {
  return template.replace(/\{([a-z_]+)\}/g, (whole, key) => {
    if (!(key in values)) {
      throw new Error(`no value for ${whole} in ${template}`);
    }
    return encodeURIComponent(values[key]);
  });
}

// Request parameters: the headers, and the tags that name the route (plus any others; the route's
// name always wins, so no id can take its place).
export function params(name, headers, tags, extra) {
  return Object.assign(
    { headers: headers || {}, tags: Object.assign({}, tags || {}, { name }) },
    extra || {},
  );
}

// Checks that a response has one of `statuses`; the check is named after the route.
export function expectStatus(response, name, statuses) {
  const allowed = Array.isArray(statuses) ? statuses : [statuses];
  return check(response, { [`${name} answered ${allowed.join(' or ')}`]: (r) => allowed.includes(r.status) });
}

// A response's JSON body, or `null` when it has none or it does not parse.
export function jsonOf(response) {
  try {
    return response.json();
  } catch (error) {
    return null;
  }
}

// The browse gate's thresholds, on every request or on one scenario's.
export function gateThresholds(scenario) {
  const where = scenario ? `{scenario:${scenario}}` : '';
  return {
    [`http_req_duration${where}`]: [`p(95)<${P95_MS}`],
    [`http_req_failed${where}`]: [`rate<${MAX_ERROR_RATE}`],
  };
}

// A VU count from the environment, or the default.
export function vusFrom(value, fallback) {
  if (value === undefined || value === '') {
    return fallback;
  }
  const vus = Number(value);
  if (!Number.isInteger(vus) || vus < 1) {
    throw new Error(`VUS must be a whole number of at least 1, not "${value}"`);
  }
  return vus;
}

// A JSON body with its content type.
export function jsonBody(body) {
  return JSON.stringify(body);
}

export const JSON_HEADERS = Object.freeze({ 'Content-Type': 'application/json' });
