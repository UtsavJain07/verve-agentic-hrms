// What the helper tests share: one iteration, and every check must pass.

import { check } from 'k6';

// Not frozen: k6 adds fields of its own to the options a script exports.
export const testOptions = {
  vus: 1,
  iterations: 1,
  thresholds: { checks: ['rate==1'] },
};

export function same(actual, expected) {
  return JSON.stringify(actual) === JSON.stringify(expected);
}

// True when `run` throws an error whose message holds `fragment`.
export function throws(run, fragment) {
  try {
    run();
  } catch (error) {
    return String(error.message).includes(fragment);
  }
  return false;
}

// Runs named cases; each is a function returning true when it holds.
export function cases(named) {
  return check(null, named);
}
