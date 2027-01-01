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
const prefs = { idle: 60, interval: 2, widget: false, style: 'strip', metrics: ['gpu', 'gpu_temp', 'battery'] };
PX.state.init = { settings: { monitor: prefs }, sandbox: true };
PX.icon = () => new Node('svg');
let modal = null, confirmed = false, counter = 0, waiting = false, resolveWait;
const calls = [], runs = [], nav = [], asks = [], errors = [];
PX.confirm = async o => { modal = o; return confirmed; };
PX.modal = o => {
  modal = o;
  for (const a of o.actions || []) {
    if (a.ref) {
      a.button = new Node('button');
      a.button.disabled = !!a.disabled;
      a.ref(a.button);
    }
  }
  return { close: () => o.onClose?.(false) };
};
PX.fail = error => errors.push(error);
PX.toast = () => {};
PX.go = name => nav.push(name);
PX.ask = (target, label, file, reading) => asks.push([target, label, file, reading]);
PX.currentPage = () => 'home';
const MB = 1024 ** 2;
const base = { name: 'demo.exe', token: 'one', pid: 50, working: 250 * MB, private: 300 * MB, cpu: 0,
  idle: 80, reason: '', status: '空闲', protected: false, grant: '', allowed: false };
const apps = [base, { ...base, name: 'PanXu.exe', protected: true, pid: 55, token: 'host', reason: 'panxu' },
  { ...base, name: '<busy>.exe', reason: 'busy', token: 'two', pid: 80 }];
let outcome = null, taskAction = 'close', taskIndex = 0;
let receiptOnly = null, slowExit = false;
const status = () => ({ revision: String(++counter), apps: apps.map(r => ({ ...r })), apps_seq: counter, prefs,
  sample: { gpu_temp: 68, battery: null, total: 1024 * MB, available: 256 * MB, ram: 75, cpu: 4 },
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
  if (name === 'resource_detail') {
    if (receiptOnly) return receiptOnly;
    const app = apps.find(r => r.token === params.token);
    return { ...app, action: app.protected ? '' : taskAction, ticket: 'once' + (++taskIndex), role: '示例',
      age: 2, note: app.protected ? '保留进程' : '先保存', effect: '查看任务', description: '模拟应用',
      signals: ['参考读数'], path: 'X:/本地路径', children: [{ name: '子进程', pid: 94, working: MB }] };
  }
  if (name === 'resource_detail_preview') return { token: 'task', about: { '主进程 CPU': '0.0%' } };
  if (name === 'resource_control') return { exited: !slowExit };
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
load('resource-insights.js');
load('resource-icons.js');
load('resource-detail.js');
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
const tips = PX.resourceInsights;
assert.equal(tips.metricFor('gpu_temp'), 'gpu');
assert.equal(tips.metricFor('receive'), 'net');
assert.equal(tips.metricFor('write'), 'disk');
assert.equal(tips.metricFor('available'), 'ram');
const normal = status();
assert.equal(tips.guide('cpu', normal, 60)[0], 'waiting');
assert.match(tips.guide('cpu', normal, 300)[1], /CPU.*平均 40%/);
assert.equal(tips.guide('gpu', normal, 300)[0], 'waiting');
assert.equal(tips.guide('cpu', { ...normal, history: [[5, 0, 90], [3, 0, 96], [0, 0, 90]] }, 60)[0], 'watch');
assert.equal(tips.guide('cpu', { ...normal, advice: ['commit', '保存', '提交上限'] }, 300)[0], 'commit');
assert.match(tips.questions('gpu', { '可读 GPU 最高主温度': '63 °C' })[2], /温度/);
assert.match(tips.process({ action: 'force' })[0], /没退出/);
assert.match(tips.process({ protected: true })[0], /保留/);
assert.equal(tips.readings({ metrics: ['cpu_temp'] }, { cpu_temp_pending: true, cpu_temp: null })[0].value, '等待读数');
assert.equal(tips.readings({ metrics: ['battery'] }, { battery: 0 })[0].value, '0%');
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
  assert.match(content(find(root, 'res-sensors')), /GPU 温度68.0 °C.*电池电量暂不可用/);
  assert.ok(find(row('demo.exe'), 'process-badge'));
  assert.equal(calls.some(([name]) => name === 'resource_icons'), false);
  metric('cpu').click();
  const readings = find(root, 'res-readings');
  assert.match(content(readings), /近 1 分钟峰值23%/);
  find(root, 'res-range').listeners.change({ target: { value: '300' } });
  assert.match(content(readings), /近 5 分钟峰值93%/);
  metric('ram').click();
  assert.ok(content(row('PanXu.exe')).includes('盘序自身受保护'));
  assert.ok(row('PanXu.exe').flat().find(n => n.tag === 'button' && content(n) === '允许').hidden);
  const search = root.flat().find(n => n.tag === 'input' && n.getAttribute('aria-label') === '搜索应用名或 PID');
  search.value = 'PID 55'; search.listeners.input();
  assert.ok(!row('demo.exe'));
  find(row('PanXu.exe'), 'res-process').click(); await tick();
  assert.match(content(modal.body), /PanXu.exe.*保留进程/);
  assert.doesNotMatch(content(modal.body), /请求关闭|强制结束/);
  modal.onClose();
  search.value = 'DEM'; search.listeners.input();
  assert.ok(!row('PanXu.exe'));
  find(row('demo.exe'), 'res-process').click(); await tick();
  const view = modal;
  assert.match(content(view.body), /PID 50.*参考读数.*本地路径.*子进程.*PID 94/);
  button(view.body, '请求关闭…').click(); await tick();
  assert.equal(modal.ok, '请求正常关闭');
  assert.ok(!calls.some(([name]) => name === 'resource_control'));
  await view.actions.find(a => a.label === 'AI 解读').onClick();
  assert.match(content(modal.body), /主进程 CPU/);
  assert.doesNotMatch(content(modal.body), /本地路径|demo.exe|PID 94/);
  view.onClose();
  search.value = ''; search.listeners.input();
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
  find(row('demo.exe'), 'res-process').click(); await tick();
  const askView = modal;
  assert.deepEqual(JSON.parse(JSON.stringify(calls.filter(c => c[0] === 'resource_preview').at(-1)[1])),
    { metric: 'ram', seconds: 300 });
  assert.equal(asks[0][3].about['内存使用率'], '77%');
  await askView.actions.find(a => a.label === 'AI 解读').onClick();
  assert.deepEqual(JSON.parse(JSON.stringify(asks[1][0])), { type: 'process', token: 'task' });
  taskAction = 'force';
  find(row('demo.exe'), 'res-process').click(); await tick();
  const forceView = modal;
  button(forceView.body, '强制结束…').click(); await tick();
  assert.equal(modal.actions[0].value, false);
  assert.match(content(modal.body), /未保存.*丢失.*无法撤销/);
  assert.ok(modal.actions[1].button.disabled);
  modal.onClose(true); await tick(); // even a positive result must not bypass the checkbox
  assert.ok(!calls.some(([name]) => name === 'resource_control'));
  button(forceView.body, '强制结束…').click(); await tick();
  const risk = modal.body.flat().find(n => n.tag === 'input');
  risk.checked = true; risk.listeners.change();
  assert.equal(modal.actions[1].button.disabled, false);
  modal.onClose(true); await tick();
  const controls = calls.filter(([name]) => name === 'resource_control');
  assert.equal(controls.length, 1);
  assert.deepEqual(JSON.parse(JSON.stringify(controls[0][1])), { token: 'one', ticket: 'once4', operation: 'force',
    confirm: true, accept_loss: true });
  assert.match(content(forceView.body), /已确认这个主进程退出/);
  assert.equal(forceView.actions.find(a => a.label === '刷新读数').button.hidden, true);
  assert.equal(forceView.actions.find(a => a.label === 'AI 解读').button.hidden, true);
  forceView.onClose();
  find(row('demo.exe'), 'res-process').click(); await tick();
  const stale = modal;
  button(stale.body, '强制结束…').click(); await tick();
  const late = modal.body.flat().find(n => n.tag === 'input');
  late.checked = true; late.listeners.change();
  assert.equal(errors.length, 0);
  // A hidden WinForms host need not trigger document.visibilitychange.
  PX.resources.onMeter({ background: true, prefs });
  assert.equal(timers.size, 0);
  assert.equal(calls.at(-1)[0], 'resource_leave');
  PX.resources.onMeter({ background: false, prefs });
  await tick();
  modal.onClose(true); await tick();
  assert.match(content(stale.body), /请刷新读数/);
  assert.ok(!find(stale.body, 'task-force'));
  assert.equal(calls.filter(([name]) => name === 'resource_control').length, 1);
  stale.onClose();
  slowExit = true; taskAction = 'close';
  find(row('demo.exe'), 'res-process').click(); await tick();
  const delayed = modal;
  button(delayed.body, '请求关闭…').click(); await tick();
  assert.match(content(delayed.body), /已请求正常关闭/);
  receiptOnly = { outcome: 'background', wait: 6 };
  await delayed.actions.find(a => a.label === '刷新读数').onClick();
  assert.match(content(delayed.body), /仍在运行.*托盘/);
  assert.ok(!find(delayed.body, 'task-force'));
  receiptOnly = { outcome: 'exited' };
  await delayed.actions.find(a => a.label === '刷新读数').onClick();
  assert.match(content(delayed.body), /已确认这个主进程退出/);
  assert.equal(delayed.actions.find(a => a.label === '刷新读数').button.hidden, true);
  assert.equal(calls.filter(([name]) => name === 'resource_control').length, 2);
  delayed.onClose();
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
  waiting = false;
  PX.pages.resources.render(new Node('main'), { section: 'advice' });
  await tick();
  assert.equal(calls.filter(c => c[0] === 'resource_preview').at(-1)[1].metric, 'gpu');
  assert.equal(asks.length, 3);
  assert.match(asks.at(-1)[3].questions[0], /显卡/);
  assert.equal(runs.length, 1, 'native advice navigation cannot run an AI job');
  PX.pages.resources.leave();
})();
