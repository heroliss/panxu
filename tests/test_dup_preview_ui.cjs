// Run the actual preview scheduler without a real disk or browser.
'use strict';
const assert = require('node:assert/strict');
const { execFileSync } = require('node:child_process');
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
      tag, attrs, children, isConnected: true, hidden: !!attrs.hidden,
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
    referenceGaps: refs => refs.issues?.join('、'), refKind: (refs, i) => refs.kinds[i],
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
  // Use the exact native format policy embedded in the packaged script, without duplicating its values.
  const script = execFileSync(process.env.PYTHON || (process.platform === 'win32' ? 'python' : 'python3'),
    ['-B', '-X', 'utf8', '-c', "from pathlib import Path; from panxu.ui_bundle import preview_script; print(preview_script(Path('web/dup-preview.js').read_text(encoding='utf-8')))"],
    { cwd: path.join(__dirname, '..'), encoding: 'utf8', windowsHide: true });
  vm.runInNewContext(script, env);
  const view = PX.dupPreviews, MB = 1024 ** 2;
  const group = (id, ext = 'JPEG', size = MB) => ({ id, content_id: 'cid' + id, size,
    files: ['A', 'B'].map(dir => ({ path: 'D:\\' + dir + '\\' + id + '.' + ext })) });
  const done = (data = 'data:image/png;base64,AA==') => finish({ kind: 'image', width: 120, height: 90, data });
  const finish = async (result, index = 0) => {
    pending.splice(index, 1)[0](result);
    await new Promise(resolve => setImmediate(resolve));
  };
  const copied = [];
  PX.copyText = value => copied.push(value);
  const small = { ...group(91, 'txt', 131072), content_id: 'a'.repeat(32) };
  const big = { ...group(92, 'zip', 131073), content_id: 'b'.repeat(40) };
  const smallProof = view.proof(small);
  assert.match(JSON.stringify(smallProof), /BLAKE2b-128/);
  assert.match(JSON.stringify(smallProof), /131072 字节/);
  assert.match(JSON.stringify(view.proof(big)), /BLAKE2b-160/);
  assert.match(JSON.stringify(view.proof(big)), /仅首尾相同不会/);
  assert.ok(!JSON.stringify(view.proof({ ...big, content_id: small.content_id })).includes(small.content_id));
  assert.ok(!JSON.stringify(view.proof({ ...small, content_id: '<invalid>' })).includes('<invalid>'));
  const [, , explain, explanation] = smallProof.children;
  assert.equal(explanation.hidden, true);
  explain.attrs.onclick();
  assert.equal(explain.attrs['aria-expanded'], 'true');
  assert.equal(explanation.hidden, false);
  explain.attrs.onclick();
  assert.equal(explain.attrs['aria-expanded'], 'false');
  assert.equal(explanation.hidden, true);
  smallProof.children[1].children[2].attrs.onclick();
  assert.deepEqual(copied, [small.content_id]);
  assert.equal(calls.length, 0, 'evidence uses the existing scan and never reopens files');
  const pic = b => b.classList.contains('has-photo');
  const rows = Array.from({ length: 6000 }, (_, i) => group(i));
  const extra = ['zip', 'md', 'exe', 'svg', 'PDF', 'mp3', 'mp4', 'unknown'].map((ext, i) => group(6000 + i, ext));
  assert.deepEqual(extra.map(g => view.describe(g).action), ['看目录', '读摘录', '看详情', '看源码', '看首页', '看信息', '看信息', '看详情']);
  assert.equal(view.filter(rows.concat(extra), 'image', () => {}).filtered.length, 6001);
  assert.equal(view.filter(rows, 'text', () => {}).filtered.length, 0);
  assert.equal(view.describe(group(6, 'PNG', 64 * MB + 1)).readable, false);
  assert.equal(view.describe(group(6, 'PNG', 35 * MB)).readable, true);
  assert.equal(view.describe(group(7, 'zip', 309 * MB)).action, '看目录');
  assert.equal(view.describe(group(8, 'pdf', 32 * MB + 1)).action, '看详情');
  const caption = badge => badge.children[1].children[1].children[0];
  const [exe, zip, large] = [extra[2], group(8, 'zip', 309 * MB), group(9, 'png', 80 * MB)]
    .map(view.page('empty', rows, 'manual'));
  assert.equal(caption(exe), '应用程序');
  assert.equal(caption(zip), '看目录');
  assert.equal(caption(large), '图片');
  assert.ok(!JSON.stringify(large.children).includes('超过'));
  assert.ok(large.attrs.title.includes('超过 64 MiB'));
  assert.notEqual(exe.children[0].children[0], zip.children[0].children[0]);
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
  assert.equal(caption(fresh[28]), '看详情');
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
  assert.equal(view.describe(group(1, 'gif', 8.4 * MB)).readable, true);
  assert.equal(view.describe(group(1, 'gif', 32 * MB + 1)).readable, false);
  assert.equal(view.describe(group(2, 'tiff')).readable, true);

  const mixed = [group(7000, 'png', 13 * MB), group(7001, 'md'), group(7002, 'zip'), ...rows.slice(0, 47)];
  mixed[0].content_id = 'f'.repeat(40);
  // A search can match the last copy while a different file is the source of the pixels.
  const matched = { path: 'D:\\Assets\\cover.png', refs: { count: 3, complete: false,
    found: ['Scenes\\Main.unity', 'src\\style.css'], kinds: ['unity', 'path'], issues: ['large'] } };
  mixed[0].files.push(...Array.from({ length: 18 }, (_, i) => ({ path: 'D:\\copies\\' + i + '.png' })), matched);
  mixed[1].content_id = '8'.repeat(40);
  let located;
  const badges = mixed.slice(0, 40).map(view.page('D', mixed, 'rich', (idx, g) => { located = [idx, g.id]; }, g => g.files.at(-1)));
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
  const evidence = () => JSON.stringify(modal.body.children[0].children[2].children);
  assert.ok(evidence().includes(mixed[0].content_id));
  const heading = JSON.stringify(modal.body.children[0].children[0]);
  assert.match(heading, /cover\.png.*预览取自 7000\.png/);
  const side = modal.body.children[1].children[1];
  assert.match(JSON.stringify(side), /当前文件.*3 个文件含引用线索.*unity.*Main\.unity.*style\.css.*仅列出 2 个来源.*large.*预览来源/);
  assert.equal(side.children.length, 13, 'first 10 copies and the show more button');
  while (side.children.at(-1).tag === 'button.btn.small') {
    const button = side.children.pop();
    button.attrs.onclick({ currentTarget: { remove() {} } });
  }
  assert.deepEqual(side.children.slice(2).map(row => row.children[0].children[2]).sort(),
    mixed[0].files.map(f => f.path).sort());
  assert.equal(calls.at(-1).index, 0, 'source stays bound to the original group index');
  assert.equal(calls.at(-1).group_id, 7000);
  assert.ok(calls.at(-1).detail);
  await done();
  assert.equal(stage().children[0].tag, 'img');
  // Zoom remains reachable in the fixed footer when the evidence or the copies scroll.
  const zoomButton = () => modal.actions.find(action => action.spacer).node.children[1];
  assert.equal(zoomButton().disabled, false);
  const photo = stage().children[0];
  Object.assign(photo, { naturalWidth: 1200, naturalHeight: 800, style: {} });
  Object.assign(stage(), { clientWidth: 600, clientHeight: 450 });
  const beforeZoom = calls.length;
  zoomButton().attrs.onclick();
  assert.ok(stage().classList.contains('magnified'));
  assert.equal(photo.style.width, '1200px');
  assert.equal(stage().scrollLeft, 300);
  photo.attrs.onclick({ offsetX: 42, offsetY: 18 });
  assert.ok(!stage().classList.contains('magnified'));
  photo.attrs.onclick({ offsetX: 450, offsetY: 225 });
  assert.equal(stage().scrollLeft, 600);
  assert.equal(calls.length, beforeZoom, 'zoom never reopens the file');
  arrow();
  assert.equal(zoomButton().hidden, true);
  assert.equal(zoomButton().disabled, true);
  assert.equal(stage().scrollLeft, 0);
  assert.ok(!stage().classList.contains('magnified'));
  await tick(80);
  assert.equal(calls.at(-1).group_id, 7001);
  assert.equal(calls.at(-1).warm, undefined);
  await finish({ kind: 'text', text: '<b>not HTML</b>' });
  assert.equal(stage().children[0].children[0], '<b>not HTML</b>');
  assert.ok(evidence().includes(mixed[1].content_id));
  assert.ok(!evidence().includes(mixed[0].content_id));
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
  assert.equal(caption(blocked), '需复查');
  assert.equal(blocked.attrs['aria-busy'], 'false');
  assert.ok(!blocked.title.includes('privatedata'));
  io.see(false, blocked);
  io.see(true, blocked);
  await tick(500);
  assert.equal(pending.length, 0, 'a failed thumbnail must not create a retry loop');
  view.reset(true);
  const docs = [group(8500, 'mp4', 800 * MB), group(8501, 'pdf'), group(8502, 'gif', 8.4 * MB)];
  const samples = docs.map(view.page('G', docs, 'rich'));
  io.see(true, samples[1], samples[0], samples[2]);
  await tick(110);
  assert.equal(calls.at(-1).group_id, 8502, 'do not let a slow PDF block visible photos');
  await done();
  await tick(90);
  assert.equal(calls.at(-1).group_id, 8500);
  await finish({ kind: 'media', label: 'MP4 影片信息', text: '1920 × 1080', title: '0:33', data: 'https://invalid.example' });
  assert.ok(!JSON.stringify(samples[0].children).includes('invalid.example'));
  await tick(90);
  const pdf = { kind: 'image', pages: 7, data: 'data:image/png;base64,AA==', width: 640, height: 960 };
  await finish(pdf);
  assert.ok(samples[1].title.includes('共 7 页'));
  samples[1].attrs.onclick();
  await finish(pdf);
  assert.ok(stage().children[0].tag === 'img');
  await tick(400);
  assert.equal(calls.at(-1).group_id, 8502);
  assert.equal(calls.at(-1).warm, true);
  await finish({ prepared: true });
  modal.close();
  view.reset(true);
  assert.ok(cleared >= 3);
  assert.equal(max, 1);
  assert.equal(timers.size, 0);

  // A PDF can take several seconds. A newly visible image can use the second native slot.
  const files = [group(9000, 'pdf'), group(9001, 'png'), group(9002, 'pdf'), group(9003, 'jpg')];
  const batch = files.map(view.page('slow', files, 'rich'));
  const laterPhoto = { kind: 'image', width: 360, height: 240, data: 'data:image/png;base64,AQ==' };
  io.see(true, batch[0], batch[2]);
  await tick(200);
  assert.equal(calls.at(-1).group_id, 9000);
  assert.equal(pending.length, 1);
  fired();
  io.see(true, batch[1], batch[3]);
  await tick(90);
  assert.equal(pending.length, 1, 'let scrolling settle even while a PDF is in flight');
  await tick(40);
  assert.equal(calls.at(-1).group_id, 9001, 'a cold PDF must not block a photo entering the viewport');
  assert.equal(pending.length, 2);
  batch[1].attrs.onclick();
  assert.equal(pending.length, 2, 'never submit a third read');
  await finish(laterPhoto, 1);
  assert.ok(pic(batch[1]));
  assert.equal(calls.at(-1).detail, true, 'a click takes priority over queued thumbnails');
  assert.equal(calls.at(-1).group_id, 9001);
  await finish(laterPhoto, 1);
  assert.equal(stage().children[0].tag, 'img');
  arrow();
  await tick(90);
  assert.equal(pending.length, 1, 'only one PDF renderer at a time');
  arrow();
  await tick(90);
  assert.equal(calls.at(-1).group_id, 9003, 'the latest browse action replaces a waiting PDF');
  await finish(laterPhoto, 1);
  modal.close();
  io.see(false, batch[0], batch[3]);
  await tick(500);
  assert.equal(pending.length, 1);
  assert.equal(timers.size, 0, 'do not poll while only the next PDF is waiting');
  await finish(pdf);
  assert.ok(!pic(batch[0]), 'old offscreen result is not attached');
  await tick(80);
  assert.equal(calls.at(-1).group_id, 9002);
  assert.equal(calls.at(-1).detail, false);
  batch[2].attrs.onclick();
  assert.equal(pending.length, 1, 'reuse the PDF thumbnail work before requesting its full view');
  await finish(pdf);
  assert.equal(calls.at(-1).detail, true);
  assert.equal(calls.at(-1).group_id, 9002);
  arrow();
  await tick(80);
  assert.equal(calls.at(-1).group_id, 9003, 'a photo also bypasses an old full-page PDF request');
  await finish(laterPhoto, 1);
  await finish(pdf);
  assert.equal(stage().children[0].attrs.src, laterPhoto.data, 'a late PDF must not replace the current photo');
  modal.close();
  view.reset(true);
  assert.equal(max, 2);
  assert.equal(inflight, 0);
  assert.equal(timers.size, 0);
})();
