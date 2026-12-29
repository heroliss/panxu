/* 操作记录: every change PanXu made, with undo for startup/service changes. */
(function () {
  'use strict';
  const { h, fmt } = PX;
  const KIND = { junk: ['垃圾清理', 'good'], recycle: ['回收站', 'info'], delete: ['永久删除', 'bad'], startup: ['开机启动', ''],
    service: ['服务', ''], ai: ['AI', ''], uninstall: ['卸载', ''], system: ['系统设置', ''] };
  let root = null;
  let rows = null, rowsOnPage = [], limit = 40, revision = 0;
  let filter = '';
  const open = new Set();
  let sort = { key: 'time', dir: 'desc' };
  const histSearch = PX.makeSearch('搜索记录或文件名', () => { limit = 40; open.clear(); draw(true); });
  const FILTERS = [['', '全部'], ['recover', '找回文件'], ['clean', '文件清理'], ['boot', '启动与服务'], ['uninstall', '应用卸载'], ['ai', 'AI 记录'], ['undo', '撤销设置']];
  const isUndoable = PX.recovery.canUndo;
  const matchFilter = (e) => {
    if (!filter) return true;
    if (filter === 'recover') return PX.recovery.available(e);
    if (filter === 'clean') return ['junk', 'recycle', 'delete'].includes(e.kind);
    if (filter === 'boot') return ['startup', 'service', 'system'].includes(e.kind);
    if (filter === 'undo') return isUndoable(e);
    if (filter === 'pending-bin') return pendingCount(e) > 0;
    return e.kind === filter;
  };
  const itemText = (it) => (typeof it === 'string' ? PX.displayPath(it)
    : [it.name, it.display_name, it.path ? PX.displayPath(it.path) : '', it.command ? PX.displayText(it.command) : '', it.note, it.error, it.error_code, it.skipped, it.partial_reason]
      .filter(Boolean).join(' '));
  const failureText = (f) => [f.title, PX.displayPath(f.path || ''), f.reason].filter(Boolean).join(' ');
  const entryInnerHit = (e, q) => {
    if (!q) return false;
    return (e.items || []).some((it) => itemText(it).toLowerCase().includes(q))
      || (e.details?.unconfirmed || []).some((p) => PX.displayPath(p).toLowerCase().includes(q))
      || (e.failures || []).some((f) => failureText(f).toLowerCase().includes(q))
      || ((e.details && e.details.content_files) || []).some((p) => PX.displayPath(p).toLowerCase().includes(q));
  };
  const SORT = {
    time: { label: '时间', kind: 'date', dir: 'desc', get: (e) => e.time },
    freed: { label: '处理大小', kind: 'num', get: (e) => e.freed || null },
    kind: { label: '类型', kind: 'text', get: (e) => (KIND[e.kind] || [e.kind])[0] },
  };

  async function load() {
    const seq = ++revision;
    try {
      const current = await PX.api.call('history', { limit: 300 });
      if (seq !== revision) return;
      rows = current;
    } catch (e) {
      if (seq !== revision) return;
      PX.fail(e);
      if (!rows) rows = [];
    }
    draw(true);
  }

  async function revert(entry) {
    const ok = await PX.confirm({ title: '撤销这次设置修改', body: h('div',
      h('b', entry.title), h('p', PX.recovery.undoNote(entry)),
      h('div.muted.small', '撤销前会核对当前状态。如果设置已经变化，将保留现状。')), ok: '确认撤销' });
    if (!ok) return;
    try {
      await PX.api.call('revert', { entry_id: entry.id });
      try { PX.state.init.drives = await PX.api.call('drives'); } catch (e) { /* ignore */ }
      PX.refreshNav?.();
      if (PX.home) PX.home.reload();
      PX.toast('已撤销');
      load();
    } catch (e) { PX.fail(e); }
  }

  const isPath = (text) => /^([A-Za-z]:\\|\\\\)/.test(text || '');
  const pathLine = (p, note) => h('div.path-line', h('span.mono-path', PX.displayPath(p) + (note ? '：' + note : '')),
    PX.copyPathButton(p), PX.revealButton(p));

  function itemLine(it) {
    if (typeof it === 'string') return isPath(it) ? pathLine(it) : h('div', it);
    if (it.freed !== undefined) {
      const issue = PX.junkIssue(it);
      if (issue) return PX.junkIssueLine(it, issue);
      return h('div', it.recycle ? PX.recycleSummary(it.recycle) : `${it.name}，释放 ${fmt.bytes(it.freed)}`);
    }
    if (it.command) return h('div', `${it.name}：${PX.displayText(it.command)}`);
    if (it.from) {
      const st = (PX.state.init && PX.state.init.start_types) || {};
      return h('div', `${it.display_name}：${st[it.from] || it.from} → ${st[it.to] || it.to}` + (it.stopped ? '，已停止' : ''));
    }
    if (it.path && it.size !== undefined) return pathLine(it.path, it.size ? fmt.bytes(it.size) : '');
    if (it.name) return h('div', it.name + (it.note ? '：' + it.note : ''));
    return h('div', JSON.stringify(it));
  }

  const nukedCount = (e) => e.details?.permanent_count || e.details?.permanent?.length || 0;
  const pendingCount = (e) => e.details?.unconfirmed_count || e.details?.unconfirmed?.length || 0;

  // These totals refer to completed operations in the visible history, not current free space.
  function overview(c) {
    const freed = rows.reduce((s, e) => s + (e.state ? 0 : PX.historyReleased(e)), 0);
    const inBin = rows.reduce((s, e) => s + PX.historyBinned(e), 0);
    const undo = rows.filter(isUndoable).length;
    const batches = rows.filter(PX.recovery.available).length;
    const tiles = c.appendChild(h('div.tiles.history-overview'));
    tiles.appendChild(PX.statTile({ label: '累计释放空间', value: fmt.bytes(freed),
      sub: '按已结束的清理累计，移入回收站不算释放' }));
    tiles.appendChild(PX.statTile({ label: '找回文件', value: fmt.count(batches) + ' 批',
      sub: batches ? (inBin ? `曾移入 ${fmt.bytes(inBin)}，点此按批核对现状` : '按原位置与时间核对回收站') : '没有待查的移入记录',
      onclick: batches ? () => setFilter('recover') : null }));
    tiles.appendChild(PX.statTile({ label: '可撤销设置', value: fmt.count(undo) + ' 次',
      sub: undo ? '查看修改前的设置，撤销时会核对当前状态' : '没有可撤销的启动项、服务或休眠修改',
      onclick: undo ? () => setFilter('undo') : null }));
    const byKind = new Map();
    for (const e of rows) {
      const bytes = e.state ? 0 : PX.historyReleased(e);
      const kind = e.kind === 'recycle' ? 'delete' : e.kind;
      if (bytes) byKind.set(kind, (byKind.get(kind) || 0) + bytes);
    }
    if (byKind.size > 1) {
      const bars = [...byKind.entries()].sort((a, b) => b[1] - a[1])
        .map(([kind, value]) => ({ label: (KIND[kind] || [kind])[0], parts: [{ value, cls: 's-hi' }] }));
      c.appendChild(h('details.hist-totals', h('summary', '按类型查看累计释放量'), PX.barList(bars)));
    }
  }

  function setFilter(next) {
    filter = next;
    open.clear();
    limit = 40;
    draw();
    const pick = root.querySelector('.history-filters .on');
    pick?.focus({ preventScroll: true });
    document.getElementById('main').scrollTop = 0;
  }

  function detail(d, e, q) {
    if (e.details?.space_change) d.appendChild(PX.spaceChange(e.details.space_change, e.details.mode));
    if (e.revert) d.appendChild(h('p', e.followup?.reverted ? '已撤销于 ' + fmt.datetime(e.followup.reverted_at)
      : e.undo_blocked || PX.recovery.undoNote(e)));
    const recycled = e.kind === 'recycle';
    if (pendingCount(e)) d.appendChild(PX.notice(PX.binCaution, 'warn'));
    if (nukedCount(e)) d.appendChild(PX.notice(`其中 ${nukedCount(e)} 项已直接删除，无法从回收站找回。`, 'warn'));
    const permanent = new Set(e.details?.permanent || []);
    const uncertain = new Set(e.details?.unconfirmed || []);
    const entries = e.items || [];
    const records = entries.map((it, index) => ({ it, index }));
    const content = e.details?.content_files || [];
    const failures = (e.failures || []).filter(f => !f.rule || !entries.some(it => it.id === f.rule && it.error));
    function section(name, lines, render, text) {
      if (!lines.length) return;
      const matches = q ? lines.filter((it) => text(it).toLowerCase().includes(q)) : [];
      d.appendChild(h('b.hist-section', name, matches.length ? ` · 匹配 ${fmt.count(matches.length)} 项` : ''));
      let end = 0;
      const wrap = d.appendChild(h('div.hist-lines'));
      const selected = matches.length ? matches : lines;
      function append() {
        const more = wrap.querySelector('.fold');
        more?.remove();
        const stop = Math.min(end + 20, selected.length);
        while (end < stop) wrap.appendChild(render(selected[end++]));
        if (end < selected.length) wrap.appendChild(h('button.fold', { type: 'button', onclick: append },
          `显示更多（${end} / ${selected.length}）`));
      }
      append();
    }
    section(e.state ? '原计划处理的项目' : '处理明细', records, ({ it, index }) => {
      if (!recycled || typeof it !== 'string') return itemLine(it);
      const code = e.details?.outcomes?.[index];
      const note = e.state ? '原计划' : code === 'p' || permanent.has(it) ? '已直接删除' : code === 's' ? '分项移入'
        : code === '?' || uncertain.has(it) ? '去向待核实' : code === 'b' ? '曾移入' : '';
      return h('div.path-line', h('span.mono-path', PX.displayPath(it)),
        note ? PX.tag(note, note === '已直接删除' ? 'bad' : note === '去向待核实' ? 'warn' : '') : null, PX.copyPathButton(it));
    }, (row) => itemText(row.it));
    if (e.item_count > entries.length) d.appendChild(h('div.small.muted', `另有 ${fmt.count(e.item_count - entries.length)} 项未保存明细。`));
    section('未完成或已跳过', failures, (f) => f.path && isPath(f.path) ? pathLine(f.path, f.reason)
      : h('div', [f.title || (f.path ? PX.displayPath(f.path) : '项目'), f.reason].filter(Boolean).join(' · ')), failureText);
    if (e.failure_count > (e.failures || []).length) d.appendChild(h('div.small.muted', '部分未完成项目没有保留路径。'));
    section('读取过开头内容的文档', content, (p) => isPath(p) ? pathLine(p) : h('div', PX.displayPath(p)), PX.displayPath);
    if (!entries.length && !failures.length && !content.length) d.appendChild(h('div', '没有更多信息'));
  }

  function historyRow(list, e, q) {
    const [label, kind] = KIND[e.kind] || [e.kind, ''];
    const reverted = e.followup?.reverted;
    const hit = !!q && entryInnerHit(e, q);
    const action = isUndoable(e) ? h('button.btn.small', { type: 'button',
      onclick: (ev) => { ev.stopPropagation(); revert(e); } }, '撤销设置…')
      : reverted ? PX.tag('已撤销') : PX.recovery.available(e) ? h('button.btn.small.history-recover', { type: 'button',
        onclick: (ev) => { ev.stopPropagation(); PX.recovery.open(e.id, hit ? q : ''); } }, '找回这批文件')
        : e.undo_blocked ? PX.tag('暂不可撤销') : h('span');
    const u = e.kind === 'ai' && e.details?.usage;
    const tokens = (u?.input_tokens || 0) + (u?.output_tokens || 0);
    const issue = e.kind === 'junk' && !e.state ? PX.junkOutcome(e.items, e.freed, e.details?.cancelled) : null;
    const alerts = [];
    if (e.state === 'interrupted') alerts.push('操作中断，明细是原计划，实际进度需核对');
    if (pendingCount(e)) alerts.push('清空回收站前请先核对去向');
    if (nukedCount(e)) alerts.push(`${fmt.count(nukedCount(e))} 项已直接删除`);
    if (e.undo_blocked) alerts.push(e.undo_blocked);
    if (e.failure_count && !issue?.issues?.length) alerts.push(`${fmt.count(e.failure_count)} 项未完成或已跳过`);
    const sub = alerts.join(' · ') || (e.kind === 'delete' && !e.state ? '无法从回收站还原'
      : e.kind === 'recycle' && e.item_count && !e.state ? '当时已移入，现状以回收站为准'
        : u ? `${fmt.count(u.requests)} 次请求` + (tokens ? ` · 约 ${fmt.count(tokens)} 模型额度` : '') : '');
    const isOpen = open.has(e.id);
    const toggle = () => {
      if (isOpen) open.delete(e.id);
      else open.add(e.id);
      draw(true);
      root.querySelectorAll('.hist-toggle')[rowsOnPage.indexOf(e)]?.focus({ preventScroll: true });
    };
    list.appendChild(h('div.row.hist-row' + (isOpen ? '.open' : ''), { onclick: toggle },
      h('div.small.muted.hist-time', fmt.datetime(e.time)),
      h('div.cell-main', h('div.name', PX.tag(label, issue?.issues?.length ? issue.tone : kind), e.title === label ? null : ' ' + e.title,
        e.state === 'interrupted' ? PX.tag('未完成', 'warn', 'warn') : e.state === 'running' ? PX.tag('进行中', 'info') : null),
      issue?.issues?.length ? h('div.sub.junk-history-status.' + issue.tone, issue.title,
        ' · ', issue.issues[0].row.name, issue.issues[0].issue.code ? ' ' + issue.issues[0].issue.code : '') : null,
      sub ? h('div.sub' + (alerts.length ? '.hist-warning' : ''), sub) : null,
      hit && !isOpen ? h('div.sub.hist-hit', '明细里有匹配项，点击展开') : null),
      h('div.size', { title: e.state ? '中断前的进度估算' : '处理大小' }, e.freed ? (e.state ? '约 ' : '') + fmt.bytes(e.freed) : ''), action,
      h('button.hist-toggle', { type: 'button', 'aria-expanded': String(isOpen),
        'aria-label': (isOpen ? '收起明细 ' : '展开明细 ') + e.title }, PX.icon('chev', 'row-chev'))));
    if (isOpen) detail(list.appendChild(h('div.hist-detail')), e, q);
  }

  function draw(keepScroll) {
    if (!root || !PX.isCurrent('history')) return;
    if (histSearch.composing) return;
    const focusSel = histSearch.captureFocus();
    const main = document.getElementById('main');
    const top = main.scrollTop;
    const c = PX.clear(root);
    c.appendChild(h('div.page-head', h('div.grow', h('h1', '操作记录'), h('div.sub', rows?.length ? `最近 ${fmt.count(rows.length)} 条记录 · 点击展开明细，回收站现状需单独核对` : '查看盘序的处理结果和设置修改')),
      h('div.actions', h('button.btn.small', { type: 'button', onclick: load }, PX.icon('refresh'), '刷新'),
        h('button.btn.small', { type: 'button', onclick: PX.recovery.bin }, PX.icon('trash'), '打开回收站'))));
    if (rows === null) { c.appendChild(PX.progressBar(null)); return; }
    if (!rows.length) {
      c.appendChild(PX.toolIntro('history', '还没有操作记录', '清理、移动文件或修改启动设置后，可以在这里核对处理结果和跳过原因。',
        [['找回文件', '移入回收站的文件可在 Windows 回收站中还原。永久删除或清空回收站后，盘序无法恢复。'],
          ['撤销设置', '支持撤销的启动项和服务会在记录中提供恢复入口。']],
        PX.helpButton('误删', '查看恢复建议')));
      return;
    }
    const q = histSearch.query.trim().toLowerCase();
    if (!q && !filter) overview(c);
    const uncertain = rows.filter((e) => pendingCount(e) > 0).length;
    const filters = uncertain || filter === 'pending-bin'
      ? [...FILTERS, ['pending-bin', `待核实 ${uncertain}`]] : FILTERS;
    c.appendChild(h('div.chips.history-filters', { style: { marginBottom: '12px' } }, filters.map(([v, label]) =>
      h('button.chip' + (filter === v ? '.on' : ''), { type: 'button', 'aria-pressed': String(filter === v),
        onclick: () => setFilter(v) }, label))));
    c.appendChild(h('div.list-tools',
      rows.length > 1 ? PX.sortBar(SORT, sort, (s) => { sort = s; draw(true); }) : h('span'),
      h('div.list-tools-right', histSearch.box())));
    const shown = PX.sortRows(rows.filter((e) => {
      if (!matchFilter(e)) return false;
      if (!q) return true;
      const headText = ((KIND[e.kind] || [e.kind])[0] + ' ' + (e.title || '')).toLowerCase();
      return headText.includes(q) || entryInnerHit(e, q);
    }), SORT, sort, 'time');
    const list = c.appendChild(h('div.list'));
    if (!shown.length) list.appendChild(PX.empty('没有匹配的记录', '换个筛选条件或关键词试试。'));
    rowsOnPage = shown.slice(0, limit);
    for (const e of rowsOnPage) historyRow(list, e, q);
    if (limit < shown.length) list.appendChild(h('button.fold', { type: 'button',
      onclick: () => { const i = limit; limit += 40; draw(true); root.querySelectorAll('.hist-toggle')[i]?.focus(); } },
    `显示更多记录（${limit} / ${shown.length}）`));
    histSearch.restoreFocus(focusSel);
    if (keepScroll) main.scrollTop = top;
  }

  PX.pages.history = { render(container) { root = container; rows = null; limit = 40; open.clear(); draw(); load(); } };
})();
