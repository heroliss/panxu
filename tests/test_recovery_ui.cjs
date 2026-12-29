// A batch lookup does not grant a real restore or send arbitrary paths to the backend.
'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const { Node, document } = require('./ui_dom.cjs')();
const context = vm.createContext({ window: {}, document, Node });
const load = name => vm.runInContext(fs.readFileSync(require.resolve('../web/' + name), 'utf8'), context, { filename: name });
load('ui.js');
const PX = context.PX = context.window.PX;
const content = n => n.flat().map(e => e.textContent).join('');
let modal, finish;
const calls = [];
Object.assign(PX, {
  state: { init: {} }, icon: () => new Node('svg'), progressBar: () => new Node('div'),
  modal: opts => {
    modal = opts;
    for (const a of opts.actions) a.ref?.(new Node('button'));
    return { close() {} };
  },
  api: { call: (name, params) => {
    calls.push({ name, ...params });
    return new Promise(resolve => { finish = resolve; });
  } },
});
load('recovery.js');
const review = PX.recovery;
const entry = { kind: 'recycle', id: 'batch', item_count: 2 };
assert.equal(review.available(entry), true);
assert.equal(review.available({ ...entry, state: 'running' }), false);
assert.equal(review.available({ ...entry, state: 'interrupted' }), true);
assert.equal(review.available({ ...entry, details: { permanent_count: 2 } }), false);
assert.equal(review.available({ ...entry, kind: 'delete' }), false);
assert.equal(review.canUndo({ revert: {}, undo_blocked: 'later' }), false);
assert.equal(review.canUndo({ revert: {}, followup: { reverted: true } }), false);
assert.equal(review.canUndo({ revert: {} }), true);
assert.match(review.undoNote({ revert: { action: 'service', start_type: 'auto' } }), /不启动或停止服务/);
const items = Array.from({ length: 1000 }, (_, i) => ({ path: 'D:\\examples\\file' + i, status: i ? 'missing' : 'found', sandbox_id: 'dummy' }));
const done = () => new Promise(resolve => setImmediate(resolve));
module.exports = (async () => {
  review.choose({ entry_id: entry.id });
  assert.deepEqual(calls, [{ name: 'recovery', entry_id: 'batch' }]);
  finish({ id: 'batch', items, total: 1500 });
  await done();
  assert.match(content(modal.body), /日志保留的 1,000 项/);
  assert.equal(modal.body.flat().filter(n => n.classList.contains('recovery-item')).length, 30);
  assert.doesNotMatch(content(modal.body), /还原演练文件/);
  modal.actions.find(a => a.label === '重新核对').onClick();
  assert.equal(calls.length, 2);
  modal.onClose();
  finish({ id: 'batch', items: [items[0]], total: 1 });
  await done();
  assert.doesNotMatch(content(modal.body), /file0/);
  review.open('other', 'file880');
  finish({ id: 'other', items, total: items.length });
  await done();
  assert.match(content(modal.body), /file880/);
  assert.doesNotMatch(content(modal.body), /file879/);
  assert.equal(calls.length, 3);
  PX.state.init.sandbox = true;
  review.open('restored');
  finish({ id: 'restored', items: [{ path: 'C:\\example', status: 'restored', deleted_at: 45 }], total: 1 });
  await done();
  assert.match(content(modal.body), /已还原 1/);
  assert.match(content(modal.body), /已还原到原位置/);
  assert.doesNotMatch(content(modal.body), /需核对|还原演练文件/);
})();
