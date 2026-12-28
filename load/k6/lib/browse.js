// One step of the browse mix, shared by `browse`, `copilot` (beside it) and `ramp`.

import http from 'k6/http';
import { sleep } from 'k6';

import { authHeaders } from './auth.js';
import { expectStatus, fill, params, url } from './checks.js';
import { BROWSE_MIX, roundRobin, thinkSeconds, weightedPicker } from './mix.js';

const pickRoute = weightedPicker(BROWSE_MIX);
export const THINK_MIN_SECONDS = 1;
export const THINK_MAX_SECONDS = 3;

// The person a VU browses as: VUs take the people in turn.
export function browserOf(people, vu) {
  return roundRobin(people, vu - 1);
}

// Sends one request of the mix as `person`, then thinks for 1 to 3 seconds. `tags` are added to
// the request's own (the ramp's step).
export function browseOnce(person, people, random, tags) {
  const route = pickRoute(random);
  const other = roundRobin(people, Math.floor(random() * people.length));
  const path = route.person ? fill(route.name, { employee_id: other.employee_id }) : route.name;
  const response = http.get(url(path), params(route.name, authHeaders(person), tags));
  expectStatus(response, route.name, 200);
  sleep(thinkSeconds(random, THINK_MIN_SECONDS, THINK_MAX_SECONDS));
  return response;
}
