// Startup prompts must wait for other dialogs, respect opt-out, and leave manual checks available.
'use strict';
const assert = require('assert');
const vm = require('vm');
const fs = require('fs');
function fixture({ auto = true, page = 'home', modal = false, status = 'unconfigured', due = true, withBanner = false } = {}) {
  const calls = [], prompts = [], toasts = [], inputs = [], failures = [];
  const state = { state: status, notice_due: due, signature: 'config', message: '测试状态', help: '测试指引' };
  const view = { page, modal };
  const banner = withBanner ? { hidden: true, dataset: {}, nodes: [], append(...n) { this.nodes.push(...n); } } : null;
  const PX = { h: (tag, a, ...c) => ({ tag, a, c }), clear: (el) => { el.nodes = []; return el; },
    releaseDialog: { refresh() {}, open: (state) => prompts.push({ release: state }) },
    state: { init: { settings: { ai_check_on_start: auto, ai: {}, checkup: { use_ai: true } } } },
    fail: (e) => failures.push(e),
    switchEl: (checked, onchange, disabled) => {
      const input = { checked, disabled, onchange };
      inputs.push(input);
      return { dataset: {}, input };
    },
    currentPage: () => view.page, modal: (options) => prompts.push(options), toast: (...a) => toasts.push(a),
    api: { call: async (method, args) => { calls.push([method, args]); return { ...state }; } } };
  for (const file of ['ai-status', 'update-status']) vm.runInNewContext(fs.readFileSync(require.resolve('../web/' + file + '.js'), 'utf8'), {
    PX, document: { querySelectorAll: (s) => s === '[data-ai-startup] input' ? inputs : [], getElementById: (id) => (id === 'ai-health-banner' ? banner : null),
      querySelector: () => view.modal ? {} : null }, setTimeout });
  return { PX, calls, prompts, toasts, state, view, banner, inputs, failures };
}
module.exports = (async () => {
  const resumed = fixture({ auto: true, status: 'untested' });
  resumed.PX.state.init.from_resident = true;
  await resumed.PX.aiStatus.start();
  assert.equal(resumed.calls[0][0], 'ai_health', 'do not automatically probe again on a tray restore');
  await resumed.PX.aiStatus.check();
  assert.equal(resumed.calls.at(-1)[0], 'ai_health_check');
  const f = fixture({ modal: true });
  await f.PX.aiStatus.start();
  assert.strictEqual(f.calls[0][0], 'ai_health_check');
  assert.strictEqual(f.prompts.length, 0, 'do not stack startup reminders over another dialog');
  f.view.modal = false;
  f.PX.aiStatus.update({ ...f.state });
  assert.strictEqual(f.prompts.length, 1, 'the next poll can show the deferred reminder');
  f.prompts[0].onClose();
  assert.strictEqual(f.calls.at(-1)[0], 'ai_health_ack');
  f.PX.aiStatus.update({ ...f.state });
  assert.strictEqual(f.prompts.length, 1, 'polling must not reopen the reminder');

  const local = fixture({ withBanner: true });
  await local.PX.aiStatus.start();
  local.prompts[0].actions[0].onClick();
  assert.strictEqual(local.banner.hidden, true, 'keep the status chip but respect a local session');
  local.PX.aiStatus.render();
  assert.strictEqual(local.banner.hidden, true, 'switching pages should not bring back the same reminder');
  local.PX.aiStatus.update({ ...local.state, state: 'error', message: '连接超时' });
  assert.strictEqual(local.banner.hidden, false, 'a new problem remains visible');

  const settings = fixture({ page: 'settings' });
  await settings.PX.aiStatus.start();
  assert.strictEqual(settings.prompts.length, 0, 'let the user finish configuring the model');
  settings.view.page = 'home';
  settings.PX.aiStatus.update({ ...settings.state });
  assert.strictEqual(settings.prompts.length, 1);

  const monitor = fixture({ page: 'resources', withBanner: true });
  await monitor.PX.aiStatus.start();
  assert.strictEqual(monitor.prompts.length, 0);
  assert.ok(monitor.banner.hidden, 'an optional model is not a warning on the local performance page');
  monitor.view.page = 'home';
  monitor.PX.aiStatus.update({ ...monitor.state });
  assert.strictEqual(monitor.prompts.length, 1, 'deferred setup was not acknowledged silently');
  const failed = fixture({ page: 'resources', status: 'error', withBanner: true });
  await failed.PX.aiStatus.start();
  assert.strictEqual(failed.banner.hidden, false, 'genuine AI failures remain visible');

  for (const options of [{ auto: false }, { due: false }, { status: 'ready' }]) {
    const disabled = fixture(options);
    await disabled.PX.aiStatus.start();
    assert.strictEqual(disabled.prompts.length, 0);
    if (options.auto === false) {
      assert.strictEqual(disabled.calls[0][0], 'ai_health', 'startup opt-out must not send a probe');
      await disabled.PX.aiStatus.check();
      assert.strictEqual(disabled.calls.at(-1)[0], 'ai_health_check', 'manual testing remains available');
    }
  }

  // Banner visibility: silent startup check and ready state keep banner hidden and empty; manual check avoids duplicate prefix
  const opted = fixture({ auto: false, status: 'untested', withBanner: true });
  let chip;
  opted.PX.aiStatus.mount({ appendChild: (el) => (chip = Object.assign(el, { dataset: {}, setAttribute() {} })) });
  await opted.PX.aiStatus.start();
  assert.equal(chip.textContent, 'AI 已配置');
  assert.match(chip.title, /启动检测已关闭/);
  assert.ok(opted.banner.hidden, 'configured opt-out is not a warning');
  assert.deepEqual(opted.calls.map(([m]) => m), ['ai_health']);
  chip.a.onclick();
  const popup = opted.prompts.at(-1);
  assert.equal(popup.title, 'AI 连接状态');
  assert.ok(popup.actions.some((action) => action.label === '现在检测'));
  const settingsSwitch = opted.PX.aiStatus.startupToggle().input;
  const first = opted.inputs[0];
  assert.equal(first.checked, false);
  opted.PX.api.call = async (method, params) => {
    opted.calls.push([method, params]);
    if (method === 'settings_save') {
      assert.deepEqual(Object.keys(params.changes), ['ai_check_on_start']);
      assert.ok(settingsSwitch.disabled);
      return { settings: params.changes };
    }
    return { ...opted.state, revision: 3, state: 'ready' };
  };
  first.checked = true;
  await first.onchange({ target: first });
  assert.equal(settingsSwitch.checked, true);
  assert.ok(!settingsSwitch.disabled);
  assert.equal(opted.PX.state.init.settings.checkup.use_ai, true);
  assert.match(chip.title, /启动检测已开启/);
  assert.deepEqual(opted.calls.map(([m]) => m), ['ai_health', 'settings_save']);
  assert.equal(await popup.actions.find((action) => action.label === '现在检测').onClick(), false);
  assert.ok(opted.calls.at(-1)[1].manual);
  opted.PX.aiStatus.update({ ...opted.state, revision: 2, state: 'checking' });
  assert.equal(chip.textContent, 'AI 已连通', 'old heartbeat cannot reset a new result');
  opted.PX.api.call = async () => { throw new Error('save failed'); };
  settingsSwitch.checked = false;
  await settingsSwitch.onchange({ target: settingsSwitch });
  assert.ok(settingsSwitch.checked && first.checked, 'failed saves restore both controls');
  assert.equal(opted.failures.length, 1);

  const b = fixture({ status: 'checking', due: false, withBanner: true });
  b.state.message = '正在检测模型连接';
  await b.PX.aiStatus.start();
  assert.strictEqual(b.banner.hidden, true, 'silent startup probe must not flash a page-level banner');
  assert.strictEqual(b.banner.nodes.length, 0);
  b.PX.aiStatus.update({ ...b.state, state: 'error', message: '连接超时' });
  assert.strictEqual(b.banner.hidden, false);
  assert.ok(b.banner.nodes.length > 0);
  b.view.page = 'settings';
  b.PX.aiStatus.render();
  assert.strictEqual(b.banner.hidden, true, 'settings page uses its inline panel instead of a top banner');
  b.view.page = 'home';
  await b.PX.aiStatus.check();
  assert.strictEqual(b.banner.hidden, false, 'manual recheck keeps banner visible without blinking');
  b.PX.aiStatus.update({ ...b.state, state: 'ready', message: '模型连接正常' });
  assert.strictEqual(b.banner.hidden, true);
  assert.strictEqual(b.banner.nodes.length, 0, 'ready state clears stale banner children');

  const stop = fixture({ status: 'error', withBanner: true });
  const links = [];
  stop.PX.connections = { usage: (primary) => ({ primary }), openPage: (page) => links.push(page) };
  Object.assign(stop.state, { preset: 'chatgpt', plan_limit: true });
  await stop.PX.aiStatus.start();
  assert.ok(stop.banner.nodes.some((n) => n.primary));
  const limitAction = stop.prompts[0].actions.find((a) => a.kind === 'primary');
  assert.strictEqual(limitAction.label, '管理用量');
  assert.deepStrictEqual(links, []);
  limitAction.onClick();
  assert.deepStrictEqual(links, ['usage']);
  stop.PX.aiStatus.update({ ...stop.state, plan_limit: false, state: 'ready' });
  assert.strictEqual(stop.banner.nodes.length, 0);

  // Release updater: startup opt-out, chip visibility, manual check modal & ignore
  const upChip = { hidden: true, textContent: '', title: '' };
  b.PX.updater.mount({ appendChild: () => upChip });
  b.PX.state.init.settings.update_mode = 'manual';
  await b.PX.updater.start();
  assert.strictEqual(b.calls.at(-1)[0], 'update_status', 'opt-out startup only reads cached update state');
  assert.strictEqual(upChip.hidden, true);
  b.PX.updater.update({ state: 'available', current_version: '2.5.0', latest_version: '2.6.0', has_update: true, ignored: false,
    notes: ['更新说明'], message: '发现新版本 v2.6.0' });
  assert.strictEqual(upChip.hidden, false);
  assert.match(upChip.textContent, /v2\.6\.0/);
  b.PX.updater.update({ state: 'available', current_version: '2.5.0', latest_version: '2.6.0', has_update: true, ignored: true,
    notes: [], message: '发现新版本 v2.6.0' });
  assert.strictEqual(upChip.hidden, true, 'ignored version hides the topbar chip');
  b.PX.state.init.settings.update_mode = 'auto';
  await b.PX.updater.start();
  assert.strictEqual(b.calls.at(-1)[0], 'update_status', 'the backend alone owns the automatic timer');
  const ready = { state: 'available', current_version: '2.7.0', latest_version: '2.7.1', has_update: true,
    automatic: { phase: 'ready', version: '2.7.1', mode: 'auto', message: '完全退出后更新' } };
  b.PX.updater.update(ready);
  assert.match(upChip.textContent, /更新已就绪.*2\.7\.1/);
  assert.match(upChip.title, /完全退出/);
  b.PX.updater.openModal();
  assert.strictEqual(b.prompts.at(-1).release, ready, 'pass the live version to the release dialog');
  await b.PX.updater.ignore('2.7.1');
  assert.strictEqual(b.calls.at(-1)[0], 'update_ignore');
  await b.PX.updater.resume('2.7.1');
  assert.strictEqual(b.calls.at(-1)[0], 'update_resume');
})().catch((error) => { console.error(error); process.exitCode = 1; });
