/* 垃圾清理: rule-based scan, selection, permanent cleanup of disposable files. */
(function () {
  'use strict';
  const { h, fmt } = PX;

  const state = { status: 'idle', results: {}, selected: PX.sel.rules, progress: {}, expanded: new Set(),
    openGroups: new Set(), lastClean: null, jobId: null, touched: false, filter: 'all', chartOpen: false, sort: { key: 'size', dir: 'desc' } };
  const search = PX.makeSearch('搜索规则或程序', () => rerender(true));
  function edited() { state.touched = true; PX.sel.followRules = false; }

  const rules = () => PX.state.init.rules;
  const ruleById = (id) => rules().find((r) => r.id === id);
  const matchRule = (r, q) => {
    if (!q) return true;
    const res = state.results[r.id] || {};
    const hay = [r.name, r.description, r.note, res.error, res.size_note, res.blocked, ...(r.processes || []), PX.appsText(res.apps), ...(res.locations || [])]
      .filter(Boolean).join(' ').toLowerCase();
    return hay.includes(q);
  };
  const SORT = {
    size: { label: '大小', kind: 'num', get: (r) => (state.results[r.id] || {}).size ?? null },
    score: { label: '建议清理度', kind: 'num', get: (r) => (state.results[r.id] || {}).score ?? null },
    name: { label: '名称', kind: 'text', get: (r) => r.name },
    order: { label: '规则顺序', kind: 'num', dir: 'asc', words: ['和规则列表一样的顺序', '倒序'], get: (r) => rules().indexOf(r) },
  };

  const status = (rule) => PX.junkStatus(rule, state.results[rule.id], PX.state.init.admin);
  const visible = (rule) => status(rule).visible;
  const ready = (rule) => status(rule).ready;
  const selected = () => rules().filter((r) => state.selected.has(r.id) && ready(r));
  function estimate(rows) {
    let direct = 0, unmeasured = 0;
    for (const rule of rows) {
      if (!ready(rule)) continue;
      if (status(rule).unknown) unmeasured++; else direct += state.results[rule.id].size;
    }
    return { direct, unmeasured };
  }
  function fitsFilter(rule) {
    const s = status(rule);
    if (state.filter === 'selected') return state.selected.has(rule.id) && s.ready;
    if (state.filter === 'manual') return s.ready && !s.bulk;
    if (state.filter === 'blocked') return !!s.reason;
    return true;
  }
  function showFilter(filter) {
    state.filter = filter;
    search.query = '';
    rerender(true);
    document.getElementById('junk-filter-' + filter)?.focus();
  }

  function syncRail(plan) {
    // Home can restore or change ticks before this tool has loaded any rows.
    const total = plan ? PX.planRuleBytes(plan, state.selected) : Object.keys(state.results).length ? estimate(selected()).direct : null;
    if (PX.state.junkTotal === total) return;
    PX.state.junkTotal = total;
    PX.renderRail();
  }

  function adopt(rows) {
    state.results = Object.fromEntries(rows.map((row) => [row.id, row]));
    if (!state.touched) {
      PX.sel.replace(state.selected, rules().filter((r) => state.results[r.id]?.selected && status(r).bulk && (state.results[r.id].size || 0) > 0).map((r) => r.id));
    } else {
      for (const id of [...state.selected]) {
        const rule = ruleById(id);
        if (!rule || !ready(rule)) state.selected.delete(id);
      }
    }
    state.status = 'done';
    syncRail();
  }

  async function loadExisting() {
    if (state.status === 'scanning' || state.status === 'cleaning') return;
    try {
      const rows = await PX.api.call('junk_result');
      if (rows !== null) { adopt(rows); rerender(true); }
    } catch (e) { PX.fail(e); }
  }

  async function scan() {
    if (state.status === 'scanning' || state.status === 'cleaning') return;
    if (PX.workBlocked()) return;
    state.status = 'scanning';
    state.progress = {};
    rerender();
    try {
      const rows = await PX.api.run('junk_scan', {}, (p) => { state.progress = p; rerender(true); },
        (jobId) => { state.jobId = jobId; });
      state.filter = 'all';
      state.lastClean = null;
      PX.sel.reconcileRules(rows);
      adopt(rows);
      await PX.home?.reload();
      const changes = rows.filter((r) => r.reset_pick).length;
      if (changes) PX.toast(`${changes} 项新增或范围有变化，需要单独核对。其他有效勾选已保留。`);
    } catch (e) {
      state.status = Object.keys(state.results).length ? 'done' : 'idle';
      if (!e.cancelled) PX.fail(e);
    }
    state.jobId = null;
    syncRail();
    rerender();
    if (PX.isCurrent('home')) PX.refresh('home');
  }

  async function clean() {
    if (state.status !== 'done' || PX.workBlocked()) return;
    const ids = selected().map((r) => r.id);
    if (!ids.length) return;
    const list = h('div.confirm-list');
    const warnings = [];
    for (const id of ids) {
      const r = ruleById(id);
      const res = state.results[id];
      list.appendChild(h('div.row', h('div.name', h('div', r.name),
        PX.sizeDifference(res) ? h('div.small.muted', PX.sizeDifference(res)) : null,
        res.size_note ? h('div.small.muted', res.size_note) : null),
      h('div.size', res.size === null ? '无法预估' : fmt.bytes(res.size))));
      if (r.note && id !== 'recycle_bin') warnings.push(r.name + '：' + r.note);
    }
    const body = h('div',
      h('div.summary', '预计直接释放 ' + PX.directEstimate(estimate(selected()))),
      ids.includes('recycle_bin')
        ? PX.notice('将清空所有磁盘的回收站，原有文件无法还原。' + (ids.length > 1 ? '其他选中项也会直接删除。' : ''), 'warn')
        : h('div', '选中的文件会直接删除，不经过回收站。请确认不再需要这些文件。'),
      list,
      warnings.map((w) => PX.notice(w)));
    const ok = await PX.confirm({ title: `确认永久清理 ${ids.length} 项`, body, ok: '永久清理', okKind: 'destructive' });
    if (!ok) return;
    state.status = 'cleaning';
    state.progress = {};
    state.lastClean = null;
    rerender();
    try {
      const result = await PX.api.run('junk_clean', { rule_ids: ids }, (p) => { state.progress = p; rerender(true); },
        (jobId) => { state.jobId = jobId; });
      state.lastClean = result;
      state.selected.clear();
      edited();
      state.filter = 'all';
      search.query = '';
    } catch (e) {
      if (!e.cancelled) PX.fail(e);
    }
    state.status = 'done';
    state.jobId = null;
    try {
      const rows = await PX.api.call('junk_result');
      if (rows !== null) adopt(rows);
      if (PX.state.init.sandbox && ids.includes('recycle_bin')) await PX.sandbox.refresh();
      PX.state.init.drives = await PX.api.call('drives');
    } catch (e) { /* keep current state */ }
    PX.refreshNav?.();
    if (PX.home) PX.home.reload();
    rerender();
    if (state.lastClean && PX.isCurrent('junk')) {
      root?.querySelector('.result')?.scrollIntoView({ block: 'nearest' });
    }
  }

  // the biggest item sets the scale of the size meters
  let largest = 1;

  // where the junk is, per group: the ticked part and the rest
  function overview(container) {
    const rows = [];
    for (const g of PX.state.init.groups) {
      let sel = 0, rest = 0;
      for (const r of rules().filter((x) => x.group === g.id && ready(x))) {
        const size = state.results[r.id].size || 0;
        if (state.selected.has(r.id)) sel += size; else rest += size;
      }
      if (sel + rest > 0) {
        rows.push({ label: g.name, onclick: () => PX.flash(document.getElementById('junk-' + g.id)),
          parts: [{ value: sel, cls: 's-hi', title: sel ? '已选 ' + fmt.bytes(sel) : '' }, { value: rest, cls: 's-lo', title: rest ? '没选 ' + fmt.bytes(rest) : '' }] });
      }
    }
    if (rows.length < 2) return;
    rows.sort((a, b) => b.parts[0].value + b.parts[1].value - a.parts[0].value - a.parts[1].value);
    const chart = container.appendChild(h('details.fold-chart',
      h('summary', PX.icon('chev'), '按类别查看可选大小'),
      PX.barList(rows, [['s-hi', '已选'], ['s-lo', '未选']])));
    chart.open = state.chartOpen;
    chart.ontoggle = () => { if (chart.isConnected) state.chartOpen = chart.open; };
  }

  function row(rule, busy) {
    const res = state.results[rule.id];
    const { reason: blocked, bulk } = status(rule);
    const checked = state.selected.has(rule.id);
    const flags = h('div.flags');
    if (blocked) flags.appendChild(PX.tag(blocked, blocked.startsWith('需要') ? 'info' : 'warn', blocked.startsWith('需要') ? 'lock' : 'warn'));
    if (res.running?.length && res.available) flags.appendChild(PX.closedButton());
    if (!blocked) {
      if (res.needs_admin) flags.appendChild(PX.tag('部分需要管理员', 'info', 'lock'));
      if (!bulk) flags.appendChild(PX.manualSelectionTag(res, checked));
      if (res.held?.length || res.busy_files) flags.appendChild(PX.tag('已扣除占用部分', 'info'));
      if (res.unreadable || res.error) flags.appendChild(PX.tag('部分未查到', 'warn'));
    }
    if (rule.slow) flags.appendChild(PX.tag('耗时较长'));
    const box = h('input', { type: 'checkbox', checked, disabled: !!blocked || !!busy, 'aria-label': '选择 ' + rule.name,
      onclick: (e) => e.stopPropagation(),
      onchange: (e) => { edited(); e.target.checked ? state.selected.add(rule.id) : state.selected.delete(rule.id); syncRail(); rerender(true); } });
    const sizeText = blocked && !res.size ? '—' : res.size == null ? '无法估算' : fmt.bytes(res.size);
    const isOpen = state.expanded.has(rule.id);
    const toggle = () => {
      isOpen ? state.expanded.delete(rule.id) : state.expanded.add(rule.id);
      rerender(true);
      document.getElementById('junk-detail-' + rule.id)?.focus({ preventScroll: true });
    };
    const el = h('div.row.junk-row' + (blocked ? '.disabled' : '') + (isOpen ? '.open' : ''), {
      onclick: toggle,
    }, box, h('div.cell-main', h('button.rule-toggle', { id: 'junk-detail-' + rule.id, type: 'button',
      'aria-expanded': String(isOpen), onclick: (e) => { e.stopPropagation(); toggle(); } }, rule.name),
    h('div.desc', rule.description), flags.childElementCount ? flags : null),
    !blocked ? PX.score(res.score) : h('span'),
    h('div.size', sizeText, res.size ? PX.meter(res.size / largest, checked ? 's-hi' : '') : null),
    h('button.btn.quiet.small.ask-rule', { type: 'button', title: '问 AI', onclick: (e) => { e.stopPropagation(); PX.ask({ type: 'rule', id: rule.id }, rule.name); } },
      PX.icon('spark'), '问 AI'),
    PX.icon('chev', 'row-chev'));
    const out = [el];
    if (state.expanded.has(rule.id)) {
      const locs = res.locations || [];
      out.push(PX.detailPanel({
        warn: rule.note,
        action: 'delete',
        score: { score: res.score, basis: res.basis || [] },
        facts: [['有多少', res.count ? `${fmt.count(res.count)} 个文件，共 ${fmt.bytes(res.size || 0)}` : ''],
          ['是哪些程序的', PX.appsText(res.apps)],
          ['为什么不能选', blocked],
          ['正在使用', res.running?.join('、')],
          ['已保留的缓存', (res.held || []).slice(0, 8).map((x) => x.app).join('、')],
          ['未读取的位置', res.unreadable ? fmt.count(res.unreadable) + ' 处' : ''],
          ['扫描范围', res.error === blocked ? '' : res.error],
          ['占用空间', PX.sizeDifference(res)],
          ['大小说明', res.size_note],
          ['怎么清理', rule.mode === 'recycle_bin' ? '清空所有磁盘的回收站' : rule.mode === 'command' ? '通过系统命令清理' : locs.length ? '' : '没有找到对应的位置']],
        places: { title: '清理这些位置', note: locs.length > 1 ? `${locs.length} 个` : '', rows: locs.map((loc) => PX.placeRow(loc, { folder: true })) },
      }));
    }
    return out;
  }

  let root = null;
  function rerender(soft) {
    if (!root || !PX.isCurrent('junk')) return;
    if (search.composing) return;
    const focusSel = search.captureFocus();
    const main = document.getElementById('main');
    const top = main.scrollTop;
    PX.clear(root);
    draw(root);
    search.restoreFocus(focusSel);
    if (soft) main.scrollTop = top;
  }

  function draw(container) {
    const init = PX.state.init;
    const busy = state.status === 'scanning' || state.status === 'cleaning';
    const hasResults = Object.keys(state.results).length > 0;
    const available = rules().filter(ready), chosen = selected();
    const summary = estimate(available);
    const measured = summary.unmeasured ? `已估算 ${fmt.bytes(summary.direct)}，另有 ${summary.unmeasured} 项大小未知`
      : `合计 ${fmt.bytes(summary.direct)}`;
    const head = h('div.page-head',
      h('div.grow', h('h1', '垃圾清理'),
        h('div.sub', state.status === 'done'
          ? `可选 ${available.length} 项 · ${measured}。已排除检测到的占用和受限部分。`
          : state.status === 'cleaning' ? '正在清理' : state.status === 'scanning' ? '正在扫描' : '查看临时文件和应用缓存，确认后才会永久清理。')),
      h('div.actions',
        PX.home?.state.plan ? h('button.btn.quiet', { type: 'button', onclick: () => PX.go('home') }, '回到清理方案') : null,
        hasResults || busy ? h('button.btn', { type: 'button', disabled: busy, onclick: scan }, PX.icon('refresh'), '重新扫描') : null));
    container.appendChild(head);
    if (!init.admin) {
      container.appendChild(PX.notice('普通权限可以检查大部分应用缓存。查看受限的系统临时文件需以管理员身份重启。', 'info',
        h('button.btn.small', { type: 'button', disabled: busy, onclick: PX.restartAsAdmin }, '以管理员身份重启')));
    }
    if (state.lastClean) {
      const lc = state.lastClean;
      const skipped = lc.rules.filter((r) => r.skipped);
      const inUse = lc.rules.reduce((s, r) => s + (r.in_use || 0), 0);
      const failed = lc.rules.reduce((s, r) => s + (r.failed || 0), 0);
      const notes = [];
      if (inUse) notes.push(`${fmt.count(inUse)} 个文件正在被使用，已跳过`);
      if (failed - inUse > 0) notes.push(`${fmt.count(failed - inUse)} 个文件未能清理，详见操作记录`);
      for (const r of lc.rules) {
        if (r.recycle) notes.push(PX.recycleSummary(r.recycle));
        if (r.partial_admin) notes.push(`${r.name} 中的系统目录需要管理员权限`);
      }
      for (const r of skipped) notes.push(`${r.name}：${r.skipped}`);
      // caches found by structure: a running app keeps all of its caches
      for (const r of lc.rules.filter((x) => (x.held || []).length)) {
        notes.push(`${r.held.length} 个程序正在运行或无法确认占用，已保留其缓存（${r.held.slice(0, 5).map((x) => x.app.split('\\').pop()).join('、')}${r.held.length > 5 ? ' 等' : ''}）。关闭后可重新扫描`);
      }
      const noneRan = lc.rules.length && skipped.length === lc.rules.length;
      container.appendChild(h('div.result', h('div.big', fmt.bytes(lc.freed)),
        h('div.grow', { role: 'status' }, h('b', noneRan ? '本次未清理' : '已释放'),
          notes.length ? notes.map((note) => h('div.small.muted', note)) : h('div.small.muted', '全部完成')),
        h('button.btn.quiet', { type: 'button', onclick: () => PX.go('history') }, '查看记录')));
    }
    if (busy) {
      const p = state.progress;
      const frac = p.total ? (p.index || 0) / p.total : null;
      container.appendChild(h('div.working',
        h('div.line', state.status === 'cleaning' ? h('span.big', fmt.bytes(p.freed || 0)) : null,
          h('span.muted', state.status === 'cleaning' ? '已释放' : '正在检查'),
          state.jobId ? h('button.btn.small', { type: 'button', onclick: () => PX.api.cancel(state.jobId) }, '停止') : null),
        PX.progressBar(frac, 'junk'), h('div.cur', p.current || '')));
    }
    if (state.status === 'idle' && !Object.keys(state.results).length) {
      container.appendChild(PX.toolIntro('broom', '先扫描，再决定清理哪些内容',
        '扫描只读取本机信息。你可以查看每项的路径、评分依据和清理影响。',
        [['建议先做', '保存正在编辑的文件。浏览器和应用仍在运行时，相关缓存可能会跳过。'],
          ['需单独选择', '回收站、故障报告和部分开发缓存可能仍有用途。清空回收站会影响所有磁盘。']],
        [h('button.btn.primary', { type: 'button', onclick: scan }, PX.icon('scan'), '扫描垃圾文件'),
          PX.helpButton('开发缓存', '缓存可以清吗')]));
      return;
    }
    if (!Object.keys(state.results).length) return;

    const visibleRules = rules().filter(visible);
    largest = Math.max(1, ...visibleRules.map((r) => state.results[r.id].size || 0));
    const q = search.query.trim().toLowerCase();
    if (!busy && !q && state.filter === 'all') overview(container);
    const types = [['all', '全部', visibleRules.length], ['selected', '已选', chosen.length],
      ['manual', '需单独选择', available.filter((r) => !status(r).bulk).length],
      ['blocked', '暂不可处理', visibleRules.length - available.length]];
    const bar = container.appendChild(h('div.review-head.junk-filters',
      h('div.plan-filters', { role: 'group', 'aria-label': '筛选清理规则' },
        types.map(([key, label, count]) => h('button', { type: 'button', id: 'junk-filter-' + key,
          'aria-pressed': String(state.filter === key), onclick: () => showFilter(key) }, label, h('span', count))))));
    bar.appendChild(search.box());
    container.appendChild(h('div.list-tools.junk-tools',
      h('span.small.muted', PX.home?.state.plan ? '与首页共用勾选。点名称看位置和依据。' : '点名称查看清理位置、影响和评分依据。'),
      visibleRules.length > 1 ? PX.sortBar(SORT, state.sort, (s) => { state.sort = s; rerender(true); }) : null));
    let matchedGroups = 0;
    for (const g of init.groups) {
      const inGroup = rules().filter((r) => r.group === g.id && fitsFilter(r) && matchRule(r, q));
      if (!inGroup.length) continue;
      matchedGroups += 1;
      const shown = PX.sortRows(inGroup.filter(visible), SORT, state.sort, 'size');
      const hidden = inGroup.length - shown.length;
      const gsize = shown.some(ready) ? PX.directEstimate(estimate(shown)) : '';
      const can = busy ? [] : shown.filter((r) => status(r).bulk);
      const box = PX.groupBox(can.length, can.filter((r) => state.selected.has(r.id)).length, (on) => {
        edited();
        for (const r of can) on ? state.selected.add(r.id) : state.selected.delete(r.id);
        syncRail();
        rerender(true);
      }, '选择「' + g.name + '」中允许批量选择的项目');
      const sec = h('section.group.junk-group', { id: 'junk-' + g.id }, h('div.group-head.with-box',
        can.length ? box : h('span.group-box-gap'), h('h2', g.name),
        can.length ? h('span.small.muted', `可批选 ${can.length} 项`) : null, h('span.size', gsize)));
      const list = sec.appendChild(h('div.list'));
      for (const r of shown) for (const el of row(r, busy)) list.appendChild(el);
      if (hidden) {
        if (q || state.openGroups.has(g.id)) {
          for (const r of inGroup.filter((x) => !visible(x))) {
            list.appendChild(h('div.row.junk-row.disabled', h('span'), h('div.cell-main', h('div.name', r.name), h('div.desc', r.description)),
              h('div.flags'), h('div.size.faint', '未发现'), h('span'), h('span')));
          }
        } else {
          list.appendChild(h('button.fold', { type: 'button', onclick: () => { state.openGroups.add(g.id); rerender(true); } },
            `另有 ${hidden} 项未发现可清理的内容`));
        }
      }
      container.appendChild(sec);
    }
    if (!matchedGroups) container.appendChild(PX.empty('当前筛选下没有项目', '其他勾选仍然保留。',
      h('button.btn', { type: 'button', onclick: () => showFilter('all') }, '查看全部')));
    const n = chosen.length;
    const outside = chosen.filter((r) => !fitsFilter(r) || !matchRule(r, q)).length;
    if (n || state.status === 'cleaning') {
      container.appendChild(h('div.actionbar.review-bar',
        h('div.grow', h('b', `已选 ${n} 项`),
          PX.hiddenPicks(outside, () => showFilter('selected')),
          h('div.small.muted', '预计直接释放 ' + PX.directEstimate(estimate(chosen)) + ' · 不经过回收站')),
        !busy && n ? h('button.btn', { type: 'button', onclick: () => { edited(); state.selected.clear(); syncRail(); rerender(true); } }, '全部取消') : null,
        h('button.btn.primary', { type: 'button', disabled: !n || busy, onclick: clean }, PX.icon('broom'),
          state.status === 'cleaning' ? '正在清理…' : `核对并清理 ${n} 项`)));
    }
  }

  // fresh 「请先关闭」 state from the backend (no rescan): unlock rows whose program was closed
  function applyRunning(running) {
    let changed = false;
    for (const [id, procs] of Object.entries(running || {})) {
      const res = state.results[id];
      if (!res || (res.running || []).join() === procs.join()) continue;
      res.running = procs;
      if (!procs.length && res.blocked?.startsWith('请先关闭')) res.blocked = null;
      changed = true;
      const rule = ruleById(id);
      res.selected = !!res.eligible && !res.review_changed && !procs.length && PX.points(res.score) >= (PX.state.init.settings.checkup.auto_threshold ?? 7);
      if (procs.length) state.selected.delete(id);
      else if (res.selected && !state.touched && ready(rule) && (res.size || 0) > 0) state.selected.add(id);
    }
    if (!changed) return;
    syncRail();
    rerender(true);
  }
  const waitingForPrograms = () => Object.values(state.results).some((r) => r.running && r.running.length);
  // something was cleaned elsewhere (首页): scan again next time this page is shown
  function invalidate() {
    if (state.status === 'scanning' || state.status === 'cleaning') return;
    state.status = 'idle';
    state.results = {};
    PX.state.junkTotal = null;
    PX.renderRail();
  }

  async function reload({ elevated = false } = {}) {
    if (state.status === 'scanning' || state.status === 'cleaning') return;
    try {
      const rows = await PX.api.call('junk_result');
      if (elevated) PX.sel.reconcileRules(rows || []);
      if (rows !== null) { adopt(rows); rerender(true); return; }
    } catch (e) { if (elevated) PX.sel.rules.clear(); }
    invalidate();
  }

  PX.junk = { state, scan, syncRail, applyRunning, waitingForPrograms, invalidate, reload };
  PX.pages.junk = {
    render(container) {
      root = container;
      draw(container);
      loadExisting();
    },
  };
})();
