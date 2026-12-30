/* 首页: system drive, 一键体检, and the cleanup plan (放心清理 / 建议你看看 / 仅供了解).

   The plan gathers what the tool pages find; ticks are shared with those pages (PX.sel), so ticking
   a junk rule here or in 垃圾清理 is the same tick. */
(function () {
  'use strict';
  const { h, fmt } = PX;
  // whose judgment an item is, when it is one: [tag, colour, tooltip]. A rule, a file of yours or a duplicate needs
  // no tag: its category already says so
  const SOURCE = { ai: ['AI 判断', 'info', 'AI 模型看过这个文件夹的摘要后给出的建议'],
    heuristic: ['盘序推断', 'warn', '没有规则认得它，盘序按线索推断（找不到对应的程序、很久没有改动等）'] };
  // what a row is, as an icon in front of its title, when it is not a file or folder with an icon of its own
  const KIND_ICON = { rule: 'broom', startup: 'power', service: 'gear', app: 'apps' };
  const GROUP = {
    safe: ['g-safe', '符合本次体检的勾选门槛，可自行勾选或取消。', '建议清理'],
    review: ['g-review', '有些文件可能仍在使用，先看原因和位置。', '需要判断'],
    info: ['g-info', '这里显示实际占用，不计入预计释放。', '占用说明'],
  };
  // where each category is handled in detail
  const CAT_PAGE = { 垃圾文件: ['junk', '垃圾清理'], 应用数据: ['space', '空间分析'], 其他目录: ['space', '空间分析'],
    其他临时目录: ['space', '空间分析'], 重复文件: ['dups', '重复文件'], 开机启动: ['startup', '开机与服务'],
    软件残留: ['residues', '应用·软件残留'], 旧版本数据: ['residues', '应用·软件残留'],
    可以卸载的程序: ['apps', '应用'], 服务: ['services', '开机与服务·服务'] };
  // inside each category of the plan (the categories keep their place)
  const PLAN_SORT = {
    score: { label: '建议清理度', kind: 'num', get: (it) => it.score },
    size: { label: '大小', kind: 'num', get: (it) => it.size || null },
    title: { label: '名称', kind: 'text', get: (it) => it.title },
    path: { label: '位置', kind: 'text', get: (it) => {
      const p = (it.paths && it.paths[0]) || it.location || (it.locations || [])[0];
      return p ? PX.displayPath(p) : null;
    } },
  };
  const openTool = (page) => page === 'residues' ? PX.apps.open('residues') : page === 'apps' ? PX.apps.open()
    : page === 'startup' || page === 'services' ? PX.startup.open(page) : PX.go(page);
  const THRESHOLDS = [9, 8, 7, 6, 5].map((t) => [t, `≥ ${t} 分`]);
  const state = { status: 'idle', plan: null, planId: null, open: new Set(), progress: {}, report: null, jobId: null,
    withMine: false, picked: null, run: { started: Date.now(), stage: null, stageAt: Date.now(), shown: 0, left: null },
    executing: null, stopping: false, entering: null, savingOption: null, activeOptions: null, optionsOpen: new Set(),
    filter: 'all', confirming: false,
    sort: { key: 'score', dir: 'desc' } };
  let root = null;
  const planSearch = PX.makeSearch('搜索名称、程序或路径', () => draw(true));
  const matchPlanItem = (it, q) => {
    if (!q) return true;
    const hay = [it.title, it.category, it.why, it.what, it.advice, it.location, ...(it.paths || []), PX.appsText(it.apps)]
      .filter(Boolean).join(' ').toLowerCase();
    return hay.includes(q);
  };

  const items = () => (state.plan ? state.plan.items : []);
  // a program is uninstalled by its own uninstaller, one at a time: it has a button, not a tick
  const selectable = (it) => it.status === 'pending' && it.action !== 'none' && it.action !== 'uninstall' && !it.blocked;
  const isSel = (it) => selectable(it) && PX.sel.has(it);
  function setSel(it, on) {
    PX.sel.set(it, on);
    if (it.kind === 'rule' && PX.junk) {
      PX.junk.state.touched = true;  // 垃圾清理 keeps this choice
      PX.junk.syncRail?.(state.plan);
    }
  }
  function selectedItems() { return items().filter(isSel); }
  function selectedSize() { return selectedItems().reduce((s, it) => s + (it.size || 0), 0); }
  const catAnchor = (group, name) => 'cat-' + group + '-' + name;

  function adopt(plan) {
    // a new check-up resets the ticks to what it suggests; the same plan only refreshes statuses
    if (plan.id !== state.planId) {
      if (plan.coverage?.duplicates && !plan.coverage.duplicates.superseded) PX.dupReferences?.clear();
      PX.sel.rules.clear(); PX.sel.paths.clear(); PX.sel.items.clear();
      for (const it of plan.items) if (it.selected && selectable(it)) PX.sel.set(it, true);
      if (PX.junk) PX.junk.state.touched = true;
      PX.junk?.syncRail(plan);
      state.planId = plan.id;
      state.open = new Set();
      state.optionsOpen.delete('next');
      state.filter = 'all';
      state.withMine = false;
      state.picked = null;
      planSearch.query = '';
    }
    state.plan = plan;
    state.status = 'done';
  }

  async function loadExisting() {
    try {
      const plan = await PX.api.call('plan');
      if (plan && state.status !== 'running' && state.status !== 'executing') adopt(plan);
    } catch (e) { /* no plan yet */ }
    draw(true);
  }
  // something in the plan was handled elsewhere (a program uninstalled from its row): take the current statuses
  async function reload() {
    if (!state.plan || state.status === 'running' || state.status === 'executing') return;
    try {
      const plan = await PX.api.call('plan');
      if (plan && plan.id === state.planId) state.plan = plan;
    } catch (e) { return; }
    draw(true);
  }

  async function checkup(localOnly = false) {
    if (state.status === 'running' || state.status === 'executing' || state.savingOption) return;
    if (PX.workBlocked()) return;
    const dups = PX.state.nav?.dups;
    if (dups?.can_continue && PX.state.init.settings.checkup.duplicates !== false) {
      const ok = await PX.confirm({ title: '重新体检会替换查重结果', ok: '开始新体检',
        body: h('div', dups.split_managed && dups.pending === dups.internal
          ? `程序或工程内还有 ${fmt.count(dups.pending)} 个候选可按需比对。`
          : `还有 ${fmt.count(dups.pending)} 个候选文件待比对。`, '需要保留这份清单时，请取消并到「重复文件」继续比对。') });
      if (!ok || PX.workBlocked()) return;
    }
    // Keep previous picks away from stage snapshots. A fresh plan creates its own
    // suggestions, while a failed or cancelled run resumes the previous selection.
    const previousPicks = PX.sel.export();
    PX.sel.restore({});
    state.status = 'running';
    const aiReady = PX.checkupAIReady(PX.state.init);
    state.activeOptions = PX.runOptions(PX.state.init.settings.checkup, localOnly === true, aiReady);
    const opts = state.activeOptions;
    state.progress = { stages: (PX.state.init.checkup_stages || []).filter((s) =>
      (s.id !== 'space' || opts.space_scan !== false) && (s.id !== 'dups' || opts.duplicates !== false)
      && (s.id !== 'apps' || opts.apps_services !== false) && (s.id !== 'ai' || (PX.checkupAIEnabled(opts) && aiReady))) };
    state.report = null;
    state.run = { started: Date.now(), stage: null, stageAt: Date.now(), shown: 0, left: null };
    draw();
    try {
      const plan = await PX.api.run('checkup', { options: state.activeOptions }, (p) => {
        state.progress = p;
        if (root && PX.isCurrent('home')) stepper(root);
      }, (id) => {
        state.jobId = id;
        const stop = root?.querySelector('.checkup-start button');
        if (stop && PX.isCurrent('home')) stop.disabled = false;
      });
      adopt(plan);
      // A drive refresh can fail independently after the new plan was committed.
      try { PX.state.init.drives = await PX.api.call('drives'); } catch (e) { PX.fail(e); }
    } catch (e) {
      state.status = state.plan ? 'done' : 'idle';
      PX.sel.restore(previousPicks);
      await PX.junk?.reload();
      if (!e.cancelled) PX.fail(e);
      else PX.toast(state.plan ? '已停止体检，已恢复之前的方案和勾选。' : '已停止体检，预览已关闭。');
    }
    state.jobId = null;
    state.activeOptions = null;
    draw();
  }

  async function execute() {
    if (state.confirming || state.status !== 'done' || PX.workBlocked()) return;
    state.confirming = true;
    try { await reviewSelection(); }
    finally { state.confirming = false; }
  }
  async function reviewSelection() {
    const chosen = selectedItems();
    if (!chosen.length) return;
    let preview;
    try { preview = await PX.api.call('plan_preview', { item_ids: chosen.map((it) => it.id) }); } catch (e) { PX.fail(e); return; }
    const body = h('div');
    const impact = PX.planImpact(chosen);
    if (preview.delete.count) body.appendChild(h('div.summary', `预计直接释放 ${PX.directEstimate({ ...impact, direct: preview.delete.size || 0 })}`));
    if (preview.recycle.count) body.appendChild(h('p.muted', `另有 ${fmt.bytes(preview.recycle.size)} 将移入回收站，暂不释放空间。`));
    if (impact.unmeasured) body.appendChild(PX.notice('组件存储清理无法预估大小，运行时请保持供电。', 'warn'));
    const lines = h('div.confirm-list.summary-list');
    if (preview.delete.count) {
      lines.appendChild(h('div.row', h('div', h('b', `永久删除 ${preview.delete.count} 项`), h('div.small.muted',
        preview.delete.titles.slice(0, 6).join('、') + (preview.delete.count > 6 ? ' 等' : '') + '。删除后无法从回收站恢复。')),
      h('span.num', PX.directEstimate({ ...impact, direct: preview.delete.size || 0 }))));
    }
    if (preview.recycle.count) {
      lines.appendChild(h('div.row', h('div', h('b', `移到回收站 ${preview.recycle.count} 项`), h('div.small.muted',
        '需要时可以从回收站还原：' + preview.recycle.titles.slice(0, 6).join('、') + (preview.recycle.count > 6 ? ' 等' : ''))),
      h('span.num', fmt.bytes(preview.recycle.size))));
    }
    if (preview.disable.count) {
      lines.appendChild(h('div.row', h('div', h('b', `禁用 ${preview.disable.count} 个开机启动项`), h('div.small.muted',
        preview.disable.titles.join('、') + '。随时可以在「开机与服务」里重新启用。')), h('span')));
    }
    if (preview.service && preview.service.count) {
      lines.appendChild(h('div.row', h('div', h('b', `把 ${preview.service.count} 个服务改为手动启动`), h('div.small.muted',
        preview.service.titles.join('、') + '。开机时不再自动运行，需要它的程序仍能按需启动；可以在「开机与服务」或「操作记录」里改回。')), h('span')));
    }
    body.appendChild(lines);
    const q = planSearch.query.trim().toLowerCase();
    const outside = chosen.filter((it) => !fitsFilter(it) || !matchPlanItem(it, q)).length;
    if (outside) body.appendChild(PX.notice(`含当前筛选外的 ${outside} 项。请核对完整清单，或取消并调整勾选。`, 'warn'));
    const guarded = chosen.filter((it) => it.manual_only && it.action === 'recycle');
    if (guarded.length) body.appendChild(PX.notice(`其中 ${guarded.length} 项需单独核对用途，请查看下方的路径和提示。`, 'warn'));
    const whole = chosen.filter(it => it.folder_mark || it.finding_kind === 'empty_folders')
      .reduce((n, it) => n + it.paths.length, 0);
    if (whole) body.appendChild(h('div.folder-review', PX.icon('shield'), h('div',
      h('b', `移入回收站前会复查 ${fmt.count(whole)} 个目录`),
      h('div.small', '包括所有子目录。文件信息有变化、无法完整读取或原先的空目录有了内容时，保留对应目录。'))));
    const expanded = h('details.confirm-details', h('summary', PX.icon('chev'), `逐项核对已选清单（${chosen.length} 项）`),
      PX.reviewList(chosen, (it) => {
        const paths = it.paths || [];
        const warnings = it.dup_files ? PX.copyWarnings(it.dup_files, new Set(paths)) : null;
        const action = PX.ACTIONS[it.action]?.[1] || '';
        return h('div.row', h('div.confirm-item', h('b', it.title), h('div.small.muted', action),
          paths.map((p) => h('div', h('div.small.mono-path', PX.displayPath(p)),
            warnings?.get(p) ? h('div.small.caution-text', warnings.get(p)) : null)),
          it.manual_only && it.source === 'insight' && it.why ? h('div.small.caution-text', it.why) : null,
          it.kind === 'dup' && it.keeps?.length ? h('div.small.muted', '保留 ', it.keeps.map(PX.displayPath).join('、')) : null,
          it.caution || it.effect ? h('div.small.caution-text', it.caution || it.effect) : null),
        h('span.num.small', it.action === 'delete' ? PX.directEstimate(PX.planImpact([it])) : it.action === 'recycle' ? fmt.bytes(it.size) : ''));
      }));
    expanded.open = !!outside || !!guarded.length;
    body.appendChild(expanded);
    if (chosen.some((it) => it.rule === 'recycle_bin')) {
      body.appendChild(PX.notice('将清空所有磁盘的回收站，原有文件无法还原。'
        + (preview.recycle.count ? '本次新移入的文件会在清空后放入回收站。' : ''), 'warn'));
    }
    if (preview.recycle.count) body.appendChild(h('p.small.muted',
      '放不进回收站时，Windows 可能另行询问是否永久删除。需要保留还原机会时，请取消该提示。'));
    if ((preview.all_copies || []).length) {
      body.appendChild(PX.notice(`${preview.all_copies.length} 组重复文件你选了全部副本，这些文件一份都不保留，只能从回收站还原：`
        + preview.all_copies.slice(0, 3).join('、') + (preview.all_copies.length > 3 ? ' 等' : ''), 'warn'));
    }
    const foreign = chosen.filter((it) => it.account);
    if (foreign.length) {
      body.appendChild(PX.notice(`其中 ${foreign.length} 项是其他账户（${[...new Set(foreign.map((it) => it.account))].join('、')}）的文件，不是你的。`
        + '它们会进入你的回收站：对方登录后看不到，也不能自己还原。请先确认对方不再需要。', 'warn'));
    }
    if (preview.skipped.length) body.appendChild(h('div.small.muted', `${preview.skipped.length} 项会跳过：` + preview.skipped.slice(0, 3).map((s) => `${s.title}（${s.reason}）`).join('；')));
    const executable = preview.delete.count + preview.recycle.count + preview.disable.count + (preview.service?.count || 0);
    if (!executable) {
      PX.modal({ title: '没有可处理的选项', body, actions: [{ label: '返回核对' }] });
      return;
    }
    const label = preview.delete.count ? (impact.binCount || impact.changes ? '确认删除并处理' : '确认永久删除')
      : preview.recycle.count ? (impact.changes ? '确认移入并更改设置' : '确认移入回收站') : '确认更改设置';
    const ok = await PX.confirm({ title: `核对已选的 ${chosen.length} 项`, body, ok: label, okKind: preview.delete.count ? 'destructive' : 'primary', wide: true });
    if (!ok) return;
    const current = selectedItems();
    if (current.length !== chosen.length || current.some((it, i) => it.id !== chosen[i].id)) {
      PX.toast('可处理项目已变化，请重新核对勾选。', true);
      draw(true);
      return;
    }
    state.status = 'executing';
    state.report = null;
    state.progress = {};
    state.executing = impact;
    state.stopping = false;
    draw();
    try {
      state.report = await PX.api.run('plan_execute', { item_ids: chosen.map((it) => it.id) }, (p) => {
        state.progress = p;
        if (root && PX.isCurrent('home')) stepper(root);
      }, (id) => {
        state.jobId = id;
        const stop = root?.querySelector('.stop-plan');
        if (stop && PX.isCurrent('home')) stop.disabled = false;
      });
      const fresh = await PX.api.call('plan');
      if (fresh) state.plan = fresh;
      for (const it of items()) if (it.status !== 'pending') PX.sel.set(it, false);
      if (state.filter === 'selected' && !selectedItems().length) state.filter = 'all';
      planSearch.query = '';
      PX.state.init.drives = await PX.api.call('drives');
      if (PX.sandbox) PX.sandbox.refresh();
      if (PX.junk) PX.junk.reload();
    } catch (e) { if (!e.cancelled) PX.fail(e); }
    state.status = 'done';
    state.jobId = null;
    draw();
  }

  // 按分数勾选 (rule: PX.scoreTick): items a guard holds back keep whatever the user chose for them
  function selectByScore(threshold, dropMine) {
    const before = new Set(selectedItems());
    let held = 0;
    for (const it of items()) {
      if (!selectable(it)) continue;
      const want = PX.scoreTick(it, threshold, state.withMine);
      if (want !== null) { setSel(it, want); continue; }
      held += 1;
      // 「包括我的文件」 just switched off: your files the score had ticked are unticked again
      if (dropMine && it.personal && PX.scoreTick(it, threshold, true)) setSel(it, false);
    }
    state.picked = threshold;
    draw(true);
    const after = selectedItems();
    const added = after.filter((it) => !before.has(it)).length;
    const removed = before.size - (after.length - added);
    const change = added && removed ? `新勾 ${added} 项、取消 ${removed} 项` : added ? `多勾了 ${added} 项` : removed ? `取消了 ${removed} 项` : '勾选没有变化';
    if (threshold === 'none') { PX.toast(removed ? `已全部取消（${removed} 项）` : '本来就没有勾选'); return; }
    PX.toast(`按 ≥ ${threshold} 分：${change}，现在共选 ${after.length} 项（${fmt.bytes(selectedSize())}）`
      + (held ? `。另有 ${held} 项需要你单独决定` + (state.withMine ? '' : '（包括你的文件）') : ''));
  }
  // which 按分数勾选 choice the ticks follow right now: the threshold last picked (or the check-up's), another
  // threshold that happens to give the same ticks, 'none', or null once the user ticked by hand since
  function scoreMatch() {
    return PX.scoreMatch(items().filter(selectable), isSel, state.withMine,
      [state.picked, state.plan.threshold, 'none', ...THRESHOLDS.map(([t]) => t)]);
  }

  // ------------------------------------------------------------------ drawing
  async function saveOption(key, value, focusId = 'checkup-' + key) {
    if (state.savingOption || state.status === 'running' || state.status === 'executing') return;
    state.savingOption = { key, value };
    draw(true);
    try {
      const r = await PX.api.call('settings_save', { changes: { checkup: { [key]: value } } });
      PX.state.init.settings = r.settings;
      PX.state.init.has_key = r.has_key;
      PX.state.init.has_login = !!r.has_login;
    } catch (e) { PX.fail(e); }
    state.savingOption = null;
    draw(true);
    if (PX.isCurrent('home')) document.getElementById(focusId)?.focus({ preventScroll: true });
  }

  function disclosure(key, title, cls = 'checkup-advanced') {
    return h('details.' + cls, { open: state.optionsOpen.has(key), ontoggle: (e) => {
      if (!e.target.isConnected) return;
      if (e.target.open) state.optionsOpen.add(key); else state.optionsOpen.delete(key);
    } }, h('summary', PX.icon('chev'), title));
  }

  // A small, purely decorative stack of drives. The adjacent bars carry the real measurements.
  function driveArt() {
    const art = h('div.drive-art', { 'aria-hidden': 'true' });
    art.innerHTML = `<svg viewBox="0 0 178 114" xmlns="http://www.w3.org/2000/svg">
      <defs>
        <linearGradient id="case-top" x2=".82" y2=".95"><stop stop-color="#fff"/><stop offset="1" stop-color="#bcd3ff"/></linearGradient>
        <linearGradient id="case-side"><stop stop-color="#95baff"/><stop offset=".55" stop-color="#739cf6"/><stop offset=".57" stop-color="#527ce1"/><stop offset="1" stop-color="#3453ba"/></linearGradient>
        <linearGradient id="case-blue" x2=".8" y2=".8"><stop stop-color="#72a9ff"/><stop offset="1" stop-color="#284cde"/></linearGradient>
        <g id="disk-case">
          <path d="M28 30v10q0 4 6 6l53 19q7 2 13-1l42-21q5-3 5-6V27L92 8Z" fill="url(#case-side)"/>
          <path d="M32 26 76 5q6-3 12-1l54 18q10 4 0 9l-43 21q-6 3-13 0L33 34q-10-4-1-8" fill="url(#case-top)" stroke="#fff" stroke-width="1.5"/>
          <path d="m40 41 18 6" stroke="#3559af" stroke-width="3" stroke-linecap="round"/>
          <path d="m80 55 4 1.4" stroke="#e0fff8" stroke-width="3" stroke-linecap="round"/>
        </g>
      </defs>
      <ellipse cx="92" cy="79" rx="70" ry="26" fill="#315ccc" opacity=".09"/>
      <ellipse cx="92" cy="80" rx="83" ry="32" stroke="#84a4ee" stroke-dasharray="3 5" fill="none" opacity=".6"/>
      <use href="#disk-case" y="37"/><use href="#disk-case" y="19"/><use href="#disk-case" y="1"/>
      <path d="m40 29 39-19q4-2 8-1l49 17q5 2 0 4L97 49q-4 2-8 0L40 33q-5-2 0-4" fill="url(#case-blue)"/>
      <path d="m69 28 22-11m-11 14 17-8m-6 12 11-5" fill="none" stroke="white" stroke-width="3.6" stroke-linecap="round"/>
      <path d="M20 14v10m-5-5h10m127 41v8m-4-4h8" stroke="#7da1ef" stroke-linecap="round" stroke-width="2"/>
    </svg>`;
    return art;
  }

  const driveName = (d) => d.letter || PX.displayPath(d.root).replace(/\\$/, '');
  function spaceAdvice(drives, selected) {
    const advice = PX.spaceAdvice(drives.filter((d) => selected.includes(d.root)));
    return h('aside.space-advice', { 'aria-label': '空间建议' },
      h('div.advice-heading', PX.icon('bulb'), '空间建议'), driveArt(),
      h('div.advice-copy', h('h3', advice.title), h('p', advice.detail)),
      h('button.advice-link', { type: 'button', onclick: () => PX.go(advice.page) }, advice.action, PX.icon('arrow')));
  }

  function checkupChoices(box, drives) {
    const init = PX.state.init;
    const ck = { ...init.settings.checkup, ...(state.savingOption ? { [state.savingOption.key]: state.savingOption.value } : {}) };
    const busy = !!state.savingOption;
    const selected = PX.checkupDriveRoots(drives, ck);
    const fixed = drives.filter((d) => d.fixed).map((d) => d.root);
    const system = drives.filter((d) => d.system).map((d) => d.root);
    const allFixed = selected.length === fixed.length && fixed.every((r) => selected.includes(r));
    const next = allFixed ? system : fixed;
    const aiReady = PX.checkupAIReady(init);
    const config = box.appendChild(h('div.checkup-config'));
    const scope = config.appendChild(h('section.disk-scope', { 'aria-label': '检查范围' },
      h('div.scope-head', h('h2', '检查范围'), h('span.small.muted', { role: 'status' }, `已选 ${selected.length} / ${drives.length} 个磁盘`),
        (system.length && fixed.length > 1) || (!allFixed && fixed.length) ? h('button.btn.quiet.small',
          { type: 'button', id: 'scope-preset', disabled: busy, onclick: () => saveOption('selected_drives', next, 'scope-preset') },
          allFixed ? '仅选系统盘' : '选中本地固定盘') : null)));
    const disks = scope.appendChild(h('div.checkup-drives'));
    for (const [index, d] of drives.entries()) {
      const id = 'checkup-drive-' + index;
      const on = selected.includes(d.root);
      const name = driveName(d);
      const label = d.label || (d.system ? '系统盘' : d.removable ? '可移动磁盘' : '本地磁盘');
      const [health, warning] = PX.driveHealth(d);
      const measured = d.total > 0 && Number.isFinite(d.free);
      const used = measured ? Math.max(0, Math.min(d.total, d.total - d.free)) : 0;
      const percent = measured ? fmt.pct(used, d.total) : null;
      const usage = measured ? `已用 ${fmt.bytes(used)}，占 ${percent}%，可用 ${fmt.bytes(d.free)}，共 ${fmt.bytes(d.total)}` : '容量暂不可用';
      disks.appendChild(h('label.checkup-drive' + (!on ? '.not-chosen' : '') + (health ? '.' + health : ''), { title: `${name} ${label} · ${usage}` },
        h('input', { type: 'checkbox', id, checked: on, disabled: busy, 'aria-label': '整盘检查 ' + name, 'aria-describedby': id + '-usage',
          onchange: (e) => { const roots = selected.filter((p) => p !== d.root); if (e.target.checked) roots.push(d.root);
            saveOption('selected_drives', roots, id); } }),
        h('span.drive-symbol', PX.icon(d.system ? 'windows' : 'drive')),
        h('span.drive-identity', h('b', name), h('span', label)),
        h('span.drive-ratio', h('span', h('span', warning || '已用'), h('b.num', measured ? percent + '%' : '—')),
          h('span.drive-track', { 'aria-hidden': 'true' }, h('i', { style: { width: (percent ?? 0) + '%' } }))),
        h('span.drive-capacity', { id: id + '-usage', 'aria-label': usage },
          measured ? [h('span', h('b.num', fmt.bytes(d.free)), ' 可用'), h('span.muted', '共 ', fmt.bytes(d.total))] : '容量未知')));
    }
    if (!drives.length) disks.appendChild(h('p.muted', '暂未读取到磁盘信息，可先检查常用位置。'));
    scope.appendChild(h('div.scope-foot', PX.icon('info'), h('div',
      selected.length ? '常用位置也会检查，包括用户目录、公共文件夹和你添加的位置。' : '未选整盘，仍检查常用位置、垃圾规则和已启用的系统项目。',
      h('button.text-link', { type: 'button', onclick: () => PX.go('settings', { top: true, section: 'exclude' }) }, '管理排除项'))));
    config.appendChild(spaceAdvice(drives, selected));

    const analysis = box.appendChild(h('section.analysis', { 'aria-label': '分析选项' },
      h('div.scope-head', h('h2', '分析选项'), h('span.small.muted', '选择会自动保存'),
        h('button.btn.small.quiet', { type: 'button', onclick: () => PX.guide.open('体检') }, PX.icon('info'), '体检说明'))));
    const choices = analysis.appendChild(h('div.analysis-options'));
    function toggle(key, icon, label, help, unavailable = false) {
      const id = 'checkup-' + key;
      const row = choices.appendChild(h('div.checkup-option', PX.icon(icon),
        h('div.option-words', h('label', { for: id }, label), h('p', { id: id + '-help' }, help)),
        h('label.switch', h('input', { id, type: 'checkbox', role: 'switch', checked: !unavailable && ck[key] !== false,
          'aria-describedby': id + '-help', disabled: busy || unavailable, onchange: (e) => saveOption(key, e.target.checked) }), h('span'))));
      return row.querySelector('.option-words');
    }
    toggle('space_scan', 'map', '空间与大文件', '统计目录占用，查找大文件和软件残留。');
    toggle('apps_services', 'apps', '应用与服务', '查看应用使用情况和第三方服务的启动方式。');
    const dup = toggle('duplicates', 'copy', '查找重复文件', ck.cross_drive_duplicates !== false
      ? '核对文件内容，包括不同磁盘间的副本。' : '核对文件内容，只比较同一磁盘内的副本。');
    const dupDetails = dup.appendChild(disclosure('duplicates', '查重选项'));
    dupDetails.appendChild(h('label', h('input', { type: 'checkbox', id: 'checkup-cross_drive_duplicates',
      checked: ck.cross_drive_duplicates !== false, disabled: busy || ck.duplicates === false,
      onchange: (e) => saveOption('cross_drive_duplicates', e.target.checked) }), '跨磁盘比较'));
    dupDetails.appendChild(h('label', h('input', { type: 'checkbox', id: 'checkup-split_managed_duplicates',
      checked: ck.split_managed_duplicates !== false, disabled: busy || ck.duplicates === false,
      onchange: (e) => saveOption('split_managed_duplicates', e.target.checked) }), '大批候选分步比对'));
    dupDetails.appendChild(h('p', '程序和工程内的候选可能超出首轮读取上限时，先查这些目录外的文件，以及与它们同大小的文件。其余可在“重复文件”中继续。单独查找文件夹时不分步。'));

    dupDetails.appendChild(h('label', h('input', { type: 'checkbox', id: 'checkup-fast_references',
      checked: ck.fast_references === true, disabled: busy || ck.duplicates === false,
      onchange: (e) => saveOption('fast_references', e.target.checked) }), '加快工程引用检查'));
    dupDetails.appendChild(h('p', '同一目录最多同时读 2 份小文本。读取范围和上限不变，磁盘繁忙时建议关闭。'));

    const hideUser = init.settings.ai.anonymize_paths !== false;
    const ai = toggle('use_ai', 'spark', 'AI 复核', aiReady
      ? (ck.use_ai === false || !PX.checkupAIEnabled(ck) ? '本轮不用模型，只做本地检查。'
        : init.sandbox ? '使用模拟回答，不会向真实模型发送数据。'
          : init.settings.ai.preset === 'chatgpt' ? '发送摘要至 OpenAI，使用 ChatGPT 订阅或点数。'
          : init.presets?.find((p) => p.id === init.settings.ai.preset)?.local ? '向本机模型服务发送所选类别的摘要。' : '仅向模型发送选中类别的摘要，会消耗额度。')
      : '尚未配置模型，本地检查可正常使用。', !aiReady);
    if (aiReady && !hideUser && PX.checkupAIEnabled(ck)) {
      ai.appendChild(h('button.text-link.path-warning', { type: 'button', disabled: busy,
        onclick: () => PX.go('settings', { top: true, section: 'ai' }) }, PX.icon('info'), '原始路径可能含用户名。查看隐私设置'));
    }
    if (!aiReady) ai.appendChild(h('button.text-link', { type: 'button', disabled: busy, onclick: () => PX.go('settings', { top: true, section: 'ai' }) }, '配置模型'));
    const aiDetails = ai.appendChild(disclosure('ai', '选择发送内容'));
    if (aiReady) aiDetails.appendChild(h('p', `本次体检所有类别共用 ${init.settings.ai.max_requests} 次请求。命中缓存不占次数。`,
      h('button.text-link', { type: 'button', onclick: () => PX.go('settings', { top: true, section: 'ai' }) }, '调整上限')));
    const aiGrid = aiDetails.appendChild(h('div.checkup-ai-scopes'));
    for (const [key, title] of PX.checkupAIScopes) {
      const parent = PX.checkupScopeParent[key];
      const parentOff = !!parent && ck[parent[0]] === false;
      const id = 'checkup-ai-' + key;
      aiGrid.appendChild(h('label', h('input', { type: 'checkbox', id, checked: ck.ai_scopes?.[key] !== false,
        disabled: busy || !aiReady || ck.use_ai === false || parentOff,
        onchange: (e) => saveOption('ai_scopes', { ...ck.ai_scopes, [key]: e.target.checked }, id) }),
        title + (parentOff ? `（${parent[1]}）` : '')));
    }
    aiDetails.appendChild(h('p', '体检不上传文件内容。摘要可含名称、路径、大小、日期、类别、判断依据、引用统计、版本、发布者和使用情况。',
      hideUser ? '路径中的用户目录会替换为变量，文件名仍可见。' : '当前会发送原始路径。',
      '启动连接检测可在设置中单独关闭。'));
    const names = init.other_accounts || [];
    const can = !!(init.admin || init.sandbox);
    const extra = analysis.appendChild(disclosure('scope', names.length ? '常规检查与其他账户' : '每次都会检查哪些内容', 'scope-details'));
    extra.appendChild(h('p', '每次还会检查缓存和临时文件、个人文件、开机启动项和软件登记。只有另行确认后才会处理。排除目录和系统保护始终生效。'));
    if (names.length) {
      extra.appendChild(h('label', h('input', { type: 'checkbox', id: 'checkup-other_accounts', checked: can && !!ck.other_accounts,
        disabled: busy || !can, 'aria-describedby': 'checkup-other_accounts-help', onchange: (e) => saveOption('other_accounts', e.target.checked) }),
      '其他账户的个人文件', h('span.small.muted', names.join('、'))));
      extra.appendChild(h('p', { id: 'checkup-other_accounts-help' }, can
        ? '列出并标注所属账户。不会自动勾选或交给 AI，也不查看其他账户的应用数据。' : '需要管理员权限才能查看。'));
      if (!can) extra.appendChild(h('button.btn.small', { type: 'button', disabled: busy, onclick: PX.restartAsAdmin }, '以管理员身份重启'));
      if (ck.other_accounts && can) extra.querySelector('summary').appendChild(PX.tag('包含其他账户', 'warn', 'user'));
    }
  }

  function checkupHeader(c) {
    const init = PX.state.init;
    const drives = init.drives || [];
    const ck = init.settings.checkup || {};
    const running = state.status === 'running', executing = state.status === 'executing';
    const withAI = PX.checkupAIReady(init) && PX.checkupAIEnabled(ck);
    const title = running ? '正在体检' : executing ? '正在处理' : state.plan ? '体检结果' : '磁盘体检';
    const sub = running ? '可以切换页面查看其他工具，停止检查不会删除文件。'
      : executing ? '停止后将跳过后续操作，已完成的更改不会自动撤销。'
      : state.plan ? [state.plan.created && fmt.datetime(state.plan.created), state.plan.ai?.used ? '含 AI 复核' : '本地检查',
        '结果与各工具页共用'].filter(Boolean).join(' · ')
      : '先查清空间用在哪里。体检不会删除文件或更改系统设置。';
    const actions = h('div.actions.checkup-start');
    if (running) actions.appendChild(h('button.btn', { type: 'button', disabled: !state.jobId, onclick: () => PX.api.cancel(state.jobId) }, '停止体检'));
    else if (executing) actions.appendChild(h('button.btn.stop-plan', { type: 'button', disabled: !state.jobId || state.stopping,
      onclick: async (event) => {
        const id = state.jobId;
        if (!id || state.stopping) return;
        state.stopping = true;
        const button = event.currentTarget;
        button.disabled = true;
        button.textContent = '正在停止…';
        stepper(c);
        try { await PX.api.cancel(id); }
        catch (err) {
          if (state.jobId !== id) return;
          state.stopping = false;
          draw(true);
          PX.fail(err);
        }
      } }, state.stopping ? '正在停止…' : '停止处理'));
    else {
      if (withAI) actions.appendChild(h('button.btn.large', { type: 'button', disabled: !!state.savingOption, onclick: () => checkup(true),
        title: '这次不使用 AI 复核，保留已保存的设置。启动连接检测是独立设置。' }, PX.icon('lock'), '仅本地检查'));
      actions.appendChild(h('button.btn.large.primary', { type: 'button', disabled: !!state.savingOption, onclick: () => checkup(),
        title: withAI ? '按当前选项体检，包含 AI 复核' : '按当前选项在本地体检' },
      PX.icon(state.plan ? 'refresh' : 'scan'), state.savingOption ? '正在保存…' : state.plan ? '重新体检' : '一键体检'));
    }
    c.appendChild(h('div.page-head.checkup-head', h('div.grow', h('h1', title), h('div.sub', sub)), actions));
    if (running || executing) return;
    const target = state.plan ? c.appendChild(disclosure('next', '调整下次体检的范围与选项', 'checkup-next')) : c;
    checkupChoices(target, drives);
  }

  // A time estimate needs a complete local history. Walking an unknown tree gives no real percentage.
  function checkupProgress(p) {
    const run = state.run, now = Date.now();
    const elapsed = (now - run.started) / 1000;
    if (p.stage && p.stage !== run.stage) {
      run.stage = p.stage;
      run.stageAt = now;
      run.left = null;
    }
    const ids = (p.stages || []).map((s) => s.id);
    const i = ids.indexOf(p.stage);
    const learned = p.expected || {};
    const known = i >= 0 && ids.every((id) => Number.isFinite(learned[id]) && learned[id] > 0);
    const inStage = (now - run.stageAt) / 1000;
    if (!known || inStage > learned[p.stage] * 1.25) {
      return { fraction: Number.isFinite(p.part) ? p.part : null, elapsed, left: null, local: true, known };
    }
    const weight = (list) => list.reduce((a, id) => a + learned[id], 0);
    const part = Number.isFinite(p.part) ? p.part : Math.min(0.92, inStage / learned[p.stage]);
    const left = weight(ids.slice(i + 1)) + Math.max(learned[p.stage] - inStage, learned[p.stage] * (1 - part), 2);
    run.left = run.left === null ? left : run.left * 0.85 + left * 0.15;
    run.shown = Math.max(run.shown, Math.min(0.995, (weight(ids.slice(0, i)) + learned[p.stage] * part) / weight(ids)));
    return { fraction: run.shown, elapsed, left: run.left, local: false, known };
  }

  function stepper(c) {
    const p = state.progress || {};
    const stages = p.stages || PX.state.init.checkup_stages || [];
    if (state.status === 'executing') {
      PX.showPlanProgress(c, p, state.executing, state.stopping);
      return;
    }
    const label = p.stage_label || stages[(p.step || 1) - 1]?.label || '准备检查';
    const prog = checkupProgress(p);
    const meter = p.stage === 'dups' && p.dup_meter;
    const key = [p.stage, p.step, prog.local, meter?.total_files || 0, meter?.phase === 'refs'].join('|');
    const old = c.querySelector('.working');
    const percent = !p.stage ? '…' : prog.local ? `第 ${p.step || 1} / ${stages.length} 步` : `约 ${Math.floor(prog.fraction * 100)}%`;
    const elapsed = `已用 ${fmt.clock(prog.elapsed)}` + (prog.left !== null ? ` · 参考上次，预计${fmt.left(prog.left)}`
      : p.stage ? (prog.known ? ' · 已超出上次用时' : ' · 暂无历史用时') : '');
    const counter = p.count || (p.stage ? '' : '准备中…');
    const detail = p.detail ? PX.displayPath(p.detail) : '';
    const isRefs = meter?.phase === 'refs';
    const metrics = meter?.total_files ? [
      ['同大小候选', fmt.count(meter.total_files)],
      [isRefs ? '可在结果页继续比对' : '尚未比对完', fmt.count(Math.max(0, meter.total_files - (meter.completed_files || 0)))],
      ['已确认内容相同', fmt.count(meter.confirmed || 0) + ' 组'],
      isRefs ? ['已检查工程位置', `${fmt.count(meter.done || 0)} / ${fmt.count(meter.total || 0)}`]
        : ['已读取内容', fmt.bytes(meter.bytes_done || 0)],
    ] : [];
    if (old && old.dataset.step === key) {
      PX.workText(old, 'h2', label);
      PX.workText(old, '.running-head .num', percent);
      PX.workText(old, '.work-time', elapsed);
      PX.workText(old, '.work-count', counter);
      PX.workText(old, '.cur', detail);
      PX.workBar(old.querySelector('.progress'), p.stage ? prog.fraction : null);
      metrics.forEach((row, i) => PX.workText(old, '.metric-' + i, row[1]));
      return;
    }
    const box = h('section.working', { dataset: { step: key } });
    if (old) old.replaceWith(box); else c.appendChild(box);
    box.appendChild(h('div.running-head', h('div', h('h2', label),
      h('div.small.muted', [PX.checkupDriveRoots(PX.state.init.drives, state.activeOptions || {}).map((r) => PX.displayPath(r).replace(/\\$/, '')).join('、') || '常用位置',
        stages.some((s) => s.id === 'ai') ? '含 AI 复核' : '仅本地检查'].join(' · '))),
      h('b.num', percent)));
    const list = box.appendChild(h('ol.steps'));
    const at = p.step || 1;
    stages.forEach((s, i) => {
      const n = i + 1;
      list.appendChild(h('li' + (n < at ? '.done' : n === at ? '.on' : ''), n < at ? PX.icon('check')
        : h('span.n', n === at ? { style: { animationDelay: -(performance.now() % 1600) + 'ms' } } : null, String(n)), s.label));
    });
    box.appendChild(h('div.work-legend', prog.local ? '当前步骤进度' : '整体预计进度'));
    box.appendChild(PX.progressBar(p.stage ? prog.fraction : null, 'checkup'));
    box.appendChild(h('div.work-meta', h('span.work-count', counter), h('span.work-time', elapsed)));
    box.appendChild(h('div.cur', detail));
    if (metrics.length) box.appendChild(h('div.work-measures', metrics.map(([name, value], i) =>
      h('div', h('span.small.muted', name), h('b.num.metric-' + i, value)))));
    const hints = {
      junk: '程序占用中的缓存会保留。检查结束后可保存工作、退出程序再复查。',
      space: '统计实际占用。自动跳过已知的系统保护位置，保留普通隐藏文件，不下载云端占位文件。结果中可查看跳过原因。',
      insights: '个人文件只给整理建议。以后要跳过的目录，可以在设置中排除。',
      dups: '首次体检限制读盘量。未查完的候选可以接着比对，工程引用单独核对。只读文件，不会自动处理副本。',
      apps: '只检查应用占用、使用线索与启动方式。卸载和服务更改都需要单独确认。',
      ai: '只提交已开启类别的摘要。AI 建议不能绕过文件保护，也不能执行操作。',
      plan: '即将生成清理方案。先核对已选项，再决定是否处理。',
    };
    if (hints[p.stage]) box.appendChild(h('div.running-tip', PX.icon('bulb'), hints[p.stage]));
  }

  // the last cleanup at a glance: what was freed now, what waits in the Recycle Bin, what did not work and why
  function reportBox(c) {
    const r = state.report;
    if (!r) return;
    const figures = [];
    if (r.deleted.bytes || (r.bin_result && r.bin_result.measured)) figures.push(['good', fmt.bytes(r.deleted.bytes), r.space_change ? '清理统计' : '已释放',
      PX.recycleSummary(r.bin_result) || '直接删除的文件和缓存']);
    if (r.recycled.count) figures.push(['', fmt.bytes(r.recycled.bytes), '已移入回收站', `${r.recycled.count} 项，清空前可核对并还原，不计入释放量`]);
    const nuked = r.permanent || {};
    const uncertain = r.unconfirmed || {};
    if (uncertain.count) figures.push(['warn', fmt.bytes(uncertain.bytes), '还原状态待核实', `${uncertain.count} 项，不计入释放量`]);
    if (nuked.count) figures.push(['warn', fmt.bytes(nuked.bytes), '已直接删除', `${nuked.count} 项回收站放不下，你在 Windows 的提示里选了直接删除，不能还原`]);
    if (r.disabled.length) figures.push(['', String(r.disabled.length), '个开机启动项已禁用', '随时可以在「开机与服务」里重新启用']);
    if ((r.services || []).length) figures.push(['', String(r.services.length), '个服务改为手动启动', '可以在「开机与服务」或「操作记录」里改回']);
    const problems = r.failures || [];
    // left alone because a program has them open: expected, said calmly and apart from what went wrong
    const skipped = r.skipped || [];
    const users = [...new Set(skipped.flatMap((s) => s.by || []))];
    const whole = skipped.filter((s) => s.path && !/其余/.test(s.reason || '')).length;   // left exactly as they were
    const ok = Object.values(r.items || {}).filter((x) => x.status === 'done' || x.status === 'partial').length;
    const attention = r.cancelled || problems.length || uncertain.count || r.restart_required || skipped.length;
    const card = c.appendChild(h('section.result-card' + (attention ? '.has-problems' : ''),
      h('div.rc-head', PX.icon(attention ? 'warn' : 'check'),
        h('b', r.cancelled ? '已停止处理' : problems.length ? `清理结束，${problems.length} 项没有完成` : uncertain.count ? '清理结束，请核对回收站' : r.restart_required ? '清理完成，需重启 Windows' : skipped.length ? '清理结束，有项目已跳过' : r.outside_review ? '本次清理结束' : '清理完成'),
        h('span.muted', ok ? `处理了 ${ok} 项` : ''), h('span.grow'),
        r.recycled?.count || uncertain.count ? h('button.btn.small', { type: 'button',
          onclick: () => r.recycle_entry_id ? PX.recovery.open(r.recycle_entry_id) : PX.recovery.bin() },
        r.recycle_entry_id ? '找回这批文件' : '打开回收站') : null,
        h('button.btn.small', { type: 'button', onclick: () => PX.go('history') }, '查看记录')),
      figures.length ? h('div.rc-figures', figures.map(([kind, value, label, note]) =>
        h('div.rc-figure' + (kind ? '.' + kind : ''), h('div.rc-value', value), h('div.rc-label', label), h('div.rc-note', note))))
        : !attention && !r.outside_review && !r.space_change ? h('div.muted', '没有需要处理的内容') : null));
    if (r.cancelled) card.appendChild(PX.notice('已完成的更改不会自动撤销。中途停止的清理项目请重新体检，尚未开始的项目可再次核对。', 'info'));
    if (r.space_change) card.appendChild(PX.spaceChange(r.space_change));
    if (r.unmeasured) card.appendChild(PX.notice(`有 ${r.unmeasured} 项没有完整的磁盘读数，未计入释放量。`
      + (r.bin_result && !r.deleted.bytes ? PX.recycleSummary(r.bin_result) : ''), 'info'));
    if (r.recycle_space) card.appendChild(PX.spaceChange(r.recycle_space, 'recycle'));
    if (r.outside_review) {
      card.appendChild(h('div.rc-problems.rc-skipped', h('div.rc-skip-line', PX.icon('info'),
        h('span', h('b', PX.retainedFiles(r.outside_review)), '。如要处理这些变动文件，请重新体检并确认。'))));
    }
    if (uncertain.count) {
      card.appendChild(h('div.rc-problems', h('div.dp-label', PX.binCaution),
        (uncertain.paths || []).slice(0, 3).map((p) => h('div.mono-path.small', PX.displayPath(p))),
        uncertain.count > 3 ? h('div.small.muted', '其余待核实项可在操作记录中查看。') : null));
    }
    if (problems.length) {
      card.appendChild(h('div.rc-problems', h('div.dp-label', '没有完成的'),
        problems.slice(0, 5).map((f) => f.rule ? PX.junkIssueLine({ name: f.title },
          { tone: 'bad', text: f.reason, advice: f.advice })
          : h('div.rc-problem', h('b', f.title || PX.displayPath(f.path || '')), h('span', f.reason))),
        problems.length > 5 ? h('div.small.muted', `另有 ${problems.length - 5} 项，详见「操作记录」`) : null));
    }
    if (skipped.length) {
      const openList = state.open.has('skipped');
      card.appendChild(h('div.rc-problems.rc-skipped',
        h('div.rc-skip-line', PX.icon('info'),
          h('span', h('b', `${skipped.length} 项正在被程序使用，已跳过`),
            users.length ? `（${users.slice(0, 4).join('、')}${users.length > 4 ? ' 等' : ''}）` : '',
            whole ? '。关闭占用程序后，可对仍勾选的文件夹再次点「核对并处理」。' : '。要处理被占用的文件，请关闭占用程序后重新扫描。'),
          h('button.btn.quiet.small', { type: 'button', 'aria-expanded': String(openList),
            onclick: () => { openList ? state.open.delete('skipped') : state.open.add('skipped'); draw(true); } },
          openList ? '收起' : `看是哪 ${skipped.length} 项`)),
        openList ? skipped.slice(0, 30).map((f) => h('div.rc-problem', h('b', f.title || PX.displayPath(f.path || '')), h('span.muted', f.reason))) : null,
        openList && skipped.length > 30 ? h('div.small.muted', `另有 ${skipped.length - 30} 项，详见「操作记录」`) : null));
    }
  }

  // how a handled item went, in words, with the size it gave back
  function outcome(it) {
    const size = fmt.bytes(it.freed !== undefined && it.freed !== null ? it.freed : it.size || 0);
    if (it.unconfirmed) return [it.result || '还原状态待核实，请先检查回收站', 'warn'];
    if (it.permanent) return [`回收站放不下，按你在 Windows 提示里的选择直接删除了（${size}），不能还原`, 'warn'];
    if (it.status === 'failed') return [it.result || '处理失败，请查看操作记录', 'bad'];
    if (it.status === 'done') {
      if (it.result?.includes('需重启 Windows')) return [it.result, 'warn'];
      if (it.result?.includes('未测得完整')) return [it.result, 'info'];
      if (it.result && /^已在|^已处理/.test(it.result)) return [it.result, 'good'];  // handled on a tool page
      if (it.action === 'delete') return [`已清理，释放 ${size}`, 'good'];
      if (it.action === 'recycle') return [`已移到回收站（${size}），需要时可以还原`, 'good'];
      if (it.action === 'disable') return ['已禁用开机启动，随时可以重新启用', 'good'];
      if (it.action === 'service' && !it.result?.startsWith('已在')) return ['已改为手动启动，随时可以改回', 'good'];
      return [it.result || '已完成', 'good'];
    }
    if (it.status === 'partial') return [/正在使用/.test(it.result || '') ? it.result : `只完成了一部分：${it.result}`, 'warn'];
    if (it.status === 'skipped' && /正在/.test(it.result || '')) return [it.result, 'warn'];
    return [`没有完成：${it.result || '原因未知'}`, 'warn'];
  }

  // everything handled (this session or on a tool page), out of the way of what is still to decide: folded by default
  function handled(c) {
    const done = items().filter((it) => it.status !== 'pending');
    if (!done.length) return;
    const ok = done.filter((it) => it.status === 'done');
    const hasIssues = done.some(it => it.status !== 'done' || it.result?.includes('需重启 Windows'));
    const open = state.open.has('handled');
    const sec = c.appendChild(h('section.group-card.g-done', { id: 'group-handled' }));
    sec.appendChild(h('button.gc-head.gc-toggle' + (hasIssues ? '.has-issues' : ''), { type: 'button', 'aria-expanded': open ? 'true' : 'false',
      onclick: () => { open ? state.open.delete('handled') : state.open.add('handled'); draw(true); } },
    PX.icon(hasIssues ? 'warn' : 'check'), h('h2', '已处理'), h('span.gc-count', `${done.length} 项`),
    h('span.gc-note', `${ok.length} 项完成` + (done.length > ok.length ? `，${done.length - ok.length} 项没有完成` : '')),
    h('span.gc-size', fmt.bytes(ok.reduce((s, it) => s + (it.freed !== undefined && it.freed !== null ? it.freed : it.size || 0), 0))),
    PX.icon('chev', 'gc-chev')));
    if (!open) return;
    const list = sec.appendChild(h('div.list'));
    for (const it of done) {
      const [text, kind] = outcome(it);
      const one = it.paths && it.paths.length === 1 ? it.paths[0] : '';
      list.appendChild(h('div.row.done-row', PX.icon(kind === 'good' ? 'check' : 'warn', 'ic ' + kind),
        h('div.cell-main', h('div.name-line', h('span.name-text', it.title), h('span.muted.small', it.category)), h('div.why.' + kind, text)),
        PX.rowActions({ path: one, isDir: true })));
    }
  }

  function toolCoverage(c) {
    const p = state.plan;
    const coverage = p.coverage || {};
    const space = coverage.space;
    const roots = (space?.roots || []).map((r) => PX.displayPath(r).replace(/\\$/, ''));
    const dups = coverage.duplicates;
    const limits = PX.duplicateLimits(dups);
    const pending = dups?.deferred_files || 0;
    const extra = dups?.supplemental_groups || 0;
    const inTool = dups?.review_in_tool || 0;
    const continuing = !!dups?.continuation_id && PX.activeJob?.() === 'dup_continue';
    const rows = PX.checkupCoverage(p, continuing);
    const optional = PX.duplicateQueue(dups)?.optional && dups.continuation_id && !dups.superseded;
    const incomplete = rows.filter((row) => !['已检查', '正在比对', '可深入比对'].includes(row.status));
    const scan = p.personal_scan || p.extra?.personal_scan;
    const lines = [];
    if (space?.denied) lines.push(`空间统计有 ${fmt.count(space.denied)} 处未读全`);
    if (space?.cloud_files) lines.push(`${fmt.count(space.cloud_files)} 个云端占位文件未下载`);
    if (scan?.truncated) lines.push('个人文件已达数量上限');
    if (scan?.accounts_denied?.length) lines.push('部分账户目录无法读取');
    const label = space ? `已统计 ${fmt.count(space.files)} 个文件` : '未检查空间占用';
    const summary = h('div.coverage-lead', h('div', h('b', '本次检查'), h('span', label),
      h('span', incomplete.length ? `${incomplete.length} 类有待核对` : continuing ? '正在继续查重' : optional ? '查重可按需深入' : '已完成各项检查')),
    lines.length ? h('div.coverage-gaps', lines.join(' · ')) : null);
    const panel = c.appendChild(h('section.checkup-coverage', { 'aria-label': '检查范围与下一步' }));
    const disclosureBox = disclosure('coverage', summary, 'coverage-detail');
    const head = disclosureBox.querySelector('summary');
    head.appendChild(h('span.coverage-cta', '查看范围'));
    const grid = disclosureBox.appendChild(h('div.coverage-grid'));
    for (const row of rows) {
      const kind = row.status === '已检查' ? 'good' : row.status.includes('部分') || row.status === '有跳过项' ? 'warn' : '';
      const detailed = row.details?.length > 1;
      grid.appendChild(h(detailed ? 'div.coverage-card.cv-expanded' : 'div.coverage-card',
        h('div.cv-head', h('b', row.name), PX.tag(row.status, kind)),
        detailed ? h('dl.small.muted.cv-note.cv-parts', row.details.map(([key, text]) =>
          h('div', h('dt', key), h('dd', text)))) : h('div.small.muted.cv-note', row.note),
        h('div.cv-actions', h('button.btn.quiet.small', { type: 'button', onclick: () => openTool(row.page) }, row.action || (row.skipped ? '单独检查' : '查看结果')),
          row.page === 'space' && (space?.denied || space?.protected) && coverage.space_scanned_at ? h('button.btn.quiet.small', { type: 'button',
            onclick: (e) => PX.spaceChart.showIssues({ scanned_at: coverage.space_scanned_at }, e.currentTarget) },
          space.protected ? '跳过原因' : '查看未读位置') : null,
          row.page === 'space' && space ? h('button.btn.quiet.small', { type: 'button', onclick: () => PX.space.changes() }, '占用变化') : null,
          row.extra ? h('button.btn.quiet.small', { type: 'button', onclick: () => openTool(row.extra[0]) }, row.extra[1]) : null)));
    }
    const notes = disclosureBox.appendChild(h('div.coverage-notes.small.muted'));
    if (roots.length) notes.appendChild(h('div.mono-path', '空间统计范围　' + roots.join('、')));
    if (scan?.accounts_denied?.length) notes.appendChild(h('div', '无法读取的账户目录　' + scan.accounts_denied.join('、')));
    if (limits) notes.appendChild(h('div', '内容校验一致的副本才会列入结果。候选文件可能只是大小相同。'));
    notes.appendChild(h('div', '个人文件与查重会跳过系统、应用数据和排除位置。未启用的工具可能保留之前的结果。'));
    panel.appendChild(disclosureBox);
    if (dups?.superseded) {
      panel.appendChild(h('div.coverage-follow', PX.icon('copy'),
        h('div.grow', h('b', '重复文件已单独重新查找'), h('span.small.muted', '本页保留原体检记录，清理方案未追加新分组')),
        h('button.btn.small', { type: 'button', onclick: () => openTool('dups') }, '查看新结果', PX.icon('chev'))));
    } else if (pending || extra || inTool || dups?.file_limit_reached || dups?.read_errors || dups?.references_complete === false) {
      const queue = PX.duplicateQueue(dups);
      const title = continuing ? '正在继续比对候选文件' : queue?.staged ? PX.duplicateQueueTitle(dups)
        : pending ? `还有 ${fmt.count(pending)} 个候选文件待比对`
        : dups.file_limit_reached ? '查重已达到文件数量上限' : extra ? `续查新增 ${fmt.count(extra)} 组相同文件`
          : `已确认 ${fmt.count(dups.groups)} 组内容相同`;
      const reason = continuing ? '只读检查' : pending && !dups.continuation_id ? '待比对清单已失效，可重新查找'
        : queue?.staged ? PX.duplicateQueueDetail(dups) : pending ? (dups.paused ? '已暂停' : dups.timed_out ? '已到时间上限'
        : dups.hash_limit ? `首轮最多读取 ${fmt.bytes(dups.hash_limit)}` : '部分内容未读完')
        : dups.file_limit_reached ? '请缩小范围继续检查' : extra ? '新增结果仅在重复文件页展示'
          : inTool ? `${fmt.count(inTool)} 组程序或工程相关副本只在工具页展示` : '内容相同的副本可能各有用途';
      const next = continuing ? '可以回到重复文件页查看进度或暂停' : pending && !dups.continuation_id ? '原清单已失效，可重新查找'
        : pending ? (inTool ? `${fmt.count(inTool)} 组涉及程序或工程，已单独列出` : '大小相同，内容待确认')
          : extra ? '原方案和勾选保持不变' : '请先确认用途';
      const checked = Number.isInteger(dups.checked_files) && dups.candidates > 0
        ? `内容已核对 ${fmt.count(dups.checked_files)} / ${fmt.count(dups.candidates)} 个` : '';
      const ref = PX.referenceProgress(dups);
      const status = [checked, pending && dups.file_limit_reached ? '列出的文件已达上限' : '', pending && inTool ? `${fmt.count(inTool)} 组涉及程序或工程` : '',
        PX.duplicateSkips(dups),
        dups.references_complete === false ? PX.activeJob?.() === 'dup_references' ? '正在补查工程引用' : (ref ? `工程引用 ${fmt.count(ref.done)} / ${fmt.count(ref.total)} 个位置${ref.waiting ? ' · 可继续' : ''}`
          : '工程引用待核实') : ''].filter(Boolean);
      panel.appendChild(h('div.coverage-follow.has-meter', optional ? PX.icon('copy') : PX.comparisonDial(dups),
        h('div.grow', h('div.follow-title', h('b', title), h('span.small.muted', reason)),
          h('span.small.muted', status.length ? status.join(' · ') : next)),
        h('button.btn.small', { type: 'button', onclick: () => openTool('dups') },
          continuing ? '查看比对进度' : optional ? '查看重复文件' : dups.continuation_id ? '查看并继续比对' : '查看重复文件', PX.icon('chev'))));
    }
  }

  function showFilter(id, move = false) {
    state.filter = id;
    planSearch.query = '';
    state.open.delete('closed:safe');
    state.open.delete('closed:review');
    state.open.delete('closed:info');
    draw(true);
    const selected = document.getElementById('filter-' + id);
    if (move) selected?.scrollIntoView({ block: 'nearest' });
    selected?.focus({ preventScroll: true });
  }
  function overview(c) {
    const selected = selectedItems();
    const impact = PX.planImpact(selected);
    const section = c.appendChild(h('section.impact.result-impact', { 'aria-label': '已选项目的影响' }));
    const roots = state.plan.coverage?.space?.roots || [];
    const drives = PX.state.init.drives || [];
    const checked = new Set(PX.checkupDriveRoots(drives, { selected_drives: roots }));
    const measured = drives.filter((d) => checked.has(d.root) && d.total > 0 && Number.isFinite(d.free));
    section.appendChild(h('div.release-total',
      h('span.small', PX.icon('broom'), '预计直接释放'),
      h('strong.num', PX.directEstimate(impact)),
      h('div.small', impact.directCount ? `${impact.directCount} 项永久清理，不能从回收站还原` : '没有选择永久清理项目')));
    const effects = section.appendChild(h('div.effects-list'));
    effects.appendChild(h('button.impact-choice', { type: 'button', disabled: !selected.length,
      onclick: () => showFilter('selected', true) }, PX.icon('shield'), `核对已选 ${selected.length} 项`, PX.icon('arrow')));
    effects.appendChild(h('span', PX.icon('trash'), '移入回收站', h('b.num', fmt.bytes(impact.bin))));
    effects.appendChild(h('span', PX.icon('sliders'), '系统设置变更', h('b.num', `${impact.changes} 项`)));
    effects.appendChild(h('div.small.muted', impact.binCount ? '移入时不释放空间' : '确认后才会执行'));
    if (measured.length) {
      const capacity = section.appendChild(h('div.disk-snapshot', h('div.small', '磁盘已用比例', h('span', '可用空间'))));
      for (const d of measured) {
        const used = Math.max(0, Math.min(100, 100 * (1 - d.free / d.total)));
        const detail = `${driveName(d)} 已用 ${Math.round(used)}%，可用 ${fmt.bytes(d.free)}，共 ${fmt.bytes(d.total)}`;
        capacity.appendChild(h('div.drive-share', { title: detail, role: 'img', 'aria-label': detail },
          h('b.num', driveName(d)), h('span.capacity-gauge' + (used > 90 ? '.low' : ''),
            h('i', { style: { width: used + '%' } })), h('span.num', fmt.bytes(d.free))));
      }
    }
  }

  const filterKey = (it) => PX.planFilter(it, isSel(it));
  const fitsFilter = (it) => state.filter === 'all' || filterKey(it) === state.filter;
  function reviewPlan(c) {
    const pending = items().filter((it) => it.status === 'pending');
    if (!pending.length) {
      if (!state.report && !items().length) c.appendChild(PX.empty('未发现待处理项目', '可展开“本次检查”了解本次范围和已跳过的位置。'));
      handled(c);
      return;
    }
    const sel = selectedItems(), q = planSearch.query.trim().toLowerCase();
    const counts = { selected: 0, review: 0, blocked: 0, info: 0 };
    for (const it of pending) counts[filterKey(it)]++;
    const filters = [['all', '全部', pending.length], ['selected', '已选', counts.selected],
      ['review', '未选', counts.review], ['blocked', '暂不可处理', counts.blocked], ['info', '占用说明', counts.info]];
    const bar = c.appendChild(h('div.review-head', h('h2', '清理方案'),
      h('div.plan-filters', { role: 'group', 'aria-label': '筛选方案' },
        filters.filter(([k, , n]) => n || k === 'all' || k === 'selected' || k === state.filter)
          .map(([k, label, n]) => h('button', { type: 'button', id: 'filter-' + k, 'aria-pressed': String(state.filter === k),
            onclick: () => showFilter(k) }, label, h('span', n))))));
    bar.appendChild(planSearch.box());
    const details = c.appendChild(h('section', { id: 'checkup-plan-details', 'aria-label': '方案明细' }));
    const controls = details.appendChild(h('div.review-tools'));
    const score = disclosure('score', '按分数勾选', 'score-control');
    if (pending.some(selectable)) {
      controls.appendChild(score);
      if (q || state.filter !== 'all') {
        score.appendChild(h('div.score-bar', '按分数勾选会调整整个方案。请先返回全部项目，以免改动没有显示的勾选。 ',
          h('button.text-link', { type: 'button', onclick: () => showFilter('all') }, '清除筛选并查看全部')));
      } else scoreBar(score);
    }
    if (pending.length > 1) controls.appendChild(PX.sortBar(PLAN_SORT, state.sort, (s) => { state.sort = s; draw(true); }));
    if (state.filter === 'review' && counts.review) {
      details.appendChild(h('p.small.muted', '这里只列出尚未选择的项目。勾选后可在“已选”中核对或取消。'));
    }
    let matched = 0;
    for (const g of state.plan.groups) matched += group(details, g.id, g.name, q);
    if (!matched) details.appendChild(PX.empty(state.filter === 'selected' && !sel.length ? '还没有勾选项目' : '没有匹配的项目',
      '筛选和搜索不会取消其他选择。', h('button.btn', { type: 'button', onclick: () => showFilter('all') }, '查看全部')));
    if (!q && state.filter === 'all') handled(details);
    if (!sel.length) return;
    const impact = PX.planImpact(sel);
    const outside = sel.filter((it) => !fitsFilter(it) || !matchPlanItem(it, q)).length;
    const facts = [impact.directCount && '预计直接释放 ' + PX.directEstimate(impact),
      impact.binCount && '移到回收站 ' + fmt.bytes(impact.bin), impact.changes && `设置变更 ${impact.changes} 项`].filter(Boolean);
    c.appendChild(h('div.actionbar.review-bar',
      h('div.grow', h('b', `已选 ${sel.length} 项`),
        PX.hiddenPicks(outside, () => showFilter('selected', true)),
        h('div.small.muted', facts.join(' · '))),
      h('button.btn', { type: 'button', onclick: () => selectByScore('none') }, '全部取消'),
      h('button.btn.primary', { type: 'button', onclick: execute }, `核对并处理 ${sel.length} 项`, PX.icon('arrow'))));
  }

  // 按分数勾选 + what the numbers mean
  function scoreBar(c) {
    const used = state.plan.threshold;
    const now = scoreMatch();
    const locked = state.status === 'executing';
    const bar = c.appendChild(h('div.score-bar'));
    bar.appendChild(h('div.sb-row', h('b', '按分数勾选'),
      PX.seg([...THRESHOLDS, ['none', '全不选']], now, (t) => { if (!locked) selectByScore(t); }),
      now === null ? h('span.small.muted', '你已经手动调整过勾选') : null,
      // the box changes what the score ticks, so it applies to the current choice at once
      h('label.inline-check.small', h('input', { type: 'checkbox', checked: state.withMine, disabled: locked, onchange: (e) => {
        state.withMine = e.target.checked;
        if (typeof now === 'number') selectByScore(now, !state.withMine); else draw(true);
      } }), '包括我的文件')));
    bar.appendChild(h('div.sb-legend', PX.score(90), h('span', '8–10 建议清理'), PX.score(60), h('span', '5–7 可以考虑'),
      PX.score(30), h('span', '0–4 看你需要')));
    bar.appendChild(h('div.small.muted', `分数用于排序和勾选，不代表文件可以放心删除。本次门槛为 ${used} 分。标注为需单独选择的项目、其他账户文件和受保护的副本不会按分数勾选。`));
  }

  // 仅供了解: what can be done about it instead of deleting
  async function infoAction(it, a) {
    const init = PX.state.init;
    if (a.kind === 'hibernate') {
      const sandbox = !!init.sandbox;
      if (!init.admin && !sandbox) {
        const ok = await PX.confirm({ title: '关闭休眠需要管理员权限', ok: '以管理员身份重启', body: h('div',
          '盘序需要以管理员身份重启，然后再点一次「关闭休眠」。') });
        if (ok) PX.restartAsAdmin();
        return;
      }
      const ok = await PX.confirm({ title: '关闭休眠', ok: '关闭休眠', body: h('div',
        h('div.summary', fmt.bytes(it.size)),
        h('div', '关闭后 Windows 会删除 hiberfil.sys。之后不能再使用「休眠」，「快速启动」也会一起关闭（开机可能慢几秒）。'),
        h('div.small.muted', { style: { marginTop: '8px' } }, '随时可以在「操作记录」里撤销，重新开启休眠。' + (sandbox ? '（演练环境：只是模拟）' : ''))) });
      if (!ok) return;
      try {
        await PX.api.call('hibernate_set', { enabled: false });
        it.status = 'done';
        it.result = '已关闭休眠';
        PX.toast('已关闭休眠');
        PX.state.init.drives = await PX.api.call('drives');
      } catch (e) { PX.fail(e); }
      draw(true);
    } else if (a.kind === 'settings') {
      PX.api.call('open_system_page', { page: a.arg }).catch(PX.fail);
    } else if (a.kind === 'page') {
      PX.go(a.arg);
    } else if (a.kind === 'copy') {
      PX.copyText(a.arg, `已复制：${a.arg}（在 PowerShell 或终端里运行）`);
    } else if (a.kind === 'reveal') {
      PX.reveal(it.location);
    }
  }

  // folders: AI and heuristic suggestions (app data), empty folders, explained locations without an extension
  // (Docker, but not hiberfil.sys); everything else offered by path is a file
  const isFolder = (it) => it.kind === 'app' || (it.kind !== 'service' && it.kind !== 'startup'
    && (it.source === 'ai' || it.source === 'heuristic' || it.category === '空文件夹' ||
    (it.source === 'knowledge' && !/\.[a-z0-9]{2,5}$/i.test(it.location || ''))));

  // the line under a row's title: why it is offered; for 仅供了解, what to do about it
  const rowText = (it) => it.kind === 'dup' ? PX.copyPlanNote(it)
    : it.group === 'info' ? it.advice || it.what || it.why : it.why || it.what;

  function itemRow(list, it) {
    const can = selectable(it) && state.status !== 'executing';
    const box = h('input', { type: 'checkbox', checked: isSel(it), disabled: !can,
      id: 'pick-' + it.id, 'aria-label': '选择 ' + it.title, onclick: (e) => e.stopPropagation(),
      onchange: (e) => { setSel(it, e.target.checked); draw(true); } });
    const src = SOURCE[it.source];
    const flags = h('span.inline-tags');
    if (it.account) flags.appendChild(PX.accountTag(it.account));
    if (src) flags.appendChild(h('span.tag' + (src[1] ? '.' + src[1] : ''), { title: src[2] }, src[0]));
    if (it.unconfirmed) flags.appendChild(PX.tag('还原状态待核实', 'warn', 'warn'));
    else if (it.status === 'done') flags.appendChild(PX.tag(it.result && it.result !== '已移到回收站' ? it.result : '已完成', 'good', 'check'));
    else if (it.status !== 'pending') flags.appendChild(PX.tag(it.result || '未完成', 'warn'));
    else if (it.blocked) {
      flags.appendChild(PX.tag(it.blocked, 'warn', 'lock'));
      if (it.blocked.startsWith('请先关闭')) flags.appendChild(PX.closedButton());
    }
    // the last cleanup left it alone because a running program was using it: close that, then 「执行」 again
    if (it.in_use && it.status === 'pending') {
      flags.appendChild(h('span.tag.warn', { title: '上次因占用而跳过。关闭占用程序后可以再次核对并处理。' },
        PX.icon('lock'), '上次跳过：' + it.in_use));
    }
    if (it.ai && it.ai.verdict_label) flags.appendChild(PX.tag('AI：' + it.ai.verdict_label, it.ai.verdict === 'delete' ? 'good' : it.ai.verdict === 'keep' ? 'warn' : 'info', 'spark'));
    // one file or folder: a button to see it in Explorer right in the row
    const one = it.paths && it.paths.length === 1 ? it.paths[0] : !(it.paths && it.paths.length) && it.location ? it.location : '';
    // every row is built alike: [☐] icon title tags / one line of why · score · size · the same three button slots.
    // What cannot be ticked (a program to uninstall, something only explained) keeps the column, empty.
    const action = { delete: '永久清理', recycle: '移到回收站', disable: '禁用启动项', service: '改为手动' }[it.action];
    if (action && !it.blocked && it.status === 'pending') flags.appendChild(h('span.row-effect', action));
    if (!it.blocked && can && !PX.bulkPlanItem(it)) flags.appendChild(PX.manualSelectionTag(it, isSel(it)));
    const icon = KIND_ICON[it.kind] ? PX.icon(KIND_ICON[it.kind], 'file-ic')
      : one ? PX.fileIcon(one, isFolder(it)) : PX.icon(it.kind === 'dup' ? 'copy' : isFolder(it) ? 'folder' : 'file', 'file-ic');
    const buttons = [];
    if (it.status === 'pending' && it.group === 'info') {
      for (const a of it.actions || []) {
        buttons.push(h('button.btn.small' + (a.kind === 'hibernate' ? '.primary' : ''), { type: 'button',
          onclick: (e) => { e.stopPropagation(); infoAction(it, a); } }, a.label));
      }
    }
    if (it.status === 'pending' && it.action === 'uninstall') {
      buttons.push(PX.apps && PX.apps.uninstalling(it.app_id)
        ? h('button.btn.small.primary', { type: 'button', title: '卸载程序结束后会自动发现；也可以点这里马上检查',
          onclick: (e) => { e.stopPropagation(); PX.apps.check(it.app_id); } }, PX.icon('refresh'), '检查是否卸载完成')
        : h('button.btn.small', { type: 'button', title: '打开它自己的卸载程序，和「设置 > 应用」里卸载一样',
          onclick: (e) => { e.stopPropagation(); if (PX.apps) PX.apps.uninstall(it.app_id); } }, '卸载…'));
    }
    const row = h('div.row.plan-row' + (it.status !== 'pending' ? '.disabled' : ''), {
      onclick: () => {
        if (state.open.has(it.id)) state.open.delete(it.id);
        else { state.open.add(it.id); state.entering = it.id; }  // only a panel that just opened slides in
        draw(true);
        state.entering = null;
      } },
    it.group === 'info' || it.action === 'uninstall' ? h('span.no-box') : box,
    h('div.cell-main',
      h('div.name-line', icon, h('button.item-inspect', { type: 'button', id: 'inspect-' + it.id,
        'aria-expanded': String(state.open.has(it.id)), title: it.title, 'aria-label': '查看详情 ' + it.title },
      h('span.name-text', it.title), PX.icon('chev')), flags),
      it.group === 'info' && it.location ? h('div.sub', PX.pathText(it.location)) : null,
      h('div.why', it.kind === 'dup' ? { style: { overflowWrap: 'anywhere' } } : null, rowText(it)),
      buttons.length ? h('div.info-actions', buttons) : null),
    PX.score(it.score, (it.basis || []).join('\n')),
    h('div.size', it.rule === 'component_store' ? '无法估算' : it.size || it.logical_size > 0 ? fmt.bytes(it.size) : ''),
    PX.rowActions({ path: one, isDir: isFolder(it) || it.kind === 'rule',
      ask: it.account ? null : () => PX.ask({ type: 'plan_item', id: it.id }, it.title) }));
    list.appendChild(row);
    if (state.open.has(it.id)) list.appendChild(detail(it));
  }

  // a duplicate's copies picked by hand, every one of them too (the detail then warns); the backend scores the new
  // choice by the same rules
  async function chooseCopies(it, path, want, box) {
    if (state.status === 'executing') return;
    const wasSelected = PX.sel.has(it);
    const oldPaths = [...(it.paths || [])];
    const remove = new Set(oldPaths);
    want ? remove.add(path) : remove.delete(path);
    if (!remove.size) { box.checked = true; PX.toast('至少留一份要移到回收站的；不想处理这一组，取消它前面的勾选就好'); return; }
    try {
      const fresh = await PX.api.call('plan_dup_choose', { item_id: it.id, remove: [...remove] });
      const nextPaths = new Set(fresh.paths || []);
      for (const p of oldPaths) if (!nextPaths.has(p)) PX.sel.paths.delete(p);
      if (fresh.blocked) {
        for (const p of nextPaths) PX.sel.paths.delete(p);
      } else if (wasSelected) {
        for (const p of nextPaths) PX.sel.paths.add(p);
      }
      Object.assign(it, fresh);
    } catch (e) { PX.fail(e); }
    draw(true);
  }

  // what is behind a row: what it is and what happens, why it scored what it did, and where it is
  function detail(it) {
    const copies = new Map((it.dup_files || []).map((f) => [f.path, f]));  // a duplicate's copies: where each lives
    const all = it.paths && it.paths.length ? it.paths : it.location ? [it.location] : it.locations || [];
    const showAll = state.open.has('paths:' + it.id);
    const dup = it.kind === 'dup';
    const rows = [];
    if (dup) {
      // every copy, in a fixed order: ticked ones go to the Recycle Bin, any of them, all of them too
      const going = new Set(it.paths);
      const editable = it.status === 'pending' && state.status !== 'executing';
      for (const f of it.dup_files || []) {
        const on = going.has(f.path);
        rows.push(PX.placeRow(f.path, { badge: on ? ['移到回收站', 'warn'] : ['保留', 'good'], facts: PX.copyFacts(f, true),
          pick: { checked: on, disabled: !editable, onchange: (want, box) => chooseCopies(it, f.path, want, box) } }));
      }
    } else {
      for (const p of all.slice(0, PX.foldCount(all.length, showAll))) rows.push(PX.placeRow(p, { folder: isFolder(it) || it.kind === 'rule' }));
    }
    const more = dup ? null : PX.foldButton(all.length, showAll, (open) => {
      open ? state.open.add('paths:' + it.id) : state.open.delete('paths:' + it.id);
      draw(true);
    });
    const title = dup ? '这几份副本' : it.kind === 'rule' ? '清理这些位置' : '位置';
    const shown = rowText(it);  // the row already says this: never again below
    const fact = (text) => (text && text !== shown ? text : '');
    const everyCopy = dup && !it.keep && it.status === 'pending';
    const canExclude = it.status === 'pending' && isFolder(it) && it.kind === 'paths' && all.length === 1 && !it.blocked;
    return PX.detailPanel({
      action: it.status === 'pending' ? it.action : null,
      warn: everyCopy ? `你选了全部 ${(it.dup_files || []).length} 份：这个文件一份都不保留，只能从回收站还原。` : it.caution,
      facts: [dup && ['判重依据', PX.dupPreviews.proof({ size: it.dup_size, content_id: it.content_id, files: it.dup_files })],
        ['是什么', fact(it.what)], ['是哪些程序的', PX.appsText(it.apps)],
        ['AI 认为它是', fact(it.ai && it.ai.what), 'ai'], ['建议', fact(it.advice)],
        ['占用空间', PX.sizeDifference(it)], ['大小说明', it.size_note], ['还要知道', fact(it.effect)]],
      // 「很久没动过的大文件：1.9 年没有修改过」 when the row says 「1.9 年没有修改过」: once is enough
      score: { score: it.score, basis: (it.basis || []).filter((l) => l !== shown && l.replace(/^[^：]{1,12}：/, '') !== shown) },
      places: { title, note: dup ? `${(it.dup_files || []).length} 份，勾选的移到回收站` : all.length > 1 ? `${all.length} 项` : '', rows, more },
      actions: canExclude ? [PX.excludeButton(all[0], () => reload(), '加入排除（以后不再提示）')] : null,
      enter: state.entering === it.id,
    });
  }

  function group(c, id, name, q) {
    const rows = items().filter((it) => it.group === id && it.status === 'pending' && fitsFilter(it) && matchPlanItem(it, q));  // handled ones: see handled()
    if (!rows.length) return 0;
    const closed = !q && state.open.has('closed:' + id);
    const flip = (key) => (open) => { open ? state.open.add(key) : state.open.delete(key); draw(true); };
    const sec = c.appendChild(h('section.group-card.' + GROUP[id][0], { id: 'group-' + id }));
    const blocked = state.filter === 'blocked';
    const bytes = rows.reduce((sum, it) => sum + (it.size || 0), 0);
    sec.appendChild(PX.foldHead('div.gc-head', !closed, (open) => flip('closed:' + id)(!open),
      h('i.sw.' + GROUP[id][0]), h('h2', blocked ? '暂不可处理' : GROUP[id][2] || name), h('span.gc-count', `${rows.length} 项`),
      h('span.gc-note', blocked ? '请查看每项的保护、权限或占用提示。' : GROUP[id][1]),
      bytes ? h('span.gc-size', h('span.small.muted', '涉及 '), fmt.bytes(bytes)) : null));
    if (closed) return rows.length;
    const list = sec.appendChild(h('div.list'));
    const cats = [];
    for (const it of rows) { let cat = cats.find((x) => x.name === it.category); if (!cat) cats.push(cat = { name: it.category, rows: [] }); cat.rows.push(it); }
    for (const cat of cats) {
      cat.rows = PX.sortRows(cat.rows, PLAN_SORT, state.sort, 'size');
      const can = cat.rows.filter((it) => selectable(it) && PX.bulkPlanItem(it) && state.status !== 'executing');
      const personal = cat.rows.some((it) => it.personal) && !CAT_PAGE[cat.name];
      const page = CAT_PAGE[cat.name] || (personal ? ['mine', '我的文件'] : null);
      // programs are uninstalled one at a time: their category has no box to tick them all
      const tickable = can.length > 0;
      // 仅供了解 has a single category that only repeats the card's title: no sub-heading then
      if (!(id === 'info' && cats.length === 1)) {
        list.appendChild(h('div.cat-head', { id: catAnchor(id, cat.name) },
          tickable ? PX.groupBox(can.length, can.filter(isSel).length, (on) => { for (const it of can) setSel(it, on); draw(true); },
            '批量勾选「' + cat.name + '」中可批量选择的项目') : h('span.group-box-gap'),
          h('div.cat-title', h('b', cat.name), h('span.muted.small', `${cat.rows.length} 项` + (cat.rows.some((it) => it.size)
            ? ` · ${fmt.bytes(cat.rows.reduce((s, it) => s + (it.size || 0), 0))}` : ''))),
          page && id !== 'info' ? h('button.btn.quiet.small.go', { type: 'button', title: `在「${page[1]}」里看全部细节`, onclick: () => openTool(page[0]) },
            `去「${page[1]}」`, PX.icon('chev')) : null));
      }
      const key = 'cat:' + id + cat.name;
      const open = !!q || state.open.has(key);
      const cap = cat.name === '重复文件' ? 40 : cat.rows.length;
      cat.rows.slice(0, Math.min(cap, PX.foldCount(cat.rows.length, open))).forEach((it) => itemRow(list, it));
      if (open && cat.rows.length > cap) list.appendChild(h('button.fold', { type: 'button', onclick: () => openTool('dups') },
        `已显示前 ${cap} 项，在重复文件页筛选完整结果`));
      const more = q ? null : PX.foldButton(Math.min(cap, cat.rows.length), open, flip(key));
      if (more) list.appendChild(more);
    }
    return rows.length;
  }

  function draw(keepScroll) {
    if (!root || !PX.isCurrent('home')) return;
    if (planSearch.composing) return;
    const focusId = root.contains(document.activeElement) ? document.activeElement.id : '';
    const focusSel = planSearch.captureFocus();
    const main = document.getElementById('main');
    const top = main.scrollTop;
    const c = PX.clear(root);
    checkupHeader(c);
    if (state.status === 'running' || state.status === 'executing') stepper(c);
    if (state.status === 'running') PX.scanFeed.mount(c);
    reportBox(c);
    if (state.plan && state.status === 'done') {
      const p = state.plan;
      if (p.resumed) c.appendChild(PX.notice('已保留提权前的检查结果，新增或范围变化的项目需要重新勾选。空间统计仍可能有访问受限的位置。', 'info'));
      const receipt = PX.reviewReceipt(p.ai);
      if (receipt) c.appendChild(receipt);
      else if (p.ai?.errors?.length) c.appendChild(PX.notice('部分 AI 复核未完成。' + p.ai.errors[0], 'info'));
      if (!state.report || selectedItems().length) overview(c);
      toolCoverage(c);
      reviewPlan(c);
    }
    if (focusId) document.getElementById(focusId)?.focus({ preventScroll: true });
    planSearch.restoreFocus(focusSel);
    main.scrollTop = keepScroll ? top : 0;
  }

  // Releasing a process lock changes availability, never the user's permanent-deletion scope.
  async function applyRunning(changed) {
    if (!changed || !changed.length || !state.plan) return 0;
    let fresh;
    try { fresh = await PX.api.call('plan'); } catch (e) { return 0; }
    if (!fresh || fresh.id !== state.planId) return 0;
    state.plan = fresh;
    let released = 0;
    for (const it of fresh.items) {
      if (!changed.includes(it.id)) continue;
      if (!selectable(it)) PX.sel.set(it, false);
      else released++;
    }
    PX.junk?.syncRail(fresh);
    draw(true);
    return released;
  }
  const waitingForPrograms = () => items().some((it) => it.status === 'pending' && it.blocked && it.blocked.startsWith('请先关闭'));

  PX.home = { state, checkup, adopt, applyRunning, waitingForPrograms, reload,
    selectedImpact: () => state.plan ? PX.planImpact(selectedItems()) : null };
  // the tool pages may have cleaned something since: always take the plan's current statuses
  PX.pages.home = { render(container) { root = container; draw(); loadExisting(); } };
})();
