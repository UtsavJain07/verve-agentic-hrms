// The pure helpers of lib/mix.js: k6 run tests/mix.test.js (no network).

import { cases, same, testOptions, throws } from './assert.js';
import {
  BROWSE_MIX,
  addDays,
  rampStages,
  rampSteps,
  roundRobin,
  seconds,
  seededRandom,
  stepAt,
  stepTag,
  thinkSeconds,
  weightedPicker,
} from '../lib/mix.js';

export const options = testOptions;

function draws(random, count) {
  return Array.from({ length: count }, () => random());
}

function shares(entries, count, seed) {
  const pick = weightedPicker(entries);
  const random = seededRandom(seed);
  const counts = {};
  for (let i = 0; i < count; i += 1) {
    const name = pick(random).name;
    counts[name] = (counts[name] || 0) + 1;
  }
  return counts;
}

export default function () {
  const tenThousand = shares(BROWSE_MIX, 10000, 42);
  cases({
    'the browse mix adds up to 100': () => BROWSE_MIX.reduce((sum, entry) => sum + entry.weight, 0) === 100,
    'the browse mix names route templates, never ids': () =>
      BROWSE_MIX.every((entry) => entry.name.startsWith('/api/v1/') && !/[0-9a-f]{8}-/.test(entry.name)),
    'only the person route needs an employee id': () =>
      BROWSE_MIX.filter((entry) => entry.name.includes('{employee_id}')).every((entry) => entry.person) &&
      BROWSE_MIX.filter((entry) => entry.person).length === 1,
    'the same seed gives the same numbers': () => same(draws(seededRandom(7), 20), draws(seededRandom(7), 20)),
    'another seed gives other numbers': () => !same(draws(seededRandom(7), 20), draws(seededRandom(8), 20)),
    'a seed of zero still draws': () => new Set(draws(seededRandom(0), 50)).size > 40,
    'numbers fall in [0, 1)': () => draws(seededRandom(3), 1000).every((value) => value >= 0 && value < 1),
    'each route is picked about as often as its weight says': () =>
      BROWSE_MIX.every((entry) => Math.abs(tenThousand[entry.name] / 100 - entry.weight) < 2),
    'a lone entry is always picked': () => {
      const pick = weightedPicker([{ name: 'only', weight: 3 }]);
      const random = seededRandom(1);
      return draws(random, 10).every(() => pick(random).name === 'only');
    },
    'an empty mix is refused': () => throws(() => weightedPicker([]), 'at least one entry'),
    'a weight of zero is refused': () => throws(() => weightedPicker([{ name: 'x', weight: 0 }]), 'positive'),
    'think times fall between their bounds': () => {
      const random = seededRandom(11);
      return draws(random, 200).every(() => {
        const think = thinkSeconds(random, 1, 3);
        return think >= 1 && think < 3;
      });
    },
    'round robin goes round': () =>
      same([0, 1, 2, 3, 4, -1].map((index) => roundRobin(['a', 'b', 'c'], index)), ['a', 'b', 'c', 'a', 'b', 'c']),
    'round robin refuses an empty list': () => throws(() => roundRobin([], 0), 'empty'),
    'durations read as seconds': () =>
      same(['5m', '90s', '1m30s', '1h', '60s', '3m'].map(seconds), [300, 90, 90, 3600, 60, 180]),
    'a duration that is not one is refused': () =>
      ['', 'five', '5', '5x', '1m 30s', '-5s'].every((text) => throws(() => seconds(text), 'is not a duration')),
    'the ramp holds 10 VUs for a step, then adds 10 each step to 200': () => {
      const stages = rampStages(10, 200, 10, 30);
      return (
        stages.length === 1 + 19 * 2 &&
        same(stages[0], { duration: '30s', target: 10 }) &&
        same(stages.slice(1, 3), [
          { duration: '1s', target: 20 },
          { duration: '29s', target: 20 },
        ]) &&
        same(stages[stages.length - 1], { duration: '29s', target: 200 })
      );
    },
    'the ramp to 200 in 30s steps lasts 10 minutes': () =>
      rampStages(10, 200, 10, 30).reduce((sum, stage) => sum + seconds(stage.duration), 0) === 600,
    'a ramp without room is refused': () => throws(() => rampStages(10, 5, 10, 30), 'a ramp needs'),
    'the step follows the elapsed time and stops at the top': () =>
      same(
        [0, 29999, 30000, 59999, 60000, 570000, 600000, 900000].map((ms) => stepAt(ms, 10, 200, 10, 30)),
        [10, 10, 20, 20, 30, 200, 200, 200],
      ),
    'the step tag is the step VUs as text': () =>
      same(stepTag(45000, 10, 200, 10, 30), { step: '20' }) && same(stepTag(-5, 10, 200, 10, 30), { step: '10' }),
    'every step has its VUs': () => same(rampSteps(10, 50, 10), [10, 20, 30, 40, 50]),
    'the steps match the stages': () => {
      const targets = rampStages(10, 200, 10, 30).map((stage) => stage.target);
      return same([...new Set(targets)], rampSteps(10, 200, 10));
    },
    'days are added across months and years': () =>
      same(
        [addDays('2026-10-26', 42), addDays('2026-12-25', 7), addDays('2026-03-01', -1)],
        ['2026-12-07', '2027-01-01', '2026-02-28'],
      ),
    'a date that is not one is refused': () => throws(() => addDays('26/10/2026', 1), 'is not a date'),
  });
}
