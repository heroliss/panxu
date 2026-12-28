// Run the actual preview scheduler without a real disk or browser.
'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

module.exports = (async () => {
  let now = 0, nextId = 1, io, fired, inflight = 0, max = 0;
  const timers = new Map(), calls = [], pending = [];
  const root = {
    addEventListener(type, fn) { assert.equal(type, 'scroll'); fired = fn; },
    removeEventListener(type, fn) { if (fired === fn) fired = null; },
  };
  class Observer {
    constructor(fn, opts) {
      assert.equal(opts.root, root);
      this.callback = fn;
      this.watched = new Set();
      io = this;
    }
    observe(target) { this.watched.add(target); }
    unobserve(target) { this.watched.delete(target); }
    disconnect() { this.watched.clear(); }
    see(visible, ...targets) {
      this.callback(targets.map(target => ({ target, isIntersecting: visible })));
    }
  }
  const delay = (cb, ms) => {
    const id = nextId++;
    timers.set(id, { cb, at: now + ms });
    return id;
  };
  async function tick(ms) {
    const end = now + ms;
    while (true) {
      const next = [...timers].sort((a, b) => a[1].at - b[1].at)[0];
      if (!next || next[1].at > end) break;
      timers.delete(next[0]);
      now = next[1].at;
      next[1].cb();
      await Promise.resolve();
    }
    now = end;
  }
  function h(tag, attrs, ...children) {
    const classes = new Set(tag.split('.').slice(1));
    return {
      tag, attrs, children, isConnected: true,
      classList: { add: c => classes.add(c), contains: c => classes.has(c), remove: c => classes.delete(c) },
      replaceChildren(...items) { this.children = items; },
    };
  }
  const PX = {
    fmt: { count: String }, icon: String, h,
    api: { call(method, args) {
      assert.equal(method, 'dup_preview');
      calls.push({ ...args });
      max = Math.max(max, ++inflight);
      return new Promise(resolve => pending.push(result => { --inflight; resolve(result); }));
    } },
  };
  const env = {
    PX, document: { getElementById: name => name === 'main' && root }, window: { IntersectionObserver: Observer },
    IntersectionObserver: Observer, performance: { now: () => now }, setTimeout: delay, clearTimeout: id => timers.delete(id),
  };
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../web/dup-preview.js'), 'utf8'), env);
  const view = PX.dupPreviews, MB = 1024 ** 2;
  const group = (id, ext = 'JPEG', size = MB) => ({ id, content_id: 'cid' + id, size,
    files: ['A', 'B'].map(dir => ({ path: 'D:\\' + dir + '\\' + id + '.' + ext })) });
  const done = async (data = 'data:image/png;base64,AA==') => {
    pending.shift()({ kind: 'image', width: 120, height: 90, data });
    await new Promise(resolve => setImmediate(resolve));
  };
  const pic = b => b.classList.contains('has-photo');
  const rows = Array.from({ length: 6000 }, (_, i) => group(i));
  const extra = ['zip', 'md', 'exe', 'svg', 'PDF', 'mp3', 'mp4', 'unknown'].map((ext, i) => group(6000 + i, ext));
  assert.deepEqual(extra.map(g => view.describe(g).action), ['看目录', '读摘录', ...Array(6).fill('看详情')]);
  assert.equal(view.filter(rows.concat(extra), 'image', () => {}).filtered.length, 6001);
  assert.equal(view.filter(rows, 'text', () => {}).filtered.length, 0);
  assert.equal(view.describe(group(6, 'PNG', 24 * MB + 1)).readable, false);
  const protectedGroup = group(6100);
  protectedGroup.files[0].account = 'other';
  assert.equal(view.describe(protectedGroup).index, 1);
  protectedGroup.files[1].blocked = true;
  assert.equal(view.describe(protectedGroup).readable, false);

  const page = view.page('A', rows, true);
  const [a, b, c] = rows.slice(0, 40).map(page);
  [...extra, protectedGroup, group(6200, 'png', 8 * MB + 1)].forEach(page);
  assert.equal(io.watched.size, 40);
  await tick(1000);
  assert.equal(calls.length, 0);
  io.see(true, a, b, c);
  await tick(70);
  fired();
  io.see(false, a);
  await tick(90);
  assert.equal(calls.length, 0);
  await tick(10);
  assert.deepEqual(calls, [{ scan_id: 'A', group_id: 1, content_id: 'cid1', index: 0, detail: false }]);
  await tick(200);
  assert.equal(calls.length, 1);
  await done();
  assert.ok(pic(b));
  io.see(false, b);
  assert.ok(!pic(b));
  io.see(true, b);
  assert.ok(pic(b), 'in-memory cache hit');
  await tick(20);
  assert.equal(calls[1].group_id, 2);
  const old = io;
  view.reset(true);
  assert.equal(fired, null);
  assert.equal(io.watched.size, 0);
  await done();
  assert.ok(!pic(c), 'stale response was dropped');
  old.see(true, a);
  rows.slice(0, 40).map(view.page('B', rows, false));
  await tick(500);
  assert.equal(calls.length, 2);
  assert.equal(io, old, 'no observer when disabled');

  const fresh = rows.slice(0, 29).map(view.page('C', rows, true));
  io.see(true, ...fresh);
  view.release({ querySelector: () => fresh[27] });
  for (let i = 0; i < 28; i++) {
    await tick(120);
    await done(i === 27 ? 'https://invalid.example/tracker' : undefined);
  }
  assert.equal(max, 1);
  assert.equal(calls.at(-1).group_id, 28);
  assert.ok(!pic(fresh[28]), 'no remote image sources');
  io.see(false, fresh[0], fresh[26]);
  io.see(true, fresh[0], fresh[26]);
  assert.ok(pic(fresh[26]));
  assert.ok(!pic(fresh[0]), 'oldest image evicted');
  await tick(150);
  assert.equal(calls.at(-1).group_id, 0);
  await done();
  view.reset(true);
  assert.equal(timers.size, 0);
})();
