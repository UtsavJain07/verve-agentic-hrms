// The load scenarios' pure helpers: a seeded random, the weighted request mix, think times,
// durations and the ramp's steps. Nothing here touches the network, so `tests/mix.test.js` runs
// them as they are.

// The browse mix of `GET` requests under /api/v1, by share of requests; `person` marks the route
// whose `{employee_id}` the scenario fills with someone's employee id.
export const BROWSE_MIX = Object.freeze([
  { name: '/api/v1/dashboard/summary', weight: 25 },
  { name: '/api/v1/people', weight: 20 },
  { name: '/api/v1/people/{employee_id}', weight: 15, person: true },
  { name: '/api/v1/leave/balances', weight: 10 },
  { name: '/api/v1/leave/requests', weight: 10 },
  { name: '/api/v1/attendance', weight: 10 },
  { name: '/api/v1/approvals', weight: 10 },
]);

const UNIT_SECONDS = Object.freeze({ h: 3600, m: 60, s: 1 });
const TWO_TO_32 = 4294967296;

// A small xorshift generator: the same seed gives the same numbers, in [0, 1).
export function seededRandom(seed) {
  let state = (Math.abs(Math.trunc(Number(seed))) % 0x7fffffff) || 0x2545f491;
  return function next() {
    state ^= state << 13;
    state ^= state >>> 17;
    state ^= state << 5;
    return (state >>> 0) / TWO_TO_32;
  };
}

// Returns a function that picks an entry with a chance proportional to its `weight`.
export function weightedPicker(entries) {
  if (!Array.isArray(entries) || entries.length === 0) {
    throw new Error('a mix needs at least one entry');
  }
  const total = entries.reduce((sum, entry) => {
    if (!(entry.weight > 0)) {
      throw new Error(`the weight of ${entry.name} is not a positive number`);
    }
    return sum + entry.weight;
  }, 0);
  return function pick(random) {
    let left = random() * total;
    for (const entry of entries) {
      left -= entry.weight;
      if (left < 0) {
        return entry;
      }
    }
    return entries[entries.length - 1];
  };
}

// A think time in seconds, evenly between `min` and `max`.
export function thinkSeconds(random, min, max) {
  return min + random() * (max - min);
}

// The entry at `index`, going round the list: the same index always gives the same entry.
export function roundRobin(list, index) {
  if (list.length === 0) {
    throw new Error('the list is empty');
  }
  return list[((index % list.length) + list.length) % list.length];
}

// A k6 duration such as `5m`, `90s` or `1m30s`, in whole seconds.
export function seconds(duration) {
  const text = String(duration).trim();
  const parts = text.match(/(\d+)([hms])/g);
  if (parts === null || parts.join('') !== text) {
    throw new Error(`"${text}" is not a duration such as 5m, 90s or 1m30s`);
  }
  return parts.reduce((sum, part) => {
    const unit = part[part.length - 1];
    return sum + Number(part.slice(0, -1)) * UNIT_SECONDS[unit];
  }, 0);
}

// The ramp's stages: `start` VUs for one step, then `increment` more each step up to `top`; each
// step reaches its VUs within its first second and holds them for the rest.
export function rampStages(start, top, increment, stepSeconds) {
  if (!(start > 0 && increment > 0 && top >= start && stepSeconds > 1)) {
    throw new Error('a ramp needs 0 < start <= top, a positive increment and steps over 1s');
  }
  const stages = [{ duration: `${stepSeconds}s`, target: start }];
  for (let vus = start + increment; vus <= top; vus += increment) {
    stages.push({ duration: '1s', target: vus });
    stages.push({ duration: `${stepSeconds - 1}s`, target: vus });
  }
  return stages;
}

// The VUs of the step the ramp is in, `elapsedMs` after it started.
export function stepAt(elapsedMs, start, top, increment, stepSeconds) {
  const step = Math.max(0, Math.floor(elapsedMs / (stepSeconds * 1000)));
  return Math.min(top, start + step * increment);
}

// The `step` tag of a request sent `elapsedMs` after the ramp started: its step's VUs.
export function stepTag(elapsedMs, start, top, increment, stepSeconds) {
  return { step: String(stepAt(elapsedMs, start, top, increment, stepSeconds)) };
}

// Every step's VUs, for one threshold per step.
export function rampSteps(start, top, increment) {
  const steps = [];
  for (let vus = start; vus <= top; vus += increment) {
    steps.push(vus);
  }
  return steps;
}

// A date `days` after `day` (a YYYY-MM-DD text), as YYYY-MM-DD.
export function addDays(day, days) {
  const at = new Date(`${day}T00:00:00Z`);
  if (Number.isNaN(at.getTime())) {
    throw new Error(`"${day}" is not a date such as 2026-10-26`);
  }
  at.setUTCDate(at.getUTCDate() + days);
  return at.toISOString().slice(0, 10);
}
