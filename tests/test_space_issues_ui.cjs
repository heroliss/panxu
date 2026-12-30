// The read-only drilldown keeps intentional protection separate from Windows failures.
'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const { Node, document } = require('./ui_dom.cjs')();
const ctx = vm.createContext({ window: {}, document, Node });
const load = name => vm.runInContext(fs.readFileSync(require.resolve('../web/' + name), 'utf8'), ctx, { filename: name });
load('ui.js');
const PX = ctx.PX = ctx.window.PX;
load('space-chart.js');

const entry = new Node('button');
const words = n => n.flat().map(k => k.textContent).join('');
let db, errors = [], box;
const open = async () => {
  box = null;
  await PX.spaceChart.showIssues({ scanned_at: 17 }, entry);
  assert.equal(entry.disabled, false);
};
const text = () => words(box.body);
const select = title => {
  const choice = box.body.flat().find(n => n.tag === 'button' && words(n) === title);
  assert.ok(choice, title);
  choice.click();
  assert.equal(choice.getAttribute('aria-pressed'), 'true');
};
Object.assign(PX, {
  copyPathButton: () => PX.h('button', '复制路径'),
  modal(value) { box = value; },
  fail(e) { errors.push(e); },
  api: { async call(name, opts) {
    assert.equal(name, 'space_issues');
    assert.equal(opts.scanned_at, 17);
    assert.equal(entry.disabled, true);
    if (db instanceof Error) throw db;
    return db;
  } },
});

module.exports = (async () => {
  const protectedList = [{ title: '卷系统信息', path: 'D:\\System Volume Information', note: '请在系统保护中管理。' }];
  db = { admin: true, counts: { denied: 2, missing: 10 }, protected: protectedList, items: [
    { path: 'C:\\Windows\\Trace', operation: 'list', reason: 'denied', area: 'windows', winerror: 5, note: '服务跟踪日志' },
    { path: 'C:\\ProgramData\\Sample', operation: 'entry', reason: 'denied', area: 'programdata', winerror: 5 },
    { path: 'C:\\Temp\\moved', operation: 'enumerate', reason: 'missing' },
  ] };
  await open();
  assert.equal(box.title, '扫描范围说明');
  assert.match(text(), /管理员权限扫描.*全部位置 2.*列出目录失败.*错误 5.*服务跟踪日志/);
  select('程序数据 1');
  assert.doesNotMatch(text(), /Trace/);
  assert.match(text(), /ProgramData.*读取目录内某一项的属性失败/);
  select('全部位置 2');
  assert.match(text(), /Trace/);
  select('位置已不存在 10');
  assert.match(text(), /仅保留 1 个位置示例.*moved/);
  select('自动保护 1');
  assert.match(text(), /无需提权.*普通隐藏文件.*卷系统信息.*系统保护中管理/);
  assert.doesNotMatch(text(), /失败|错误 5|同一文件夹/);
  db.before_elevation = true;
  db.counts.denied = 100;
  await open();
  assert.match(text(), /提权前未能读全.*全部示例 2/);
  db = { counts: {}, items: [], protected: protectedList };
  await open();
  assert.match(text(), /卷系统信息/);
  assert.doesNotMatch(text(), /拒绝访问|读取问题/);
  db = new Error('范围已更新');
  await open();
  assert.deepEqual(errors, [db]);
  assert.equal(box, null);
  db = { counts: {}, items: [], protected: protectedList };
  entry.isConnected = false;
  await open();
  assert.equal(box, null);
})();
