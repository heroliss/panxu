// The shared move/delete dialog must never re-run an operation or hide a partial result.
'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const { Node, document } = require('./ui_dom.cjs')();
const context = vm.createContext({ window: { addEventListener() {} }, document, Node, performance, setInterval, clearInterval });
const load = name => vm.runInContext(fs.readFileSync(require.resolve('../web/' + name), 'utf8'), context, { filename: name });
load('ui.js');
const PX = context.PX = context.window.PX;
const path = 'D:\\examples\\folder';
const content = n => n.flat().map(e => e.textContent).join('');
let modal, end, progress, stop, count = 0;
Object.assign(PX, {
  state: { init: {} }, fail: e => { throw e; }, icon: () => new Node('svg'),
  confirm: async options => { assert.equal(options.ok, '确认永久删除'); return true; },
  modal: opts => {
    modal = opts;
    if (opts.locked) {
      stop = new Node('button');
      stop.disabled = opts.actions[0].disabled;
      assert.equal(stop.disabled, true);
      opts.actions[0].ref(stop);
    }
    return { close() {} };
  },
  api: {
    call: async name => {
      assert.equal(name, 'check_paths');
      return [{ path, exists: true, directory: true, version: 'reviewed', size: 100, logical_size: 100 }];
    },
    run: (name, args, update, started) => {
      assert.equal(name, 'delete_paths');
      assert.equal(args.mode, 'permanent');
      assert.equal(args.versions[path], 'reviewed');
      started('op');
      progress = update;
      return new Promise(resolve => { end = resolve; });
    },
    cancel: async id => { assert.equal(id, 'op'); count++; },
  },
});
load('live-scan.js');
load('page-space.js');
module.exports = (async () => {
  let attempts = 0;
  PX.toast = text => assert.match(text, /未移动文件/);
  assert.equal(await PX.deleteFlow({ paths: [path], defaultMode: 'permanent', current: () => false }), null);
  assert.equal(await PX.deleteFlow({ paths: [path], defaultMode: 'permanent', current: () => ++attempts === 1 }), null);
  assert.equal(attempts, 2);
  assert.equal(modal, undefined);
  PX.sel.paths.add(path);
  const running = PX.deleteFlow({ paths: [path], defaultMode: 'permanent' });
  await new Promise(resolve => setImmediate(resolve));
  try {
    assert.equal(stop.disabled, false);
    const bar = modal.body.querySelector('.progress');
    for (let i = 1; i <= 50; i++) progress({ total: 1, current: path, removed_files: i, freed: i });
    assert.equal(modal.body.querySelector('.progress'), bar);
    assert.match(content(modal.body), /已删除 50 个文件/);
    await modal.actions[0].onClick(stop);
    await modal.actions[0].onClick(stop);
    assert.equal(count, 1);
    assert.equal(stop.disabled, true);
    assert.match(content(modal.body), /已请求停止/);
  } finally {
    end?.({ mode: 'permanent', freed: 50, done: [], incomplete: [path], removed_files: 50, cancelled: true });
  }
  await running;
  assert.equal(modal.title, '已停止处理');
  assert.match(content(modal.body), /只处理了一部分.*已永久删除 50 个文件/);
  assert.equal(PX.sel.paths.has(path), false);
})();
