/* One visible activity across pages; completed check-up stages publish existing results, never rescan. */
(function () {
  'use strict';
  const { h } = PX;
  const LABELS = {
    admin_refresh: ['补查管理员项目', 'home', '正在补查管理员项目…'],
    checkup: ['一键体检', 'home', '正在体检…'],
    junk_scan: ['扫描垃圾文件', 'junk', '正在扫描垃圾文件…'],
    junk_clean: ['清理垃圾文件', 'junk', '正在清理垃圾文件…'],
    space_scan: ['分析磁盘空间', 'space', '正在分析磁盘空间…'],
    insights_scan: ['整理我的文件', 'mine', '正在整理我的文件…'],
    dup_continue: ['继续比对候选文件', 'dups', '正在继续比对…'],
    dup_references: ['补查工程引用', 'dups', '正在补查工程引用…'],
    chatgpt_login: ['登录 ChatGPT', 'settings', '等待浏览器授权…'],
    chatgpt_logout: ['退出 ChatGPT', 'settings', '正在退出…'],
    ai_sample_review: ['试用示例复核', 'settings', '正在复核虚构示例…'],
    update_download: ['下载更新', 'settings', '正在下载更新…'],
    ai_ask: ['AI 顾问', null, '正在等待回答…'],
    dup_scan: ['查找重复文件', 'dups', '正在查找重复文件…'],
    app_residues_scan: ['查找软件残留', 'apps', '正在查找软件残留…'],
    ai_analyze: ['AI 分析目录', 'space', 'AI 正在分析目录…'],
    ai_review: ['AI 复核文件', 'mine', 'AI 正在复核文件…'],
    ai_review_files: ['AI 复核文件', 'mine', 'AI 正在复核文件…'],
    large_ai_review: ['AI 复核大文件', 'large', 'AI 正在复核大文件…'],
    dup_ai_review: ['AI 复核副本', 'dups', 'AI 正在复核副本…'],
    ai_explain: ['AI 分析', null, 'AI 正在分析…'],
    apps_measure: ['统计应用占用', 'apps', '正在统计应用占用…'],
    apps_measure_all: ['统计应用占用', 'apps', '正在统计应用占用…'],
    app_leftovers: ['查找卸载残留', 'apps', '正在查找卸载残留…'],
    delete: ['处理文件', null, '正在处理文件…'],
    review_folders: ['核对文件夹', null, '正在核对文件夹…'],
    delete_paths: ['处理文件', null, '正在处理文件…'],
    dup_delete: ['清理重复副本', 'dups', '正在清理重复副本…'],
    insights_delete: ['移到回收站', 'mine', '正在移到回收站…'],
    plan_execute: ['执行清理方案', 'home', '正在执行清理方案…'],
    resource_tidy: ['整理空闲应用内存', 'resources', '正在复查并整理内存…'],
  };
  const MODAL_JOBS = new Set(['review_folders', 'delete', 'delete_paths', 'dup_delete', 'insights_delete', 'app_leftovers',
    'chatgpt_login', 'chatgpt_logout', 'ai_sample_review', 'update_download']);
  const PAGES = { admin_refresh: ['home', 'junk', 'apps', 'startup'], checkup: ['home', 'junk', 'space', 'large', 'mine', 'dups', 'apps', 'startup'],
    junk_scan: ['junk'], space_scan: ['space', 'large'], insights_scan: ['mine'], dup_scan: ['dups', 'home'], dup_continue: ['dups', 'home'],
    dup_references: ['dups', 'home'], app_residues_scan: ['apps'], ai_analyze: ['space'], ai_review: ['mine', 'large'], ai_review_files: ['mine'], large_ai_review: ['large'],
    dup_ai_review: ['dups'], ai_explain: ['startup', 'apps'], apps_measure: ['apps'], apps_measure_all: ['apps'],
    junk_clean: ['home', 'junk', 'large'], plan_execute: ['home', 'junk', 'space', 'large', 'mine', 'dups', 'apps', 'startup'],
    delete: ['home', 'space', 'large', 'mine', 'dups', 'apps'] };
  const finished = new Set();
  const jobOrigin = {};
  let job = null, win = {}, statusButton, maxButton, closeButton, controls, polling = false;
  let lastExit = '', exitDialog = null;
  const label = (j) => LABELS[j.kind]?.[0] || '检查';
  const ownerPage = (j) => (j ? j.originPage || jobOrigin[j.id] || LABELS[j.kind]?.[1] || null : null);
  const runningText = (j) => {
    const s = j.progress?.stage_label;
    if (s) return (/^AI\b/i.test(s) ? s.replace(/^AI\s*/, 'AI 正在') : '正在' + s) + '…';
    return LABELS[j.kind]?.[2] || `正在${label(j)}…`;
  };
  const view = (j) => {
    if (j.kind === 'dup_references' && PX.dupReferences?.showProgress()) return;
    const target = ownerPage(j) || 'home';
    if (j.kind === 'ai_analyze' && PX.space?.state) PX.space.state.view = 'ai';
    PX.go(target);
  };

  PX.activeJob = () => job?.kind;
  PX.resultLocked = () => job?.kind === 'checkup' || PX.home?.state.status === 'running';
  PX.workBlocked = () => {
    const active = job || (PX.home?.state.status === 'running' ? { kind: 'checkup' } : null);
    if (!active) return false;
    PX.toast(active.kind === 'checkup' ? '正在一键体检，本页会复用已完成的结果。范围不同的检查请等体检结束后再开始。'
      : `${label(active)}正在进行，完成后可开始另一项检查。`, false, { label: '查看进度', onClick: () => view(active) });
    return true;
  };
  PX.trackJob = (next) => {
    if (next.kind === 'ai_ask' || finished.has(next.id)) return;
    if (next.originPage) jobOrigin[next.id] = next.originPage;
    else if (jobOrigin[next.id]) next.originPage = jobOrigin[next.id];
    const prior = job;
    if (prior?.id === next.id && ((prior.progress?.step || 0) > (next.progress?.step || 0)
        || (prior.progress?.completed || []).length > (next.progress?.completed || []).length
        || (prior.progress?.preview?.seq || 0) > (next.progress?.preview?.seq || 0))) return;
    job = next;
    PX.scanFeed?.track(next);
    PX.renderActivity();
    if (prior?.id !== next.id && next.kind === 'dup_continue') PX.renderRail?.();
    // a check-up stage just published its results: the rail marks that tool
    if (prior?.id !== next.id || (prior.progress?.completed || []).length !== (next.progress?.completed || []).length) PX.refreshNav?.();
    if (next.kind === 'checkup') {
      const page = PX.currentPage?.();
      if (page && page !== 'home' && (next.progress?.completed || []).includes(page)
        && (prior?.id !== next.id || !(prior.progress?.completed || []).includes(page))) PX.refresh(page);
    }
  };
  PX.finishJob = (done, fromCaller) => {
    // An activity snapshot can predate a new task. A fresh job query wins.
    if (done.status === 'running' || done.kind === 'ai_ask' || finished.has(done.id)) return;
    finished.add(done.id);
    PX.scanFeed?.finish(done.id);
    if (finished.size > 256) finished.delete(finished.values().next().value);
    const origin = done.originPage || jobOrigin[done.id] || null;
    delete jobOrigin[done.id];
    if (job?.id === done.id) job = null;
    if (done.kind === 'dup_continue') PX.renderRail?.();
    if (done.kind === 'checkup' && done.status === 'done' && done.result) PX.home.adopt(done.result);
    PX.renderActivity();
    PX.refreshNav?.();
    const page = PX.currentPage?.();
    // When the user stayed on the initiating page and its own await PX.api.run(...) handled the redraw, skip a redundant PX.go(page) flash.
    if (fromCaller && origin && page === origin && done.kind !== 'admin_refresh') return;
    if ((PAGES[done.kind] || []).includes(page)) PX.refresh(page);
  };
  PX.renderActivity = () => {
    if (statusButton) {
      statusButton.hidden = !job;
      statusButton.textContent = job ? runningText(job) : '';
      statusButton.title = job ? `${label(job)}，点击查看进度` : '';
    }
    const el = document.getElementById('work-status');
    if (!el) return;
    const page = PX.currentPage?.();
    const owner = ownerPage(job);
    const onOwner = !!owner && page === owner && job.kind !== 'admin_refresh'
      && !(job.kind === 'ai_analyze' && PX.space?.state?.view && PX.space.state.view !== 'ai');
    const reviewing = job?.kind === 'dup_references';
    el.hidden = !job || MODAL_JOBS.has(job.kind) || (onOwner && !reviewing);
    if (el.hidden) return;
    if (reviewing) {
      const p = job.progress || {};
      const text = p.total ? `${p.large_only ? '较大文本' : '普通文本'} · 已遍历 ${p.done || 0} / ${p.total} 个位置`
        + ` · 本次查阅 ${PX.fmt.count(p.searched)} 个文件（${PX.fmt.bytes(p.bytes || 0)}）` : '正在核对所选位置，可继续浏览已有结果。';
      if (el.dataset.activity !== job.id || !el.querySelector('p')) {
        el.dataset.activity = job.id;
        PX.clear(el).append(h('div.grow', h('b', '正在补查工程引用'), h('p', text)),
          h('button.btn.small', { type: 'button', onclick: () => job?.kind === 'dup_references' && view(job) }, '查看进度与暂停'));
      } else el.querySelector('p').textContent = text;
      return;
    }
    const key = [job.id, job.progress?.stage, (job.progress?.completed || []).join(','), page].join('|');
    if (el.dataset.activity === key) return;
    el.dataset.activity = key;
    const ready = (job.progress?.completed || []).includes(page);
    const text = job.kind === 'checkup' ? (ready ? '本页已显示本轮结果，体检结束后可勾选和处理。'
      : '本页暂时只读，可能显示上次结果。当前阶段完成后会自动更新。')
      : '可继续查看已有结果。另一项检查或清理请等当前操作完成后再开始。';
    PX.clear(el).append(h('div.grow', h('b', `${label(job)}正在进行${job.progress?.stage_label ? ' · ' + job.progress.stage_label : ''}`),
      h('p', text)), ...(page === owner ? [] : [h('button.btn.small', { type: 'button', onclick: () => view(job) }, '查看进度')]));
  };

  async function windowAction(action) {
    try {
      updateWindow(await PX.api.call('window_action', { action }));
      if (action === 'close' || action === 'quit') offerExit((await PX.api.call('activity')).exit_request);
    } catch (e) { PX.fail(e); }
  }
  PX.exitInfo = (items) => {
    const types = new Set(items.map((x) => x.kind));
    const changes = items.some((j) => ['delete', 'junk_clean', 'plan_execute'].includes(j.kind));
    const messages = [];
    if (!items.length) messages.push('盘序正在完成当前操作。请稍后再退出。');
    if (changes) {
      const done = items.reduce((n, j) => n + (['delete', 'junk_clean', 'plan_execute'].includes(j.kind) ? j.done || 0 : 0), 0);
      messages.push((done ? `已处理 ${done} 项。` : '') + '停止后会先处理完当前步骤并写入操作记录。已删除、移入回收站或更改的项目不会自动恢复。');
    }
    else if (types.has('chatgpt_login')) messages.push('停止后不再等待浏览器授权。回到盘序后可以重新登录。');
    else if (types.has('chatgpt_logout')) messages.push('请等本机凭证处理完毕。关闭窗口不会跳过正在进行的退出操作。');
    else if (types.has('update_download')) messages.push('退出会取消未完成的下载。已安装的版本不会改变。');
    else if (items.some((j) => !j.kind.includes('ai_'))) messages.push('现在退出会丢失这次检查的进度和窗口中的结果。下次打开需要重新检查。');
    const init = PX.state?.init;
    const provider = init?.presets?.find((p) => p.id === init.settings?.ai?.preset);
    if (!init?.sandbox && !provider?.local && items.some((j) => j.kind.includes('ai_') || j.reviewing)) {
      messages.push('已经发出的模型请求仍可能计入用量。');
    }
    if (items.length && !messages.length) messages.push('停止后，本轮未返回的回答将不会显示。');
    return { changes, messages, tasks: [...new Set(items.map(label))].join('、') || '当前操作' };
  };

  function offerExit(request) {
    if (exitDialog && exitDialog.ticket !== request?.ticket) exitDialog.expire();
    if (!request || lastExit === request.ticket) return;
    lastExit = request.ticket;
    const { changes, messages, tasks } = PX.exitInfo(request.jobs);
    const state = h('p.small.muted', { role: 'status' },
      request.tray ? '收起到托盘后任务会继续。点击任务栏右侧的盘序图标即可返回。' : '留在盘序可以继续查看进度。');
    let replied = false;
    async function answer(choice) {
      if (choice === 'stop') state.textContent = '正在等待任务安全停止，请稍候…';
      replied = true;
      try {
        const response = await PX.api.call('window_exit', { ticket: request.ticket, choice });
        if (response?.state === 'waiting') {
          PX.modal({ title: '已保留窗口', body: h('p', '当前步骤还没有结束。已请求停止，盘序会继续等待，避免中断文件处理或记录。任务结束后请再退出。'),
            actions: [{ label: '查看进度', kind: 'primary' }] });
        }
      } catch (e) {
        lastExit = '';
        PX.fail(e);
      }
    }
    const dialog = PX.modal({ title: request.jobs.length ? '任务还在进行，要退出盘序吗？' : '请等当前操作结束',
      body: h('div.exit-review', h('div.exit-activity', PX.icon(changes ? 'shield' : 'info'), h('b', tasks)),
        messages.map((text) => h('p', text)), state),
      actions: [{ label: '留在盘序', kind: 'primary', onClick: () => answer('stay') },
        ...(request.tray ? [{ label: '收起到托盘', onClick: () => answer('tray') }] : []),
        ...(request.jobs.length ? [{ label: '停止并退出', kind: 'exit-stop', onClick: () => answer('stop') }] : [])],
      onClose: () => {
        if (exitDialog?.ticket === request.ticket) exitDialog = null;
        if (!replied) answer('stay');
      } });
    exitDialog = { ticket: request.ticket, expire() {
      if (replied) return;
      replied = true;
      dialog.close();
      PX.toast('任务状态已变化，已保留窗口供你查看。');
    } };
  }

  PX.trayAvailable = () => !!win.tray;
  PX.quitApp = () => windowAction('quit');
  let notifiedFailure = false;
  // A hidden window can be shed only on simple, reconstructible surfaces.
  // Backend jobs, grants and unsaved results have independent guards.
  PX.disposableWindow = () => {
    const page = PX.currentPage?.();
    if (!['home', 'resources', 'settings'].includes(page) || job || PX.advisor?.hasWork?.()
        || document.querySelector('.backdrop, .drawer-open, [aria-modal="true"]')) return false;
    if (page === 'settings' && !PX.pages.settings.disposable?.()) return false;
    if (page === 'resources' && !PX.resources.disposable?.()) return false;
    return !PX.home?.state?.plan && !PX.home?.state?.report &&
      !['rules', 'paths', 'items'].some(k => PX.sel?.[k]?.size);
  };
  function updateWindow(state) {
    win = state || {};
    if (!controls) return;
    controls.hidden = !win.available || !win.custom;
    document.body.classList.toggle('native-controls', !controls.hidden);
    if (win.tray_failed && !notifiedFailure) {
      notifiedFailure = true;
      PX.toast('系统托盘暂不可用，已保留任务栏窗口。可在设置中退出盘序。', true);
    }
    const action = win.tray && PX.state.init.settings.close_to_tray ? '关闭窗口并收起到托盘' : '退出盘序';
    closeButton.title = action;
    closeButton.setAttribute('aria-label', action);
    for (const id of ['minimize-to-tray', 'close-to-tray']) {
      const option = document.getElementById(id);
      if (option) option.disabled = !win.tray;
    }
    const title = win.maximized ? '还原窗口' : '最大化';
    if (maxButton.title !== title) {
      maxButton.title = title;
      maxButton.setAttribute('aria-label', title);
      maxButton.innerHTML = win.maximized
        ? '<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M5 5V2h9v9h-3"/><path d="M2 5h9v9H2z"/></svg>'
        : '<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M2 2h12v12H2z"/></svg>';
    }
  }
  PX.startActivity = async () => {
    const bar = PX.clear(document.getElementById('appbar'));
    let lastPress = null;
    const drag = { onmousedown: (e) => {
      if (e.button !== 0 || !win.available || !win.custom) return;
      // Moving a native WebView between presses can reset Chromium's click count.
      const repeated = lastPress && e.timeStamp - lastPress.time < 500
        && Math.abs(e.screenX - lastPress.x) < 5 && Math.abs(e.screenY - lastPress.y) < 5;
      lastPress = { time: e.timeStamp, x: e.screenX, y: e.screenY };
      if (e.detail !== 2 && !repeated) return;
      lastPress = null;
      e.preventDefault(); e.stopPropagation(); windowAction('toggle_maximize');
    } };
    bar.appendChild(h('div.appbar-brand.pywebview-drag-region', drag, PX.icon('mark'), h('b', '盘序')));
    const version = bar.appendChild(h('button.appbar-version', { type: 'button', title: '关于与更新',
      onclick: () => PX.go('settings', { section: 'about' }) }, 'v' + PX.state.init.version));
    bar.appendChild(h('div.appbar-drag.pywebview-drag-region', drag));
    PX.updater?.mount(bar, version);
    PX.aiStatus?.mount(bar);
    statusButton = bar.appendChild(h('button.appbar-activity', { type: 'button', hidden: true, onclick: () => job && view(job) }));
    controls = bar.appendChild(h('div.window-controls', { hidden: true }));
    const button = (name, action, svg, cls = '') => {
      const el = controls.appendChild(h('button' + cls, { type: 'button', title: name,
        'aria-label': name, onclick: () => windowAction(action) }));
      el.innerHTML = `<svg viewBox="0 0 16 16" aria-hidden="true">${svg}</svg>`;
      return el;
    };
    button('最小化', 'minimize', '<path d="M2 8h12"/>');
    maxButton = button('最大化', 'toggle_maximize', '<path d="M2 2h12v12H2z"/>');
    closeButton = button('关闭窗口', 'close', '<path d="m3 3 10 10M13 3 3 13"/>', '.window-close');
    async function poll() {
      if (polling) return;
      polling = true;
      try {
        const result = await PX.api.call('activity');
        updateWindow(result.window);
        offerExit(result.exit_request);
        PX.resources?.onMeter(result.meter);
        PX.updater?.update(result.update);
        PX.aiStatus?.update(result.ai_health);
        const active = result.jobs?.[0];
        if (active) PX.trackJob(active);
        else if (job) PX.finishJob(await PX.api.call('job', { job_id: job.id }));
        if (win.idle_ticket && !active && !result.exit_request && PX.currentPage()) {
          await PX.api.call('window_idle', { ticket: win.idle_ticket, page: PX.currentPage(),
            disposable: PX.disposableWindow() });
        }
      } catch (e) { /* retain the last status through a transient bridge failure */ }
      finally { polling = false; }
    }
    await poll();
    setInterval(poll, 1000);
  };
})();
