// Render the actual report list after a paused batch and a successful resume.
'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const { Node, document } = require('./ui_dom.cjs')();
document.querySelectorAll = () => [];
Node.prototype.querySelectorAll = function (selector) {
  assert.equal(selector, '.ref-causes button');
  return this.querySelector('.ref-causes').children.filter(n => n.tag === 'button');
};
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
assert.match(PX.copyFacts({ refs: { count: 2 } }).map(read).join(''), /2 个文件含引用线索/);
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
    progress({ batch: 1, batches: 12, searched: 2, bytes: 640, steps: 4, total: 2, done: 1, current: 'D:\\B',
      mentions: ['app.js', 'wall.html', 'menu.yml', 'too-many.txt'] });
    assert.match(read(modal.body), /文件名线索见 app\.js、wall\.html、menu\.yml · 以报告为准/);
    assert.doesNotMatch(read(modal.body), /too-many\.txt/);
    assert.equal(buttons('查看报告').length, 0);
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
  // The ordinary-copy filter scopes both visible rows and the action.
  result.groups = [{ files: [{ ...files[0], place: 'project' }, { path: 'D:\\Photos\\wall.png' }] },
    { files: [{ ...files[1], place: 'project' }, { path: 'D:\\App\\wall.png', place: 'program' }] }];
  result.stats = { scan_id: 'filtered', reference_locations: 2, reference_completed: 0,
    reference_cut_short: 2, reference_finished_with_gaps: 0, reference_shared: 4 };
  PX.dupReferences.workspace(() => refreshes++);
  assert.match(read(modal.body), /查重时.*到达上限或暂停 2 个.*嵌套目录复用核对结果 4 次/);
  assert.equal(buttons('补查 2 个位置').length, 1);
  await press('含普通位置 1');
  assert.match(read(modal.body), /筛选后显示 1 \/ 2.*只列出同组中含普通位置/);
  assert.equal(buttons('补查 2 个位置').length, 0);
  assert.equal(buttons('补查 1 个位置').length, 1);
  assert.doesNotMatch(read(modal.body), /D:\\B/);
  const accept = PX.confirm;
  let scope;
  PX.confirm = async opts => { scope = opts; return false; };
  await press('补查 1 个位置');
  assert.equal(scope.title, '只补查这个位置的引用');
  assert.match(read(scope.body), /D:\\A/);
  assert.doesNotMatch(read(scope.body), /D:\\B/);
  assert.deepEqual(calls, []);
  PX.confirm = accept;
  PX.dupReferences.clear();
  result.groups = [{ files }];
  result.stats = { scan_id: 'scan', reference_locations: 3, reference_completed: 1 };
  PX.dupReferences.workspace(() => refreshes++);
  assert.match(read(modal.body), /全部 3 个位置.*首轮已查完 1 个位置。下方列出其余 2 个位置/);
  Object.assign(result.stats, { reference_locations: 2, reference_completed: 0 });
  await press('补查 2 个位置');
  assert.doesNotMatch(read(modal.body), /首轮已查完/);
  assert.match(read(modal.body), /补查列表 2/);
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
    refs: { complete: false, issues: ['large', 'excluded'], exclusions: ['excluded_path'], inventory: '2:aa', count: 0 } }] });
  result.stats.reference_locations = 3;
  PX.dupReferences.workspace(() => refreshes++);
  assert.equal(buttons('补查较大文本 · 1 个位置').length, 1);
  await press('排除范围1');
  assert.match(read(modal.body), /排除范围内的内容仍会跳过.*符合条件的其他文本/);
  await press('排除范围1');
  await press('补查 2 个位置');
  assert.equal(buttons('补查较大文本 · 1 个位置').length, 0);
  assert.match(read(modal.body), /本批还剩 1 个位置.*完成本批后.*1 个位置.*较大文本/);
  await press('继续补查本批（剩 1 个位置）');
  assert.equal(buttons('补查较大文本 · 1 个位置').length, 1);
  assert.deepEqual(calls, ['', 'cursor', '', 'cursor']);

  // The opt-in ceiling must come from its own visible action, also on resume.
  PX.dupReferences.clear();
  result.groups = [{ files }];
  result.stats.reference_locations = 2;
  result.stats.scan_id = 'second';
  result.stats.recovered_reference_keys = ['A'];
  Object.assign(files[0].refs, { issues: ['oversized'], inventory: '3:1' });
  Object.assign(files[1].refs, { issues: ['excluded'], exclusions: ['private_config'] });
  const confirmations = [];
  PX.confirm = async opts => { confirmations.push(opts); return confirmations.length > 1; };
  let requests = 0;
  PX.api.run = async (method, args) => {
    requests++;
    assert.equal(method, 'dup_references');
    assert.equal(args.large_only, true);
    assert.equal(args.extended_size, true);
    assert.deepEqual([...args.ref_keys], ['A']);
    assert.equal(args.resume_id, requests > 1 ? 'next' : '');
    const finished = requests > 1;
    return { reports: { A: { root: files[0].place_root, complete: finished, finished, searched: 1,
      large_only: true, extended_size: true, bytes: 56789, copies: { [files[0].path]: {
        count: 1, kinds: ['unity'], found: ['art.unity'], issues: finished ? [] : ['stopped', 'oversized'] } } } },
      skipped: [], slices: 1, added_files: 1, added_bytes: 56789, complete: finished,
      stop_reason: finished ? 'finished' : 'paused', resume_id: finished ? '' : 'next', remaining: finished ? 0 : 1 };
  };
  PX.dupReferences.workspace(() => refreshes++);
  assert.match(read(modal.body), /目录身份与上次相符/);
  assert.equal(PX.dupReferences.restoredCount(result.stats), 1);
  assert.ok(!read(modal.body).includes('D:\\B'));
  await press('扩大至 128 MiB · 1 个位置');
  assert.equal(requests, 0);
  assert.match(read(confirmations[0].body), /128 MiB.*不.*调用 AI/);
  assert.equal(confirmations[0].ok, '确认查阅至 128 MiB');
  await press('扩大至 128 MiB · 1 个位置');
  assert.equal(requests, 1);
  await press('继续补查较大文本');
  assert.equal(requests, 2);
  assert.match(read(modal.body), /Unity 资源标识.*art\.unity/);
  assert.equal(PX.dupReferences.latest(files[0]).kinds[0], 'unity');
  assert.equal(PX.dupReferences.progress('second').protectedCount, 1);
  assert.equal(PX.dupReferences.restoredCount(result.stats), 0);
  assert.equal(PX.dupReferences.progress('scan'), null);
})();
