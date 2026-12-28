// Who the load scenarios sign in as: the tokens file `verve load tokens` mints for the run.
//
// The file (version 1) holds short-lived sign-in tokens for the five personas and today's
// headcount, and the run's personal access tokens (`vrv_pat_…`, scope hr.read). It lives in
// load/results, which is never committed, and is deleted after the run; no token is ever written
// into these scripts. Every person P is {token, user_id, employee_id, code, role, manager_id,
// is_manager}; the scenarios use the lists' own lengths.

import { SharedArray } from 'k6/data';

export const FORMAT_VERSION = 1;
export const PERSONAS = Object.freeze(['priya', 'arjun', 'meera', 'rohan', 'kabir']);
const PERSON_FIELDS = Object.freeze(['token', 'user_id', 'employee_id', 'code', 'role']);
const DEFAULT_FILE = '/out/tokens.json';

// Reads and checks the tokens file's text; the error names what is wrong, never a token.
export function parseTokens(text) {
  let data;
  try {
    data = JSON.parse(text);
  } catch (error) {
    throw new Error('the tokens file is not JSON');
  }
  if (data === null || typeof data !== 'object' || data.version !== FORMAT_VERSION) {
    throw new Error(`the tokens file is not version ${FORMAT_VERSION}`);
  }
  if (data.personas === null || typeof data.personas !== 'object') {
    throw new Error('the tokens file has no personas');
  }
  for (const name of PERSONAS) {
    checkPerson(data.personas[name], `personas.${name}`);
  }
  for (const list of ['employees', 'pats']) {
    if (!Array.isArray(data[list]) || data[list].length === 0) {
      throw new Error(`the tokens file has no ${list}`);
    }
    data[list].forEach((person, index) => checkPerson(person, `${list}[${index}]`));
  }
  return data;
}

function checkPerson(person, where) {
  if (person === null || typeof person !== 'object') {
    throw new Error(`${where} is missing`);
  }
  for (const field of PERSON_FIELDS) {
    if (typeof person[field] !== 'string' || person[field] === '') {
      throw new Error(`${where} has no ${field}`);
    }
  }
}

// The tokens file of the run, read once and shared by every VU (only in a script's init code).
export function loadTokens() {
  const path = __ENV.TOKENS_FILE || DEFAULT_FILE;
  return new SharedArray('tokens', () => [parseTokens(open(path))])[0];
}

// Everyone with a sign-in token: the personas, then the headcount, each person once.
export function everyone(tokens) {
  const seen = new Set();
  const people = [];
  for (const person of [...PERSONAS.map((name) => tokens.personas[name]), ...tokens.employees]) {
    if (!seen.has(person.user_id)) {
      seen.add(person.user_id);
      people.push(person);
    }
  }
  return people;
}

// The leave scenario's pairs: each person whose manager also has a token, with that manager
// (the person whose employee_id is their manager_id).
export function leavePairs(tokens) {
  const byEmployee = new Map(everyone(tokens).map((person) => [person.employee_id, person]));
  const pairs = [];
  for (const person of tokens.employees) {
    const manager = person.manager_id ? byEmployee.get(person.manager_id) : undefined;
    if (manager !== undefined && manager.user_id !== person.user_id) {
      pairs.push({ employee: person, manager });
    }
  }
  return pairs;
}

// The headers that sign a request in as `person`.
export function authHeaders(person, extra) {
  return Object.assign({ Authorization: `Bearer ${person.token}` }, extra || {});
}
