/* 大文件 and 重复文件. Both only ever move files to the Recycle Bin by default. */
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
        const r = await PX.deleteFlow({ paths: sel.map((f) => f.path), title: `删除 ${sel.length} 个文件`, source: 'large_files' });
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

  // ------------------------------------------------------------------ duplicates
  const dup = { roots: null, defaults: null, min: 1, status: 'idle', progress: {}, result: null, selected: PX.sel.paths, keep: 'oldest',
    jobId: null, shown: 60, selectedOnly: false, sort: { key: 'wasted', dir: 'desc' } };
  let dupRoot = null;
  const dupSearch = PX.makeSearch('搜索文件名或路径', () => drawDups(true));
  const matchDupGroup = (g, q) => !q || g.files.some((f) => PX.matchesFilePath(f, q));
  const fileName = (p) => (p || '').split('\\').pop();
  const DUP_SORT = {
    wasted: { label: '副本占用', kind: 'num', get: (g) => g.wasted },
    size: { label: '每份大小', kind: 'num', get: (g) => g.size },
    count: { label: '份数', kind: 'num', get: (g) => g.files.length },
    name: { label: '文件名', kind: 'text', get: (g) => (g.files[0] ? fileName(g.files[0].path) : null) },
    path: { label: '位置', kind: 'text', get: (g) => (g.files.length ? g.files.map((f) => PX.displayPath(f.path)).sort()[0] : null) },
    mtime: { label: '修改时间', kind: 'date', words: ['最早的副本在前', '最近改过的在前'],
      get: (g) => (g.files.length ? Math.max(...g.files.map((f) => f.mtime || 0)) || null : null) },
    ai: { label: 'AI 建议', kind: 'rank', words: ['建议保留的在前', '有更推荐删除的副本的在前'],
      get: (g) => (g.files.some((f) => f.ai) ? Math.max(...g.files.map((f) => PX.aiRank(f.ai) ?? 0)) : null) },
  };

  function selectCopies(groups, byAI = false) {
    const add = PX.suggestCopies(groups, dup.selected, dup.keep, byAI);
    for (const f of add) dup.selected.add(f.path);
    drawDups(true);
    PX.toast(add.length ? `新勾选 ${add.length} 个副本，已有选择未改动` : '当前没有可批量添加的副本。保留手动选择和需要逐项判断的文件。');
  }

  async function askAI(groups) {
    if (!groups.length || PX.workBlocked()) return;
    const init = PX.state.init;
    const preset = init.presets.find((p) => p.id === init.settings.ai.preset) || {};
    if (!init.has_key && preset.needs_key !== false) {
      if (await PX.confirm({ title: '先配置模型', body: h('div', '需要先在设置中填写模型服务的 API Key。'), ok: '去设置' })) PX.go('settings', { top: true, section: 'ai' });
      return;
    }
    const reviewed = dup.result;
    const copies = groups.flatMap((g) => g.files);
    const ok = await PX.confirm({ title: '让 AI 看看这些副本', ok: '发送', wide: true, body: h('div',
      h('div', `仅复核当前列表中的 ${groups.length} 组，共 ${copies.length} 个副本。每组都会包含所有副本，方便比较保留哪一份。`),
      h('div.small.muted', `模型可收到路径${init.settings.ai.anonymize_paths !== false ? '（发送时隐藏用户名）' : ''}、大小、修改日期、工程位置和引用统计。不发送引用它的源码文件名或文件内容，达到请求上限后停止。`),
      PX.reviewList(copies, (f) => h('div.row', h('div.confirm-item.mono-path', PX.displayPath(f.path))))) });
    if (!ok) return;
    if (reviewed !== dup.result) { PX.toast('查重结果已更新，请重新确认复核范围。'); return; }
    dup.aiBusy = true;
    drawDups(true);
    try {
      const r = await PX.api.run('dup_ai_review', { group_ids: groups.map((g) => g.id), file_paths: copies.map((f) => f.path) });
      for (const g of groups) for (const f of g.files) if (r.copies[f.path]) f.ai = r.copies[f.path];
      if (r.errors && r.errors.length) PX.toast(r.errors[0], true);
    } catch (e) { if (!e.cancelled) PX.fail(e); }
    dup.aiBusy = false;
    drawDups(true);
  }

  async function scanDups() {
    if (PX.workBlocked()) return;
    const previous = dup.result;
    dup.status = 'scanning';
    dup.scopeOpen = false;
    dup.selectedOnly = false;
    dupSearch.query = '';
    dup.progress = PX.duplicateProgress({});
    dup.result = null;
    drawDups();
    try {
      dup.result = await PX.api.run('dup_scan', { roots: dup.roots, min_size_mb: dup.min }, (p) => {
        dup.progress = PX.duplicateProgress(p, dup.progress.fraction);
        drawDups(true);
      }, (id) => { dup.jobId = id; });
      const cleared = PX.reconcileCopies(previous, dup.result, dup.selected);
      if (cleared) PX.toast(`有 ${cleared} 份副本的内容、分组或可用状态发生变化。请重新核对后再勾选。`);
    } catch (e) {
      dup.result = previous;
      dup.scopeOpen = true;
      if (!e.cancelled) PX.fail(e);
    }
    dup.status = 'idle';
    dup.jobId = null;
    dup.shown = 60;
    drawDups();
  }

  async function onlyFolder(startNow = false) {
    try {
      const folder = await PX.api.call('pick_folder');
      if (!folder) return;
      dup.roots = [folder];
      if (startNow) await scanDups(); else drawDups();
    } catch (e) { PX.fail(e); }
  }

  async function addFolder() {
    try {
      const f = await PX.api.call('pick_folder');
      if (f) {
        const next = PX.topRoots([...dup.roots, f]);
        if (!next.includes(f)) PX.toast(`「${PX.displayPath(f)}」已经在查找范围里了`);
        dup.roots = next;
      }
    } catch (e) { PX.fail(e); }
    drawDups();
  }

  function deferredScopes(c, stats) {
    const choices = stats.deferred_scopes || [];
    if (!choices.length) return;
    const details = c.appendChild(h('details.fold-chart.deferred-scopes',
      h('summary', PX.icon('chev'), h('b', '哪些位置值得继续比对'), h('span.small.muted', `${choices.length} 个建议范围`)),
      h('p.small.muted', '以下只统计因读取上限暂缓的部分同大小文件。内容是否相同还未确认。填入范围后可继续调整，重新查找才会读取文件。文件夹查找可能耗时较长。')));
    details.open = !!dup.hintsOpen;
    details.ontoggle = () => { if (details.isConnected) dup.hintsOpen = details.open; };
    for (const hint of choices) {
      const folders = PX.topRoots(hint.roots);
      const active = sameRoots(dup.roots || [], folders);
      details.appendChild(h('div.deferred-scope', h('div', folders.map((p) => h('div.mono-path', PX.displayPath(p)))),
        h('span.small.muted', `${fmt.count(hint.files)} 个候选文件`),
        h('button.btn.small', { type: 'button', disabled: active, 'aria-label': '填入查找范围 ' + folders.map((p) => PX.displayPath(p)).join('、'),
          onclick: () => {
            dup.roots = folders.slice();
            dup.scopeOpen = true;
            dup.hintsOpen = false;
            drawDups();
            dupRoot.querySelector('.dup-scope-box summary')?.focus();
            document.getElementById('main').scrollTop = 0;
          } }, active ? '已填入' : '填入范围')));
    }
  }

  function drawDups(soft) {
    if (!dupRoot || !PX.isCurrent('dups')) return;
    if (dupSearch.composing) return;
    const focusSel = dupSearch.captureFocus();
    const main = document.getElementById('main');
    const top = main.scrollTop;
    const c = PX.clear(dupRoot);
    const busy = dup.status === 'scanning';
    c.appendChild(h('div.page-head', h('div.grow', h('h1', '重复文件'),
      h('div.sub', dup.result ? `找到 ${fmt.count(dup.result.groups.length)} 组相同文件。按每组保留一份估算，其余副本占 ${fmt.bytes(dup.result.stats.wasted)}` : '按文件内容比对，文件名不同也可以找到相同副本。'))));

    // where to look: by default the same as the check-up on 首页 (local fixed disks and your own folders)
    const folders = h('div.folder-list');
    const isDefault = sameRoots(dup.roots || [], dup.defaults || []);
    const wholeDisk = (dup.roots || []).some((r) => /^[A-Za-z]:\\?$/.test(PX.displayPath(r)));
    for (const r of dup.roots || []) {
      const disk = /^[A-Za-z]:\\?$/.test(PX.displayPath(r));
      folders.appendChild(h('div.row', disk ? PX.icon('drive', 'file-ic') : PX.fileIcon(r, true),
        h('div.name', PX.pathText(r), disk ? h('span.small.muted', { style: { marginLeft: '8px', fontWeight: 400 } }, '整个磁盘') : null),
        h('div.row-actions', PX.revealButton(r),
          h('button.btn.quiet.small', { type: 'button', disabled: busy, onclick: () => { dup.roots = dup.roots.filter((x) => x !== r); drawDups(); } }, '移除'))));
    }
    const scope = h('details.dup-scope-box.fold-chart', h('summary', PX.icon('chev'),
      h('b', '查找范围'), h('span.small.muted', `${(dup.roots || []).length} 个位置 · 最小 ${dup.min === 0.1 ? '100 KB' : dup.min + ' MB'}`),
      h('span.text-link', '调整范围')));
    scope.open = (!dup.result && !busy) || !!dup.scopeOpen;
    scope.ontoggle = () => { if (dup.result && scope.isConnected) dup.scopeOpen = scope.open; };
    c.appendChild(scope);
    scope.appendChild(h('div.small.muted.dup-scope', isDefault
      ? '沿用首页范围，包括所选磁盘和常用位置。' : '这是自选范围。可以恢复到首页所选磁盘和常用位置。',
    '跳过系统、程序、应用数据和缓存。', wholeDisk ? ' 整盘查重设有读取上限。' : ''));
    scope.appendChild(folders);
    scope.appendChild(h('div.filters',
      h('button.btn', { type: 'button', disabled: busy, onclick: addFolder }, PX.icon('plus'), '添加文件夹'),
      !isDefault && (dup.defaults || []).length ? h('button.btn.quiet', { type: 'button', disabled: busy,
        onclick: () => { dup.roots = dup.defaults.slice(); drawDups(); } }, '恢复默认范围') : null,
      h('div.filter-label', { role: 'group', 'aria-label': '只比较不小于' }, '只比较不小于', PX.seg([[0.1, '100 KB'], [1, '1 MB'], [10, '10 MB'], [100, '100 MB']], dup.min, (v) => { dup.min = v; drawDups(); }), '的文件'),
      h('div', { style: { flex: 1 } }),
      h('button.btn.primary', { type: 'button', disabled: busy || !(dup.roots || []).length, onclick: scanDups }, dup.result ? '按此范围重新查找' : '开始查找')));
    if (dup.result && dup.result.stats.roots && (!sameRoots(dup.roots || [], PX.topRoots(dup.result.stats.roots))
      || (dup.result.stats.min_size && dup.result.stats.min_size !== Math.floor(dup.min * 1024 * 1024)))) {
      c.appendChild(PX.notice('查找条件已调整。下方仍是上次的结果，重新查找后才会更新。', 'warn',
        h('button.btn.small', { type: 'button', disabled: !(dup.roots || []).length, onclick: scanDups }, '重新查找')));
    }

    if (busy) {
      c.appendChild(h('div.working', h('div.line', h('span.muted', dup.progress.text),
        dup.jobId ? h('button.btn.small', { type: 'button', onclick: () => PX.api.cancel(dup.jobId) }, '停止') : null),
      PX.progressBar(dup.progress.fraction, 'dups')));
      return;
    }
    if (!dup.result) {
      c.appendChild(PX.toolIntro('copy', '也可以只查一个文件夹',
        '全盘查重有读取上限。先选照片、下载或备份所在的文件夹，更容易完成内容比对。',
        [['默认保留个人文件', '查找不会自动勾选副本。处理前会重新核对副本和保留文件的内容。'],
          ['同样的内容也可能都有用', '多个工程可能各自依赖一份素材。建议先了解引用情况，需要的副本都可以保留。']],
        h('button.btn', { type: 'button', onclick: () => onlyFolder() }, PX.icon('folder'), '改为单个文件夹')));
      return;
    }
    if (dup.result.stats.cross_drives === false) c.appendChild(PX.notice('这份体检结果只比较同一磁盘内的文件。本页重新查找时，会将所选文件夹放在一起比对。', 'info'));
    const refNote = PX.referenceNote(dup.result.stats);
    if (refNote) c.appendChild(PX.notice(`${refNote}。其余位置的副本可能仍在使用，请先确认。`, 'info'));
    const limits = PX.duplicateLimits(dup.result.stats);
    if (limits) c.appendChild(PX.notice(`${limits}。已列出的副本均已校验内容。选择具体文件夹可缩小范围重新查找。`, 'warn',
      h('button.btn.small', { type: 'button', disabled: busy, onclick: () => onlyFolder(true) }, '选一个文件夹重新查找')));
    deferredScopes(c, dup.result.stats);
    if (!dup.result.groups.length) { c.appendChild(PX.empty('暂未找到重复文件', '已完成比对的文件中没有发现内容相同的副本。')); return; }

    const KEEP_LABELS = { oldest: '最早的', newest: '最新的', shortest: '路径最短的' };
    const q = dupSearch.query.trim().toLowerCase();
    const filteredGroups = dup.result.groups.filter((g) => matchDupGroup(g, q)
      && (!dup.selectedOnly || g.files.some((f) => dup.selected.has(f.path))));
    const displayed = PX.sortRows(filteredGroups, DUP_SORT, dup.sort, 'wasted').slice(0, dup.shown);
    const visible = new Set(displayed.flatMap((g) => g.files.map((f) => f.path)));
    const eligible = PX.suggestCopies(displayed, dup.selected, dup.keep).length;
    const unclear = PX.duplicateReviewGroups(displayed);
    c.appendChild(h('div.filters.dup-actions',
      h('div.filter-label', { role: 'group', 'aria-label': '优先保留' }, '优先保留', PX.seg(Object.entries(KEEP_LABELS), dup.keep, (v) => { dup.keep = v; drawDups(true); })),
      h('button.btn.small', { type: 'button', disabled: !eligible, onclick: () => selectCopies(displayed) },
        eligible ? `按规则勾选 ${eligible} 个副本` : '暂无可批选副本'),
      h('div', { style: { flex: 1 } }),
      unclear.length ? h('button.btn', { type: 'button', disabled: dup.aiBusy, onclick: () => askAI(unclear),
        title: '程序、工程里或工程旁边的副本不好判断：请模型结合路径和盘序查到的情况，说说每一份能不能删' },
      PX.icon('spark'), dup.aiBusy ? 'AI 正在看…' : `让 AI 看看这 ${unclear.length} 组`) : null,
      dup.result.groups.some((g) => g.files.some((f) => f.ai)) ? h('button.btn', { type: 'button', disabled: !PX.suggestCopies(displayed, dup.selected, dup.keep, true).length, onclick: () => selectCopies(displayed, true) }, '按 AI 建议勾选') : null));
    const anyAI = dup.result.groups.some((g) => g.files.some((f) => f.ai));
    c.appendChild(h('div.small.muted.bulk-note', '批量勾选仅对当前显示、没有勾选的组生效。工程、程序和已识别的源文件与备份需逐项确认。'));
    if (dup.selectedOnly) c.appendChild(PX.notice('只显示有勾选的组，方便同时核对保留的文件。', 'info',
      h('button.btn.small', { type: 'button', onclick: () => { dup.selectedOnly = false; drawDups(true); } }, '显示全部')));
    c.appendChild(h('div.list-tools',
      dup.result.groups.length > 1 ? PX.sortBar(DUP_SORT, dup.sort, (s) => { dup.sort = s; drawDups(true); },
        ['wasted', 'size', 'count', 'name', 'path', 'mtime', ...(anyAI ? ['ai'] : [])]) : h('span'),
      h('div.list-tools-right', dupSearch.box())));
    const list = c.appendChild(h('div.copy-groups'));
    if (!filteredGroups.length) list.appendChild(PX.empty('没有匹配的重复文件', '换个关键词试试。'));
    for (const g of displayed) {
      const grp = list.appendChild(h('div.dup-group', h('div.dup-head', h('b', `${g.files.length} 个相同文件`),
        h('span.muted.small', `每份标称 ${fmt.bytes(g.size)}`), h('span.size', '其余副本占 ' + fmt.bytes(g.wasted)))));
      if (g.files.every((f) => f.place) && g.files.some((f) => f.place !== 'build')) {
        grp.appendChild(h('div.small.muted.dup-note', '每一份都在程序文件夹、代码工程里或工程旁边，可能各自被用到，所以没有自动勾选。'
          + '删掉其中一份前，先确认对应的程序或工程不再需要它。'));
      }
      // every copy ticked is allowed (the user's call), and said plainly
      if (g.files.every((f) => dup.selected.has(f.path))) {
        grp.appendChild(PX.notice(`这 ${g.files.length} 份都勾上了：这个文件一份都不保留，只能从回收站还原。`, 'warn'));
      }
      for (const f of g.files) {
        const checked = dup.selected.has(f.path);
        const box = h('input', { type: 'checkbox', checked, disabled: !!f.blocked, 'aria-label': '选择 ' + f.path,
          onchange: (e) => { e.target.checked ? dup.selected.add(f.path) : dup.selected.delete(f.path); drawDups(true); } });
        grp.appendChild(h('div.row.dup-file' + (checked ? '' : '.keep'), box,
          h('div.cell-main.ic-cell', PX.fileIcon(f.path), h('div', h('div.name', PX.pathText(f.path)),
            f.place || f.manual_reason || f.ai || PX.sizeDifference(f) ? h('div.dup-facts', PX.copyFacts(f)) : null)),
          h('div.size.muted.small', '修改于 ' + fmt.date(f.mtime)),
          PX.rowActions({ path: f.path, ask: () => PX.ask({ type: 'file', path: f.path }, fileName(f.path)) })));
      }
    }
    if (filteredGroups.length > dup.shown) {
      list.appendChild(h('button.fold', { type: 'button', onclick: () => { dup.shown += 100; drawDups(true); } },
        `还有 ${filteredGroups.length - dup.shown} 组，显示更多`));
    }
    const sel = [];
    let size = 0;
    for (const g of dup.result.groups) for (const f of g.files) if (!f.blocked && dup.selected.has(f.path)) { sel.push(f.path); size += PX.copySize(f, g.size); }
    if (sel.length) {
      c.appendChild(h('div.actionbar.review-bar',
        h('div.grow', h('b', `已选 ${sel.length} 个副本`), PX.hiddenPicks(sel.filter((p) => !visible.has(p)).length,
          () => { dup.selectedOnly = true; dupSearch.query = ''; dup.shown = Math.max(60, sel.length); drawDups(); }),
        h('div.small.muted', '移入回收站 ' + fmt.bytes(size) + ' · 暂不释放空间')),
        h('button.btn', { type: 'button', onclick: () => { for (const p of sel) dup.selected.delete(p); dup.selectedOnly = false; drawDups(true); } }, '取消选择'),
        h('button.btn.primary', { type: 'button', onclick: async () => {
          const whole = dup.result.groups.filter((g) => g.files.every((f) => dup.selected.has(f.path)));
          const r = await PX.deleteFlow({ paths: sel, title: `把 ${sel.length} 个重复副本移到回收站`, allowPermanent: false,
            method: 'dup_delete', params: { paths_to_delete: sel },
            warning: whole.length ? `其中 ${whole.length} 组你选了全部副本，这些文件一份都不保留，只能从回收站还原：`
              + whole.slice(0, 3).map((g) => g.files[0].path.split('\\').pop()).join('、') + (whole.length > 3 ? ' 等' : '') : '' });
          if (r) {
            const gone = new Set(r.done);
            for (const g of dup.result.groups) g.files = g.files.filter((f) => !gone.has(f.path));
            dup.result.groups = dup.result.groups.filter((g) => g.files.length > 1);
            for (const g of dup.result.groups) g.wasted = PX.duplicateWaste(g);
            dup.result.stats.wasted = dup.result.groups.reduce((s, g) => s + g.wasted, 0);
            for (const p of gone) dup.selected.delete(p);
            drawDups();
          }
        } }, PX.icon('trash'), '移到回收站…')));
    }
    dupSearch.restoreFocus(focusSel);
    if (soft) main.scrollTop = top;
  }

  const rootKey = (p) => String(p).replace(/\//g, '\\').replace(/\\+$/, '').toLowerCase();
  const sameRoots = (a, b) => a.length === b.length && a.every((p) => b.some((q) => rootKey(p) === rootKey(q)));

  PX.pages.dups = {
    async render(container) {
      dupRoot = container;
      const followDefault = !dup.roots || sameRoots(dup.roots, dup.defaults || []);
      try { dup.defaults = await PX.api.call('dup_default_roots'); } catch (e) { dup.defaults ||= []; }
      if (followDefault) dup.roots = dup.defaults.slice();
      dup.selectedOnly = false;
      if (dup.status !== 'scanning') {
        try {
          const found = await PX.api.call('dup_result');
          if (found) {
            dup.result = found;
            // the check-up looks in overlapping places (your folders first, then the disks they are on)
            if (followDefault && found.stats.roots) dup.roots = PX.topRoots(found.stats.roots);
            if (!dup.scopeOpen && found.stats.min_size) dup.min = Number((found.stats.min_size / 1048576).toFixed(1));
          }
        } catch (e) { /* no existing result */ }
      }
      if (!dup.result && followDefault) {
        dup.min = (PX.state.init.settings.duplicates || {}).min_size_mb || 1;
      }
      drawDups();
    },
  };
})();
