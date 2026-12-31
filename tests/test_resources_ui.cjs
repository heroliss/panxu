// Counter rendering, scope, stale views, and per-instance consent across page changes.
'use strict';
const assert = require('node:assert/strict');
const vm = require('node:vm');
const fs = require('node:fs');
const { Node, document } = require('./ui_dom.cjs')();
const events = {};
document.documentElement = new Node('html');
document.addEventListener = (type, fn) => { events[type] = fn; };
document.removeEventListener = type => { delete events[type]; };
Node.prototype.matches = () => false;
Node.prototype.contains = () => false;
Node.prototype.insertBefore = function (child, before) {
  this.removeChild(child); this.children.splice(this.children.indexOf(before), 0, child);
};
Node.prototype.remove = function () { this.parent?.removeChild(this); };
const oldAppend = Node.prototype.appendChild;
Node.prototype.appendChild = function (child) { child.parent = this; return oldAppend.call(this, child); };
class Observer { observe() {} disconnect() {} }
const timers = new Map();
let ticks = 0;
const ctx = vm.createContext({ Node, document, window: {}, console, MutationObserver: Observer, ResizeObserver: Observer,
  setTimeout: fn => { timers.set(++ticks, fn); return ticks; }, clearTimeout: id => timers.delete(id),
  cancelAnimationFrame() {}, getComputedStyle: () => ({ getPropertyValue: () => '#112233' }) });
const load = name => vm.runInContext(fs.readFileSync(require.resolve('../web/' + name), 'utf8'), ctx, { filename: name });
load('ui.js');
const PX = ctx.PX = ctx.window.PX;
const prefs = { idle: 60, interval: 2, widget: false };
PX.state.init = { settings: { monitor: prefs }, can_light: true };
PX.icon = () => new Node('svg');
let modal = null, confirmed = false, counter = 0, waiting = false, resolveWait;
const calls = [], runs = [], nav = [], asks = [], errors = [];
PX.confirm = async o => { modal = o; return confirmed; };
PX.modal = o => { modal = o; };
PX.fail = error => errors.push(error);
PX.toast = () => {};
PX.go = name => nav.push(name);
PX.ask = (target, label) => asks.push([target, label]);
PX.currentPage = () => 'home';
const MB = 1024 ** 2;
const base = { name: 'demo.exe', token: 'one', pid: 50, working: 250 * MB, private: 300 * MB, cpu: 0,
  idle: 80, reason: '', status: '空闲', protected: false, grant: '', allowed: false };
const apps = [base, { ...base, name: 'PanXu.exe', protected: true, pid: 55, token: 'host', reason: 'panxu' },
  { ...base, name: '<busy>.exe', reason: 'busy', token: 'two', pid: 80 }];
let outcome = null;
const status = () => ({ revision: String(++counter), apps: apps.map(r => ({ ...r })), apps_seq: counter, prefs,
  sample: { total: 1024 * MB, available: 256 * MB, ram: 75, cpu: 4 },
  history: [[180, 60, 93], [5, 65, 23], [0, 75, 4]],
  advice: ['normal', '余量充足', '无需处理'], outcome });
PX.api = { async call(name, params) {
  calls.push([name, params]);
  if (name === 'resource_status') {
    if (waiting) return new Promise(resolve => { resolveWait = resolve; });
    return status();
  }
  if (name === 'resource_allow') {
    const app = apps.find(r => r.token === params.token);
    assert.equal(app.protected, false);
    app.allowed = params.allowed;
    app.grant = app.allowed && !app.reason ? 'active-key' : '';
    return true;
  }
  if (name === 'resource_preview') return { token: 'numbers', about: { '内存使用率': '77%' } };
  if (name === 'resource_own_memory') return { host: 71 * MB, views: 125 * MB, count: 5, partial: true };
  if (name === 'resource_revoke') { apps.forEach(r => { r.allowed = false; r.grant = ''; }); return true; }
  if (name === 'resource_leave') return true;
  throw new Error(name);
}, async run(name, params) {
  runs.push([name, params]);
  base.reason = 'cooldown'; base.grant = '';
  return (outcome = { time: 110, done: 1, before: 500 * MB, after: 480 * MB,
    items: [{ name: base.name, before: base.working, after: 32 * MB, reason: 'ok' }] });
} };
load('resource-chart.js');
load('page-resources.js');
const content = node => node.flat().map(n => n.textContent).join('');
const find = (root, klass) => root.flat().find(n => n.classList.contains(klass));
const tick = () => new Promise(resolve => setImmediate(resolve));
const button = (root, text) => {
  const btn = root.flat().filter(n => n.tag === 'button' && !n.hidden && content(n) === text);
  assert.equal(btn.length, 1, text);
  return btn[0];
};
const chart = PX.resourceChart;
assert.equal(chart.format('gpu', null), '—');
assert.equal(chart.format('gpu', 0), '0%');
assert.equal(chart.value('disk', { read: 0, write: 0 }), 0);
assert.equal(chart.value('net', { receive: 1024 }), null);
assert.equal(chart.scaleOf('ram', [[0, 7]]), 100);
assert.equal(chart.scaleOf('disk', [[0, 20, 30, 0, 2049, 2]]), 4096);
assert.deepEqual(chart.slots([[61], [60], [0], [-1]], 60), [[60], [0]]);
const graph = chart.graph();
const canvas = find(graph.root, 'res-main-chart');
const points = [];
canvas.clientWidth = 610; canvas.clientHeight = 110;
canvas.getContext = () => new Proxy({
  createLinearGradient: () => ({ addColorStop() {} }), moveTo(x, y) { points.push([x, y]); },
  lineTo(x, y) { points.push([x, y]); },
}, { get: (target, key) => target[key] || (() => {}) });
graph.update('ram', [[60, 80], [32, 20], [30, 25], [0, 50]], 60, { ram: 50 });
assert.ok(points.some(([x, y]) => x === 5 && y === 25));
assert.ok(points.some(([x, y]) => x === 305 && y === 80));
assert.ok(points.some(([x, y]) => x === 605 && y === 55));
assert.equal(points.every(([x]) => x >= 0 && x <= 610), true);
canvas.listeners.keydown({ key: 'ArrowLeft', preventDefault() {} });
assert.match(canvas.getAttribute('aria-label'), /30 秒前.*25%/);
canvas.listeners.keydown({ key: 'Escape', preventDefault() {} });
assert.match(canvas.getAttribute('aria-label'), /50%/);
graph.update('gpu', [[8], [4], [0]], 60, { gpu: null });
assert.match(find(graph.root, 'res-chart-empty').textContent, /暂未提供 GPU/);
assert.equal(PX.resources.candidates([{ ...base, protected: true, grant: 'x', allowed: true },
  { ...base, grant: 'x' }, { ...base, allowed: true }, { ...base, grant: 'x', allowed: true, reason: 'busy' }]).length, 0);

module.exports = (async () => {
  const root = new Node('main');
  PX.pages.resources.render(root);
  await tick();
  const row = name => root.flat().find(n => n.classList.contains('res-row') && content(n).includes(name));
  const metric = key => root.flat().find(n => n.tag === 'button' && n.dataset.metric === key);
  metric('cpu').click();
  const readings = find(root, 'res-readings');
  assert.match(content(readings), /近 1 分钟峰值23%/);
  find(root, 'res-range').listeners.change({ target: { value: '300' } });
  assert.match(content(readings), /近 5 分钟峰值93%/);
  metric('ram').click();
  assert.ok(content(row('PanXu.exe')).includes('盘序自身受保护'));
  assert.ok(row('PanXu.exe').flat().find(n => n.tag === 'button').hidden);
  assert.ok(content(row('<busy>.exe')).includes('仍有后台活动'));
  const tidy = button(root, '一键整理');
  assert.equal(tidy.disabled, true);
  assert.ok(!calls.some(([name]) => name === 'resource_own_memory'));
  button(root, '盘序占用').click();
  await tick();
  assert.match(content(modal.body), /已核实部分196 MB.*71.0 MB.*WebView2.*125 MB.*可能偏低/);
  assert.equal(runs.length, 0);
  button(row('demo.exe'), '允许').click();
  await tick();
  assert.equal(calls.some(([name]) => name === 'resource_allow'), false);
  assert.match(content(modal.body), /PID 50.*不会关闭应用/);
  confirmed = true;
  button(row('demo.exe'), '允许').click();
  await tick();
  assert.equal(runs.length, 0);
  assert.equal(tidy.disabled, false);
  assert.equal(row('demo.exe').dataset.ready, 'true');
  button(root, '暂停').click();
  assert.equal(tidy.disabled, true);
  assert.equal(row('demo.exe').dataset.ready, 'false');
  assert.match(content(row('demo.exe')), /已暂停.*可撤回/);
  assert.doesNotMatch(content(row('demo.exe')), /可整理/);
  button(row('demo.exe'), '撤回').click();
  await tick();
  assert.equal(timers.size, 0);
  assert.equal(base.allowed, false);
  button(root, '继续').click();
  await tick();
  button(row('demo.exe'), '允许').click();
  await tick();
  button(row('<busy>.exe'), '允许').click();
  await tick();
  assert.equal(runs.length, 0);
  assert.ok(content(tidy).includes('1 项'));
  tidy.click(); tidy.click();
  await tick();
  assert.deepEqual(JSON.parse(JSON.stringify(runs)), [['resource_tidy', { grants: ['active-key'] }]]);
  assert.equal(tidy.disabled, true);
  assert.match(content(root), /整机可用内存减少 20.0 MB/);
  button(root, '全部撤回').click(); await tick();
  assert.equal(apps.some(r => r.allowed), false);
  button(root, 'AI 解读').click(); await tick();
  assert.match(content(modal.body), /77%/);
  assert.doesNotMatch(content(modal.body), /demo.exe/);
  assert.deepEqual(JSON.parse(JSON.stringify(asks[0][0])), { type: 'performance', token: 'numbers' });
  assert.equal(errors.length, 0);
  // A hidden WinForms host need not trigger document.visibilitychange.
  PX.resources.onMeter({ background: true, prefs });
  assert.equal(timers.size, 0);
  assert.equal(calls.at(-1)[0], 'resource_leave');
  PX.resources.onMeter({ background: false, prefs });
  await tick();
  assert.equal(calls.at(-1)[0], 'resource_status');
  assert.equal(timers.size, 1);
  document.hidden = true;
  events.visibilitychange();
  assert.equal(timers.size, 0);
  document.hidden = false;
  waiting = true;
  events.visibilitychange();
  PX.pages.resources.leave();
  resolveWait(status());
  await tick();
  assert.equal(timers.size, 0);
  assert.equal(events.visibilitychange, undefined);
  PX.resources.onMeter({ open: 1, prefs }); PX.resources.onMeter({ open: 1, prefs });
  assert.deepEqual(nav, ['resources']);
})();
