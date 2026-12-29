// The shared move/delete dialog must never re-run an operation or hide a partial result.
'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const { Node, document } = require('./ui_dom.cjs')();
const context = vm.createContext({ window: { addEventListener() {} }, document, Node, performance, setInterval, clearInterval, setTimeout, clearTimeout });
const load = name => vm.runInContext(fs.readFileSync(require.resolve('../web/' + name), 'utf8'), context, { filename: name });
load('ui.js');
const PX = context.PX = context.window.PX;
const path = 'D:\\examples\\folder';
const content = n => n.flat().map(e => e.textContent).join('');
let modal, end, progress, stop, count = 0;
Object.assign(PX, {
  state: { init: {} }, fail: e => { throw e; }, icon: () => new Node('svg'),
  confirm: async options => {
    assert.equal(options.ok, '确认永久删除');
    assert.match(content(options.body), /已核对 1 个目录.*3 个文件、2 个子目录/);
    return true;
  },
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
      if (name === 'review_folders') {
        assert.equal(args.versions[path], 'reviewed');
        started('review');
        update({ current: path, files: 3, dirs: 2, size: 100 });
        return [{ path, directory: true, version: 'checked-deep', files: 3, dirs: 2, permanent: true }];
      }
      assert.equal(name, 'delete_paths');
      assert.equal(args.mode, 'permanent');
      assert.equal(args.versions[path], 'checked-deep');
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
    progress({ total: 1, reviewing: true, review_files: 9, review_size: 60 });
    assert.match(content(modal.body), /再次核对.*9 个文件/);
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

  PX.api.run = async name => { assert.equal(name, 'review_folders'); return [{ path, blocked: '深层内容已变化' }]; };
  assert.equal(await PX.deleteFlow({ paths: [path] }), null);
  assert.equal(modal.title, '文件夹已保留');
  assert.match(content(modal.body), /深层内容已变化/);
  const keep = path + '-project';
  const row = path => ({ path, directory: true, exists: true, version: 'sample' });
  PX.api.call = async () => [row(keep), row(path)];
  PX.api.run = async name => {
    assert.equal(name, 'review_folders');
    return [{ ...row(keep), permanent: false, risk: '含工程标记', files: 1, dirs: 0, size: 4096 }];
  };
  let seen = false;
  PX.confirm = async options => {
    seen = true;
    assert.equal(options.ok, '确认移入回收站');
    assert.match(options.title, /仅处理已核对的 1 项/);
    const body = content(options.body);
    assert.match(body, /含工程标记/);
    assert.match(body, /未能完整核对/);
    assert.doesNotMatch(body, /直接删除立即释放/);
    return false;
  };
  assert.equal(await PX.deleteFlow({ paths: [path, keep], defaultMode: 'permanent' }), null);
  assert.ok(seen);
  // A late completion of the read-only job cannot open a confirmation after Stop.
  PX.api.run = async (name, args, update, started) => {
    assert.equal(name, 'review_folders');
    started('op');
    return new Promise(resolve => { end = resolve; });
  };
  let closed = false;
  PX.modal = opts => { modal = opts; return { close: () => { closed = true; } }; };
  PX.confirm = async () => { throw Error('cancelled review reached confirmation'); };
  const slow = PX.deleteFlow({ paths: [path, keep] });
  await new Promise(resolve => setTimeout(resolve, 450));
  assert.equal(modal.title, '核对文件夹内容');
  await modal.actions[0].onClick(new Node('button'));
  end([row(path), row(keep)]);
  assert.equal(await slow, null);
  assert.equal(count, 2);
  assert.ok(closed);
})();
