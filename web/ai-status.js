/* Model readiness stays visible; startup probes never contain local file information. */
(function () {
  'use strict';
  const { h } = PX;
  const LABELS = { unconfigured: 'AI 未配置', untested: 'AI 已配置', checking: '正在检测 AI…', ready: 'AI 已连通', error: 'AI 连接异常' };
  let state = null, chip = null, startupPending = false, manual = false;
  let dismissed = '';
  const bannerKey = () => JSON.stringify([state?.state, state?.signature, state?.message]);
  const dismiss = () => { dismissed = bannerKey(); render(); };
  const problem = () => ['unconfigured', 'error'].includes(state?.state);
  // The native meter opens a local view. Keep AI setup in the title bar until it is relevant.
  const deferSetup = () => state?.state === 'unconfigured' && PX.currentPage?.() === 'resources';
  const openSettings = () => PX.go('settings', { top: true, section: 'ai' });
  const manageUsage = () => ({ label: '管理用量', kind: 'primary', onClick: () => PX.connections.openPage('usage') });
  const autoEnabled = () => PX.state.init.settings.ai_check_on_start === true;
  const autoLabel = () => autoEnabled() ? '启动检测已开启' : '启动检测已关闭';
  const resumeNote = () => PX.state.init.from_resident && state?.state === 'untested'
    ? '从桌面监控恢复时不会重复发送测试消息。可手动检测，或在使用 AI 时查看连接结果。' : '';
  const testLabel = () => state?.state === 'untested' ? '现在检测' : '重新检测';
  const privacy = () => PX.state.init.sandbox ? '演练只模拟检测结果，不发送真实请求。'
    : '检测只发固定测试消息，不含文件名或内容，可能消耗少量额度。';
  let savingStartup = false;
  function syncStartup() {
    for (const input of document.querySelectorAll('[data-ai-startup] input')) {
      input.disabled = savingStartup;
      if (!savingStartup) input.checked = autoEnabled();
    }
    for (const label of document.querySelectorAll('[data-ai-startup-note]')) {
      label.textContent = savingStartup ? '正在保存…' : autoEnabled()
        ? '已开启，下次启动时检测一次。' : '已关闭，启动时不发送测试消息。';
    }
  }
  function startupToggle() {
    const el = PX.switchEl(autoEnabled(), async (e) => {
      if (savingStartup) return;
      const enabled = e.target.checked;
      savingStartup = true;
      syncStartup();
      try {
        const saved = await PX.api.call('settings_save', { changes: { ai_check_on_start: enabled } });
        PX.state.init.settings.ai_check_on_start = saved.settings.ai_check_on_start;
        PX.toast(autoLabel() + '，下次启动生效');
      } catch (error) { PX.fail(error); }
      finally { savingStartup = false; render(); }
    }, savingStartup, '启动时自动检测模型连接');
    el.dataset.aiStartup = '';
    return el;
  }
  const checkButton = () => h('button.btn.small', { type: 'button', 'data-ai-health-check': '',
    disabled: state?.state === 'checking', onclick: () => PX.aiStatus.check() }, testLabel());

  function render() {
    syncStartup();
    if (!state) return;
    if (chip) {
      chip.textContent = state.state === 'ready' && PX.state.init.sandbox ? 'AI 演练可用' : LABELS[state.state] || 'AI 状态';
      chip.dataset.state = state.state;
      chip.title = `${state.message}。${resumeNote()}${autoLabel()}。点击查看${PX.state.init.sandbox ? '演练' : ''}连接状态`;
      chip.setAttribute('aria-label', chip.textContent + '，' + autoLabel() + '，查看连接状态');
    }
    for (const detail of document.querySelectorAll('[data-ai-detail]')) {
      detail.dataset.state = state.state;
      PX.clear(detail).append(h('b', state.message),
        h('p', state.state === 'untested' ? resumeNote() || '连接结果只在本次运行内有效。可以现在检测，也可以在使用 AI 时查看结果。' : state.help));
      if (state.checked_at && state.state !== 'checking') {
        detail.append(h('p.small.muted', '最近连接结果　' + new Date(state.checked_at * 1000).toLocaleTimeString()));
      }
      if (state.plan_limit) detail.append(PX.connections.usage(true));
    }
    for (const btn of document.querySelectorAll('[data-ai-detail-test]')) {
      btn.disabled = state.state === 'checking' || state.state === 'unconfigured' || manual;
      btn.textContent = state.state === 'checking' || manual ? '正在检测…' : testLabel();
    }
    for (const el of document.querySelectorAll('[data-ai-health-panel]')) {
      PX.clear(el).append(h('b', state.message), h('p', state.state === 'untested'
        ? resumeNote() || autoLabel() + '。' + privacy() : PX.state.init.sandbox ? privacy() : state.help));
      el.dataset.state = state.state;
      if (!el.dataset.inline) el.appendChild(checkButton());
    }
    const banner = document.getElementById('ai-health-banner');
    if (banner) {
      const hideBanner = state.state === 'ready' || state.state === 'untested' || dismissed === bannerKey() || PX.currentPage?.() === 'settings'
        || deferSetup() || (state.state === 'checking' && !manual);
      banner.hidden = hideBanner;
      banner.dataset.state = state.state;
      PX.clear(banner);
      if (!hideBanner) {
        const heading = state.state === 'checking' ? state.message + '…' : `${LABELS[state.state]}：${state.message}`;
        banner.append(h('div.grow', h('b', heading),
          h('p', state.state === 'unconfigured' ? '可在本机完成体检和清理。配置模型后可选 AI 复核。'
            : state.state === 'checking' || state.help.includes('基础扫描') ? state.help : state.help + ' 当前仍可进行基础扫描。')),
        ...(state.plan_limit ? [PX.connections.usage(true)] : []),
        h('button.btn.small', { type: 'button', onclick: openSettings }, '去设置'),
        ...(state.state !== 'unconfigured' ? [checkButton()] : []),
        h('button.btn.quiet.small', { type: 'button', onclick: dismiss, title: '本次收起，顶栏仍可查看连接状态' }, '收起'));
      }
    }
    for (const btn of document.querySelectorAll('[data-ai-health-check]')) btn.disabled = state.state === 'checking';
  }

  function maybeNotice() {
    if (PX.state.init.settings.ai_check_on_start === false) startupPending = false;
    if (!startupPending || !state || state.state === 'checking') return;
    if (state.state === 'ready') { startupPending = false; return; }
    if (problem() && !state.notice_due) { startupPending = false; return; }
    if (!problem() || !state.notice_due || deferSetup() || PX.currentPage?.() === 'settings' || document.querySelector('.modal')) return;
    startupPending = false;
    const signature = state.signature;
    const local = state.state === 'unconfigured';
    PX.modal({ title: local ? '可直接开始本地检查' : 'AI 连接需要处理',
      body: h('div', h('p', local ? '无需配置 AI，也可以检查磁盘、查找重复文件和查看清理建议。' : state.message + '。' + state.help),
        h('p', local ? '如果想让模型解释陌生目录或复核清理建议，可稍后从顶栏进入设置。只有选择体检或扫描才会开始检查。'
          : '暂时无法使用 AI 复核和问答。仍可在首页点击“仅本地检查”。'),
        h('p.small.muted', '同一问题确认后 24 小时内不重复弹窗。顶栏会继续显示连接状态。')),
      actions: [{ label: local ? '先用本地功能' : '暂时收起', kind: local ? 'primary' : '', onClick: dismiss },
        state.plan_limit ? manageUsage() : { label: '去配置模型', kind: local ? '' : 'primary', onClick: openSettings }],
      onClose: () => { PX.api.call('ai_health_ack', { signature }).catch(() => {}); } });
  }

  PX.aiStatus = {
    signature: () => state?.signature || '',
    startupToggle,
    mount(bar) {
      chip = bar.appendChild(h('button.ai-health-chip', { type: 'button', onclick: () => {
        const s = state;
        if (!s) return openSettings();
        const config = PX.state.init.settings.ai;
        const name = PX.state.init.presets?.find((p) => p.id === config.preset)?.name;
        const configured = s.state !== 'unconfigured';
        const status = h('div.ai-health-detail', { 'data-ai-detail': '', role: 'status' });
        PX.modal({ title: 'AI 连接状态', body: h('div', status,
          name ? h('div.sample-to', h('b', name), config.model ? h('div.small.muted', config.model) : null,
            h('div.small.muted', PX.state.init.settings.checkup?.use_ai === false ? '已关闭体检 AI 复核' :
              !PX.checkupAIReady(PX.state.init) ? '配置完成后才能复核' :
              PX.checkupAIEnabled(PX.state.init.settings.checkup) ? `体检复核最多 ${config.max_requests} 次请求` : '未选择复核类别')) : null,
          configured ? h('div.ai-startup-option', h('div.grow', h('b', '启动时自动检测模型连接'),
            h('div.small.muted', { 'data-ai-startup-note': '', role: 'status' })), startupToggle()) : null,
          h('p.small.muted', privacy())),
        actions: [{ label: '关闭' },
          { label: 'AI 与隐私设置', kind: !configured ? 'primary' : '', onClick: openSettings },
          ...(configured ? [{ label: testLabel(), kind: s.plan_limit ? '' : 'primary', disabled: s.state === 'checking',
            ref: (button) => { button.dataset.aiDetailTest = ''; },
            onClick: async () => { await PX.aiStatus.check(); return false; } }] : [])] });
        render();
      } }, 'AI 状态'));
      render();
    },
    banner() { return h('div.ai-health-banner', { id: 'ai-health-banner', hidden: true, role: 'status' }); },
    panel(inline) { const el = h('div.ai-health-panel', { 'data-ai-health-panel': '', role: 'status',
      dataset: { inline: inline ? '1' : '' } }); setTimeout(render); return el; },
    update(next) {
      if (!next) return;
      if (Number.isInteger(next.revision) && next.revision < state?.revision) return;
      const changed = JSON.stringify(state) !== JSON.stringify(next);
      const previous = state;
      state = next;
      if (changed) {
        render();
        if (state.preset === 'chatgpt' && state.state !== 'checking') PX.connections?.syncPlan?.();
      }
      if (manual && previous?.state === 'checking' && state.state !== 'checking') {
        manual = false;
        render();
        PX.toast(state.message, state.state !== 'ready');
      }
      maybeNotice();
    },
    render,
    async refresh() { this.update(await PX.api.call('ai_health')); },
    async check() {
      if (manual || state?.state === 'checking') return;
      startupPending = false;
      dismissed = '';
      manual = true;
      render();
      try {
        this.update(await PX.api.call('ai_health_check', { manual: true }));
        if (manual && state.state !== 'checking') {
          manual = false; PX.toast(state.message, state.state !== 'ready');
        }
      }
      catch (e) { manual = false; PX.fail(e); }
      finally { if (!manual) render(); }
    },
    async start() {
      // Restoring a local monitor must not trigger another billable request.
      startupPending = !PX.state.init.from_resident && autoEnabled();
      try {
        this.update(await PX.api.call(startupPending ? 'ai_health_check' : 'ai_health'));
      } catch (e) { PX.toast('无法检测 AI 状态，可到设置里重新测试连接。', true); }
    },
  };
})();
