// Run the actual preview scheduler without a real disk or browser.
'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

module.exports = (async () => {
  let now = 0, nextId = 1, io, fired, inflight = 0, max = 0;
  let modal, cleared = 0;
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
    if (attrs == null || typeof attrs !== 'object' || attrs.tag || Array.isArray(attrs)) {
      if (attrs != null) children.unshift(attrs);
      attrs = {};
    }
    return {
      tag, attrs, children, isConnected: true,
      classList: { add: c => classes.add(c), contains: c => classes.has(c), remove: c => classes.delete(c) },
      appendChild(item) { this.children.push(item); return item; },
      setAttribute(name, v) { this.attrs[name] = v; },
      contains() { return false; },
      addEventListener(name, listener) { this['on' + name] = listener; },
      replaceChildren(...items) { this.children = items; },
    };
  }
  const PX = {
    fmt: { count: String, bytes: String, date: String }, icon: String, h,
    displayPath: String, copyPathButton: String, revealButton: String,
    modal(options) {
      return modal = { ...options, box: h('div'), close: options.onClose };
    },
    api: { call(method, args) {
      if (method === 'dup_preview_clear') { cleared++; return Promise.resolve({}); }
      assert.equal(method, 'dup_preview');
      calls.push({ ...args });
      max = Math.max(max, ++inflight);
      return new Promise((resolve, reject) => pending.push(result => {
        --inflight;
        if (result instanceof Error) reject(result);
        else resolve(result);
      }));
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
  const done = (data = 'data:image/png;base64,AA==') => finish({ kind: 'image', width: 120, height: 90, data });
  const finish = async result => {
    pending.shift()(result);
    await new Promise(resolve => setImmediate(resolve));
  };
  const pic = b => b.classList.contains('has-photo');
  const rows = Array.from({ length: 6000 }, (_, i) => group(i));
  const extra = ['zip', 'md', 'exe', 'svg', 'PDF', 'mp3', 'mp4', 'unknown'].map((ext, i) => group(6000 + i, ext));
  assert.deepEqual(extra.map(g => view.describe(g).action), ['看目录', '读摘录', ...Array(6).fill('看详情')]);
  assert.equal(view.filter(rows.concat(extra), 'image', () => {}).filtered.length, 6001);
  assert.equal(view.filter(rows, 'text', () => {}).filtered.length, 0);
  assert.equal(view.describe(group(6, 'PNG', 24 * MB + 1)).readable, false);
  assert.deepEqual(['DOCX', 'pptx', 'xlsx', 'wav'].map(ext => view.describe(group(9, ext)).action),
    ['读摘录', '读摘录', '看表名', '看波形']);
  const protectedGroup = group(6100);
  protectedGroup.files[0].account = 'other';
  assert.equal(view.describe(protectedGroup).index, 1);
  protectedGroup.files[1].blocked = true;
  assert.equal(view.describe(protectedGroup).readable, false);

  const page = view.page('A', rows, 'images');
  const [a, b, c] = rows.slice(0, 40).map(page);
  [...extra, protectedGroup, group(6200, 'png', 8 * MB + 1)].forEach(page);
  assert.equal(io.watched.size, 41, 'images above the former 8 MiB limit now load automatically');
  await tick(1000);
  assert.equal(calls.length, 0);
  env.document.hidden = true;
  io.see(true, b);
  await tick(1000);
  assert.equal(calls.length, 0, 'do not start background reads while the view is hidden');
  env.document.hidden = false;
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
  assert.ok(!pic(b), 'backend must revalidate every re-entry before serving the cache');
  await tick(20);
  assert.equal(calls[1].group_id, 2);
  const old = io;
  view.reset(true);
  assert.equal(fired, null);
  assert.equal(io.watched.size, 0);
  await done();
  assert.ok(!pic(c), 'stale response was dropped');
  old.see(true, a);
  rows.slice(0, 40).map(view.page('B', rows, 'manual'));
  await tick(500);
  assert.equal(calls.length, 2);
  assert.equal(io, old, 'no observer when disabled');

  const fresh = rows.slice(0, 29).map(view.page('C', rows, 'images'));
  io.see(true, ...fresh);
  view.release({ querySelector: () => fresh[27] });
  for (let i = 0; i < 28; i++) {
    await tick(120);
    await done(i === 27 ? 'https://invalid.example/tracker' : undefined);
  }
  assert.equal(max, 1);
  assert.equal(calls.at(-1).group_id, 28);
  assert.ok(!pic(fresh[28]), 'no remote image sources');
  assert.equal(fresh[28].children[1].children[0], '未能预览');
  assert.equal(fresh[28].attrs['aria-busy'], 'false');
  io.see(false, fresh[0], fresh[26]);
  io.see(true, fresh[0], fresh[26]);
  assert.ok(!pic(fresh[26]));
  assert.ok(!pic(fresh[0]));
  await tick(150);
  assert.equal(calls.at(-1).group_id, 0);
  await done();
  view.reset(true);
  assert.equal(timers.size, 0);

  // A renamed member can still supply a photo without opening a blocked original.
  const renamed = group(7100, 'bin');
  renamed.files[1].path = 'D:\\B\\renamed.heic';
  assert.equal(view.describe(renamed).index, 1);
  assert.equal(view.filter([renamed], 'image', () => {}).filtered.length, 1);
  assert.equal(view.describe(group(1, 'gif', 5 * MB)).readable, false);
  assert.equal(view.describe(group(2, 'tiff')).readable, true);

  const mixed = [group(7000, 'png', 13 * MB), group(7001, 'md'), group(7002, 'zip'), ...rows.slice(0, 47)];
  let located;
  const badges = mixed.slice(0, 40).map(view.page('D', mixed, 'rich', (idx, g) => { located = [idx, g.id]; }));
  io.see(true, badges[1], badges[2]);
  await tick(95);
  assert.equal(calls.at(-1).group_id, 7001);
  await finish({ kind: 'text', text: '<script>alert(1)</script>\n   example' });
  assert.equal(badges[1].children[1].children[0], '<script>alert(1)</script> example');
  await tick(50);
  await finish({ kind: 'zip', count: 1, entries: [{ name: 'one.png' }] });
  assert.ok(badges[2].classList.contains('has-excerpt'));
  // No explicit read is needed for large images, text or archives in the open viewer.
  badges[0].attrs.onclick();
  const navigation = key => modal.box.onkeydown({ key, preventDefault() {} });
  const arrow = () => navigation('ArrowRight');
  const stage = () => modal.body.children[1].children[0];
  assert.equal(calls.at(-1).group_id, 7000);
  assert.ok(calls.at(-1).detail);
  await done();
  assert.equal(stage().children[0].tag, 'img');
  arrow();
  await tick(80);
  assert.equal(calls.at(-1).group_id, 7001);
  assert.equal(calls.at(-1).warm, undefined);
  await finish({ kind: 'text', text: '<b>not HTML</b>' });
  assert.equal(stage().children[0].children[0], '<b>not HTML</b>');
  arrow();
  await tick(80);
  await finish({ kind: 'zip', count: 1, entries: [{ name: 'book.md', size: 300 }] });
  assert.equal(stage().children[0].tag, 'div.dup-zip-rows');
  const start = calls.length;
  for (let i = 0; i < 39; i++) {
    arrow();
    await tick(20);
  }
  assert.equal(calls.length, start);
  await tick(70);
  assert.equal(calls.at(-1).group_id, mixed[41].id, 'viewer crosses the 40-group page boundary');
  await done();
  await tick(240);
  assert.equal(calls.at(-1).warm, true);
  assert.equal(calls.at(-1).group_id, mixed[42].id);
  navigation('ArrowLeft');
  await tick(80);
  assert.equal(calls.length, start + 2, 'one in-flight full preview or prefetch at a time');
  await finish({ prepared: true });
  assert.equal(calls.at(-1).group_id, mixed[40].id);
  arrow();
  await done();
  assert.notEqual(stage().children[0].tag, 'img', 'an old response cannot replace the next file');
  await tick(80);
  await done();
  modal.close('locate');
  assert.deepEqual(located, [41, mixed[41].id]);
  await tick(300);
  assert.equal(pending.length, 0, 'closing cancels adjacent prefetch');
  view.reset(true);
  const manual = view.page('E', mixed, 'manual')(mixed[0]);
  manual.attrs.onclick();
  await done();
  arrow();
  await tick(600);
  assert.equal(pending.length, 0, 'manual mode reads nothing when navigating');
  assert.equal(stage().children[0].tag, 'div.dup-view-note');
  modal.close();
  view.reset(true);
  const blocked = view.page('F', rows, 'images')(rows[0]);
  io.see(true, blocked);
  await tick(100);
  assert.equal(blocked.attrs['aria-busy'], 'true');
  await finish(new Error('文件或查重结果已变化，请重新扫描后查看。privatedata'));
  assert.equal(blocked.children[1].children[0], '文件已变化');
  assert.equal(blocked.attrs['aria-busy'], 'false');
  assert.ok(!blocked.title.includes('privatedata'));
  io.see(false, blocked);
  io.see(true, blocked);
  await tick(500);
  assert.equal(pending.length, 0, 'a failed thumbnail must not create a retry loop');
  view.reset(true);
  assert.ok(cleared >= 3);
  assert.equal(max, 1);
  assert.equal(timers.size, 0);
})();
