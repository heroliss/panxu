// A comparison changes neither the file selection nor the active deletion scope.
'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const { Node, document } = require('./ui_dom.cjs')();
Node.prototype.insertBefore = function (child, before) {
  this.children.splice(this.children.indexOf(before), 0, child);
  return child;
};
document.createElementNS = (ns, name) => new Node(name);
const ctx = vm.createContext({ Node, document, window: { addEventListener() {} } });
const load = name => vm.runInContext(fs.readFileSync(require.resolve('../web/' + name), 'utf8'), ctx, { filename: name });
load('ui.js');
const PX = ctx.PX = ctx.window.PX;
PX.state.init = { settings: {} };
PX.icon = () => new Node('svg');
const content = el => el.flat().map(n => n.textContent).join('');
const button = (host, name) => {
  const result = host.flat().filter(n => n.tag === 'button' && content(n) === name);
  assert.equal(result.length, 1, name);
  return result[0];
};
const tick = () => new Promise(resolve => setImmediate(resolve));
const requests = [], calls = [], opened = [];
const current = { id: 'last', root: 'D:\\', at: 5004, prior: 2, files: 5, size: 9000, free: 60, fixed: true };
const first = { ...current, id: 'first', at: 1001, size: 5000, free: 400 };
const previous = { ...current, id: 'prev', at: 2002, size: 8000, free: 1000 };
const info = { allow_disk: true, remember: false, frames: 3, stored: 0, bytes: 0, warning: '', skipped: 0,
  total: 48, per_scope: 12, days: 30, max_bytes: 6291456, scopes: [current] };
const result = { root: { path: current.root }, stats: {}, history: info };
const folder = 'D:\\<unsafe>';
const base = { id: current.id, trend: [first, previous, current], previous, delta: 1000, free_delta: -940,
  counts: { all: 70, up: 53, down: 17 }, largest: 1600, offset: 0, limit: 50, unknown: { areas: 1, before: 620, after: 800 },
  increase: 1600, decrease: 780, items: [{ node_id: 3, path: folder, before: 0, after: 1600, delta: 1600, kind: 'appeared' },
    { node_id: 6, path: 'D:\\gone', before: 780, after: 0, delta: -780, kind: 'absent' }] };
let modal = null, notified;
PX.modal = options => { modal = options; };
PX.toast = text => { notified = text; };
PX.api = { call(method, args) {
  calls.push([method, args]);
  if (method === 'space_history_detail') return new Promise((resolve, reject) => requests.push({ args, resolve, reject }));
  if (method === 'space_history') return Promise.resolve(info);
  if (method === 'space_history_configure') return Promise.resolve({ ...info, remember: args.remember });
  if (method === 'space_history_clear') return Promise.resolve({ ...info, scopes: [], frames: 0, stale: true });
  throw Error('unexpected action ' + method);
} };
load('space-history.js');

module.exports = (async () => {
  const host = new Node('main');
  const actions = { active: () => true, scan: path => opened.push(['scan', path]),
    open: (node, id) => opened.push([node, id]), redraw: () => { PX.clear(host); PX.spaceHistory.mount(host, result, actions); },
    reload: () => opened.push(['reload']) };
  PX.sel.paths.add('keep');
  result.history = { ...info, scopes: [{ ...current, prior: 0 }] };
  actions.redraw();
  assert.match(content(host), /已记下第一次扫描/);
  assert.equal(requests.length, 0);
  button(host, '再次扫描并比较').click();
  assert.deepEqual(opened.pop(), ['scan', 'D:\\']);
  result.history = info;
  actions.redraw();
  assert.equal(requests[0].args.token, current.id);
  requests.shift().resolve(base);
  await tick();
  assert.match(content(host), /未归因 \+180 B/);
  assert.match(content(host), /整盘可用空间变化−940 B/);
  assert.match(content(host), /本次未见/);
  assert.match(content(host), /<unsafe>/);
  const rows = host.flat().filter(n => n.classList.contains('sh-row'));
  rows[1].click();
  assert.deepEqual(opened.pop(), [6, 'last']);
  button(host, '下一页').click();
  const late = requests.shift();
  assert.equal(late.args.offset, 50);
  button(host, '减少 17').click();
  const latest = requests.shift();
  assert.equal(latest.args.direction, 'down');
  assert.equal(latest.args.offset, 0);
  latest.resolve({ ...base, items: [base.items[1]] });
  await tick();
  late.resolve(base);
  await tick();
  assert.doesNotMatch(content(host), /<unsafe>/);
  rows[0].click(); // event delivered after replacing the page
  assert.equal(opened.length, 0);
  const points = host.flat().filter(n => n.classList.contains('sh-dot'));
  assert.equal(points.length, 3);
  points[0].click();
  assert.equal(requests[0].args.baseline, 'first');
  requests.shift().reject(Error('范围已经变化'));
  await tick();
  assert.match(content(host), /范围已经变化/);
  button(host, '刷新记录').click();
  assert.deepEqual(opened.pop(), ['reload']);
  const settings = PX.spaceHistory.settings();
  await tick();
  button(settings, '管理记录').click();
  assert.match(content(modal.body), /默认只在本次运行/);
  await modal.actions.at(-1).onClick();
  assert.equal(PX.state.init.settings.remember_space, true);
  assert.match(notified, /开启/);
  button(settings, '管理记录').click();
  PX.confirm = async () => false;
  assert.equal(await modal.actions.at(-1).onClick(), false);
  assert.equal(PX.state.init.settings.remember_space, true);
  PX.confirm = async () => true;
  await modal.actions.at(-1).onClick();
  assert.equal(PX.state.init.settings.remember_space, false);
  button(settings, '管理记录').click();
  await modal.actions.find(action => action.label === '清除记录…').onClick();
  assert.match(content(settings), /0 条/);
  result.stats.denied = 3;
  PX.spaceChart = { showIssues: res => { assert.equal(res, result); opened.push(['issues']); } };
  result.history = { ...info, scopes: [{ ...current, prior: 1 }] };
  actions.redraw();
  const issues = button(host, '查看未读位置');
  issues.listeners.click({ currentTarget: issues });
  assert.deepEqual(opened.pop(), ['issues']);
  requests.shift().resolve({ ...base, trend: [previous, current],
    items: [{ ...base.items[0], path: 'D:\\$RECYCLE.BIN' }] });
  await tick();
  assert.match(content(host), /空心圆为上次/);
  assert.doesNotMatch(content(host), /点击空心圆/);
  assert.ok(host.flat().some(node => node.tag === 'b' && content(node) === '回收站'));
  assert.ok(content(host).includes('D:\\$RECYCLE.BIN'));
  result.history = { ...info, stale: true, scopes: [] };
  actions.redraw();
  assert.match(content(host), /重新扫描/);
  assert.equal(calls.filter(([method]) => method === 'space_history_clear').length, 1);
  assert.deepEqual([...PX.sel.paths], ['keep']);
})();
