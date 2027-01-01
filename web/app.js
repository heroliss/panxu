/* App shell: navigation rail, routing, theme, elevation. */
(function () {
  'use strict';
  const { h } = PX;
  // 首页 gathers everything into one plan; the tools show one kind of thing in detail
  const NAV = [
    [null, [['home', '首页', 'home']]],
    ['空间与文件', [['junk', '垃圾清理', 'broom'], ['space', '空间分析', 'map'], ['mine', '我的文件', 'file'],
      ['large', '大文件', 'big'], ['dups', '重复文件', 'copy']]],
    ['系统管理', [['resources', '性能监控', 'pulse'], ['apps', '应用', 'apps'], ['startup', '开机与服务', 'power']]],
    ['记录与设置', [['history', '操作记录', 'history'], ['settings', '设置', 'gear']]],
  ];
  let current = null;
  let arrived = null;  // { id, at }: a page opened from a button elsewhere, lit up in the rail for a moment
  const ARRIVE_MS = 1800;

  PX.applyTheme = function (theme) {
    const dark = theme === 'dark' || (theme === 'system' && window.matchMedia('(prefers-color-scheme: dark)').matches);
    document.documentElement.dataset.theme = dark ? 'dark' : 'light';
  };
  window.matchMedia('(prefers-color-scheme: dark)').addEventListener('change', () => {
    if (PX.state.init) PX.applyTheme(PX.state.init.settings.theme);
  });

  PX.renderRail = function () {
    const rail = document.getElementById('rail');
    const focus = rail.contains(document.activeElement) ? document.activeElement.id : null;
    PX.clear(rail);
    rail.appendChild(h('button.find-tools', { id: 'find-tools', type: 'button', 'aria-keyshortcuts': 'Control+k',
      'aria-label': '查找工具与帮助', title: '查找工具与帮助 (Ctrl+K)', onclick: () => PX.guide.open() },
    PX.icon('search'), h('span', '工具与帮助'), h('kbd', 'Ctrl K')));
    for (const [section, entries] of NAV) {
      if (section) rail.appendChild(h('div.nav-section', section));
      for (const [id, label, icon] of entries) {
        const [badge, tip, kind] = id === 'dups' && PX.activeJob?.() === 'dup_continue'
          ? ['比对中', '正在继续比对，点击查看进度或暂停', '']
          : PX.navMark(id, (PX.state.nav || {})[id], PX.state.junkTotal);
        const since = arrived && arrived.id === id ? Date.now() - arrived.at : null;
        const lit = since !== null && since < ARRIVE_MS;
        // a re-render of the rail (a badge changed) continues the animation instead of restarting it
        rail.appendChild(h('button.nav-item' + (id === current ? '.active' : '') + (lit ? '.arrived' : ''), {
          type: 'button', id: 'nav-' + id, 'aria-current': id === current ? 'page' : null, 'aria-label': label,
          onclick: () => PX.go(id, { fromRail: true }),
          style: lit ? { '--arrive-delay': -since + 'ms' } : null, title: tip ? `${label} · ${tip}` : label,
        }, PX.icon(icon), h('span', label),
        badge === true ? h('em.nav-badge.checked', { 'aria-label': tip }, PX.icon('check'))
          : badge ? h('em.nav-badge' + (kind ? '.' + kind : ''), { 'aria-label': tip }, badge) : null));
      }
    }
    rail.appendChild(h('button.nav-item.advisor-btn', { type: 'button', id: 'nav-advisor', title: 'AI 顾问', 'aria-label': 'AI 顾问',
      onclick: () => PX.advisor.open() }, PX.icon('spark'), h('span', 'AI 顾问')));
    const init = PX.state.init || {};
    const foot = h('div.rail-foot');
    if (init.sandbox) {
      foot.appendChild(h('div.admin-ok', { title: '演练环境' }, PX.icon('shield'), h('span', '演练环境'), h('b.rail-short', { 'aria-hidden': 'true' }, '演练')));
    } else if (init.admin) {
      foot.appendChild(h('div.admin-ok', { title: '管理员模式' }, PX.icon('shield'), h('span', '管理员模式'), h('b.rail-short', { 'aria-hidden': 'true' }, '管理员')));
    } else {
      foot.appendChild(h('div.admin-basic', { title: '普通权限，部分系统目录需要管理员权限' }, PX.icon('shield'), h('span', '普通权限'), h('b.rail-short', { 'aria-hidden': 'true' }, '普通')));
      foot.appendChild(h('button.btn.small', { type: 'button', id: 'nav-elevate', title: '以管理员身份重启',
        'aria-label': '以管理员身份重启', onclick: PX.restartAsAdmin }, h('span', '以管理员身份重启'), h('b.rail-short', { 'aria-hidden': 'true' }, '提权')));
    }
    rail.appendChild(foot);
    if (focus) document.getElementById(focus)?.focus({ preventScroll: true });
  };

  // which tools have results, and one figure each (Backend.m_nav_summary): asked again whenever a job ends, a
  // check-up stage completes or the page changes, so the rail never claims more than the backend holds
  let navAsked = 0;
  PX.refreshNav = async function () {
    const mine = ++navAsked;
    try {
      const nav = await PX.api.call('nav_summary');
      if (mine !== navAsked) return;
      if (JSON.stringify(nav) === JSON.stringify(PX.state.nav || null)) return;
      PX.state.nav = nav;
      PX.renderRail();
    } catch (e) { /* the rail keeps what it showed */ }
  };

  PX.restartAsAdmin = async function () {
    if (PX.workBlocked()) return;
    const dups = PX.state.nav?.dups;
    const ok = await PX.confirm({
      title: '以管理员身份重启',
      body: h('div', '盘序将向 Windows 请求管理员权限。系统可能直接允许，也可能显示确认提示。已完成的检查结果、AI 结论和勾选会保留。重启后只补查系统垃圾和应用使用记录，新增项目由你勾选。',
        dups?.can_continue ? h('p', dups.split_managed && dups.pending === dups.internal
          ? `还有 ${PX.fmt.count(dups.pending)} 个候选仅在程序或工程内。重启后如需深入比对，需重新查找。`
          : `还有 ${PX.fmt.count(dups.pending)} 个候选文件待比对。重启后不能接着核对这份清单，建议先到「重复文件」继续比对。`) : null,
        PX.dupReferences?.count() ? h('p', '重启后将清除本次工程引用补查进度和报告。') : null),
      ok: '保留结果并重启',
    });
    if (!ok) return;
    const hold = PX.modal({ title: '正在交接体检结果', locked: true, actions: [],
      body: h('div', PX.progressBar(null), h('p', '正在准备新窗口。如果出现 Windows 权限提示，取消后可以回到当前窗口。')) });
    try {
      await PX.api.call('restart_as_admin', { page: PX.currentPage(), selection: PX.sel.export() });
    } catch (e) { PX.fail(e); }
    finally { hold.close(); }
  };

  // ---- where each page was scrolled to when the user left it: coming back lands there again, like a browser
  // tab. A page starts at the top when its content was replaced meanwhile (a new scan or check-up finished),
  // for 「查看」 on a finished job, and when its own entry in the rail is clicked while on it.
  const scrolled = {};
  let restoring = null;  // { top, stop } while a restored position waits for the page's data to load
  const USER_SCROLL = ['wheel', 'touchstart', 'keydown', 'mousedown'];

  function restoreScroll(main, root, top) {
    main.scrollTop = top;
    if (!top || main.scrollTop >= top - 1) return;
    // most pages draw first and fill in once their data has loaded: keep the place until it fits, the user
    // scrolls or clicks, or 3 seconds pass
    const observer = new ResizeObserver(() => {
      main.scrollTop = top;
      if (main.scrollTop >= top - 1) stop();
    });
    const timer = setTimeout(() => stop(), 3000);
    function stop() {
      observer.disconnect();
      clearTimeout(timer);
      for (const e of USER_SCROLL) main.removeEventListener(e, stop);
      if (restoring && restoring.stop === stop) restoring = null;
    }
    for (const e of USER_SCROLL) main.addEventListener(e, stop, { passive: true });
    observer.observe(root);
    restoring = { top, stop };
  }
  PX.forgetScroll = (id) => { delete scrolled[id]; };

  PX.go = function (id, opts) {
    const page = PX.pages[id];
    if (!page) return;
    opts = opts || {};
    const main = document.getElementById('main');
    if (current) scrolled[current] = restoring ? restoring.top : main.scrollTop;
    PX.pages[current]?.leave?.();
    if (restoring) restoring.stop();
    const top = opts.top || (opts.fromRail && id === current) ? 0 : scrolled[id] || 0;
    // light the entry up only when the page changes from somewhere other than the rail itself
    arrived = current && current !== id && !opts.fromRail ? { id, at: Date.now() } : null;
    current = id;
    PX.renderRail();
    PX.refreshNav();
    PX.clear(main);
    if (PX.state.init && PX.state.init.sandbox) main.appendChild(PX.sandbox.banner());
    if (PX.aiStatus) { main.appendChild(PX.aiStatus.banner()); PX.aiStatus.render(); }
    main.appendChild(h('div.work-status', { id: 'work-status', hidden: true }));
    if (PX.renderActivity) PX.renderActivity();
    const root = main.appendChild(h('div.page', { dataset: { page: id } }));
    main.scrollTop = 0;
    try {
      page.render(root, opts);
    } catch (e) {
      console.error(e);
      root.appendChild(PX.notice('页面出错：' + e.message));
    }
    restoreScroll(main, root, top);
  };
  PX.isCurrent = (id) => current === id;
  PX.currentPage = () => current;

  // ---- dragging across a row to copy its text (or double-clicking a word) ends in a click on the row, which
  // would expand it and redraw it, losing the selection: such a click is not a click
  let pressedAt = null;
  document.addEventListener('mousedown', (e) => { pressedAt = [e.clientX, e.clientY]; }, true);
  PX.endsSelection = function (e) {
    if (e.target && e.target.closest && e.target.closest('button, input, select, textarea, a, label, summary')) return false;
    const sel = window.getSelection();
    if (!sel || sel.isCollapsed || !sel.toString().trim()) return false;
    const moved = pressedAt && Math.hypot(e.clientX - pressedAt[0], e.clientY - pressedAt[1]) > 3;
    return moved || e.detail >= 2;
  };
  document.addEventListener('click', (e) => {
    if (PX.endsSelection(e)) { e.stopPropagation(); e.preventDefault(); }
  }, true);
  // Ctrl+F / Cmd+F focuses the active page's search input.
  document.addEventListener('keydown', (e) => {
    if ((e.ctrlKey || e.metaKey) && !e.altKey && !e.shiftKey && e.key.toLowerCase() === 'f') {
      if (document.querySelector('.backdrop') || document.body.classList.contains('drawer-open')) return;
      const box = document.querySelector('#main .search-box input[type="text"]');
      if (box) {
        e.preventDefault();
        box.focus();
        box.select();
      }
    }
  });

  // ---- a job that took a while has finished: a short message with what came out, 「查看」 when the user has
  // moved to another page meanwhile, and the taskbar button flashes when PanXu is not the active window.
  // [what to say, the page that shows it (null: where it was started)]
  const bytes = (n) => PX.fmt.bytes(n || 0);
  const DONE = {
    checkup: [(r) => {
      const impact = PX.planImpact((r.items || []).filter((it) => it.selected));
      return '体检完成' + (impact.directCount ? ` · 预计直接释放 ${PX.directEstimate(impact)}` : '，请查看结果');
    }, 'home'],
    plan_execute: [PX.completedImpact, 'home'],
    junk_scan: [() => '垃圾扫描完成', 'junk'],
    junk_clean: [(r) => PX.junkOutcome(r.rules, r.freed, r.cancelled).title + (r.freed ? ' · 清理统计 ' + bytes(r.freed) : ''), 'junk'],
    space_scan: [(r) => `空间分析完成：${PX.displayPath(r.root.path)} 共 ${bytes(r.root.size)}`, 'space'],
    ai_analyze: [(r) => `AI 分析完成：${r.suggestions.filter((s) => !s.expanded).length} 个文件夹有了建议`, 'space'],
    insights_scan: [(r) => (r.findings.length ? `我的文件整理完成：${r.findings.length} 类文件值得看看` : '我的文件整理完成：没有发现需要注意的文件'), 'mine'],
    ai_review_files: [(r) => `AI 看完了 ${Object.keys(r.files || {}).length} 个文件，结论写在每个文件下面`, 'mine'],
    large_ai_review: [(r) => `AI 看完了 ${Object.keys(r.files || {}).length} 个大文件，结论写在每个文件下面`, 'large'],
    dup_ai_review: [(r) => `AI 看完了 ${Object.keys(r.copies || {}).length} 个副本，建议写在每个副本下面`, 'dups'],
    dup_continue: [(r) => PX.duplicateOutcome(r, true), 'dups'],
    dup_scan: [(r) => PX.duplicateOutcome(r), 'dups'],
    dup_recover: [(r) => PX.duplicateOutcome(r), 'dups'],
    app_residues_scan: [(r) => `软件残留检查完成：发现 ${(r.items || []).length} 项`, 'apps'],
    ai_explain: [() => 'AI 解释完成，结论写在每一项下面', null],
    apps_measure_all: [(r) => `${Object.keys(r || {}).length} 个程序的大小算好了`, 'apps'],
  };
  // jobs whose result replaces what these pages show: an old scroll position means nothing there any more
  const REPLACES = { checkup: ['home', 'junk', 'space', 'large', 'mine', 'dups', 'apps', 'startup'], junk_scan: ['junk'],
    space_scan: ['space', 'large'], insights_scan: ['mine'], dup_scan: ['dups'], dup_recover: ['dups'], dup_continue: ['dups'], app_residues_scan: ['apps'] };
  PX.jobDone = function (method, result, ms, startedOn) {
    for (const id of REPLACES[method] || []) if (!PX.isCurrent(id)) PX.forgetScroll(id);
    const done = DONE[method];
    if (!done) return;
    const page = done[1] || startedOn;
    if (ms < 4000) return;  // quick ones are visibly done where the user is
    let text;
    try { text = done[0](result || {}); } catch (e) { text = '已完成'; }
    const issue = method === 'junk_clean' ? PX.junkOutcome(result?.rules, result?.freed).errors
      : method === 'plan_execute' && result?.failures?.length;
    PX.toast(text, !!issue, page && !PX.isCurrent(page) ? { label: '查看', onClick: () => PX.go(page, { top: true }) } : null);
    if (!document.hasFocus()) PX.api.call('flash_window').catch(() => {});
  };

  // ---- 「请先关闭 …」: the block is decided at scan time, so check the running programs again (cheap,
  // no rescan) when the user comes back to the window, every few seconds while something waits, or on
  // 「我已关闭」 -- and unlock what was closed
  let checking = false;
  // browsers that keep running with every window closed, and how to make them really quit
  const BACKGROUND = {
    'chrome.exe': ['Chrome', '扩展会让 Chrome 在关掉所有窗口后继续在后台运行。在屏幕右下角的托盘里右键 Chrome 图标，选「退出」。',
      '以后不想让它常驻：Chrome 设置 > 系统，关掉「关闭 Google Chrome 后继续运行后台应用」。'],
    'msedge.exe': ['Edge', '「启动增强」和后台扩展会让 Edge 在关掉所有窗口后继续运行。在托盘里右键 Edge 图标选「退出」（如果有），或者在任务管理器里结束 Microsoft Edge。',
      '以后不想让它常驻：Edge 设置 > 系统和性能，关掉「启动增强」和「关闭 Microsoft Edge 后继续运行后台扩展和应用」。'],
  };
  function stillRunning(names) {
    const known = names.filter((n) => BACKGROUND[n.toLowerCase()]);
    if (!known.length) {
      PX.toast(`还在运行：${names.join('、')}。有些程序关掉窗口后仍在后台或托盘里，请从托盘图标退出，或在任务管理器中结束。`, true);
      return;
    }
    const others = names.filter((n) => !BACKGROUND[n.toLowerCase()]);
    PX.modal({ title: '程序还在后台运行', body: h('div',
      known.map((n) => { const [name, now, later] = BACKGROUND[n.toLowerCase()];
        return h('div', { style: { marginBottom: '12px' } }, h('b', name), h('div', now), h('div.small.muted', later)); }),
      others.length ? h('div.small.muted', `还在运行的其他程序：${others.join('、')}。可以从托盘图标退出，或在任务管理器中结束。`) : null,
      h('div.small.muted', '退出后回到盘序，会自动重新检查。')),
    actions: [{ label: '知道了', kind: 'primary' }] });
  }
  const waiting = () => (PX.isCurrent('junk') && PX.junk.waitingForPrograms()) || (PX.isCurrent('home') && PX.home.waitingForPrograms());
  PX.recheckRunning = async function (byUser) {
    if (checking) return;
    checking = true;
    try {
      const r = await PX.api.call('running_check');
      const junkReleased = PX.junk.applyRunning(r.running);
      const homeReleased = await PX.home.applyRunning(r.plan_changed);
      const released = PX.isCurrent('home') ? homeReleased : junkReleased;
      if (byUser) {
        const still = [...new Set(Object.values(r.running).flat())];
        if (still.length) stillRunning(still);
        else PX.toast('已重新检查，可以自行勾选了');
      } else if (released) PX.toast(`${released} 项已解除占用，可自行勾选。没有新增已选项。`);
    } catch (e) { if (byUser) PX.fail(e); }
    checking = false;
  };
  PX.closedButton = () => h('button.btn.quiet.small', { type: 'button', title: '关掉程序后点这里重新检查',
    onclick: (e) => { e.stopPropagation(); PX.recheckRunning(true); } }, '我已关闭');
  window.addEventListener('focus', () => { if (waiting()) PX.recheckRunning(); });
  document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'visible' && waiting()) PX.recheckRunning(); });
  setInterval(() => { if (document.visibilityState === 'visible' && waiting()) PX.recheckRunning(); }, 4000);

  // ---- 演练环境: a fixed banner, the simulated Recycle Bin and rebuilding the simulation
  let bannerEl = null;
  PX.sandbox = {
    banner() {
      const sb = PX.state.init.sandbox;
      bannerEl = h('div.sandbox-banner', PX.icon('shield'),
        h('div.grow', h('b', '演练环境'), ' · 仅操作模拟数据，保存在 ', h('span.mono-path', sb.root)),
        h('button.btn.small', { type: 'button', onclick: PX.sandbox.showBin }, `演练回收站（${sb.recycle_count}）`),
        h('button.btn.small', { type: 'button', onclick: PX.sandbox.reset }, '重建演练环境'));
      return bannerEl;
    },
    async refresh() {
      try { PX.state.init.sandbox = (await PX.api.call('init')).sandbox; } catch (e) { return; }
      if (bannerEl && bannerEl.parentNode) bannerEl.replaceWith(PX.sandbox.banner());
    },
    async showBin() {
      let rows;
      try { rows = await PX.api.call('sandbox_recycle_list'); } catch (e) { PX.fail(e); return; }
      const list = h('div.confirm-list', { style: { maxHeight: '420px' } });
      const fill = () => {
        PX.clear(list);
        if (!rows.length) list.appendChild(h('div.row.muted', '演练回收站是空的'));
        for (const r of rows) {
          list.appendChild(h('div.row', { style: { gridTemplateColumns: 'minmax(0,1fr) auto auto' } },
            h('div.cell-main', h('div.name', r.name), h('div.sub', PX.displayPath(r.original))), h('span.num.small', PX.fmt.bytes(r.size)),
            h('button.btn.small', { type: 'button', onclick: async () => {
              try { await PX.api.call('sandbox_restore', { item_id: r.id }); rows = rows.filter((x) => x !== r); fill(); PX.sandbox.refresh(); PX.toast('已还原：' + r.name); } catch (e) { PX.fail(e); }
            } }, '还原')));
        }
      };
      fill();
      PX.modal({ title: '演练回收站', wide: true, body: h('div', h('div.small.muted', '在演练环境里「移到回收站」的文件都在这里，可以还原到原位置。'), list),
        actions: [{ label: '在资源管理器中打开', onClick: () => { PX.api.call('open_system_page', { page: 'recyclebin' }).catch(PX.fail); return false; } },
          { label: '关闭', kind: 'primary' }] });
    },
    async reset() {
      const ok = await PX.confirm({ title: '重建演练环境', ok: '重建', body: h('div',
        '这会删除演练用的 C 盘、D 盘及演练回收站中的所有文件，再生成一组轻量样例。请先移出自行放入的资料。演练设置和操作记录会保留。') });
      if (!ok) return;
      try {
        PX.state.init.sandbox = await PX.api.call('sandbox_reset');
        PX.state.init.drives = await PX.api.call('drives');
        PX.toast('演练环境已重建');
        location.reload();
      } catch (e) { PX.fail(e); }
    },
  };
  PX.refresh = function (id) { if (current === id) PX.go(id); };

  function launchFailed(error, retry) {
    const launch = document.getElementById('launch');
    if (!launch) { PX.fail(error); return; }
    launch.classList.add('failed');
    document.getElementById('launch-status').textContent = retry ? '暂时连不上盘序' : '工作台未能打开';
    document.getElementById('launch-detail').textContent = error?.message || '请稍后重试。';
    const button = document.getElementById('launch-retry');
    button.hidden = !retry;
    if (retry) {
      button.onclick = () => {
        button.hidden = true;
        launch.classList.remove('failed');
        document.getElementById('launch-status').textContent = '正在重新连接…';
        boot();
      };
    }
  }
  async function start() {
    try {
      PX.state.init = await PX.api.call('init');
    } catch (e) {
      launchFailed(e, true);
      return;
    }
    PX.applyTheme(PX.state.init.settings.theme);
    const resume = PX.state.init.resume;
    if (resume?.restored) {
      try {
        const plan = await PX.api.call('plan');
        if (plan) PX.home.adopt(plan);
      } catch (e) { /* a tool-only session has no home plan */ }
      PX.sel.restore(resume.selection);
      PX.junk.state.touched = true;
      if (PX.home.state.plan) PX.junk.syncRail(PX.home.state.plan);
      else await PX.junk.reload();
    }
    await PX.startActivity();
    const startPage = PX.state.init.open_page;
    if (resume?.restored && PX.pages[resume.page]) PX.go(resume.page);
    else if (['options', 'advice'].includes(startPage)) PX.go('resources', { section: startPage });
    else PX.go(['resources', 'settings'].includes(startPage) ? startPage : 'home');
    document.getElementById('launch')?.remove();
    PX.aiStatus?.start();
    PX.updater?.start();
    if (resume) PX.toast(resume.message, !resume.restored);
    if (resume?.refresh_pending) {
      PX.api.run('admin_refresh', {}).then(async (plan) => {
        await PX.junk.reload({ elevated: true });
        if (plan) {
          PX.home.adopt(plan);
          PX.junk.syncRail(plan);
        }
        PX.refresh(PX.currentPage());
        PX.toast('管理员项目已补查。新增或范围变化的项目需要重新勾选。');
      }).catch(PX.fail);
    }
  }
  function boot() { start().catch((err) => launchFailed(err, false)); }
  document.addEventListener('DOMContentLoaded', boot, { once: true });
})();
