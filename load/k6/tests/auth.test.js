// The tokens file's reading and the pairs of lib/auth.js: k6 run tests/auth.test.js (no network,
// no file: the people below are made up, and their tokens are plain words).

import { cases, same, testOptions, throws } from './assert.js';
import { FORMAT_VERSION, PERSONAS, authHeaders, everyone, leavePairs, parseTokens } from '../lib/auth.js';

export const options = testOptions;

function person(code, manager, role) {
  return {
    token: `sign-in-${code}`,
    user_id: `user-${code}`,
    employee_id: `employee-${code}`,
    code,
    role: role || 'employee',
    manager_id: manager ? `employee-${manager}` : null,
    is_manager: false,
  };
}

function tokensFile(changes) {
  const personas = {};
  PERSONAS.forEach((name, index) => {
    personas[name] = person(`P${index}`, null, 'hr');
  });
  return Object.assign(
    {
      version: FORMAT_VERSION,
      issued_at: '2026-10-26T04:30:00Z',
      expires_at: '2026-10-26T04:45:00Z',
      personas,
      // E2 and E3 report to E1; E4 to the persona P1; E5 to someone without a token.
      employees: [
        person('E1', null, 'manager'),
        person('E2', 'E1'),
        person('E3', 'E1'),
        person('E4', 'P1'),
        person('E5', 'X9'),
        personas.priya,
      ],
      pats: [Object.assign(person('E1', null, 'manager'), { name: 'load-1', token_id: 't1', scopes: ['hr.read'] })],
    },
    changes || {},
  );
}

function text(changes) {
  return JSON.stringify(tokensFile(changes));
}

export default function () {
  const tokens = parseTokens(text());
  const pairs = leavePairs(tokens);
  cases({
    'a version 1 file is read': () => tokens.version === 1 && tokens.employees.length === 6,
    'text that is not JSON is refused': () => throws(() => parseTokens('{'), 'not JSON'),
    'another version is refused': () => throws(() => parseTokens(text({ version: 2 })), 'not version 1'),
    'a missing persona is refused': () => {
      const file = tokensFile();
      delete file.personas.rohan;
      return throws(() => parseTokens(JSON.stringify(file)), 'personas.rohan is missing');
    },
    'empty lists are refused': () =>
      throws(() => parseTokens(text({ employees: [] })), 'no employees') &&
      throws(() => parseTokens(text({ pats: [] })), 'no pats'),
    'a person without a token is refused, naming where': () => {
      const file = tokensFile();
      file.employees[2].token = '';
      return throws(() => parseTokens(JSON.stringify(file)), 'employees[2] has no token');
    },
    'an error never quotes a token': () => {
      const file = tokensFile();
      file.employees[1].code = '';
      try {
        parseTokens(JSON.stringify(file));
      } catch (error) {
        return !String(error.message).includes('sign-in-');
      }
      return false;
    },
    'everyone is the personas, then the headcount, each once': () => {
      const codes = everyone(tokens).map((one) => one.code);
      return same(codes, ['P0', 'P1', 'P2', 'P3', 'P4', 'E1', 'E2', 'E3', 'E4', 'E5']);
    },
    'a pair is a person and the holder of their manager_id': () =>
      same(
        pairs.map((pair) => [pair.employee.code, pair.manager.code]),
        [
          ['E2', 'E1'],
          ['E3', 'E1'],
          ['E4', 'P1'],
        ],
      ),
    'a person whose manager has no token has no pair': () => !pairs.some((pair) => pair.employee.code === 'E5'),
    'the headers sign in as the person': () =>
      same(authHeaders(tokens.employees[1]), { Authorization: 'Bearer sign-in-E2' }) &&
      same(authHeaders(tokens.employees[1], { Accept: 'x' }), { Authorization: 'Bearer sign-in-E2', Accept: 'x' }),
  });
}
