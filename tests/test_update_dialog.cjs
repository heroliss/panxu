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
  Node.prototype.append = function (...items) { this.children.push(...items.map(n => typeof n === 'string' ? document.createTextNode(n) : n)); };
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
  script('update-status');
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
  const retry = busy.modal.buttons[1];
  assert.match(retry.textContent, /重试并重启/);
  assert.strictEqual(busy.modal.body.querySelector('.update-more').hidden, false);
  assert.strictEqual(busy.modal.body.querySelector('.update-more').open, true);
  assert.strictEqual(busy.modal.body.querySelector('.release-state').dataset.tone, 'error');
  assert.strictEqual(busy.modal.canClose(), true);
  let attempts = 0;
  busy.PX.api.call = async name => { attempts++; assert.strictEqual(name, 'update_restart'); return true; };
  await Promise.all([busy.act(), busy.act()]);
  assert.strictEqual(attempts, 1);
  assert.strictEqual(busy.modal.body.querySelector('.release-error').hidden, true);
  assert.strictEqual(busy.modal.canClose(), false);

  // Joining a short wait for the in-memory signature keeps the single confirmed action.
  for (const reason of ['starting', '', 'busy']) {
    const wait = fixture();
    wait.open('idle');
    wait.PX.api.call = async name => {
      wait.calls.push(name);
      if (name === 'update_prepare') return wait.snapshot('waiting', { reason, retry_at: 60 });
      return true;
    };
    await wait.act();
    wait.update('ready');
    assert.deepStrictEqual(wait.calls, reason === 'starting' ? ['update_prepare', 'update_restart'] : ['update_prepare']);
  }
  const interrupted = fixture();
  interrupted.open('preparing');
  await interrupted.act();
  interrupted.PX.updater.update({ ...interrupted.snapshot('preparing'), state: 'checking' });
  assert.strictEqual(interrupted.modal.buttons[1].disabled, false, 'can still withdraw during a check');
  await interrupted.act();
  interrupted.update('ready');
  assert.strictEqual(interrupted.calls.length, 0);

  const checks = fixture();
  const version = checks.document.createElement('button');
  const topBar = checks.document.createElement('div');
  checks.PX.updater.mount(topBar, version);
  const cached = { current_version: '2.12.0', state: 'up_to_date', check_id: 0, checked_at: 11000,
    automatic: { mode: 'notify', next_check: 11300 } };
  checks.PX.updater.update(cached);
  assert.match(version.title, /关于与更新.*上次成功检查.*5 分钟内已检查过/);
  const getStatus = () => version.flat().map(n => n.textContent).join('');
  assert.match(getStatus(), /刚检查过/);
  checks.PX.updater.update({ ...cached, automatic: { mode: 'manual' } });
  assert.match(version.title, /手动检查/);
  assert.doesNotMatch(version.title, /自动检查/);
  const pending = { ...cached, check_id: 1, state: 'checking' };
  const found = { ...checks.snapshot('ready'), check_id: 1 };
  let resolveRequest;
  const toasts = [];
  checks.PX.toast = message => toasts.push(message);
  checks.PX.api.call = () => new Promise(resolve => { resolveRequest = resolve; });
  const request = checks.PX.updater.check();
  checks.PX.updater.update(cached);
  assert.deepStrictEqual(toasts, [], 'a background poll cannot finish a pending manual check');
  resolveRequest(pending);
  await request;
  assert.match(version.title, /正在检查/);
  checks.PX.updater.update(cached);
  assert.deepStrictEqual(toasts, []);
  assert.strictEqual(checks.modal.buttons, undefined);
  checks.PX.updater.update(found);
  assert.match(checks.modal.title, /2\.10\.0/);
  checks.PX.updater.update(pending);
  assert.notStrictEqual(version.dataset.icon, 'refresh', 'a stale poll cannot turn a finished check back on');
  assert.strictEqual(checks.modal.buttons[1].disabled, false);
  const reused = fixture();
  reused.PX.updater.update(cached);
  reused.PX.toast = message => toasts.push(message);
  reused.PX.api.call = async () => ({ ...cached, message: '当前已是最新版本' });
  await reused.PX.updater.check();
  assert.match(toasts.pop(), /1 分钟内已检查过.*最新版本/);
  reused.PX.api.call = async () => ({ ...cached, check_id: 1, checked_at: 11200, message: '已是最新' });
  await reused.PX.updater.check();
  assert.strictEqual(toasts.pop(), '已是最新');
  const metered = fixture();
  metered.open('metered');
  metered.PX.confirm = async () => false;
  await metered.act();
  assert.strictEqual(metered.calls.length, 0);
  metered.PX.confirm = async () => true;
  await metered.act();
  assert.strictEqual(metered.calls[0][1].metered, true);
})().catch((e) => { console.error(e); process.exitCode = 1; });
