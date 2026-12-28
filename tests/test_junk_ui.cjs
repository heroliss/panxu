// Drive the real tool page through a simulated long system operation.
'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const { Node, document } = require('./ui_dom.cjs')();
const context = vm.createContext({ window: {}, document, Node, performance });
const load = name => vm.runInContext(fs.readFileSync(require.resolve('../web/' + name), 'utf8'), context);
load('ui.js');
const PX = context.PX = context.window.PX;
const rule = { id: 'component_store', name: '组件存储清理（WinSxS）', admin: true };
const main = document.body;
document.getElementById = () => main;
const find = name => main.querySelector('.' + name);
const read = el => el.flat().map(n => n.textContent).join('');
let report, finish, stop = 0;
Object.assign(PX, {
  state: { init: { rules: [rule], groups: [], admin: true } },
  icon: () => new Node('svg'), empty: () => new Node('div'),
  makeSearch: () => ({ query: '', box: () => new Node('input'), captureFocus() {}, restoreFocus() {} }),
  confirm: async ({ body }) => { assert.match(read(body), /无法估算/); return true; },
  fail: e => { throw e; }, isCurrent: page => page === 'junk', renderRail() {}, workBlocked: () => false,
  api: {
    call: async () => null,
    run: (method, args, progress, started) => {
      assert.equal(method, 'junk_clean');
      assert.deepEqual(Array.from(args.rule_ids), [rule.id]);
      started('demo');
      report = progress;
      return new Promise(resolve => { finish = resolve; });
    },
    cancel: async id => { assert.equal(id, 'demo'); stop++; },
  },
});
load('page-junk.js');
module.exports = (async () => {
  Object.assign(PX.junk.state, { status: 'done', results: { [rule.id]: { available: true, size: 0 } } });
  PX.junk.state.selected.add(rule.id);
  PX.pages.junk.render(main);
  const operation = find('primary').listeners.click();
  await new Promise(resolve => setImmediate(resolve));
  const bar = find('junk-progress');
  const button = bar.querySelector('.btn');
  const progress = bar.querySelector('.progress');
  report({ current: '缩略图缓存', index: 1, total: 3 }, { elapsed: 1 });
  assert.equal(progress.attrs['aria-valuenow'], '33.3');
  const tick = elapsed => report({ current: rule.name, index: 2, total: 3, freed: 115826966 }, { elapsed });
  for (let i = 0; i < 120; i++) tick(2 + i);
  assert.equal(find('junk-progress'), bar, 'polling must not replay the entry animation');
  assert.equal(bar.querySelector('.btn'), button, 'keep the same focus target');
  assert.equal(progress.attrs['aria-valuenow'], undefined, 'the rule index is not a DISM percentage');
  assert.equal(progress.classList.contains('indeterminate'), true);
  assert.match(find('junk-time').textContent, /110 MB.*2:01/);
  assert.match(find('junk-wait').textContent, /无法立即停止/);
  await button.listeners.click();
  tick(122);
  await button.listeners.click();
  assert.equal(stop, 1);
  assert.equal(button.disabled, true);
  assert.match(find('junk-wait').textContent, /等待/);
  // A command may finish with an error while a cooperative stop is pending.
  finish({ rules: [{ ...rule, error: '拒绝访问', error_code: '0x80070005' }], freed: 0 });
  await operation;
  assert.equal(find('junk-progress'), null);
  assert.ok(find('junk-result').classList.contains('bad'));
  assert.match(read(find('junk-result')), /清理未完成.*0x80070005.*拒绝访问/);
  assert.equal(find('junk-freed'), null);
})();
