// Render the actual report list after a paused batch and a successful resume.
'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const { Node, document } = require('./ui_dom.cjs')();
document.querySelectorAll = () => [];
const context = vm.createContext({ window: {}, document, Node, performance });
const load = name => vm.runInContext(fs.readFileSync(require.resolve('../web/' + name), 'utf8'), context, { filename: name });
load('ui.js');
const PX = context.PX = context.window.PX;
const files = ['A', 'B'].map(key => ({
  path: 'D:\\' + key + '\\wall.png', place_root: 'D:\\' + key, ref_key: key,
  refs: { complete: false, issues: ['budget'], count: 0 },
}));
const result = { groups: [{ files }], stats: { scan_id: 'scan', reference_locations: 2, reference_completed: 0 } };
const read = el => el.flat().map(n => n.textContent).join('');
let modal, refreshes = 0;
const buttons = name => modal.body.flat().filter(n => n.tag === 'button' && read(n) === name);
const press = name => {
  const matches = buttons(name);
  assert.equal(matches.length, 1, name);
  return matches[0].listeners.click();
};
const calls = [];
Object.assign(PX, {
  dupsResult: () => result, icon: () => new Node('svg'), isCurrent: page => page === 'dups',
  workBlocked: () => false, fail: err => { throw err; }, confirm: async () => true,
  modal: opts => { modal = opts; return { close() { opts.onClose?.(); } }; },
  api: { async run(method, args, progress, started) {
    assert.equal(method, 'dup_references');
    assert.equal(args.mode, 'continuous');
    assert.deepEqual([...args.ref_keys], ['A', 'B']);
    calls.push(args.resume_id);
    const resumed = !!args.resume_id;
    started('job');
    progress({ batch: 1, batches: 12, searched: 2, bytes: 640, steps: 4, total: 2, done: 1, current: 'D:\\B' });
    assert.match(read(modal.body), /已遍历 1 \/ 2.*640 B/);
    const reports = {};
    for (const f of files) {
      const finished = resumed || f.ref_key === 'A';
      reports[f.ref_key] = { root: f.place_root, complete: finished, finished, searched: 2, bytes: 640,
        copies: { [f.path]: { count: 1, found: ['app.js'], issues: finished ? [] : ['stopped'] } } };
    }
    return { reports, skipped: [], slices: 1, added_files: 2, added_bytes: 640, complete: resumed,
      stop_reason: resumed ? 'finished' : 'paused', resume_id: resumed ? '' : 'cursor', remaining: resumed ? 0 : 1 };
  } },
});
load('dup-references.js');
module.exports = (async () => {
  PX.dupReferences.workspace(() => refreshes++);
  await press('补查 2 个位置');
  assert.match(read(modal.body), /已暂停补查.*还有 1 个位置可继续/);
  assert.equal(buttons('查看报告').length, 2);
  await press('可继续');
  assert.equal(buttons('查看报告').length, 1);
  assert.match(read(modal.body), /D:\\B/);
  await press('继续补查本批（剩 1 个位置）');
  assert.equal(refreshes, 2);
  assert.deepEqual(calls, ['', 'cursor']);
  assert.equal(PX.dupReferences.progress('scan').complete, 2);
  assert.equal(buttons('查看报告').length, 2);
  await buttons('查看报告')[0].listeners.click();
  assert.equal(modal.title, '工程引用补查结果');
  assert.match(read(modal.body), /累计查阅 2 个文件.*app\.js/);

  // Another location may be ready for large texts while a regular batch is paused.
  // The UI must not promise an unavailable action or discard the active cursor.
  PX.dupReferences.clear();
  result.groups.push({ files: [{ path: 'D:\\C\\logo.png', place_root: 'D:\\C', ref_key: 'C',
    refs: { complete: false, issues: ['large'], inventory: '2:aa', count: 0 } }] });
  result.stats.reference_locations = 3;
  PX.dupReferences.workspace(() => refreshes++);
  assert.equal(buttons('补查较大文本 · 1 个位置').length, 1);
  await press('补查 2 个位置');
  assert.equal(buttons('补查较大文本 · 1 个位置').length, 0);
  assert.match(read(modal.body), /本批还剩 1 个位置.*完成本批后.*1 个位置.*较大文本/);
  await press('继续补查本批（剩 1 个位置）');
  assert.equal(buttons('补查较大文本 · 1 个位置').length, 1);
  assert.deepEqual(calls, ['', 'cursor', '', 'cursor']);
})();
