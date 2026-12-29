// Update consent belongs to one visible release dialog, never to the download itself.
'use strict';
const assert = require('assert');
const fs = require('fs');
const vm = require('vm');
const dom = require('./ui_dom.cjs');

const fixture = () => {
  const { document, Node } = dom();
  let clock = 1;
  const context = vm.createContext({ window: {}, document, Node, performance: { now: () => clock }, setTimeout });
  const script = name => vm.runInContext(fs.readFileSync(require.resolve('../web/' + name + '.js'), 'utf8'), context);
  script('ui');
  const PX = context.PX = context.window.PX;
  const calls = [], subscriptions = {};
  Node.prototype.closest = () => null;
  Node.prototype.append = function (...items) { this.children.push(...items); };
  document.addEventListener = (name, cb) => { subscriptions[name] = cb; };
  document.removeEventListener = name => { delete subscriptions[name]; };
  const orig = document.createElement;
  document.createElement = tag => Object.assign(orig(tag), { dataset: {} });
  document.querySelectorAll = () => [];
  PX.icon = () => new Node('svg');
  PX.state.init = { settings: {} };
  const modal = {};
  PX.modal = spec => {
    Object.assign(modal, spec);
    modal.buttons = spec.actions.map(a => { const b = new Node('button'); a.ref(b); return b; });
    return { close: spec.onClose };
  };
  const snapshot = (phase, props = {}) => ({ current_version: '2.9.2', latest_version: '2.10.0', has_update: true,
    state: 'available', notes: ['测试记录'], packages: [{ kind: 'setup', name: 'PanXu-2.10.0-setup-x64.exe', size_label: '20 MB', sha256: '1'.repeat(64) }],
    automatic: { mode: 'notify', phase, supported: true, version: '2.10.0', ...props } });
  PX.api = { call: async (name, args) => { calls.push([name, args]); return snapshot('preparing'); } };
  PX.confirm = async () => true;
  script('update-dialog');
  script('ai-status');
  const update = (phase, props) => PX.updater.update(snapshot(phase, props));
  const open = (phase, props) => { update(phase, props); PX.updater.openModal(); };
  const act = () => modal.actions[1].onClick(modal.buttons[1]);
  return { PX, calls, open, update, modal, document, subscriptions, act, snapshot, advance: ms => { clock += ms; } };
};

module.exports = (async () => {
  const f = fixture();
  f.open('idle');
  assert.match(f.modal.buttons[1].textContent, /立即更新并重启/);
  const publisher = f.modal.body.querySelector('.release-publisher');
  assert.equal(publisher.hidden, false);
  assert.match(publisher.flat().map(n => n.textContent).join(''), /未知发布者.*PanXu-2\.10\.0-setup-x64\.exe/);
  await f.act();
  assert.deepStrictEqual(f.calls.map(c => c[0]), ['update_prepare']);
  const bar = f.modal.body.querySelector('.progress');
  f.update('preparing', { total: 200, received: 120 });
  assert.strictEqual(f.modal.body.querySelector('.progress'), bar);
  assert.strictEqual(bar.attrs['aria-valuenow'], '60');
  f.update('ready');
  f.update('ready');
  assert.deepStrictEqual(f.calls.map(c => c[0]), ['update_prepare', 'update_restart']);
  assert.strictEqual(f.modal.canClose(), false);

  for (const action of ['closed', 'busy', 'skipped', 'hidden', 'superseded', 'deferred', 'blocked', 'expired']) {
    const u = fixture();
    u.open('preparing');
    await u.act();
    assert.strictEqual(u.calls.length, 0, 'join the download');
    if (action === 'expired') u.advance(300001);
    if (action === 'closed') u.modal.onClose();
    if (action === 'hidden') { u.document.hidden = true; u.subscriptions.visibilitychange(); u.document.hidden = false; }
    if (action === 'busy') u.update('preparing', { busy: true });
    if (action === 'blocked') u.update('blocked');
    if (action === 'skipped') u.PX.updater.update({ ...u.snapshot('ready'), ignored: true });
    if (action === 'superseded') u.PX.updater.update({ ...u.snapshot('ready'), latest_version: '2.10.1' });
    if (action === 'deferred') await u.act();
    u.update('ready');
    assert.strictEqual(u.calls.length, 0, action);
  }
  const busy = fixture();
  busy.open('ready', { busy: true });
  assert.strictEqual(busy.modal.buttons[1].disabled, true);
  busy.update('ready');
  busy.PX.api.call = async () => { throw Error('桌面不可用'); };
  await busy.act();
  assert.strictEqual(busy.modal.canClose(), true);
  assert.match(busy.modal.body.querySelector('.release-error').textContent, /桌面不可用/);
  const metered = fixture();
  metered.open('metered');
  metered.PX.confirm = async () => false;
  await metered.act();
  assert.strictEqual(metered.calls.length, 0);
  metered.PX.confirm = async () => true;
  await metered.act();
  assert.strictEqual(metered.calls[0][1].metered, true);
})().catch((e) => { console.error(e); process.exitCode = 1; });
