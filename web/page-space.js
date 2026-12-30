/* 空间分析: folder tree + treemap, file types, and AI suggestions for large unknown folders.
   Also hosts the shared delete flow (confirm → progress → result) used by other pages. */
(function () {
  'use strict';
  const { h, fmt } = PX;

  // ------------------------------------------------------------------ shared delete flow
  // Keep the interactive confirmation separate from the read-only, cancellable inventory.
  async function reviewFolders(checks, source, stale) {
    const folders = checks.filter(c => c.directory && c.exists && !c.blocked);
    if (!folders.length) return checks;
    let modal, cancelled = false;
    const detail = h('div.small.muted', { role: 'status' }, '正在读取文件信息…');
    const current = h('div.mono-path');
    const stop = PX.cancelOnStart(detail, '正在停止核对，没有移动文件。');
    const timer = setTimeout(() => {
      modal = PX.modal({ title: '核对文件夹内容', locked: true,
        body: h('div', h('p', '只检查所选目录的文件信息，不读取正文。核对完再由你确认。'),
          PX.progressBar(null), current, detail),
        actions: [{ label: '停止核对', onClick: btn => { cancelled = true; return stop.stop(btn); } }] });
    }, 350);
    let reviewed;
    try {
      reviewed = await PX.api.run('review_folders', { items: folders.map(c => c.path),
        versions: Object.fromEntries(folders.map(c => [c.path, c.version])), source }, p => {
        if (cancelled) return;
        current.textContent = p.current ? PX.displayPath(p.current) : '';
        detail.textContent = (p.total > 1 ? `第 ${(p.done || 0) + 1} / ${p.total} 个目录 · ` : '')
          + `已核对 ${fmt.count(p.files)} 个文件 · ${fmt.count(p.dirs)} 个文件夹 · ${fmt.bytes(p.size || 0)}`;
      }, stop.started);
    } catch (e) {
      if (!e.cancelled) PX.fail(e);
      return null;
    } finally {
      clearTimeout(timer);
      modal?.close();
    }
    if (cancelled || stale()) return null;
    const byPath = new Map((reviewed || []).map(r => [r.path, r]));
    return checks.map(c => {
      if (!c.directory || !c.exists || c.blocked) return c;
      const row = byPath.get(c.path);
      if (!row || (!row.blocked && (!row.version || !row.directory))) return { ...c, blocked: '未能完整核对，请重新扫描' };
      return { ...c, ...row };
    });
  }

  function folderSummary(folders) {
    const count = folders.reduce((sum, c) => sum + (c.files || 0), 0);
    const children = folders.reduce((sum, c) => sum + (c.dirs || 0), 0);
    return h('div.folder-review',
      PX.icon('shield'), h('div',
        h('b', `已核对 ${fmt.count(folders.length)} 个目录 · 含 ${fmt.count(count)} 个文件、${fmt.count(children)} 个子目录`),
        h('div.small', '操作前再检查一次。发现新增、移除或文件信息变化时，保留对应目录。'),
        h('div.small.muted', '核对依据是名称、身份、大小和时间等信息，不能判断文件用途。请先确认没有需要保留的内容。')));
  }

  // paths: list of absolute paths. Returns the job result, or null if cancelled.
  // warning: what the user should read before confirming (shown above the list)
  PX.deleteFlow = async function ({ paths, title, allowPermanent = true, defaultMode = 'recycle', source = 'space', method = 'delete_paths', params, warning, pathWarnings, current: stillCurrent }) {
    let checks;
    try { checks = await PX.api.call('check_paths', { items: paths }); } catch (e) { PX.fail(e); return null; }
    const stale = () => {
      if (!stillCurrent || stillCurrent()) return false;
      PX.toast('勾选或列表已变化。未移动文件，请重新核对。');
      return true;
    };
    if (stale()) return null;
    if (method !== 'delete_paths' && checks.some(c => c.directory)) {
      PX.toast('原文件已变成文件夹，请重新扫描后核对。', true);
      return null;
    }
    checks = await reviewFolders(checks, source, stale);
    if (!checks) return null;
    const blocked = checks.filter((c) => c.blocked);
    const ok = checks.filter((c) => !c.blocked && c.exists);
    const declined = blocked.filter(c => c.directory);
    const blockedList = () => PX.reviewList(blocked, c => h('div.row',
      h('div.confirm-item', h('div.mono-path', PX.displayPath(c.path)), h('div.small.caution-text', c.blocked))));
    if (!ok.length && declined.length) {
      PX.modal({ title: '文件夹已保留', body: h('div', h('p', '没有移动或删除文件。请先核对以下位置。'), blockedList()),
        actions: [{ label: '知道了', kind: 'primary' }] });
      return null;
    }
    if (!ok.length) {
      PX.toast(blocked.length ? `「${PX.displayPath(blocked[0].path)}」不能删除：${blocked[0].blocked}` : '选中的项目已不存在', true);
      return null;
    }
    const size = ok.reduce((s, c) => s + (c.size || 0), 0);
    const unmeasured = ok.filter((c) => !Number.isFinite(c.size)).length;
    const cautions = ok.filter((c) => c.caution || pathWarnings?.get(c.path));
    const folders = ok.filter(c => c.directory);
    const recycleOnly = folders.some(c => !c.permanent);
    allowPermanent = allowPermanent && !recycleOnly;
    let mode = allowPermanent ? defaultMode : 'recycle';
    if (method === 'dup_delete' && ok.length !== paths.length) {
      PX.toast('有副本已受保护或不存在。请重新查找后核对保留项。', true);
      return null;
    }
    const list = PX.reviewList(ok, (c) => h('div.row', h('div.confirm-item', h('div.mono-path', PX.displayPath(c.path)),
      c.directory ? h('div.small.muted', `${fmt.count(c.files)} 个文件 · ${fmt.count(c.dirs)} 个子目录`
        + (c.newest ? ' · 最近修改 ' + fmt.datetime(c.newest) : '')) : null,
      c.risk ? h('div.small.caution-text', c.risk) : null,
      PX.sizeDifference(c) ? h('div.small.muted', PX.sizeDifference(c)) : null,
      c.caution ? h('div.small.caution-text', c.caution) : null,
      pathWarnings?.get(c.path) ? h('div.small.caution-text', pathWarnings.get(c.path)) : null),
    h('div.size', Number.isFinite(c.size) ? fmt.bytes(c.size) : '大小未知')));
    const confirmLabel = () => mode === 'permanent' ? '确认永久删除' : '确认移入回收站';
    const choices = h('div');
    const drawChoices = () => {
      PX.clear(choices);
      const opt = (value, label, desc) => h('label.choice' + (mode === value ? '.on' : ''),
        h('input', { type: 'radio', name: 'delmode', checked: mode === value, onchange: () => {
          mode = value;
          const confirm = choices.closest('.modal')?.querySelector('.foot .btn:last-child');
          if (confirm) {
            confirm.textContent = confirmLabel();
            confirm.classList.toggle('destructive', mode === 'permanent');
            confirm.classList.toggle('primary', mode !== 'permanent');
          }
          for (const el of choices.children) el.classList.toggle('on', el.querySelector('input').checked);
        } }),
        h('div', h('b', label), h('div.small.muted', desc)));
      choices.appendChild(opt('recycle', '移到回收站（推荐）', '可以从回收站恢复，清空回收站后才会真正释放空间。放不进回收站的大文件，Windows 会先问你是否直接删除。'));
      if (allowPermanent) choices.appendChild(opt('permanent', '直接删除', '立即释放空间，无法从回收站恢复。'));
    };
    drawChoices();
    const body = h('div',
      h('div.summary', PX.directEstimate({ direct: size, unmeasured })),
      warning ? PX.notice(warning, 'warn') : null,
      folders.length ? folderSummary(folders) : null,
      cautions.length ? PX.notice(`有 ${cautions.length} 项需要留意，请逐项核对路径下的提示。`, 'warn') : null,
      list,
      blocked.length ? h('details.excluded-folders', h('summary', `另有 ${blocked.length} 项已保留 · 查看原因`), blockedList()) : null,
      recycleOnly ? h('p.small.muted', '本批仅可选择移到回收站。若 Windows 提示无法回收，建议取消，先确认备份。') : null,
      choices);
    const confirmed = await PX.confirm({ title: blocked.length ? `仅处理已核对的 ${ok.length} 项` : title || `删除 ${ok.length} 项`, body, ok: confirmLabel(), okKind: mode === 'permanent' ? 'destructive' : 'primary', wide: true });
    if (!confirmed || stale()) return null;

    // stays until the work is done (a click beside it must not hide it): what is being moved, how far, for how long
    const bar = PX.progressBar(null);
    const current = h('div.del-current');
    const meta = h('div.work-meta', h('span.work-count', '准备中…'), h('span.work-time', '已用 0:00'));
    const hint = h('div.small.muted.del-hint', mode === 'recycle'
      ? '大文件夹可能要几分钟，Windows 会显示自己的进度窗口；回收站放不下的，Windows 会问你是否直接删除。' : '');
    let jobId = null, stopButton = null;
    const started = Date.now();
    let last = {};
    const paint = () => {
      const p = last;
      PX.workBar(bar, p.total > 1 ? (p.done || 0) / p.total : null);
      current.textContent = p.current ? PX.displayPath(p.current) : '';
      meta.firstChild.textContent = p.reviewing ? `再次核对 · ${fmt.count(p.review_files)} 个文件 · ${fmt.bytes(p.review_size)}`
        : p.total ? `${p.done || 0} / ${p.total} 项`
        + (p.removed_files ? ` · 已删除 ${fmt.count(p.removed_files)} 个文件` : '')
        + (p.freed ? ` · ${fmt.bytes(p.freed)}` : '') : '准备中…';
      meta.lastChild.textContent = `已用 ${fmt.clock((Date.now() - started) / 1000)}`;
    };
    paint();
    const ticker = setInterval(paint, 500);
    const dlg = PX.modal({ title: mode === 'recycle' ? '正在移到回收站' : '正在删除', locked: true,
      body: h('div', bar, meta, current, hint),
      actions: [{ label: '停止', disabled: true, ref: btn => { stopButton = btn; }, onClick: async btn => {
        if (!jobId || btn.disabled) return false;
        btn.disabled = true;
        btn.textContent = '正在停止…';
        const previous = hint.textContent;
        hint.textContent = '已请求停止。正在等待当前步骤结束，已完成的操作不会自动撤销。';
        try { await PX.api.cancel(jobId); }
        catch (err) {
          btn.disabled = false;
          btn.textContent = '停止';
          hint.textContent = previous;
          PX.fail(err);
        }
        return false;
      } }] });
    let result = null;
    try {
      const callParams = params ? { ...params } : { items: ok.map((c) => c.path), mode, source };
      if (method === 'delete_paths') {
        callParams.items = ok.map(c => c.path);
        callParams.source = source;
        callParams.mode = mode;
        callParams.versions = Object.fromEntries(ok.map(c => [c.path, c.version]));
      }
      result = await PX.api.run(method, callParams, (p) => { last = p; paint(); }, (id) => {
        jobId = id;
        if (stopButton) stopButton.disabled = false;
      });
    } catch (e) {
      clearInterval(ticker);
      dlg.close();
      if (!e.cancelled) PX.fail(e);
      else PX.toast('已停止，尚未执行文件操作。');
      return null;
    }
    clearInterval(ticker);
    dlg.close();
    if (PX.sandbox) PX.sandbox.refresh();
    for (const path of result.incomplete || []) PX.sel.paths.delete(path);
    const failed = new Set((result.failures || []).map(item => item.path));
    for (const folder of folders) if (failed.has(folder.path)) PX.sel.paths.delete(folder.path);
    PX.deleteResult(result);
    return result;
  };

  // A path leaving its original folder does not prove a permanent deletion.
  PX.deleteResult = function (result) {
    const failures = result.failures || [];
    const partial = result.incomplete || [];
    const skipped = result.skipped || [];
    const nuked = result.permanent || [];
    const uncertain = result.unconfirmed || [];
    const binned = result.done.length - nuked.length - uncertain.length + (result.partial || []).length;
    const lines = h('div.confirm-list');
    if (result.mode === 'recycle') {
      if (binned) lines.appendChild(h('div.row', h('div', h('b', `移到回收站 ${binned} 项`), h('div.small.muted', '可按本次操作核对回收站，暂不计入释放量')),
        h('span.num', fmt.bytes(Math.max(0, result.freed - (result.permanent_bytes || 0) - (result.unconfirmed_bytes || 0))))));
      if (uncertain.length) lines.appendChild(h('div.row', h('div', h('b', `还原状态待核实 ${uncertain.length} 项`),
        h('div.small.muted', uncertain.slice(0, 3).map(PX.displayPath).join('、') + (uncertain.length > 3 ? ' 等，详见操作记录' : ''))),
        h('span.num', fmt.bytes(result.unconfirmed_bytes || 0))));
      if (nuked.length) lines.appendChild(h('div.row', h('div', h('b', `直接删除 ${nuked.length} 项`), h('div.small.muted', nuked.slice(0, 3).map(PX.displayPath).join('、'))),
        h('span.num', fmt.bytes(result.permanent_bytes || 0))));
    } else {
      const label = partial.length ? `已永久删除 ${fmt.count(result.removed_files)} 个文件` : `永久删除 ${result.done.length} 项`;
      lines.appendChild(h('div.row', h('div', h('b', label)), h('span.num', fmt.bytes(result.freed))));
    }
    const body = h('div',
      h('div.summary', failures.length && !result.done.length && !partial.length && !result.removed_files && !result.freed
        ? '未移动或删除文件'
        : (result.mode === 'recycle' ? '已处理 ' : result.space_change ? '删除文件占用 ' : '已释放 ') + fmt.bytes(result.freed)),
      result.cancelled ? PX.notice('处理已停止。已完成的操作不会自动撤销，请核对下方记录。', 'info') : null,
      partial.length ? PX.notice(`${partial.length} 个文件夹只处理了一部分。请先重新扫描，再决定如何处理剩余内容。`
        + partial.slice(0, 2).map(PX.displayPath).join('、'), 'warn') : null,
      uncertain.length ? PX.notice(PX.binCaution, 'warn') : null,
      nuked.length ? PX.notice(`${nuked.length} 项太大，回收站放不下，你在 Windows 的提示里选了直接删除：已经彻底删除，不能从回收站还原。`, 'warn') : null,
      lines,
      PX.spaceChange(result.space_change, result.mode),
      skipped.length ? h('div', { style: { marginTop: '10px' } }, h('b', '正在被程序使用，已跳过：'),
        h('span.small.muted', ' 它们没有动；关掉相关程序后可以再处理'),
        h('div.confirm-list', skipped.slice(0, 50).map((f) => h('div.row', h('div.name.mono-path', PX.displayPath(f.path)), h('div.small.muted', f.reason))))) : null,
      failures.length ? h('div.delete-issues', h('b', PX.icon('shield'), `${result.failed} 项没有完成`),
        PX.reviewList(failures, f => h('div.row', h('div.confirm-item', h('div.mono-path', PX.displayPath(f.path)),
          h('div.small.caution-text', f.reason))))) : null);
    PX.modal({ title: uncertain.length ? '请核对回收站' : result.cancelled ? '已停止处理'
      : partial.length || failures.length ? '有项目未完成' : nuked.length ? '完成，部分已直接删除' : '完成', body, actions: [
      ...(result.mode === 'recycle' && (binned > 0 || uncertain.length)
        ? [result.entry_id || result.entries?.length
          ? { label: '找回这批文件', onClick: () => { PX.recovery.choose(result); return false; } }
          : { label: '打开回收站', onClick: () => { PX.recovery.bin(); return false; } }] : []),
      { label: '好的', kind: 'primary' },
    ] });
  };

  // ------------------------------------------------------------------ state
  const state = { status: 'idle', loading: false, target: null, progress: {}, jobId: null, result: null, nodeId: 0,
    node: null, treemap: null, chartMode: 'map', tablePage: 0, view: 'dirs', selected: PX.sel.paths, focus: null, search: null,
    ai: { status: 'idle', result: null, progress: {}, selected: PX.sel.paths, jobId: null, showKeep: false },
    types: null, typesFailed: false, sort: { key: 'size', dir: 'desc' }, typeSort: { key: 'bytes', dir: 'desc' }, aiSort: { key: 'score', dir: 'desc' } };
  let searchSeq = 0, searchTimer = null, openSeq = 0;
  const dirSearch = PX.makeSearch('查找文件夹', (q) => {
    clearTimeout(searchTimer);
    const seq = ++searchSeq;
    const trimmed = q.trim();
    state.search = null;
    state.focus = null;
    state.tablePage = 0;
    rerender(true);  // no actionable rows from the previous query while awaiting a new one
    if (!trimmed) return;
    searchTimer = setTimeout(async () => {
      try {
        const r = await PX.api.call('space_search', { query: trimmed, limit: 60 });
        if (seq === searchSeq) { state.search = r; rerender(true); }
      } catch (e) {
        if (seq === searchSeq) { state.search = { items: [], total: 0, failed: true }; rerender(true); PX.fail(e); }
      }
    }, 120);
  });
  // the folder list's columns, the file types and the AI's suggestions: what each can be sorted by
  const DIR_SORT = {
    name: { label: '名称', kind: 'text', get: (it) => PX.displayPath(it.name) },
    size: { label: '大小', kind: 'num', get: (it) => it.size },
    files: { label: '文件数', kind: 'num', get: (it) => (it.type === 'dir' ? it.files : null) },
    mtime: { label: '修改时间', kind: 'date', get: (it) => it.mtime || null },
  };
  const TYPE_SORT = {
    label: { label: '类型', kind: 'text', get: (t) => t.label },
    bytes: { label: '大小', kind: 'num', get: (t) => t.bytes },
    count: { label: '文件数', kind: 'num', get: (t) => t.count },
  };
  const AI_SORT = {
    score: { label: '建议清理度', kind: 'num', get: (s) => s.score },
    size: { label: '大小', kind: 'num', get: (s) => s.size },
    path: { label: '路径', kind: 'text', get: (s) => PX.displayPath(s.path) },
    app: { label: '类型', kind: 'text', get: (s) => (s.app && s.app !== '未知' ? s.app : null),
      words: ['按 AI 判断的程序或用途分在一起', '倒序'] },
    mtime: { label: '修改时间', kind: 'date', get: (s) => s.mtime || null },
    confidence: { label: 'AI 把握', kind: 'num', get: (s) => (s.source === 'knowledge' ? null : s.confidence) },
  };

  async function start(target) {
    if (state.status === 'scanning') { PX.go('space'); return; }
    if (PX.workBlocked()) return;
    const prev = { target: state.target, result: state.result, nodeId: state.nodeId, node: state.node,
      treemap: state.treemap, ai: state.ai, types: state.types, typesFailed: state.typesFailed, search: state.search };
    const previousQuery = prev.search ? dirSearch.query : '';
    openSeq++;
    searchSeq++;
    clearTimeout(searchTimer);
    state.target = target;
    state.status = 'scanning';
    state.progress = {};
    state.result = null;
    state.node = null;
    state.treemap = null;
    state.ai = { status: 'idle', result: null, progress: {}, selected: PX.sel.paths, jobId: null, showKeep: false };
    state.types = null;
    state.typesFailed = false;
    dirSearch.query = '';
    state.search = null;
    PX.go('space', { top: true });
    try {
      state.result = await PX.api.run('space_scan', { root: target }, (p) => {
        state.progress = p;
        if (!root || !PX.isCurrent('space')) return;
        PX.workText(root, '.working .big', fmt.bytes(p.bytes || 0));
        PX.workText(root, '.working .muted', scanCount(p));
      }, (id) => { state.jobId = id; rerender(true); });
      state.status = 'done';
      await open(state.result.root.id, true);
    } catch (e) {
      if (!state.result && prev.result) {
        Object.assign(state, prev, { status: 'done' });
        dirSearch.query = previousQuery;
      } else {
        state.status = state.result ? 'done' : 'idle';
      }
      if (!e.cancelled) PX.fail(e);
    }
    state.jobId = null;
    state.loading = false;
    if (state.view === 'types' && state.result && !state.types) await loadTypes(false);
    rerender();
  }

  async function open(nodeId, silent, historyId) {
    // Walking a very wide directory can finish after a later navigation or scan.
    const seq = ++openSeq;
    const current = state.result;
    try {
      const args = { node_id: nodeId, ...(historyId ? { history_id: historyId } : {}) };
      const [node, tm] = await Promise.all([PX.api.call('space_node', args), PX.api.call('space_treemap', args)]);
      if (seq !== openSeq || !current || current !== state.result) return false;
      if (nodeId !== state.nodeId || node.unavailable || state.node?.scanned_at !== current.scanned_at) {
        state.focus = null;
        state.tablePage = 0;
      }
      node.scanned_at = current.scanned_at;
      state.nodeId = nodeId;
      state.node = node;
      state.treemap = node.unavailable ? null : tm;
      if (historyId) {
        searchSeq++;
        clearTimeout(searchTimer);
        state.search = state.focus = null;
        dirSearch.query = '';
        state.tablePage = 0;
      }
      if (!silent) state.view = 'dirs';
    } catch (e) {
      if (seq !== openSeq || current !== state.result) return false;
      if (silent && state.result && nodeId !== state.result.root.id) return open(state.result.root.id, true);
      PX.fail(e);
      return false;
    }
    if (!silent) rerender();
    return true;
  }

  async function pickFolder() {
    try {
      const folder = await PX.api.call('pick_folder');
      if (folder) start(folder);
    } catch (e) { PX.fail(e); }
  }

  // ------------------------------------------------------------------ rendering
  let root = null;
  function rerender(soft) {
    if (!root || !PX.isCurrent('space')) return;
    if (dirSearch.composing) return;
    const focusSel = dirSearch.captureFocus();
    const main = document.getElementById('main');
    const top = main.scrollTop;
    PX.clear(root);
    draw(root);
    dirSearch.restoreFocus(focusSel);
    if (soft) main.scrollTop = top;
  }

  function locationBar() {
    const bar = h('div.loc-bar');
    for (const d of PX.state.init.drives) {
      const on = state.target && state.target.toLowerCase() === d.root.toLowerCase();
      bar.appendChild(h('button.btn' + (on ? '.on' : ''), { type: 'button', disabled: state.status === 'scanning', onclick: () => start(d.root) },
        PX.icon('drive'), d.letter || d.root.replace(/\\$/, '')));
    }
    bar.appendChild(h('button.btn', { type: 'button', disabled: state.status === 'scanning', onclick: pickFolder }, PX.icon('folder'), '选择文件夹…'));
    return bar;
  }

  const scanCount = (p) => `${fmt.count(p.dirs || 0)} 个文件夹，${fmt.count(p.files || 0)} 个文件，${fmt.seconds(p.elapsed)}`;

  function draw(container) {
    const stats = state.result && state.result.stats;
    const sub = state.status === 'scanning' ? '正在扫描 ' + PX.displayPath(state.target)
      : stats ? `${state.result.root.virtual ? state.result.root.name : PX.displayPath(state.result.root.path)}：${fmt.count(stats.dirs)} 个文件夹，${fmt.count(stats.files)} 个文件，用时 ${fmt.seconds(stats.seconds)}`
        : '按实际占用查看磁盘和文件夹，定位占用空间最多的内容。';
    container.appendChild(h('div.page-head', h('div.grow', h('h1', '空间分析'), h('div.sub', sub)), state.result || state.status === 'scanning' ? locationBar() : null));

    if (state.status === 'scanning') {
      const p = state.progress;
      container.appendChild(h('div.working',
        h('div.line', h('span.big', fmt.bytes(p.bytes || 0)),
          h('span.muted', scanCount(p)),
          state.jobId ? h('button.btn.small', { type: 'button', onclick: () => PX.api.cancel(state.jobId) }, '停止') : null),
        PX.progressBar(null)));
      PX.scanFeed.mount(container);
      return;
    }
    if (!state.result || !state.node) {
      if (state.loading) { container.appendChild(PX.progressBar(null)); return; }
      container.appendChild(PX.toolIntro('map', '选择一个磁盘或文件夹',
        '点击下方位置开始扫描。文件数量多时会花更长时间，可以随时停止。',
        [['不知道从哪里开始', '系统盘空间不足时，先看用户目录内的下载、视频和应用数据。点击方块可逐层查看。'],
          ['查看占用变化', '完成两次同范围扫描后，可以按目录查看增加和减少。默认只记本次运行。'],
          ['留意占用差异', '稀疏文件、压缩文件和云端占位文件显示的大小可能远超实际占用。大不代表可以删除。']],
        locationBar()));
      return;
    }
    if (stats?.needs_rescan || stats?.estimated_change) {
      const note = stats.needs_rescan ? '部分文件与之前的扫描不一致，无法核实的占用保留上次统计。'
        : '部分小文件按移走时的大小估算，统计可能与实际有差异。';
      container.appendChild(PX.notice(note + '可在上方选取磁盘或文件夹重新扫描。', 'info'));
    }
    if ((stats?.denied || stats?.protected) && state.view !== 'changes') {
      const text = PX.spaceReadNote(stats, PX.state.init.admin, state.result.before_elevation);
      const detail = h('button.btn.small', { type: 'button',
        onclick: (e) => PX.spaceChart.showIssues(state.result, e.currentTarget) }, stats.protected ? '查看跳过原因' : '查看未读位置');
      container.appendChild(stats.denied ? PX.notice(text, 'info', detail) :
        h('div.space-protected-note.small', PX.icon('shield'), h('span', text), detail));
    }
    const aiCount = state.ai.result ? state.ai.result.suggestions.filter((s) => !s.expanded).length : 0;
    const tabs = h('div.tabs', { role: 'tablist' },
      [['dirs', '文件夹'], ['changes', '占用变化'], ['types', '文件类型'], ['ai', aiCount ? `AI 建议（${aiCount}）` : 'AI 建议']].map(([id, label]) =>
        h('button' + (state.view === id ? '.on' : ''), { type: 'button', role: 'tab', 'aria-selected': state.view === id ? 'true' : 'false',
          onclick: () => { state.view = id; if (id === 'types') loadTypes(); rerender(); } }, label)));
    container.appendChild(tabs);
    if (state.view === 'changes') {
      const result = state.result;
      const active = () => result === state.result && state.view === 'changes' && PX.isCurrent('space');
      PX.spaceHistory.mount(container, result, {
        active, scan: start, redraw: () => rerender(true),
        reload: async () => {
          try {
            const data = await PX.api.call('space_result');
            if (active()) { state.result = data; PX.go('space', { top: true }); }
          } catch (err) { PX.fail(err); }
        },
        open: async (nodeId, id) => {
          if (await open(nodeId, false, id)) document.getElementById('main').scrollTop = 0;
        },
      });
    }
    else if (state.view === 'types') drawTypes(container);
    else if (state.view === 'ai') drawAI(container);
    else drawDirs(container);
  }

  // ---------------- folders view
  function noteTags(row) {
    const tags = [];
    if (row.note) tags.push(h('span.tag', h('span.dot', { style: { background: PX.kindColor(row.note.kind) } }), row.note.label));
    if (row.ai) {
      const kind = row.ai.verdict === 'clean' ? 'good' : row.ai.verdict === 'keep' ? '' : 'warn';
      tags.push(PX.tag('AI：' + row.ai.verdict_label, kind, 'spark'));
    }
    if (row.denied) tags.push(PX.tag('未完整读取', 'warn'));
    if (row.cloud) tags.push(PX.tag('含云端文件'));
    if (row.links) tags.push(PX.tag('含链接（未计入）'));
    if (row.excluded) tags.push(PX.tag('部分位置已排除'));
    return tags;
  }

  function folderPager(page, last, total, start, end) {
    function change(to) {
      if (!Number.isSafeInteger(to) || to < 0 || to > last || to === page) return;
      state.focus = null;
      state.tablePage = to;
      rerender(true);
      const el = root.querySelector('.space-pager');
      el?.focus({ preventScroll: true });
      el?.scrollIntoView({ block: 'start' });
    }
    return h('div.space-pager.small', { tabindex: -1, 'aria-label': '当前目录分页' },
      h('span.grow.muted', `${fmt.count(start + 1)}–${fmt.count(end)} / ${fmt.count(total)} 项`),
      h('button.btn.small', { type: 'button', disabled: !page, onclick: () => change(page - 1) }, '上一页'),
      h('input', { type: 'number', min: 1, max: last + 1, value: page + 1, 'aria-label': '页码，回车跳转',
        onkeydown: (e) => { if (e.key === 'Enter') change(Number(e.target.value) - 1); } }),
      h('span.muted', '/ ' + (last + 1)),
      h('button.btn.small', { type: 'button', disabled: page === last, onclick: () => change(page + 1) }, '下一页'));
  }
  function drawDirs(container) {
    const data = state.node;
    const parentCrumb = data.crumbs.length > 1 ? data.crumbs[data.crumbs.length - 2] : null;
    const crumbs = h('div.crumbs');
    data.crumbs.forEach((c, i) => {
      if (i) crumbs.appendChild(h('i', '›'));
      crumbs.appendChild(h('button', { type: 'button', onclick: () => open(c.id) }, PX.displayPath(c.name)));
    });
    container.appendChild(h('div.crumbs-line',
      parentCrumb ? h('button.btn.quiet.small', { type: 'button', title: '返回上一级（Backspace / Alt+↑）',
        onclick: () => open(parentCrumb.id) }, PX.icon('up'), '上一级') : null,
      crumbs,
      dirSearch.box(),
      data.node.path ? PX.revealButton(data.node.path, '在资源管理器中打开') : null));

    const sq = dirSearch.query.trim();
    const searching = !!sq;
    const liveNote = !searching && PX.folderReadNote(data);
    if (liveNote) container.appendChild(PX.notice(liveNote, 'info'));
    const parentSize = (searching ? (state.result && state.result.root.size) : data.node.size) || 1;
    const rawItems = searching ? ((state.search && state.search.items) || []) : [...data.children, ...data.files];
    const sorted = PX.sortRows(rawItems, DIR_SORT, state.sort, 'size');
    const { items, page, last, start } = PX.spacePage(sorted, state.tablePage, state.focus);
    state.tablePage = page;
    view.paged = last > 0;
    view.displayed = items;
    view.rows.clear();
    const focused = items.find((it) => it.path === state.focus) || null;
    const listWrap = h('div.space-files');
    if (searching && state.search) {
      const total = state.search.total || 0;
      listWrap.appendChild(h('div.small.muted', { style: { marginBottom: '8px' } },
        total ? `找到 ${fmt.count(total)} 个匹配的文件夹` + (total > items.length ? `，按从大到小显示前 ${items.length} 个` : '') + '（双击进入，或点定位图标在空间图中查看）'
          : state.search.failed ? '未能完成搜索，请重试' : '没有找到匹配的文件夹'));
    }
    const pager = () => folderPager(page, last, sorted.length, start, start + items.length);
    if (last) {
      listWrap.appendChild(pager());
      const elsewhere = sorted.reduce((n, r, i) => n + ((i < start || i >= start + items.length) &&
        !r.blocked && state.selected.has(r.path) ? 1 : 0), 0);
      listWrap.appendChild(h('div.small.muted.space-scope', elsewhere
        ? `其他页另选了 ${fmt.count(elsewhere)} 项，本页操作不会包含它们。` : '翻页保留勾选，每次只处理当前页。'));
    }
    const head = (id, cls) => PX.sortHead(DIR_SORT, state.sort, id, (s) => { state.sort = s; state.tablePage = 0; state.focus = null; rerender(true); }, cls);
    listWrap.appendChild(h('div.thead.space-head', h('span'), head('name'), head('size', 'r'), head('files', 'r'), head('mtime', 'r'), h('span')));
    const list = listWrap.appendChild(h('div.list'));
    for (const it of items) {
      const isDir = it.type === 'dir';
      const box = h('input', { type: 'checkbox', checked: state.selected.has(it.path), disabled: !!it.blocked || PX.resultLocked?.(),
        title: it.blocked || '', 'aria-label': '选择 ' + it.name, onclick: (e) => e.stopPropagation(),
        onchange: (e) => { e.target.checked ? state.selected.add(it.path) : state.selected.delete(it.path); updateBar(); } });
      const tags = isDir ? noteTags(it) : [];
      const share = h('div.share', h('i', { style: { width: Math.min(100, (it.size / parentSize) * 100) + '%',
        '--tile': isDir ? PX.kindColor(it.note ? it.note.kind : 'unknown') : 'var(--ink-3)' } }));
      const enterFromRow = () => {
        if (searching && isDir) { dirSearch.query = ''; state.search = null; open(it.id); return; }
        enter(it);
      };
      const row = list.appendChild(h('div.row.space-row' + (it === focused ? '.focus' : ''), {
        tabindex: '0', title: it.path,
        onclick: () => focusItem(it),
        ondblclick: (e) => { if (!e.target.closest('button, input')) enterFromRow(); },
        onkeydown: (e) => {
          if (e.target !== e.currentTarget) return;
          if (e.key === 'Enter') { e.preventDefault(); enterFromRow(); }
          else if (e.key === ' ') {
            e.preventDefault();
            if (!box.disabled) { box.checked = !box.checked; box.checked ? state.selected.add(it.path) : state.selected.delete(it.path); updateBar(); }
          } else if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
            e.preventDefault();
            const idx = items.indexOf(it) + (e.key === 'ArrowDown' ? 1 : -1);
            if (idx >= 0 && idx < items.length) {
              const next = items[idx];
              focusItem(next, true);
              view.rows.get(next.path)?.focus({ preventScroll: true });
            }
          }
        },
      }, box,
      h('div.cell-main',
        h('div.nm', PX.fileIcon(it.path, isDir), h('span.name', PX.displayPath(it.name))),
        searching ? h('div.sub', PX.pathText(it.path)) : null,
        tags.length ? h('div.label', tags) : null, share),
      h('div.size', fmt.bytes(it.size)),
      h('div.size.muted', isDir ? fmt.count(it.files) : ''),
      h('div.size.muted.small', fmt.date(it.mtime)),
      searching ? h('div.row-actions',
        it.parent_id !== undefined ? h('button.btn.quiet.small.reveal', { type: 'button', title: '在空间图中定位', 'aria-label': '在空间图中定位',
          onclick: async (e) => {
            e.stopPropagation();
            const targetPath = it.path;
            dirSearch.query = '';
            state.search = null;
            if (!await open(it.parent_id, true)) return;
            state.focus = targetPath;
            rerender();
          } }, PX.icon('map')) : null,
        PX.revealButton(it.path)) : PX.pathButtons(it.path, isDir)));
      view.rows.set(it.path, row);
    }
    if (last) listWrap.appendChild(pager());
    if (!searching && page === last && data.more_files) list.appendChild(h('div.row.muted.small', { style: { gridTemplateColumns: '1fr' } },
      `另有 ${fmt.count(data.more_files)} 个较小的文件，共 ${fmt.bytes(data.more_bytes)}`));
    if (!items.length) list.appendChild(h('div.empty', searching ? (state.search ? '换个关键词试试' : '正在查找…')
      : liveNote || data.node.denied || data.node.links ? '当前没有可显示的内容' : '这个文件夹是空的'));

    view.detail = detailCard(focused);
    view.chart = searching ? null : PX.spaceChart.create({
      data, map: state.treemap, rows: new Map(data.children.map((c) => [c.id, c])), selected: focused,
      mode: state.chartMode, setMode: (mode) => { state.chartMode = mode; }, focus: focusItem, open,
    });
    const side = h('div.treemap-wrap', view.detail, searching ? h('div.space-search-note.small',
      '搜索结果可能互相包含，不能直接相加。点击定位图标查看所在目录的占用图。') : view.chart.panel);
    container.appendChild(h('div.space-grid', listWrap, side));
    container.appendChild(actionBar());
    requestAnimationFrame(() => { view.chart?.draw?.(); fitDetail(); });
  }

  // One click selects an item -- its details on the right, its block lit in the map; a double-click (or Enter)
  // goes into a folder or opens a file, as in Explorer. A click must not redraw the page: the second click of
  // a double-click would land on a new element.
  const view = { rows: new Map(), chart: null, detail: null };
  function focusItem(it, scroll) {
    state.focus = it ? it.path : null;
    if (it && view.paged && !view.rows.has(it.path)) rerender(true);
    for (const [p, el] of view.rows) el.classList.toggle('focus', p === state.focus);
    view.chart?.highlight?.(it);
    if (scroll && it) view.rows.get(it.path)?.scrollIntoView({ block: 'nearest' });
    if (view.detail) {
      const card = detailCard(it);
      view.detail.replaceWith(card);
      view.detail = card;
      fitDetail();
    }
  }
  function enter(it) {
    if (it.type === 'dir') { open(it.id); return; }
    if (PX.canOpen(it.path)) { PX.openPath(it.path); return; }
    PX.reveal(it.path);
    PX.toast('程序和脚本不会直接运行，已在资源管理器中显示');
  }

  // what is selected (or, with nothing selected, the folder being viewed). The card keeps one height so the map
  // below it does not jump; what does not fit is cut at a whole line (fitDetail), the full text in its tooltip.
  function detailCard(it) {
    const current = !it;
    const x = it || state.node.node;
    const isDir = x.type !== 'file';
    const facts = [PX.sizeDifference(x) || '占用 ' + fmt.bytes(x.size)];
    if (!current && !dirSearch.query.trim()) {
      const share = PX.spaceChart.percent(x.size, state.node.node.size);
      if (share) facts.push('占本层 ' + share);
    }
    if (isDir) {
      facts.push(`${fmt.count(x.files)} 个文件`);
      if (x.dirs) facts.push(`${fmt.count(x.dirs)} 个${x.virtual ? '文件夹' : '子文件夹'}`);
    }
    if (x.mtime) facts.push((isDir ? '最近修改 ' : '修改于 ') + fmt.date(x.mtime));
    const tags = isDir ? noteTags(x) : [];
    if (x.blocked) tags.unshift(PX.tag(x.blocked, 'bad', 'lock'));  // first: the line it is on is always shown
    const [lead, about] = x.ai && x.ai.reason ? ['AI：', x.ai.reason] : x.note && x.note.advice ? ['', x.note.advice] : ['', ''];
    const hint = current ? '单击列表或图块看详情。双击进入文件夹或打开支持的文件。'
      : !isDir && !PX.canOpen(x.path) ? '此类文件只支持定位，盘序不会直接打开。' : '';
    const name = x.virtual ? x.name : current ? PX.displayPath(x.path) : PX.displayPath(x.name);
    return h('div.space-detail',
      h('div.sd-head', x.virtual ? PX.icon('drive', 'file-ic') : PX.fileIcon(x.path, isDir), h('b.sd-title', { title: name }, name),
        h('span.sd-kicker', x.virtual ? '扫描总览' : current ? '当前文件夹' : isDir ? '选中的文件夹' : '选中的文件')),
      current ? null : h('div.sd-path', PX.pathText(x.path)),
      h('div.sd-meta', h('span.sd-facts', facts.join(' · ')), tags),
      about || hint ? h('div.sd-text', { title: [lead + about, hint].filter(Boolean).join('\n') },
        lead ? h('b', lead) : null, about, hint ? h('span.sd-hint', (about ? ' ' : '') + hint) : null) : null,
      x.virtual ? h('div.sd-actions', PX.helpButton('空间不够', '如何腾出空间')) : h('div.sd-actions',
        current ? null : isDir ? h('button.btn.small.primary', { type: 'button', onclick: () => {
          dirSearch.query = ''; state.search = null; open(x.id);
        } }, PX.icon('chev'), '进入')
          : PX.canOpen(x.path) ? h('button.btn.small.primary', { type: 'button', onclick: () => PX.openPath(x.path) }, PX.icon('open'), '打开') : null,
        h('button.btn.small', { type: 'button', title: '在资源管理器中显示', 'aria-label': '在资源管理器中显示', onclick: () => PX.reveal(x.path) },
          PX.icon('folder'), h('span.sd-btn-text', '在资源管理器中显示')),
        PX.copyPathButton(x.path, null, 'button.btn.small'),
        h('button.btn.small', { type: 'button', onclick: () => PX.ask({ type: 'path', path: x.path }, current ? PX.displayPath(x.path) : x.name) },
          PX.icon('spark'), '问 AI')));
  }
  // the text gets the room the card has left: as many whole lines as fit, the last one ending in 「…」
  function fitDetail() {
    const text = view.detail && view.detail.isConnected ? view.detail.querySelector('.sd-text') : null;
    if (!text) return;
    text.style.webkitLineClamp = '';
    if (text.scrollHeight <= text.clientHeight + 1) return;
    const line = parseFloat(getComputedStyle(text).lineHeight) || 18;
    text.style.webkitLineClamp = String(Math.max(1, Math.floor((text.clientHeight + 1) / line)));
  }

  let barEl = null;
  const visibleSelection = () => PX.spaceSelection(view.paged ? { children: view.displayed } : state.node,
    state.search, !!dirSearch.query.trim(), state.selected);
  function actionBar() {
    barEl = h('div.actionbar');
    fillBar();
    return barEl;
  }
  function fillBar() {
    if (!barEl) return;
    PX.clear(barEl);
    const { paths: sel, targets, bytes } = visibleSelection();
    barEl.hidden = !targets.length || !!PX.resultLocked?.();
    if (barEl.hidden) return;
    barEl.appendChild(h('div.grow', h('span.fig', fmt.bytes(bytes)), h('span.muted',
      `  ${dirSearch.query.trim() ? '当前搜索结果' : view.paged ? '仅本页' : '当前目录'}已选 ${sel.length} 项`),
      sel.length > targets.length ? h('div.small.muted', `子目录已包含在上级中，按 ${targets.length} 个位置处理`) : null));
    barEl.appendChild(h('button.btn', { type: 'button', onclick: () => {
      for (const p of sel) state.selected.delete(p);
      for (const p of sel) { const r = view.rows.get(p); if (r) { const cb = r.querySelector('input[type=checkbox]'); if (cb) cb.checked = false; } }
      fillBar();
    } }, '取消选择'));
    if (sel.length === 1) {
      barEl.appendChild(PX.copyPathButton(sel[0], '复制路径', 'button.btn'));
      barEl.appendChild(h('button.btn', { type: 'button', onclick: () => PX.reveal(sel[0]) },
        PX.icon('folder'), '在资源管理器中显示'));
    }
    barEl.appendChild(h('button.btn.primary', { type: 'button', onclick: deleteSelected }, PX.icon('trash'), '删除…'));
  }
  const updateBar = () => fillBar();

  async function deleteSelected() {
    const { targets: chosen, paths: checked } = visibleSelection();
    if (!chosen.length) return;
    const result = await PX.deleteFlow({ paths: chosen, title: `处理 ${chosen.length} 个已选位置`,
      current: () => {
        const next = visibleSelection();
        return next.targets.length === chosen.length && next.targets.every((p, i) => chosen[i] === p)
          && next.paths.length === checked.length && next.paths.every((p, i) => checked[i] === p);
      },
      warning: checked.length > chosen.length ? '所选位置有包含关系。只列出上级目录，操作会影响目录内全部内容。' : '' });
    if (result) {
      for (const p of checked) {
        if (result.done.some((done) => p === done || p.startsWith(done + '\\'))) state.selected.delete(p);
      }
      dirSearch.query = '';
      ++searchSeq;
      state.search = null;
      state.types = null;
      const ticket = ++openSeq;
      try {
        const [result, suggestions] = await Promise.all([PX.api.call('space_result'),
          state.ai.result ? PX.api.call('ai_results') : []]);
        if (ticket !== openSeq || state.status === 'scanning') return;
        state.result = result;
        state.ai.result = suggestions.length ? { ...state.ai.result, suggestions } : null;
      } catch (e) { PX.fail(e); }
      if (ticket === openSeq) await open(state.nodeId);
    }
  }

  document.addEventListener('keydown', (e) => {
    if (!PX.isCurrent('space') || state.view !== 'dirs' || !state.node || state.node.crumbs.length < 2) return;
    if (document.querySelector('.backdrop') || document.body.classList.contains('drawer-open')) return;
    const tag = (e.target && e.target.tagName) || '';
    if (/^(INPUT|TEXTAREA|SELECT)$/.test(tag) || (e.target && e.target.isContentEditable)) return;
    if (e.key === 'Backspace' || (e.altKey && e.key === 'ArrowUp')) {
      e.preventDefault();
      open(state.node.crumbs[state.node.crumbs.length - 2].id);
    }
  });
  let resizeFrame;
  window.addEventListener('resize', () => {
    if (!PX.isCurrent('space') || state.view !== 'dirs') return;
    cancelAnimationFrame(resizeFrame);
    resizeFrame = requestAnimationFrame(() => { view.chart?.resize?.(); fitDetail(); });
  });

  // ---------------- file types view
  let loadingTypesFor;
  async function loadTypes(paint = true) {
    const result = state.result;
    if (!result || state.types || loadingTypesFor === result) return;
    loadingTypesFor = result;
    state.typesFailed = false;
    try {
      const rows = await PX.api.call('space_types');
      if (state.result !== result) return;
      state.types = rows;
    } catch (e) {
      if (state.result !== result) return;
      state.typesFailed = true;
      PX.fail(e);
    } finally {
      if (loadingTypesFor === result) loadingTypesFor = null;
    }
    if (paint) rerender(true);
  }
  function drawTypes(container) {
    if (!state.types) {
      container.appendChild(state.typesFailed ? PX.empty('未能读取文件类型', '本次扫描结果仍然保留。',
        h('button.btn', { type: 'button', onclick: () => { loadTypes(); rerender(true); } }, '重新读取')) : PX.progressBar(null));
      return;
    }
    if (state.result.stats.types_stale) container.appendChild(PX.notice(
      '部分文件夹已移走，无法逐一还原各类型的占用变化。这里保留上次完整的类型统计，重新扫描可更新。', 'info'));
    const total = state.types.reduce((s, t) => s + t.bytes, 0) || 1;
    container.appendChild(h('div.small.muted', { style: { marginBottom: '10px' } }, '点击任意类型，可直接查看该类型下最大的文件。'));
    const head = (id, cls) => PX.sortHead(TYPE_SORT, state.typeSort, id, (s) => { state.typeSort = s; rerender(true); }, cls);
    container.appendChild(h('div.thead.types-row', h('span'), head('label'), h('span', '常见扩展名'), head('bytes', 'r'), head('count', 'r'), h('span')));
    const list = container.appendChild(h('div.list'));
    const colors = ['--c-program', '--c-personal', '--c-appdata', '--c-cache', '--c-cloud', '--c-other', '--c-system', '--c-unknown'];
    // each type keeps its colour (by its place from largest to smallest) whichever way the list is sorted
    const colour = new Map(state.types.map((t, i) => [t, `var(${colors[i % colors.length]})`]));
    for (const t of PX.sortRows(state.types, TYPE_SORT, state.typeSort, 'bytes')) {
      list.appendChild(h('div.row.types-row.clickable', {
        role: 'button', tabindex: '0', title: `查看最大的「${t.label}」文件`,
        onclick: () => { if (PX.large) PX.large.openCategory(t.category); else PX.go('large'); },
        onkeydown: (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); if (PX.large) PX.large.openCategory(t.category); else PX.go('large'); } },
      },
      h('span.dot', { style: { background: colour.get(t) } }),
      h('div', h('div.name', t.label), h('div.share', h('i', { style: { width: (t.bytes / total) * 100 + '%', background: colour.get(t) } }))),
      h('div.sub', t.top_exts.join(' ')),
      h('div.size', fmt.bytes(t.bytes)), h('div.size.muted', fmt.count(t.count)),
      PX.icon('chev', 'row-chev')));
    }
    container.appendChild(h('div', { style: { marginTop: '14px' } },
      h('button.btn', { type: 'button', onclick: () => { if (PX.large) PX.large.openCategory(''); else PX.go('large'); } }, PX.icon('big'), '查看全部大文件')));
  }

  // ---------------- AI view
  async function startAI(useCache = true) {
    const init = PX.state.init;
    let preview;
    try { preview = await PX.api.call('ai_preview', { use_cache: useCache }); } catch (e) { PX.fail(e); return; }
    if (!preview.candidates.length) {
      PX.modal({ title: 'AI 分析', body: h('div', '没有需要分析的文件夹：有内容的文件夹都已经被盘序内置的规则识别了（系统、程序、个人文件夹或可清理的缓存）。' +
        (init.settings.ai.min_dir_mb ? '可以在「设置 > AI 分析 > 最小文件夹」里选「不限」，让 AI 也看小文件夹。' : '')),
        actions: [{ label: '好的', kind: 'primary' }] });
      return;
    }
    if (preview.fresh && !PX.checkupAIReady(init)) return PX.configureModel();
    const list = h('div.confirm-list');
    for (const c of preview.candidates) list.appendChild(h('div.row', h('div.name.mono-path', c.shown_as), h('div.size', c.cached ? '有缓存' : fmt.bytes(c.size))));
    const reused = preview.candidates.length - preview.fresh;
    const left = preview.remaining || { count: 0, size: 0 };
    const body = h('div',
      h('div', `这次看 ${preview.candidates.length} 个文件夹，从大到小：把 ${preview.fresh} 个的摘要发给 ${init.settings.ai.model}` +
        (reused ? `，另外 ${reused} 个已有结果，直接复用` : '') +
        `。预计最多 ${preview.requests_estimate} 次请求；如果 AI 需要细看子文件夹，会多用几次，总数不超过 ${init.settings.ai.max_requests} 次。`),
      left.count ? h('div.small', `还有 ${left.count} 个更小的文件夹（共 ${fmt.bytes(left.size)}）这次不看，分析完可以「继续分析下一批」。`) : null,
      list,
      h('div.small.muted', '摘要包括：文件夹路径' + (init.settings.ai.anonymize_paths ? '（用户名已替换为 %USERPROFILE%）' : '') +
        '、大小、文件数、修改时间、子文件夹名、文件类型分布和最大的几个文件名。不会上传文件内容。'));
    const ok = await PX.confirm({ title: 'AI 分析文件夹', body, ok: '开始分析', wide: true });
    if (!ok) return;
    state.view = 'ai';
    state.ai.status = 'running';
    state.ai.progress = {};
    rerender();
    try {
      const result = await PX.api.run('ai_analyze', { use_cache: useCache }, (p) => { state.ai.progress = p; rerender(true); },
        (id) => { state.ai.jobId = id; });
      state.ai.result = result;
      // ticked by the backend with the check-up's rule (score, threshold and guards), never by confidence alone
      for (const s of result.suggestions) {
        if (s.selected && !s.blocked) state.ai.selected.add(s.path);
        else state.ai.selected.delete(s.path);
      }
      if (result.errors && result.errors.length) PX.toast(result.errors[0], true);
      await open(state.nodeId, true);
      state.view = 'ai';
    } catch (e) {
      if (!e.cancelled) PX.fail(e);
    }
    state.ai.status = 'idle';
    state.ai.jobId = null;
    rerender();
  }

  function drawAI(container) {
    const ai = state.ai;
    if (ai.status === 'running') {
      const p = ai.progress;
      const stage = p.stage === 'ask' ? `正在等待模型回答（第 ${p.requests || 1} 次请求）` : p.stage === 'summarize' ? '正在整理文件夹摘要' : '准备中';
      container.appendChild(h('div.working', h('div.line', h('span.big', `${p.done || 0}`), h('span.muted', '个文件夹已有结论'),
        ai.jobId ? h('button.btn.small', { type: 'button', onclick: () => PX.api.cancel(ai.jobId) }, '停止') : null),
      PX.progressBar(p.budget ? (p.requests || 0) / p.budget : null, 'space-ai'), h('div.cur', stage + (p.current ? '：' + p.current : ''))));
      return;
    }
    // which folders go to the model, and which do not (and why)
    const aiSet = PX.state.init.settings.ai;
    const minMb = aiSet.min_dir_mb || 0;
    const perRun = Math.max(1, aiSet.max_requests - Math.floor(aiSet.max_requests / 4)) * 12;
    const which = h('details.ai-which', h('summary', '哪些文件夹会发给 AI？'),
      h('ul',
        h('li', `从磁盘最上层往下看，每条分支上第一个盘序不认识的文件夹，从大到小。每次分析看一批（最多 ${perRun} 个，跟着「请求上限」变），还有剩下的可以「继续分析下一批」；看过的直接复用结果，不再消耗额度。AI 说「里面混着不同的东西」时，再看它点名的子文件夹。`),
        h('li', minMb ? `比 ${minMb >= 1024 ? minMb / 1024 + ' GB' : minMb + ' MB'} 小的文件夹不发——这是你在「设置 > AI 分析 > 最小文件夹」里选的，选「不限」就都看。`
          : '不限大小：内容很少的文件夹也会看，只是排在大的后面。空文件夹不发，它不占空间，也没有内容可判断。'),
        h('li', '盘序自己认得的位置不发：系统、已安装的程序、你的个人文件夹、其他账户的文件夹，以及各种缓存和临时文件夹（例如每个磁盘最上层的 Temp，会直接列在下面，标着「盘序认得」）。')));
    if (!ai.result) {
      container.appendChild(h('div.empty', h('h2', '让 AI 判断陌生的文件夹'),
        h('div', '系统、程序、个人文件夹和已知缓存由内置规则判断，不消耗额度。规则不认识的文件夹' +
          (minMb ? `（大于 ${minMb >= 1024 ? minMb / 1024 + ' GB' : minMb + ' MB'}）` : '，不论大小，') + '从大到小一批批把摘要发给模型。'),
        h('div.actions', h('button.btn.primary', { type: 'button', onclick: () => startAI(true) }, PX.icon('spark'), '开始 AI 分析')), which));
      return;
    }
    const res = ai.result;
    const groups = [['clean', '可以清理'], ['review', '需要你确认'], ['keep', '建议保留']];
    const usage = res.usage || {};
    const usedTokens = (usage.input_tokens || 0) + (usage.output_tokens || 0);
    container.appendChild(h('div.page-head', { style: { marginBottom: '8px' } },
      h('div.grow', h('div.muted.small', `本次共请求模型 ${res.requests} 次${usedTokens ? `（消耗约 ${fmt.count(usedTokens)} 模型额度）` : ''}。AI 的判断仅供参考，删除前请确认。`), which),
      h('div.actions', h('button.btn.small', { type: 'button', onclick: () => startAI(false) }, PX.icon('refresh'), '重新分析（不用缓存）'))));
    const left = res.remaining || { count: 0, size: 0 };
    if (left.count) {
      container.appendChild(PX.notice(`还有 ${left.count} 个文件夹（共 ${fmt.bytes(left.size)}）这次没有看。看过的会直接复用，继续只问新的。`, 'info',
        h('button.btn.small.primary', { type: 'button', onclick: () => startAI(true) }, PX.icon('spark'), '继续分析下一批')));
    }
    if (res.suggestions.filter((s) => !s.expanded).length > 1) {
      container.appendChild(PX.sortBar(AI_SORT, state.aiSort, (s) => { state.aiSort = s; rerender(true); }));
    }
    for (const [verdict, label] of groups) {
      // within each conclusion, in the order the user picked (the same size breaks a tie)
      const rows = PX.sortRows(res.suggestions.filter((s) => s.verdict === verdict && !s.expanded), AI_SORT, state.aiSort, 'size');
      if (!rows.length) continue;
      const gsize = rows.reduce((s, r) => s + r.size, 0);
      const sec = container.appendChild(h('section.group', h('div.group-head', h('h2', label), h('span.muted.small', `${rows.length} 个文件夹`), h('span.size', fmt.bytes(gsize)))));
      if (verdict === 'keep' && !ai.showKeep) {
        sec.appendChild(h('button.fold', { type: 'button', onclick: () => { ai.showKeep = true; rerender(true); } }, '展开查看'));
        continue;
      }
      const list = sec.appendChild(h('div.list'));
      for (const s of rows) {
        const box = verdict === 'keep' ? h('span') : h('input', { type: 'checkbox', checked: ai.selected.has(s.path), disabled: !!s.blocked || PX.resultLocked?.(),
          title: s.blocked || '', 'aria-label': '选择 ' + s.path,
          onchange: (e) => { e.target.checked ? ai.selected.add(s.path) : ai.selected.delete(s.path); rerender(true); } });
        const basis = s.basis || [];
        const decision = basis.length && /^(自动勾选|没有)/.test(basis[basis.length - 1]) ? basis[basis.length - 1] : '';
        list.appendChild(h('div.row.ai-row', box,
          h('div.cell-main',
            h('div.name', PX.pathText(s.path)),
            h('div.label', s.app && s.app !== '未知' ? PX.tag(s.app, 'info') : null, s.source === 'cache' ? PX.tag('缓存结果') : null,
              s.source === 'knowledge' ? PX.tag('盘序认得') : null,
              s.blocked ? PX.tag(s.blocked, 'bad') : s.caution ? PX.tag(s.caution, 'warn') : null),
            h('div.why', s.reason), s.effect ? h('div.eff', '删除后：' + s.effect) : null,
            h('div.conf', s.source === 'knowledge' ? '盘序认得这类文件夹，没有问 AI' : `AI 的把握 ${Math.round((s.confidence || 0) * 100)}%`,
              s.mtime ? h('span', '修改于 ' + fmt.date(s.mtime)) : null, decision ? h('span.decision', decision) : null),
            h('div.ai-actions',
              h('button.btn.quiet.small', { type: 'button', title: '在资源管理器中打开这个文件夹，看看里面是什么',
                onclick: () => PX.reveal(s.path) }, PX.icon('folder'), '打开文件夹'),
              h('button.btn.quiet.small', { type: 'button', title: '在左边的文件夹视图里找到它', onclick: () => locate(s) }, PX.icon('map'), '在空间图中定位'),
              !s.blocked ? PX.excludeButton(s.path, async () => {
                ai.selected.delete(s.path);
                res.suggestions = await PX.api.call('ai_results');
                rerender(true);
                if (PX.home) PX.home.reload();
              }) : null,
              h('button.btn.quiet.small', { type: 'button', onclick: () => PX.ask({ type: 'path', path: s.path }, s.app && s.app !== '未知' ? s.app : PX.displayPath(s.path)) },
                PX.icon('spark'), '问 AI'))),
          verdict === 'keep' ? h('span') : PX.score(s.score, basis.join('\n')),
          h('div.size', fmt.bytes(s.size))));
      }
    }
    const chosen = PX.actionableFolders(res.suggestions, ai.selected);
    const sel = chosen.map((s) => s.path);
    const size = chosen.reduce((a, s) => a + s.size, 0);
    if (sel.length && !PX.resultLocked?.()) {
      container.appendChild(h('div.actionbar',
        h('div.grow', h('span.fig', fmt.bytes(size)), h('span.muted', `  已选 ${sel.length} 个文件夹`)),
        h('button.btn', { type: 'button', onclick: () => { for (const p of sel) ai.selected.delete(p); rerender(true); } }, '取消选择'),
        h('button.btn.primary', { type: 'button', onclick: async () => {
          const r = await PX.deleteFlow({ paths: sel, title: `移到回收站 · ${sel.length} 个文件夹`,
            source: 'ai', allowPermanent: false, current: () => sel.every(path => ai.selected.has(path)),
            warning: '请核对文件夹内是否有需要保留的资料。可自动勾选的缓存目录还会检查文件类型。' });
          if (r) {
            for (const p of r.done) ai.selected.delete(p);
            state.types = null;
            try {
              state.result = await PX.api.call('space_result');
              res.suggestions = await PX.api.call('ai_results');
            } catch (e) {
              res.suggestions = res.suggestions.filter((s) => !r.done.includes(s.path));
            }
            await open(state.nodeId, true);
            rerender();
          }
        } }, PX.icon('trash'), '清理选中项…')));
    }
  }

  async function locate(s) {
    const parent = s.path.replace(/[\\/][^\\/]+$/, '');
    let id = null;
    try { id = await PX.api.call('space_find', { path: parent }); } catch (e) { /* ignore */ }
    if (id === null || id === undefined) id = s.node_id;
    await open(id);
  }

  let requestChanges = false;
  PX.space = { state, start, changes() {
    requestChanges = true;
    state.view = 'changes';
    PX.go('space', { top: true });
  } };
  PX.pages.space = { async render(container) {
    root = container;
    if (state.status !== 'scanning' && !state.result) state.loading = true;
    draw(container);
    if (state.status !== 'scanning') {
      const ticket = ++openSeq;
      try {
        const found = await PX.api.call('space_result');
        if (root !== container || state.status === 'scanning' || ticket !== openSeq) return;
        if (!found) {
          Object.assign(state, { result: null, node: null, treemap: null, types: null, status: 'idle', loading: false });
          state.ai.result = null;
        } else {
          const changedScan = !state.result || found.scanned_at !== state.result.scanned_at;
          if (changedScan || found.stats.revision !== state.result.stats.revision) {
            state.types = null;
            state.typesFailed = false;
          }
          state.result = found;
          state.target = found.root.path;
          state.status = 'done';
          if (changedScan) state.view = requestChanges ? 'changes' : 'dirs';
          if (state.view === 'types' && !state.types) loadTypes();
          const suggestions = await PX.api.call('ai_results');
          if (root !== container || ticket !== openSeq || state.result !== found) return;
          state.ai.result = suggestions.length ? { ...(changedScan ? { requests: 0, errors: [] } : state.ai.result || { requests: 0, errors: [] }), suggestions } : null;
          await open(changedScan ? found.root.id : (state.nodeId || found.root.id), true);
        }
      } catch (e) { PX.fail(e); }
      if (root === container) requestChanges = false;
      state.loading = false;
      if (root === container) rerender(true);
    }
  } };
})();
