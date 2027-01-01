// Edits stay local until Save. Responses to older preview requests cannot replace later choices.
'use strict';
const assert = require('node:assert/strict');
const vm = require('node:vm');
const fs = require('node:fs');
const { Node, document } = require('./ui_dom.cjs')();
document.createElementNS = (_, name) => new Node(name);
Node.prototype.closest = () => document.body;
const context = vm.createContext({ Node, document, window: {}, queueMicrotask });
const file = name => fs.readFileSync(require.resolve('../web/' + name), 'utf8');
vm.runInContext(file('ui.js'), context);
const PX = context.PX = context.window.PX;
const catalog = {
  styles: { strip: ['速览', '数字'], edge: ['贴边条', '换边'], tray: ['任务栏', '通知区'] },
  sides: { bottom: '下边', left: '左边' },
  palettes: { harbor: { name: '深海' }, frost: { name: '晴空' } },
  fields: { ram: ['内存占用', '内存', '%', 'RAM'], gpu_temp: ['GPU 温度', 'GPU 温', '°C', '显卡驱动'],
    cpu: ['CPU 使用率', 'CPU', '%', '整机'] },
  presets: { 日常: ['ram', 'cpu'], 只看内存: ['ram'] },
};
vm.runInContext(file('meter-options.js').replace('/* build:meter-gallery */ {}', JSON.stringify(catalog)), context);
let modal;
const writes = [], calls = [], start = Object.freeze({ widget: true, scale: 100, style: 'strip', side: 'bottom',
  metrics: Object.freeze(['ram', 'cpu']), palette: 'harbor', tray_count: 1, interval: 2, idle: 60 });
PX.icon = () => new Node('svg');
PX.modal = options => { modal = options; };
PX.toast = () => {};
PX.api = { call(name, params) {
  assert.equal(name, 'resource_layout');
  return new Promise(resolve => calls.push({ params, resolve }));
} };
const tick = () => new Promise(resolve => setImmediate(resolve));
const flat = () => modal.body.flat();
const all = cls => flat().filter(n => n.classList.contains(cls));
const control = name => flat().find(n => n.tag === 'button'
  && (n.getAttribute('aria-label') || n.flat().map(c => c.textContent).join('')).startsWith(name));
const click = text => control(text).click();
const open = () => PX.meterOptions(start, changes => writes.push(JSON.parse(JSON.stringify(changes))));
const order = () => all('meter-chosen').map(n => n.dataset.field);

module.exports = (async () => {
  open(); await tick();
  click('贴边条'); click('左边'); click('晴空'); await tick();
  assert.equal(calls.length, 2, 'batch same-turn preview edits');
  assert.equal(calls[1].params.side, 'left');
  calls[1].resolve([80, 50, 6, [['text', '当前', 8, 12, 12, 'ink', false, 'left']]]); await tick();
  calls[0].resolve([180, 25, 4, []]); await tick();
  assert.ok(all('meter-stage')[0].flat().some(n => n.textContent === '当前'));
  assert.equal(all('meter-stage')[0].dataset.side, 'left');
  const settings = modal;
  click('放大预览');
  assert.equal(modal.title, '贴边条 · 晴空');
  assert.equal(modal.body.dataset.vertical, 'true');
  assert.equal(all('meter-legend')[0].children.length, 2);
  assert.equal(calls.length, 2, 'enlargement reuses the same example, no system reads');
  assert.deepEqual(writes, []);
  modal = settings;
  click('指标与顺序');
  click('GPU 温度');
  assert.equal(control('放大预览').disabled, true, 'cannot expand a stale layout'); click('上移GPU 温度');
  assert.deepEqual(order(), ['ram', 'gpu_temp', 'cpu']);
  modal.onClose();
  assert.deepEqual(writes, []);
  open(); await tick();
  assert.deepEqual(order(), ['ram', 'cpu']);
  click('指标与顺序');
  click('只看内存'); click('内存占用');
  assert.deepEqual(order(), ['ram']);
  assert.match(modal.actions[0].node.textContent, /最后一项/);
  click('GPU 温度');
  all('meter-chosen')[1].listeners.keydown({ key: 'ArrowUp', altKey: true, preventDefault() {} });
  assert.deepEqual(order(), ['gpu_temp', 'ram']);
  click('样式与位置'); click('任务栏'); click('4 项'); await tick();
  assert.equal(calls.at(-1).params.tray_count, 4);
  calls.at(-1).resolve({ icons: [[32, 32, 6, []], [32, 32, 6, []]] });
  await tick();
  assert.equal(all('meter-tray-preview')[0].children.length, 2, 'only show selected fields');
  assert.deepEqual(writes, []);
  await modal.actions.at(-1).onClick();
  assert.deepEqual(writes, [{ style: 'tray', metrics: ['gpu_temp', 'ram'], tray_count: 4 }]);
  assert.deepEqual(start.metrics, ['ram', 'cpu']);
})();
