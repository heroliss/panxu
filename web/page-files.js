/* 大文件. Move files to the Recycle Bin by default. */
(function () {
  'use strict';
  const { h, fmt } = PX;

  // ------------------------------------------------------------------ large files
  const large = { min: 100, category: '', older: 0, rows: null, loadedFor: null, scanInfo: null, selectedOnly: false, selected: PX.sel.paths,
    sort: { key: 'size', dir: 'desc' }, aiBusy: false, request: 0, limit: 500, more: false, loading: false };
  const largeSearch = PX.makeSearch('搜索文件名或路径', () => drawLarge());
  const FILE_VERDICT = { keep: 'warn', delete: 'good', archive: 'info', review: '' };
  const LARGE_SORT = {
    name: { label: '名称', kind: 'text', get: (f) => f.name },
    path: { label: '位置', kind: 'text', get: (f) => PX.displayPath(f.path) },
    ai: { label: 'AI 建议', kind: 'rank', words: ['建议保留的在前', '可以删除的在前'], get: (f) => PX.aiRank(f.ai) },
    category: { label: '类型', kind: 'text', get: (f) => f.category_label },
    mtime: { label: '修改时间', kind: 'date', get: (f) => f.mtime || null },
    size: { label: '大小', kind: 'num', get: (f) => f.size },
  };
  const CATS = [['', '全部'], ['video', '视频'], ['archive', '压缩包'], ['installer', '安装包'], ['disk', '磁盘镜像'],
    ['image', '图片'], ['audio', '音频'], ['document', '文档'], ['data', '数据库/日志'], ['other', '其他']];
  let largeRoot = null;

  async function loadLarge(limit = 500) {
    const request = ++large.request;
    large.loading = true;
    try {
      const r = await PX.api.call('large_files', { min_mb: large.min, category: large.category, older_days: large.older, limit });
      if (request !== large.request) return;
      large.rows = r.files;
      large.limit = limit;
      large.more = !!r.more;
      large.loadedFor = r.scanned_at;
    } catch (e) {
      if (request !== large.request) return;
      PX.fail(e); large.rows = []; large.more = false;
    }
    large.loading = false;
    drawLarge();
  }

  // 「让 AI 看看这些文件」: the listed files (not the system ones) as far as the request budget goes
  async function askLarge(todo) {
    if (large.loading) return;
    const init = PX.state.init;
    const preset = init.presets.find((p) => p.id === init.settings.ai.preset) || {};
    if (!init.has_key && preset.needs_key !== false) {
      if (await PX.confirm({ title: '先配置模型', body: h('div', '需要先在设置中填写模型服务的 API Key。'), ok: '去设置' })) PX.go('settings', { top: true, section: 'ai' });
      return;
    }
    // the ones AI has not seen yet, biggest first, as many as the request budget holds
    const files = todo.slice(0, Math.max(1, init.settings.ai.max_requests) * 30);
    if (!files.length) { PX.toast('列表里的文件 AI 都看过了'); return; }
    const ok = await PX.confirm({ title: '让 AI 看看这些大文件', ok: '发送', wide: true, body: h('div',
      h('div', `仅复核当前列表内的 ${files.length} 个文件。会把文件名、所在文件夹${init.settings.ai.anonymize_paths ? '（发送时隐藏用户名）' : ''}、大小、类型、日期和用途说明发给模型，` +
        '请它说说每个文件可能是什么、能删、该留，还是适合移到移动硬盘或网盘。不会发送文件本身。'),
      files.length < todo.length ? h('div.small.muted', `还有 ${todo.length - files.length} 个更小的文件超出了这次的「请求上限」，看完这些后再点一次就会发送。`) : null,
      PX.reviewList(files, (f) => h('div.row', h('div.confirm-item.mono-path', PX.displayPath(f.path)), h('span.num.small', fmt.bytes(f.size))))) });
    if (!ok) return;
    large.aiBusy = true;
    drawLarge();
    try {
      const r = await PX.api.run('large_ai_review', { files: files.map((f) => f.path) });
      if (r.errors && r.errors.length) PX.toast(r.errors[0], true);
      large.aiBusy = false;
      await loadLarge(large.limit);
      return;
    } catch (e) { if (!e.cancelled) PX.fail(e); }
    large.aiBusy = false;
    drawLarge();
  }

  function drawLarge() {
    if (!largeRoot || !PX.isCurrent('large')) return;
    if (largeSearch.composing) return;
    const focusSel = largeSearch.captureFocus();
    const main = document.getElementById('main');
    const top = main.scrollTop;
    const c = PX.clear(largeRoot);
    const space = PX.space.state;
    const q = largeSearch.query.trim().toLowerCase();
    const rows = (large.rows || []).filter((f) => PX.matchesFilePath(f, q) && (!large.selectedOnly || large.selected.has(f.path)));
    const askable = rows.filter((f) => !f.blocked && !f.ai && !f.account);
    const scannedName = large.scanInfo ? (large.scanInfo.root.virtual ? large.scanInfo.root.name : PX.displayPath(large.scanInfo.root.path)) : '';
    c.appendChild(h('div.page-head', h('div.grow', h('h1', '大文件'),
      h('div.sub', scannedName ? `来自 ${scannedName} 的空间扫描，最多保留最大的 5,000 个文件。` : '列出磁盘上最大的文件')),
      large.scanInfo && large.rows ? h('div.actions', h('button.btn', { type: 'button', disabled: large.aiBusy || !askable.length, onclick: () => askLarge(askable) },
        PX.icon('spark'), large.aiBusy ? 'AI 正在看…' : '让 AI 看看这些文件')) : null));
    if (space.status === 'scanning') {
      c.appendChild(PX.empty('正在扫描磁盘空间', '空间分析完成后，这里会自动列出最大的文件。'));
      return;
    }
    if (!large.scanInfo) {
      const drives = PX.state.init.drives.map((d) => h('button.btn' + (d.system ? '.primary' : ''), { type: 'button',
        onclick: () => PX.space.start(d.root).then(() => { if (PX.isCurrent('space') && PX.space.state.result) PX.go('large'); }) }, PX.icon('drive'), '扫描 ' + (d.letter || d.root.replace(/\\$/, ''))));
      c.appendChild(PX.toolIntro('big', '选择要检查的磁盘', '先统计空间，再按大小、类型或修改时间找文件。这个过程不会移动或删除文件。',
        [['先核对用途', '在结果中打开文件位置，结合上级目录判断用途。安装包可检查是否已安装。'],
          ['先保留整套资料', '备份分卷、虚拟磁盘和工程素材可能互相依赖。单独移走一份可能让整套资料无法使用。']],
        drives.length ? drives : h('button.btn', { type: 'button', onclick: () => PX.go('space') }, '选择文件夹')));
      return;
    }
    if (large.rows === null) { c.appendChild(PX.progressBar(null)); return; }
    const filters = h('div.filters',
      h('div.filter-label', { role: 'group', 'aria-label': '最小' }, '最小', PX.seg([[50, '50 MB'], [100, '100 MB'], [500, '500 MB'], [1024, '1 GB']], large.min, (v) => { large.min = v; loadLarge(); })),
      h('div.filter-label', { role: 'group', 'aria-label': '修改于' }, '修改于', PX.seg([[0, '不限'], [180, '半年前'], [365, '1 年前'], [730, '2 年前']], large.older, (v) => { large.older = v; loadLarge(); })),
      h('div.list-tools-right', largeSearch.box()));
    c.appendChild(filters);
    c.appendChild(h('div.chips', { style: { marginBottom: '16px' } }, CATS.map(([v, label]) =>
      h('button.chip' + (large.category === v ? '.on' : ''), { type: 'button', onclick: () => { large.category = v; loadLarge(); } }, label))));
    if (large.more) c.appendChild(PX.notice(`已加载 ${fmt.count(large.rows.length)} 个文件。搜索和 AI 复核只针对已加载的列表。`, 'info',
      h('button.btn.small', { type: 'button', onclick: () => loadLarge(large.limit + 500) }, '继续加载（最多 500 项）')));
    if (large.selectedOnly) c.appendChild(PX.notice('只显示本次结果中已勾选的大文件。', 'info',
      h('button.btn.small', { type: 'button', onclick: () => { large.selectedOnly = false; drawLarge(); } }, '显示全部')));
    // by type, for the whole list: a row filters to that type
    // (files you cannot delete here, like pagefile.sys, are left out)
    const free = rows.filter((f) => !f.blocked);
    if (!large.selectedOnly && !large.category && !q && free.length) {
      const byCat = new Map();
      for (const f of free) byCat.set(f.category, (byCat.get(f.category) || 0) + f.size);
      if (byCat.size > 1) {
        const label = Object.fromEntries(CATS);
        const bars = [...byCat.entries()].sort((a, b) => b[1] - a[1]).slice(0, 8)
          .map(([cat, value]) => ({ label: label[cat] || cat, onclick: () => { large.category = cat; loadLarge(); }, parts: [{ value, cls: 'c-accent' }] }));
        c.appendChild(PX.chartCard('按类型', `${free.length} 个文件共 ${fmt.bytes(free.reduce((s, f) => s + f.size, 0))}` +
          (free.length < rows.length ? '（不含系统文件）' : '') + '，点一行只看这一类', PX.barList(bars)));
      }
    }
    const largest = Math.max(1, ...rows.map((f) => f.size));
    const sorted = PX.sortRows(rows, LARGE_SORT, large.sort, 'size');
    rows.splice(0, rows.length, ...sorted);
    const head = (id, cls) => PX.sortHead(LARGE_SORT, large.sort, id, (s) => { large.sort = s; drawLarge(); }, cls);
    c.appendChild(h('div.thead.file-row', h('span'),
      h('span.sort-pair', head('name'), head('path'), rows.some((f) => f.ai) ? head('ai') : null),
      head('category'), head('mtime', 'r'), head('size', 'r'), h('span')));
    const list = c.appendChild(h('div.list'));
    if (!rows.length) list.appendChild(PX.empty(large.more ? '已加载的文件中没有匹配项' : q ? '没有匹配的文件' : '没有符合条件的文件',
      large.more ? '可以继续加载下一批，当前搜索词会保留。' : q ? '换个关键词试试。' : '换个筛选条件试试。'));
    for (const f of rows) {
      const box = h('input', { type: 'checkbox', checked: large.selected.has(f.path), disabled: !!f.blocked, title: f.blocked || '',
        'aria-label': '选择 ' + f.name,
        onchange: (e) => { e.target.checked ? large.selected.add(f.path) : large.selected.delete(f.path); if (large.selectedOnly) drawLarge(); else bar(); } });
      list.appendChild(h('div.row.file-row' + (f.blocked ? '.disabled' : ''), box,
        h('div.cell-main.ic-cell', PX.fileIcon(f.path), h('div',
          h('div.name-line', h('span.name-text', f.name),
            f.ai ? h('span.inline-tags', PX.tag('AI：' + f.ai.verdict_label, FILE_VERDICT[f.ai.verdict] || '', 'spark')) : null),
          f.blocked ? h('div.sub', f.blocked + '：' + PX.displayPath(f.path)) : h('div.sub', PX.pathText(f.path)),
          f.manual_reason && !f.blocked ? h('div.small.caution-text', f.manual_reason) : null,
          PX.sizeDifference(f) ? h('div.small.muted', PX.sizeDifference(f)) : null,
          f.ai ? h('div.ai-note', h('span', f.ai.what), h('span.muted', f.ai.reason)) : null)),
        h('div.sub', f.category_label), h('div.size.muted.small', fmt.date(f.mtime)), h('div.size', fmt.bytes(f.size), PX.meter(f.size / largest)),
        PX.rowActions({ path: f.path, ask: () => PX.ask({ type: 'file', path: f.path }, f.name) })));
    }
    const barEl = c.appendChild(h('div.actionbar'));
    function bar() {
      PX.clear(barEl);
      const sel = (large.rows || []).filter((f) => !f.blocked && large.selected.has(f.path));
      barEl.hidden = !sel.length;
      if (!sel.length) return;
      const size = sel.reduce((s, f) => s + f.size, 0);
      const hidden = sel.filter((f) => !PX.matchesFilePath(f, q)).length;
      barEl.appendChild(h('div.grow', h('span.fig', fmt.bytes(size)), h('span.muted', `  已选 ${sel.length} 个文件`),
        PX.hiddenPicks(hidden, () => { largeSearch.query = ''; large.selectedOnly = true; drawLarge(); })));
      barEl.appendChild(h('button.btn', { type: 'button', onclick: () => { for (const f of sel) large.selected.delete(f.path); large.selectedOnly = false; drawLarge(); } }, '取消选择'));
      if (sel.length === 1) {
        barEl.appendChild(PX.copyPathButton(sel[0].path, '复制路径', 'button.btn'));
        barEl.appendChild(h('button.btn', { type: 'button', onclick: () => PX.reveal(sel[0].path) }, PX.icon('folder'), '打开位置'));
      }
      barEl.appendChild(h('button.btn.primary', { type: 'button', onclick: async () => {
        if (large.loading) return;
        const r = await PX.deleteFlow({ paths: sel.map((f) => f.path), title: `删除 ${sel.length} 个文件`, source: 'large_files',
          pathWarnings: new Map(sel.filter((f) => f.manual_reason).map((f) => [f.path, f.manual_reason])) });
        if (r) { r.done.forEach((p) => large.selected.delete(p)); loadLarge(large.limit); }
      } }, PX.icon('trash'), '删除…'));
    }
    bar();
    largeSearch.restoreFocus(focusSel);
    main.scrollTop = top;
  }

  PX.large = { openCategory(cat) { large.category = cat || ''; PX.go('large', { top: true }); } };
  PX.pages.large = { async render(container) {
    largeRoot = container; large.selectedOnly = false; large.rows = null; large.loadedFor = null;
    container.appendChild(PX.progressBar(null));
    try { large.scanInfo = await PX.api.call('space_result'); } catch (e) { PX.fail(e); }
    if (large.scanInfo) await loadLarge(); else drawLarge();
  } };
})();
