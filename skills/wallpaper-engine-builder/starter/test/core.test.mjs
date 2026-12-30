import assert from 'node:assert/strict';
import test from 'node:test';
import '../src/settings.js';
import '../src/core.js';

const { Core, Settings } = globalThis;

test('the loop starts again where it ended', () => {
  assert.equal(Core.loopTime(0), 0);
  assert.equal(Core.loopTime(Core.LOOP_MS), 0);
  assert.equal(Core.loopTime(Core.LOOP_MS * 1.5), 0.5);
});

test('the frame limit keeps to the fps and does not catch up after a stall', () => {
  const due = Core.frameLimit();
  let drawn = 0;
  for (let ms = 0; ms < 1000; ms += 1000 / 60) drawn += due(ms, 30);
  assert.ok(drawn >= 29 && drawn <= 31, String(drawn));
  assert.equal(due(9000, 30), true);
  assert.equal(due(9010, 30), false);
});

const packet = (v) => new Array(128).fill(v);

test('music rises smoothly, a quiet song still counts, and silence settles at 0', () => {
  const m = Core.musicFollower();
  let now = 0;
  const run = (seconds, v) => {
    let level;
    for (let i = 0; i < seconds * 60; i++) { now += 1000 / 60; if (v !== null && i % 2 === 0) m.hear(packet(v), now); level = m.level(now, 1 / 60); }
    return level.bass;
  };
  m.hear(packet(0.02), now);
  assert.ok(m.level(now, 1 / 60).bass < 0.3); // no jump
  assert.ok(run(1, 0.02) > 0.9);
  assert.ok(run(2, 0) < 0.01);
  run(1, 0.02);
  assert.ok(run(2, null) < 0.01); // the packets stopped
});

test('a bad audio packet is ignored', () => {
  const m = Core.musicFollower();
  m.hear(null, 0);
  m.hear([1, 2], 0);
  assert.equal(m.level(0, 1).bass, 0);
});

test('settings: only known keys, in range', () => {
  const s = Settings.merge(Settings.defaults(), {
    mist: { value: 900 }, clock: { value: false }, brightness: { value: 'x' }, schemecolor: { value: '1 0 2' }, other: { value: 1 },
  });
  assert.equal(s.mist, 100);
  assert.equal(s.clock, false);
  assert.equal(s.brightness, Settings.defaults().brightness);
  assert.equal(s.schemecolor, Settings.defaults().schemecolor);
  assert.ok(!('other' in s));
});

test('project.json lists every setting and turns audio on', () => {
  const p = Settings.projectJson();
  assert.equal(p.type, 'web');
  assert.equal(p.general.supportsaudioprocessing, true);
  assert.deepEqual(Object.keys(p.general.properties), Object.keys(Settings.SETTINGS));
});

test('the clock', () => {
  assert.equal(Core.clockText(new Date(2026, 0, 1, 0, 5), false), '12:05');
  assert.equal(Core.clockText(new Date(2026, 0, 1, 0, 5), true), '00:05');
  assert.equal(Core.clockText(new Date(2026, 0, 1, 15, 30), false), '3:30');
});
