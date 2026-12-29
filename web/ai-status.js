/* Model readiness stays visible; startup probes never contain local file information. */
(function () {
  'use strict';
  const { h } = PX;
  const LABELS = { unconfigured: 'AI 未配置', untested: 'AI 待验证', checking: '正在检测 AI…', ready: 'AI 已连通', error: 'AI 连接异常' };
  let state = null, chip = null, startupPending = false, manual = false;
  let dismissed = '';
  const bannerKey = () => JSON.stringify([state?.state, state?.signature, state?.message]);
  const dismiss = () => { dismissed = bannerKey(); render(); };
  const problem = () => ['unconfigured', 'error'].includes(state?.state);
  const openSettings = () => PX.go('settings', { top: true, section: 'ai' });
  const manageUsage = () => ({ label: '管理用量', kind: 'primary', onClick: () => PX.connections.openPage('usage') });
  const checkButton = () => h('button.btn.small', { type: 'button', 'data-ai-health-check': '',
    disabled: state?.state === 'checking', onclick: () => PX.aiStatus.check() }, '重新检测');

  function render() {
    if (!state) return;
    if (chip) {
      chip.textContent = state.state === 'ready' && PX.state.init.sandbox ? 'AI 演练可用' : LABELS[state.state] || 'AI 待验证';
      chip.dataset.state = state.state;
      chip.title = PX.state.init.sandbox ? '演练模式，点击查看模拟连接状态' : `${state.message}。点击查看模型连接状态`;
    }
    for (const el of document.querySelectorAll('[data-ai-health-panel]')) {
      PX.clear(el).append(h('b', state.message), h('p', PX.state.init.sandbox
        ? '演练环境使用模拟连接结果，不验证真实模型服务。' : state.state === 'untested'
          ? '仅发送固定测试消息，可能消耗少量额度。' : state.help));
      el.dataset.state = state.state;
      if (!el.dataset.inline) el.appendChild(checkButton());
    }
    const banner = document.getElementById('ai-health-banner');
    if (banner) {
      const hideBanner = state.state === 'ready' || dismissed === bannerKey() || PX.currentPage?.() === 'settings'
        || (state.state === 'checking' && !manual);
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
    if (!problem() || !state.notice_due || PX.currentPage?.() === 'settings' || document.querySelector('.modal')) return;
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
    mount(bar) {
      chip = bar.appendChild(h('button.ai-health-chip', { type: 'button', onclick: () => {
        const s = state;
        if (!s) return openSettings();
        const config = PX.state.init.settings.ai;
        const name = PX.state.init.presets?.find((p) => p.id === config.preset)?.name;
        PX.modal({ title: 'AI 连接状态', body: h('div', h('p', s.message), h('p', s.help),
          name ? h('div.sample-to', h('b', name), config.model ? h('div.small.muted', config.model) : null,
            h('div.small.muted', PX.state.init.settings.checkup?.use_ai === false ? '已关闭体检 AI 复核' :
              !PX.checkupAIReady(PX.state.init) ? '配置完成后才能复核' :
              PX.checkupAIEnabled(PX.state.init.settings.checkup) ? `体检复核最多 ${config.max_requests} 次请求` : '未选择复核类别')) : null,
          s.checked_at ? h('p.small.muted', '最近检测：' + new Date(s.checked_at * 1000).toLocaleTimeString()) : null,
          h('p.small.muted', PX.state.init.sandbox ? '演练只模拟检测结果，不会发送真实请求或使用额度。'
            : '连接检测只发送固定测试消息，不含文件名或内容，可能消耗少量模型额度。')),
        actions: [{ label: '关闭' },
          ...(s.state !== 'unconfigured' ? [{ label: '重新检测', disabled: s.state === 'checking', onClick: () => PX.aiStatus.check() }] : []),
          { label: 'AI 与隐私设置', kind: s.plan_limit ? '' : 'primary', onClick: openSettings },
          ...(s.plan_limit ? [manageUsage()] : [])] });
      } }, 'AI 待验证'));
      render();
    },
    banner() { return h('div.ai-health-banner', { id: 'ai-health-banner', hidden: true, role: 'status' }); },
    panel(inline) { const el = h('div.ai-health-panel', { 'data-ai-health-panel': '', role: 'status',
      dataset: { inline: inline ? '1' : '' } }); setTimeout(render); return el; },
    update(next) {
      if (!next) return;
      const changed = JSON.stringify(state) !== JSON.stringify(next);
      const previous = state;
      state = next;
      if (changed) {
        render();
        if (state.preset === 'chatgpt' && state.state !== 'checking') PX.connections?.syncPlan?.();
      }
      if (manual && previous?.state === 'checking' && ['ready', 'error', 'unconfigured'].includes(state.state)) {
        manual = false;
        PX.toast(state.message, state.state !== 'ready');
      }
      maybeNotice();
    },
    render,
    async refresh() { this.update(await PX.api.call('ai_health')); },
    async check() {
      dismissed = '';
      manual = true;
      try {
        this.update(await PX.api.call('ai_health_check', { manual: true }));
        if (manual && ['ready', 'error', 'unconfigured'].includes(state.state)) {
          manual = false; PX.toast(state.message, state.state !== 'ready');
        }
      }
      catch (e) { manual = false; PX.fail(e); }
    },
    async start() {
      startupPending = PX.state.init.settings.ai_check_on_start !== false;
      try {
        this.update(await PX.api.call(startupPending ? 'ai_health_check' : 'ai_health'));
      } catch (e) { PX.toast('无法检测 AI 状态，可到设置里重新测试连接。', true); }
    },
  };

  // ---- Signed release feed and GitHub fallback. Automatic packages are managed separately by the backend. ----
  let upState = null, upChip = null, upVersion = null, upManual = false;
  const packageHint = (setup) => setup
    ? '退出盘序后运行安装程序，按提示安装到当前用户。'
    : '退出旧版，将 ZIP 完整解压到新文件夹，再打开 PanXu.exe。';
  const downloadLabel = (p) => p.kind === 'setup' ? '安装版' : '免安装版';
  async function download(s, p) {
    let id, result, stopped = false;
    const line = h('p', { role: 'status' }, '正在核对正式版信息…');
    const progress = h('div', PX.progressBar(null));
    const modal = PX.modal({ title: `下载${downloadLabel(p)} v${s.latest_version}`, locked: true,
      body: h('div', line, progress, h('p.small.muted', '文件通过大小与 SHA-256 校验后才会保存。不会自动运行。')),
      actions: [{ label: '取消下载', onClick: async (button) => {
        stopped = true;
        if (id) await PX.api.cancel(id);
        button.disabled = true;
        line.textContent = '正在等当前网络请求结束…';
        return false;
      } }] });
    try {
      result = await PX.api.run('update_download', { version: s.latest_version, kind: p.kind, sha256: p.sha256 },
        (step) => {
          if (stopped) return;
          const moving = step.stage === 'transfer' && step.total > 0;
          line.textContent = moving ? `${step.fallback ? '已切换至 GitHub' : step.stage_label || '下载更新'} · ${PX.fmt.bytes(step.received)} / ${PX.fmt.bytes(step.total)}`
            : (step.stage_label || '准备下载') + '…';
          PX.clear(progress).append(PX.progressBar(moving ? step.received / step.total : null, 'update-' + id));
        }, (jobId) => { id = jobId; if (stopped) PX.api.cancel(id).catch(PX.fail); });
    } catch (e) {
      if (e.cancelled) PX.toast('已取消下载，当前版本保持不变');
      else PX.modal({ title: '没有完成更新下载', body: h('div', h('p', e.message), h('p.small.muted', '当前版本和设置未改变。')),
        actions: [{ label: '关闭' }, { label: '官方发布页', onClick: () => PX.updater.openUrl('latest') }] });
    } finally { modal.close(); }
    if (!result) return;
    PX.updater.refreshFiles();
    const actions = [{ label: '完成' }];
    if (!result.simulated) {
      actions.push({ label: '在文件夹中显示', kind: 'primary', onClick: () => PX.reveal(result.path) });
    }
    PX.modal({ title: result.simulated ? '演练下载完成' : result.reused ? '已有文件已重新校验' : '已下载并通过校验',
      body: h('div', h('p', h('b', result.name), ' · ' + p.size_label),
        h('p', result.simulated ? '未连接下载站，没有写入或运行文件。' : packageHint(result.kind === 'setup')),
        !result.simulated ? h('p.small.muted', '稍后可到「设置 → 关于与更新 → 手动下载的更新」再次找到。') : null,
        !result.simulated ? h('div.update-proof', h('b', 'SHA-256'), h('code', result.sha256),
          h('button.btn.quiet.small', { onclick: () => PX.copyText(result.sha256, '已复制 SHA-256') }, '复制校验值')) : null),
      actions });
  }

  async function refreshFiles() {
    const el = document.querySelector('[data-update-files]');
    if (!el) return;
    try {
      const rows = await PX.api.call('update_files');
      if (!el.isConnected) return;
      PX.clear(el);
      if (!rows.length) el.append(h('span.small.muted', '暂无更新包'));
      for (const row of rows) {
        el.append(h('div.update-file', h('span.small', row.name, ' · ' + PX.fmt.bytes(row.size)),
          PX.revealButton(row.path, '显示位置'), h('button.btn.small', { type: 'button', onclick: async () => {
            if (!await PX.confirm({ title: '移除已下载的更新包？', ok: '永久移除',
              body: h('div', h('p', row.name, ' · ' + PX.fmt.bytes(row.size)),
                h('p', '仅移除这份安装文件，不经过回收站。已安装的版本、设置和账号都会保留。')) })) return;
            try {
              await PX.api.call('update_discard', { name: row.name, sha256: row.sha256 });
              PX.toast('已移除更新包');
              await refreshFiles();
            } catch (e) { PX.fail(e); }
          } }, '移除')));
      }
    } catch { el.textContent = '暂时无法读取更新文件'; }
  }
  function dateLabel(epoch, seconds = false) {
    return new Date(epoch * 1000).toLocaleString('zh-CN', { month: 'numeric', day: 'numeric',
      hour: '2-digit', minute: '2-digit', second: seconds ? '2-digit' : undefined, hour12: false });
  }

  const recentCheck = (s, a) => s.check_id === 0 && s.checked_at && a.next_check > s.checked_at && a.next_check - s.checked_at <= 300;

  function checkPlan(s, a) {
    if (s.state === 'checking') return '正在检查更新…';
    if (a.mode === 'manual') return '已设为手动检查';
    if (!a.next_check) return '';
    if (s.state === 'error') return '预计 ' + dateLabel(a.next_check, true) + ' 自动重试';
    if (s.check_id === 0) {
      return (recentCheck(s, a) ? '5 分钟内已检查过，预计 ' : '启动后预计 ') + dateLabel(a.next_check, true) + ' 自动检查';
    }
    return '下次自动检查约在 ' + dateLabel(a.next_check);
  }

  function renderVersion(s, a, plan) {
    if (!upVersion) return;
    const checking = s.state === 'checking', failed = s.state === 'error';
    const fresh = s.check_id !== 0 && s.state === 'up_to_date';
    const icon = checking ? 'refresh' : failed ? 'warn' : fresh ? 'check' : s.has_update && !s.ignored ? 'up' : 'history';
    const label = checking ? '检查中' : failed ? '检查未成功' : fresh ? '已是最新'
      : s.has_update ? '' : a.mode === 'manual' ? '手动检查' : recentCheck(s, a) ? '刚检查过' : '待检查';
    const version = 'v' + (s.current_version || PX.state.init?.version);
    const key = [version, icon, label].join('-');
    if (upVersion.dataset.key !== key) {
      upVersion.dataset.key = key;
      upVersion.dataset.icon = icon;
      PX.clear(upVersion).append(version, PX.icon(icon));
      if (label) upVersion.appendChild(h('span', label));
    }
    const last = s.checked_at ? '上次成功检查 ' + dateLabel(s.checked_at, true) : '';
    const summary = s.ignored ? '已跳过 v' + s.latest_version : s.has_update ? '发现 v' + s.latest_version : label;
    const details = ['关于与更新', version, summary, last, plan].filter(Boolean).join(' · ');
    upVersion.title = details;
    upVersion.setAttribute('aria-label', details);
  }

  function renderModes(el, auto) {
    const key = [auto.mode, auto.supported, auto.portable].join('-');
    if (el.dataset.rendered === key || el.dataset.saving) return;
    el.dataset.rendered = key;
    const choices = [
      ['auto', '自动更新', '后台准备，可立即重启更新'],
      ['notify', '仅提醒', '自动检查，确认后下载'],
      ['manual', '手动检查', '自己决定何时检查'],
    ];
    const group = h('div.update-modes', { role: 'radiogroup', 'aria-label': '更新方式' });
    for (const [value, title, hint] of choices) {
      if (value === 'auto' && !auto.supported) continue;
      const onChange = async () => {
        el.dataset.saving = '1';
        for (const input of group.querySelectorAll('input')) input.disabled = true;
        const pref = auto.portable ? 'portable_update_mode' : 'update_mode';
        const saved = await el.savePreference({ [pref]: value });
        delete el.dataset.saving;
        delete el.dataset.rendered;
        if (saved) await PX.updater.start();
        if (el.isConnected) {
          renderModes(el, upState?.automatic || auto);
          el.querySelector('input:checked')?.focus({ preventScroll: true });
        }
      };
      group.append(h('label.update-mode', h('input', { type: 'radio', name: 'update-mode', value,
        checked: value === auto.mode, onchange: onChange }), h('b', title), h('span.small.muted', hint)));
    }
    const detail = auto.mode === 'auto'
      ? '空闲时通过非计费网络下载。可在弹窗中选择重启更新，也可等完全退出或下次普通启动时更新。收起到托盘仍在运行。'
      : auto.mode === 'notify' ? '只检查版本，有新版时在顶栏提醒。不会自动下载或切换版本。'
        : '不在后台检查或下载。随时可以点上方的“检查更新”。';
    PX.clear(el).append(h('div.update-preferences', group, h('div.small.muted.update-help', detail),
      !auto.supported ? h('div.small.muted', PX.state.init?.sandbox
        ? '演练环境使用模拟版本，不会联网或更换程序。'
        : '此运行位置不支持自动替换。可使用当前用户安装版，或将免安装版完整解压到本机独立的 PanXu 文件夹。') : null,
      h('details.update-more', h('summary', '检查频率、来源与安全提示'),
        h('p.small.muted', '选自动更新或仅提醒后，启动约 3 到 8 秒会检查更新。5 分钟内重复打开会先沿用上次结果，到时再查。同一次运行约每 12 小时复查。手动检查在 1 分钟内复用结果。网络失败或限流时会延后重试。'),
        h('p.small.muted', '优先使用盘序下载站，其次是作品站和 GitHub，不发送扫描结果。自动更新需通过清单签名和 SHA-256 校验。遇到未知文件会保留原目录。Windows 仍可能提示未知发布者或要求确认。'))));
  }

  function automaticNotice(s) {
    const a = s.automatic || {};
    const busy = a.phase === 'preparing';
    const success = ['updated', 'ready'].includes(a.phase);
    const problem = ['blocked', 'metered'].includes(a.phase);
    const kind = success ? '.ok' : problem ? '.warn' : '';
    if (s.ignored) return h('div.update-notice', h('span', '已跳过 v' + s.latest_version),
      h('button.btn.small', { type: 'button', onclick: () => PX.updater.resume(s.latest_version) }, '取消跳过'));
    if (!a.message || !a.phase || a.phase === 'idle' || (a.mode !== 'auto' && !a.once && a.phase !== 'blocked')) return null;
    const title = ({ ready: '准备就绪', updated: '更新完成', waiting: '等候更新', metered: '等待非计费网络',
      preparing: '正在准备更新', blocked: '自动更新已暂停' })[a.phase];
    const stats = PX.releaseDialog.meter();
    stats.refresh(a);
    const retry = problem && a.mode === 'auto' && s.has_update && a.version === s.latest_version;
    return h('div.update-notice' + kind, h('div.update-info',
      h('b', title, a.version ? ' · v' + a.version : ''),
      stats,
      a.retry_at ? h('div.small', '预计 ' + dateLabel(a.retry_at) + ' 重试') : null),
    s.has_update && (busy || a.phase === 'ready') ? h('button.btn.small.primary', { type: 'button',
      onclick: () => PX.updater.openModal() }, busy ? '查看进度' : '重启更新') : null,
    retry ? h('button.btn.small', { type: 'button', onclick: () => PX.updater.retry(s) },
      a.phase === 'metered' ? '仍要下载' : '重试') : null,
    s.has_update && a.mode === 'auto' ? h('button.btn.quiet.small', { type: 'button',
      onclick: () => PX.updater.ignore(s.latest_version) }, '跳过此版') : null);
  }

  function renderUpdate() {
    if (!upState) return;
    const auto = upState.automatic || {};
    PX.releaseDialog.refresh(upState);
    const plan = checkPlan(upState, auto);
    renderVersion(upState, auto, plan);
    const ready = auto.phase === 'ready' && auto.version === upState.latest_version;
    for (const el of document.querySelectorAll('[data-update-modes]')) renderModes(el, auto);
    if (upChip) {
      const show = !!(upState.has_update && !upState.ignored);
      upChip.hidden = !show;
      if (show) {
        const pct = auto.total > 0 && auto.received > 0 ? ' ' + Math.min(100, Math.floor(auto.received / auto.total * 100)) + '%' : '';
        upChip.textContent = (ready ? '更新已就绪' : auto.phase === 'preparing' ? '正在准备' + pct : '有新版本') + ' v' + upState.latest_version;
        upChip.title = ready ? auto.message : `发现盘序 v${upState.latest_version}，点击查看更新内容与下载`;
      }
    }
    for (const el of document.querySelectorAll('[data-update-panel]')) {
      const checking = upState.state === 'checking';
      const failed = upState.state === 'error';
      const limited = upState.limited_until * 1000 > Date.now();
      const source = PX.state.init?.sandbox ? '演练数据' : ({ cloud: '盘序下载站 · 清单签名已验证',
        site: '作品站备份 · 清单签名已验证', github: 'GitHub 正式版' })[upState.source];
      const statusText = checking ? '正在检查新版本…' : failed ? upState.message : upState.has_update
        ? `发现新版本 v${upState.latest_version}` : upState.state === 'up_to_date'
          ? upState.check_id === 0 ? '上次检查时已是最新版本' : '当前已是最新版本' : '';
      const notice = el.querySelector('[data-auto-notice]');
      const signature = JSON.stringify({ ...upState, automatic: { ...auto, received: 0, total: 0, message: '' } });
      if (notice && el.rendered === signature) {
        notice.querySelector('.update-stats')?.refresh(auto);
        continue;
      }
      el.rendered = signature;
      PX.clear(el).append(h('div.update-overview',
        h('div.inline.update-row',
          h('b', '盘序 v' + (upState.current_version || PX.state.init?.version || '')),
          statusText && (!ready || failed || checking) ? h('span.update-badge' + (failed ? '.is-error' : upState.has_update ? '.has-update' : ''), statusText) : null,
          h('button.btn.small', { type: 'button', 'data-update-check': '', disabled: checking || limited,
            onclick: () => PX.updater.check() }, checking ? '检查中…' : limited ? '稍后再试' : '检查更新'),
          upState.has_update ? h('button.btn.primary.small', { type: 'button', disabled: checking,
            onclick: () => PX.updater.openModal() }, failed ? '查看上次发现的版本' : ready || auto.phase === 'preparing' ? '更新说明' : auto.supported && !upState.ignored ? '立即更新…' : '查看更新内容') : null,
          h('button.btn.small.quiet', { type: 'button', onclick: () => PX.updater.openUrl('latest') }, '官方发布页')),
        upState.checked_at ? h('div.small.muted.update-time', '上次成功检查 ' + dateLabel(upState.checked_at, true)
          + (source ? ' · ' + source : '')) : null,
        plan && !checking ? h('div.small.update-schedule', PX.icon('history'), plan) : null,
        failed ? h('div.small.muted.update-time', '不影响本地扫描和清理。' + (limited ? '无需重复点击，' : '') + '也可以直接查看官方发布页。') : null,
        h('div', { 'data-auto-notice': '' }, automaticNotice(upState))));
    }
  }

  PX.updater = {
    mount(bar, version) {
      upVersion = version;
      upChip = bar.appendChild(h('button.update-chip', { type: 'button', hidden: true, onclick: () => PX.updater.openModal() }));
      renderUpdate();
    },
    panel() { const el = h('div.update-panel', { 'data-update-panel': '' }); setTimeout(renderUpdate); return el; },
    modes(save) {
      const el = h('div', { 'data-update-modes': '' });
      el.savePreference = save;
      setTimeout(renderUpdate);
      return el;
    },
    files() { const el = h('div', { 'data-update-files': '' }, '正在检查…'); setTimeout(refreshFiles); return el; },
    refreshFiles,
    openModal() {
      PX.releaseDialog.open(upState, { download, downloadLabel, dateLabel });
    },
    async openUrl(kind) {
      try {
        const r = await PX.api.call('open_update_url', { kind });
        if (r?.simulated) PX.toast('演练环境已模拟打开：' + r.url);
      } catch (e) { PX.fail(e); }
    },
    async ignore(version) {
      try {
        this.update(await PX.api.call('update_ignore', { version }));
        PX.toast('已跳过 v' + version + '，不再为此版本自动更新');
      } catch (e) { PX.fail(e); }
    },
    async resume(version) {
      try {
        this.update(await PX.api.call('update_resume', { version }));
        PX.toast('已恢复此版本的更新提醒');
      } catch (e) { PX.fail(e); }
    },
    async retry(s) {
      const size = s.packages?.find(p => p.kind === 'setup')?.size_label;
      if (!await PX.confirm({ title: '现在准备更新？', ok: '继续下载',
        body: h('div', h('p', '将使用当前网络下载 v' + s.latest_version + (size ? '（' + size + '）' : '') + '。可能消耗计费流量。'),
          h('p', '校验后会在完全退出或下次普通启动时切换版本。')) })) return;
      try {
        this.update(await PX.api.call('update_retry', { version: s.latest_version }));
        PX.toast('已请求准备更新');
      } catch (e) { PX.fail(e); }
    },
    update(next, reused = false) {
      if (!next) return;
      // A late activity poll may predate the button click or even its completed check.
      if (upState && Number.isInteger(next.check_id) && (next.check_id < upState.check_id
        || (next.check_id === upState.check_id && next.state === 'checking' && upState.state !== 'checking'))) {
        next = upState;
      }
      if (upState?.limited_until !== next.limited_until) {
        clearTimeout(this.retryTimer);
        const delay = next.limited_until * 1000 - Date.now();
        if (delay > 0 && delay <= 86400000) {
          this.retryTimer = setTimeout(() => PX.api.call('update_status').then(s => this.update(s)).catch(renderUpdate), delay + 300);
        }
      }
      const changed = JSON.stringify(upState) !== JSON.stringify(next);
      upState = next;
      if (changed) renderUpdate();
      else PX.releaseDialog.refresh(next);
      if (upManual === 'waiting' && next.state !== 'checking') {
        upManual = false;
        if (next.has_update && next.state !== 'error') PX.updater.openModal();
        else if (reused && next.state === 'up_to_date') PX.toast('1 分钟内已检查过，沿用上次结果。' + next.message);
        else PX.toast(next.message, next.state === 'error');
      }
    },
    render: renderUpdate,
    async check() {
      if (upManual) return;
      const previous = upState;
      upManual = 'requesting';
      try {
        const next = await PX.api.call('update_check', { force: true });
        upManual = 'waiting';
        const reused = previous?.state === 'up_to_date' && Number.isInteger(previous.check_id)
          && previous.check_id === next.check_id && previous.checked_at === next.checked_at;
        this.update(next, reused);
      } catch (e) { upManual = false; PX.fail(e); }
    },
    async start() {
      try {
        this.update(await PX.api.call('update_status'));
      } catch (e) { /* background update check failure stays silent on startup */ }
    },
  };
})();
