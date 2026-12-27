/* 垃圾清理: rule-based scan, selection, permanent cleanup of disposable files. */
(function () {
  'use strict';
  const { h, fmt } = PX;

  const state = { status: 'idle', results: {}, selected: PX.sel.rules, progress: {}, expanded: new Set(),
    openGroups: new Set(), lastClean: null, jobId: null, touched: false, sort: { key: 'size', dir: 'desc' } };
  const search = PX.makeSearch('搜索规则或程序', () => rerender(true));

  const rules = () => PX.state.init.rules;
  const ruleById = (id) => rules().find((r) => r.id === id);
  const matchRule = (r, q) => {
    if (!q) return true;
    const res = state.results[r.id] || {};
    const hay = [r.name, r.description, ...(r.processes || []), PX.appsText(res.apps), ...(res.locations || [])]
      .filter(Boolean).join(' ').toLowerCase();
    return hay.includes(q);
  };
  const SORT = {
    size: { label: '大小', kind: 'num', get: (r) => (state.results[r.id] || {}).size ?? null },
    score: { label: '建议清理度', kind: 'num', get: (r) => (state.results[r.id] || {}).score ?? null },
    name: { label: '名称', kind: 'text', get: (r) => r.name },
    order: { label: '规则顺序', kind: 'num', dir: 'asc', words: ['和规则列表一样的顺序', '倒序'], get: (r) => rules().indexOf(r) },
  };

  function blockedReason(rule, res) {
    if (!res) return '';
    if (res.scope_blocked) return res.error || '已排除';
    if (rule.admin && !PX.state.init.admin) return '需要管理员权限';
    if (res.running && res.running.length) return '请先关闭 ' + rule.name;
    return '';
  }
  function visible(rule) {
    const res = state.results[rule.id];
    if (!res) return false;
    if (res.scope_blocked) return true;
    if (rule.admin && !PX.state.init.admin) return true; // show what elevation would unlock
    return res.available && (res.size === null || res.size > 0 || res.count > 0 || rule.mode === 'command');
  }
  function total() {
    let sum = 0;
    for (const r of rules()) {
      const res = state.results[r.id];
      if (res && res.size && !blockedReason(r, res).startsWith('需要')) sum += res.size;
    }
    return sum;
  }
  // what the default selection would free right now (shown on the overview and the rail)
  function recommended() {
    let sum = 0;
    for (const r of rules()) {
      const res = state.results[r.id];
      if (res && res.size && res.selected && visible(r) && !blockedReason(r, res)) sum += res.size;
    }
    return sum;
  }
  function selectedSize() {
    let sum = 0;
    for (const id of state.selected) { const res = state.results[id]; if (res && res.size) sum += res.size; }
    return sum;
  }

  function syncRail(plan) {
    // Home can restore or change ticks before this tool has loaded any rows.
    const total = plan ? PX.planRuleBytes(plan, state.selected) : Object.keys(state.results).length ? selectedSize() : null;
    if (PX.state.junkTotal === total) return;
    PX.state.junkTotal = total;
    PX.renderRail();
  }

  function adopt(rows) {
    state.results = Object.fromEntries(rows.map((row) => [row.id, row]));
    if (!state.touched) {
      PX.sel.replace(state.selected, rules().filter((r) => state.results[r.id]?.selected && visible(r)
        && !blockedReason(r, state.results[r.id]) && (state.results[r.id].size || 0) > 0).map((r) => r.id));
    } else {
      for (const id of [...state.selected]) {
        const rule = ruleById(id);
        if (!rule || !visible(rule) || blockedReason(rule, state.results[id])) state.selected.delete(id);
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
      adopt(rows);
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
    const ids = [...state.selected];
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
      h('div.summary', '约 ' + fmt.bytes(selectedSize())),
      ids.includes('recycle_bin')
        ? PX.notice('将清空所有磁盘的回收站，原有文件无法还原。' + (ids.length > 1 ? '其他选中项也会直接删除。' : ''), 'warn')
        : h('div', '选中的文件会直接删除，不经过回收站。请确认不再需要这些文件。'),
      list,
      warnings.map((w) => PX.notice(w)));
    const ok = await PX.confirm({ title: `清理 ${ids.length} 项`, body, ok: '开始清理', okKind: 'primary' });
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
      state.touched = false;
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
      for (const r of rules().filter((x) => x.group === g.id && visible(x))) {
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
    container.appendChild(PX.chartCard('垃圾都在哪里', '点一行跳到那一组', PX.barList(rows, [['s-hi', '已选'], ['s-lo', '没选']])));
  }

  function row(rule, busy) {
    const res = state.results[rule.id];
    const blocked = blockedReason(rule, res);
    const checked = state.selected.has(rule.id);
    const flags = h('div.flags');
    if (blocked) flags.appendChild(PX.tag(blocked, blocked.startsWith('需要') ? 'info' : 'warn', blocked.startsWith('需要') ? 'lock' : 'warn'));
    if (blocked && blocked.startsWith('请先关闭')) flags.appendChild(PX.closedButton());
    else if (res.needs_admin) flags.appendChild(PX.tag('部分需要管理员', 'info', 'lock'));
    if (rule.slow) flags.appendChild(PX.tag('耗时较长'));
    const box = h('input', { type: 'checkbox', checked, disabled: !!blocked || !!busy, 'aria-label': '选择 ' + rule.name,
      onclick: (e) => e.stopPropagation(),
      onchange: (e) => { state.touched = true; e.target.checked ? state.selected.add(rule.id) : state.selected.delete(rule.id); syncRail(); rerender(true); } });
    const sizeText = res.size === null ? '—' : (blocked && blocked.startsWith('需要') && !res.size) ? '—' : fmt.bytes(res.size);
    const isOpen = state.expanded.has(rule.id);
    const el = h('div.row.junk-row' + (blocked ? '.disabled' : '') + (isOpen ? '.open' : ''), {
      onclick: () => { isOpen ? state.expanded.delete(rule.id) : state.expanded.add(rule.id); rerender(true); },
    }, box, h('div.cell-main', h('div.name', rule.name), h('div.desc', rule.description)), flags,
    h('div.size', sizeText, res.size ? PX.meter(res.size / largest, checked ? 's-hi' : '') : null),
    h('button.btn.quiet.small', { type: 'button', title: '问 AI', onclick: (e) => { e.stopPropagation(); PX.ask({ type: 'rule', id: rule.id }, rule.name); } },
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
          ['扫描范围', res.error],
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
    const head = h('div.page-head',
      h('div.grow', h('h1', '垃圾清理'),
        h('div.sub', state.status === 'done' ? `共发现 ${fmt.bytes(total())} 可清理 · 点击任意一项查看位置与评分依据`
          : state.status === 'cleaning' ? '正在清理' : state.status === 'scanning' ? '正在扫描' : '扫描可重建的系统、浏览器和应用缓存')),
      hasResults || busy ? h('div.actions', h('button.btn', { type: 'button', disabled: busy, onclick: scan }, PX.icon('refresh'), '重新扫描')) : null);
    container.appendChild(head);
    if (PX.home && PX.home.state.plan) {
      container.appendChild(PX.notice('这里的勾选和首页「清理方案」里的垃圾文件是同一份：在哪里勾都一样。', 'info',
        h('button.btn.small', { type: 'button', onclick: () => PX.go('home') }, '回到清理方案')));
    }

    if (!init.admin) {
      container.appendChild(PX.notice('Windows 临时文件、更新缓存、旧版 Windows 等系统项目需要管理员权限才能扫描和清理。', 'info',
        h('button.btn.small', { type: 'button', onclick: PX.restartAsAdmin }, '以管理员身份重启')));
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
      container.appendChild(PX.empty('还没有扫描', '扫描只读取文件信息，不会删除任何东西。',
        h('button.btn.primary', { type: 'button', onclick: scan }, '开始扫描')));
      return;
    }
    if (!Object.keys(state.results).length) return;

    largest = Math.max(1, ...rules().filter(visible).map((r) => state.results[r.id].size || 0));
    const q = search.query.trim().toLowerCase();
    if (!busy && !q) overview(container);
    container.appendChild(h('div.list-tools',
      rules().filter(visible).length > 1 ? PX.sortBar(SORT, state.sort, (s) => { state.sort = s; rerender(true); }) : h('span'),
      h('div.list-tools-right', search.box())));
    let matchedGroups = 0;
    for (const g of init.groups) {
      const inGroup = rules().filter((r) => r.group === g.id && matchRule(r, q));
      if (q && !inGroup.length) continue;
      matchedGroups += 1;
      const shown = PX.sortRows(inGroup.filter(visible), SORT, state.sort, 'size');
      const hidden = inGroup.length - shown.length;
      const gsize = shown.reduce((s, r) => s + (state.results[r.id].size || 0), 0);
      const can = busy ? [] : shown.filter((r) => !blockedReason(r, state.results[r.id]));
      const box = PX.groupBox(can.length, can.filter((r) => state.selected.has(r.id)).length, (on) => {
        state.touched = true;
        for (const r of can) on ? state.selected.add(r.id) : state.selected.delete(r.id);
        syncRail();
        rerender(true);
      }, '选择「' + g.name + '」这一组');
      const sec = h('section.group', { id: 'junk-' + g.id }, h('div.group-head.with-box', box, h('h2', g.name), h('span.size', gsize ? fmt.bytes(gsize) : '')));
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
    if (q && !matchedGroups) container.appendChild(PX.empty('没有匹配的清理规则', '换个关键词试试。'));
    const n = state.selected.size;
    if (n || state.status === 'cleaning') {
      container.appendChild(h('div.actionbar',
        h('div.grow', h('span.fig', fmt.bytes(selectedSize())), h('span.muted', `  已选 ${n} 项`)),
        !busy && n ? h('button.btn', { type: 'button', onclick: () => { state.touched = true; state.selected.clear(); syncRail(); rerender(true); } }, '取消选择') : null,
        h('button.btn.primary', { type: 'button', disabled: !n || busy, onclick: clean }, PX.icon('broom'), state.status === 'cleaning' ? '正在清理…' : '清理选中项')));
    }
  }

  // fresh 「请先关闭」 state from the backend (no rescan): unlock rows whose program was closed
  function applyRunning(running) {
    let changed = false;
    for (const [id, procs] of Object.entries(running || {})) {
      const res = state.results[id];
      if (!res || (res.running || []).join() === procs.join()) continue;
      res.running = procs;
      changed = true;
      const rule = ruleById(id);
      res.selected = !!res.eligible && !procs.length && PX.points(res.score) >= (PX.state.init.settings.checkup.auto_threshold ?? 7);
      if (procs.length) state.selected.delete(id);
      else if (res.selected && !state.touched && visible(rule) && !blockedReason(rule, res) && (res.size || 0) > 0) state.selected.add(id);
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
      if (elevated) PX.sel.afterElevation(rows || []);
      if (rows !== null) { adopt(rows); rerender(true); return; }
    } catch (e) { if (elevated) PX.sel.rules.clear(); }
    invalidate();
  }

  PX.junk = { state, scan, total, recommended, syncRail, applyRunning, waitingForPrograms, invalidate, reload };
  PX.pages.junk = {
    render(container) {
      root = container;
      draw(container);
      loadExisting();
    },
  };
})();
