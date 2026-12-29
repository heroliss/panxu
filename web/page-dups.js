/* 重复文件. Content checks, scope, and manual review of identical copies. */
(function () {
  'use strict';
  const { h, fmt } = PX;

  const dup = { roots: null, defaults: null, min: 1, status: 'idle', progress: {}, result: null, selected: PX.sel.paths, keep: 'oldest',
    jobId: null, split: null, fast: null, page: 0, filter: 'all', media: '', fullPaths: false, expanded: new Map(), sort: { key: 'priority', dir: 'asc' } };
  let dupRoot = null;
  PX.dupsResult = () => dup.result;
  const dupSearch = PX.makeSearch('搜索文件名或路径', () => { dup.page = 0; dup.expanded.clear(); drawDups(true); });
  const matchDupGroup = (g, q) => !q || g.files.some((f) => PX.matchesFilePath(f, q));
  const fileName = (p) => (p || '').split('\\').pop();
  const PRIORITY = ['loose', 'mixed', 'caution', 'project', 'build', 'program'];
  const DUP_SORT = {
    priority: { label: '核对顺序', dir: 'asc', kind: 'num', words: ['普通文件优先', '程序文件优先'],
      get: (g) => PRIORITY.indexOf(PX.duplicateKind(g)) },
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

  function selectCopies(draft, tools) {
    if (PX.workBlocked() || dup.aiBusy || !draft.count) return;
    const reviewed = dup.result;
    PX.dupBatch.preview(draft, proposal => {
      const receipt = tools.isConnected && reviewed === dup.result && !dup.aiBusy && !PX.resultLocked?.()
        && PX.dupBatch.apply(proposal, dup.selected);
      if (!receipt) { PX.toast('范围或保护信息已变化，请重新预览。没有新增勾选。'); return; }
      dup.receipt = receipt;
      const n = PX.dupBatch.undoable(receipt, dup.selected).length;
      drawDups(true);
      dupRoot?.querySelector('.undo-batch')?.focus({ preventScroll: true });
      PX.toast(`新勾选 ${n} 个副本，可在离开本页前撤回最近一次批选。`);
    });
  }

  function undoBatch() {
    if (PX.resultLocked?.()) return;
    const paths = PX.dupBatch.undoable(dup.receipt, dup.selected);
    dup.receipt = null;
    for (const path of paths) dup.selected.delete(path);
    if (dup.filter === 'selected' && !dup.result.groups.some(g => g.files.some(f => dup.selected.has(f.path)))) resetView();
    drawDups(true);
    dupRoot?.querySelector('.dup-batch summary')?.focus({ preventScroll: true });
    PX.toast(`已撤回 ${paths.length} 份勾选，手动改过的组保持原样。`);
  }

  async function askAI(groups) {
    if (!groups.length || PX.workBlocked()) return;
    const init = PX.state.init;
    if (!PX.checkupAIReady(init)) return PX.configureModel();
    const reviewed = dup.result;
    const copies = groups.flatMap((g) => g.files);
    const ok = await PX.confirm({ title: '让 AI 看看这些副本', ok: '发送', wide: true, body: h('div',
      h('div', `仅复核当前列表中的 ${groups.length} 组，共 ${copies.length} 个副本。每组都会包含所有副本，方便比较保留哪一份。`),
      h('div.small.muted', `模型可收到路径${init.settings.ai.anonymize_paths !== false ? '（发送时隐藏用户名）' : ''}、大小、修改日期、工程位置和引用统计。不发送引用它的源码文件名或文件内容。最多请求 ${init.settings.ai.max_requests} 次，超过 48 份或路径过长的组只在本机保留。`),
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

  const PAGE_SIZE = 40;
  const splitPreference = () => dup.split ?? (PX.state.init.settings.checkup?.split_managed_duplicates !== false);
  const fastPreference = () => dup.fast ?? (PX.state.init.settings.checkup?.fast_references === true);
  const fastNote = '本次加速核对工程引用，同一目录最多同时读 2 份小文本。';
  function resetView() {
    dup.filter = 'all';
    dup.media = '';
    dup.layout = '';
    dup.page = 0;
    dup.expanded.clear();
    dupSearch.query = '';
  }

  async function indexInfo() {
    try { dup.cache = await PX.api.call('dup_cache_info'); }
    catch { dup.cache = null; }
  }

  async function changeCache(remember) {
    if (PX.workBlocked() || dup.savingCache) return;
    const clearing = remember === undefined;
    const title = clearing ? '清除查重缓存' : remember ? '在本机记住查重进度' : '关闭进度保存并清除缓存';
    const body = remember ? h('div',
      h('p', '盘序将按当前 Windows 账户加密保存查重摘要和未命中文本的校验记录。候选比对或工程补查未完成时，还会保存查找范围、最小大小、待查数量和未完工程的目录标识。'),
      h('p', '仅复用本机固定 NTFS 或 ReFS 磁盘上可验证的文件。摘要有效期 14 天，缓存文件上限 6 MiB。不会保存图片、正文、逐个文件的路径或勾选状态。'),
      h('p.small.muted', '重新打开后由你确认范围。会重新枚举目录并检查引用。文件名集合和文本版本都没变时，部分未命中文本无需重读。处理前仍会完整复核文件内容。'))
      : h('div', h('p', '清除本次内存中的查重摘要和已保存的查重进度。当前结果、勾选、历史和原文件都会保留。'),
        h('p.small.muted', clearing && dup.cache?.remember ? '已开启记住进度，下次查找会重新建立缓存。' : '下次查重需要重新读取文件内容。'));
    if (!await PX.confirm({ title, body, ok: remember ? '开启保存' : clearing ? '清除缓存' : '关闭并清除' })) return;
    dup.savingCache = true;
    try {
      dup.cache = await PX.api.call(clearing ? 'dup_cache_clear' : 'dup_cache_configure', clearing ? {} : { remember });
      PX.state.init.settings.duplicates.remember_progress = dup.cache.remember;
      if ((clearing || !remember) && dup.result?.stats) delete dup.result.stats.recovered_reference_keys;
      PX.toast(dup.cache.warning || (clearing ? '已清除查重缓存' : remember ? '已开启进度保存' : '进度保存已关闭，查重缓存已清除'), !!dup.cache.warning);
    } catch (e) { PX.fail(e); }
    finally {
      dup.savingCache = false;
      drawDups(true);
      dupRoot?.querySelector('.dup-index-options button')?.focus({ preventScroll: true });
    }
  }

  function progressOptions(c, scope) {
    const info = dup.cache;
    if (!info) return;
    const { remember, entries, bytes, warning, resume } = info;
    const status = remember ? '本机加密保存' : '仅本次运行';
    const more = [entries ? `${fmt.count(entries)} 条记录` : '',
      info.reference_entries ? `含 ${fmt.count(info.reference_entries)} 条引用检查记录` : '', bytes ? fmt.bytes(bytes) : ''].filter(Boolean);
    scope.appendChild(h('div.dup-index-options', PX.icon('shield'),
      h('div.grow', h('b', '查重缓存 · ' + status),
        h('div.small.muted', more.length ? more.join(' · ') : '复用未变化文件的摘要，处理前仍会核对内容。')),
      info.allow_disk === false ? h('span.small.muted', '请在自己的 Windows 账户下管理进度') :
        h('button.btn.small', { type: 'button', disabled: dup.savingCache, onclick: () => changeCache(!remember) },
        remember ? '关闭进度保存' : '记住查重进度'),
      entries || bytes || resume || warning ? h('button.btn.small.quiet', { type: 'button', disabled: dup.savingCache,
        onclick: () => changeCache() }, '清除缓存') : null));
    if (warning) c.appendChild(PX.notice(warning, 'warn'));
    if (resume && !dup.result?.stats.continuation_id && !warning && (!resume.references || !dup.result)) {
      const pending = [resume.pending && fmt.count(resume.pending) + ' 个候选',
        resume.references && fmt.count(resume.references) + ' 个工程位置'].filter(Boolean).join('、');
      scope.before(h('section.dup-return', PX.icon('scan'), h('div.grow', h('b', resume.split_managed ? '上次分步查重 · ' + pending + ' 可继续' : '上次查重还有 ' + pending + ' 待核对'),
        h('div.small.muted', `${fmt.date(resume.saved)} · ${resume.roots.length} 个位置 · 确认范围后复用仍有效的摘要`)),
      h('button.btn.primary', { type: 'button', onclick: () => scanDups(false, resume) }, '核对范围并继续')));
    }
  }

  async function confirmContinuation(stats) {
    const queue = PX.duplicateQueue(stats);
    const choose = queue && queue.outside > 0;
    let outside = !!choose && (queue.staged || stats.split_requested !== false);
    const estimate = (count, bytes) => `${fmt.count(count)} 个候选${bytes ? ' · 最多约读 ' + fmt.bytes(bytes) : ''}`;
    const options = choose ? h('fieldset.ref-options', h('legend', '这次比对哪些候选'),
      h('div.ref-modes', [
        [true, '先查有文件在目录外的批次', estimate(queue.outside, queue.outsideBytes)],
        [false, '全部剩余候选', estimate(stats.deferred_files, stats.read_upper_bytes)],
      ].map(([value, label, detail]) => h('label',
        h('input', { type: 'radio', name: 'dup-continue', checked: value === outside, onchange: () => { outside = value; } }),
        h('span', h('b', label), h('span.small.muted', detail))))),
      h('p.small.muted', `这里的目录指程序和工程目录。选第一项时，下载目录和工程中同大小的文件会一起核对。其余 ${fmt.count(queue.inside)} 个候选留到稍后比对。`))
      : h('p', estimate(stats.deferred_files, stats.read_upper_bytes) + '。');
    const allow = await PX.confirm({
      title: queue && !choose ? '深入比对程序和工程内的文件' : '继续比对剩余文件',
      ok: '开始比对', wide: !!choose, body: h('div.ref-consent',
        options,
        queue && !choose ? h('p', '剩余候选都在识别出的程序或工程里。即使内容相同，不同程序和工程也可能各自需要一份。') : null,
        h('p', '只读上次留下的候选，不再按首轮的读盘上限停止。文件多时可能持续较久，可随时暂停。'),
        h('p.small.muted', '保留已确认的分组和勾选。重启、更改排除项或重新查找会结束当前清单。'
          + (dup.cache?.remember ? '重启后可核对上次范围并复用有效摘要。' : '如需重启后继续，可在“查找范围”中开启“记住查重进度”。')),
        PX.dupReferences.count() ? PX.notice('继续比对内容会更新分组，当前的引用补查记录将清除。', 'warn') : null,
        stats.fast_references ? h('p.small.muted', fastNote) : null,
        h('p.small.muted', '只在本机读取，不自动勾选、不删除文件、不调用 AI。工程引用另行限量核对。')) });
    return allow ? { continuation_id: stats.continuation_id, outside_only: outside } : null;
  }

  async function scanDups(resume = false, saved = null) {
    if (PX.workBlocked() || dup.status === 'scanning') return;
    const previous = dup.result;
    // An event object from an ordinary scan button is never a continuation request.
    const continuing = resume === true;
    let continuation;
    if (saved) {
      const allow = await PX.confirm({ title: '继续上次未完成的查重', ok: '重新核对并继续', body: h('div',
        h('p', `将重新列出以下位置的文件，最小 ${fmt.bytes(saved.min_size)}，${saved.cross_drives ? '包含跨盘比对' : '只在同一磁盘内比对'}。`),
        PX.reviewList(saved.roots, path => h('div.row.mono-path', PX.displayPath(path))),
        h('p', '会应用当前排除和保护规则，重新检查工程引用。文件变动后数量可能不同，整盘仍有首轮读盘上限。'),
        fastPreference() ? h('p.small.muted', fastNote) : null,
        saved.split_managed ? h('p.small.muted', '沿用上次的分步比对方式。程序和工程内的大批候选仍可按需检查。') : null,
        saved.references ? PX.notice(`重新列出文件后，会标出仍匹配的 ${fmt.count(saved.references)} 个未完工程中的可查位置。需再次确认补查，不会自动读取较大文本。`, 'info') : null,
        h('p.small.muted', '不会恢复旧勾选或自动删除文件。只在本机执行。')) });
      if (!allow || dup.cache?.resume?.id !== saved.id || dup.result !== previous || PX.workBlocked()) return;
    } else if (continuing) {
      const stats = previous?.stats;
      if (!stats?.continuation_id || !stats.deferred_files) return;
      continuation = await confirmContinuation(stats);
      if (!continuation) return;
      if (dup.result !== previous || PX.workBlocked()) { PX.toast('结果已变化，请重新核对待比对清单。'); return; }
    } else if (previous?.stats.continuation_id || PX.dupReferences.count()) {
      const allow = await PX.confirm({ title: '重新查找重复文件', ok: '重新查找',
        body: h('div', '新结果会替换当前清单，同时清除工程引用补查记录。',
          previous?.stats.continuation_id ? '如需接着核对剩余候选，请取消并在原清单上继续。' : '') });
      if (!allow || dup.result !== previous || PX.workBlocked()) return;
    }
    dup.receipt = null;
    dup.status = 'scanning';
    dup.resuming = continuing;
    dup.pausing = false;
    dup.scopeOpen = false;
    dup.hintsOpen = false;
    dup.progress = PX.duplicateProgress({}, 0, continuing);
    drawDups();
    try {
      const request = saved ? { ticket: saved.id, fast_references: fastPreference() } : continuing ? continuation
        : { roots: dup.roots, min_size_mb: dup.min, split_managed: splitPreference(), fast_references: fastPreference() };
      dup.result = await PX.api.run(saved ? 'dup_recover' : continuing ? 'dup_continue' : 'dup_scan', request, (p) => {
        const before = dup.progress;
        dup.progress = PX.duplicateProgress(p, before.fraction, continuing);
        if (!dupRoot || !PX.isCurrent('dups')) return;
        const box = dupRoot.querySelector('.dup-working');
        if (!box || (continuing && !!before.references !== !!dup.progress.references)) { drawDups(true); return; }
        PX.workBar(box.querySelector('.progress'), dup.progress.fraction);
        PX.workText(box, '.work-count', dup.progress.text);
      }, (id) => { dup.jobId = id; drawDups(true); });
      if (saved) {
        dup.roots = PX.topRoots(dup.result.stats.roots);
        dup.min = Number((dup.result.stats.min_size / 1048576).toFixed(1));
        dup.split = !!saved.split_managed;
      }
      const cleared = PX.reconcileCopies(previous, dup.result, dup.selected);
      PX.dupReferences.clear();
      if (cleared) PX.toast(`内容、分组或保护状态发生变化，已取消 ${cleared} 份副本的勾选。请重新核对。`);
      resetView();
      await PX.home?.reload();
    } catch (e) {
      dup.result = previous;
      dup.scopeOpen = !continuing;
      if (!e.cancelled) {
        PX.fail(e);
        if (continuing) {
          try {
            dup.result = await PX.api.call('dup_result');
            if (PX.reconcileCopies(previous, dup.result, dup.selected)) PX.toast('比对范围已变化，请重新核对勾选。');
          } catch { /* keep the last visible results */ }
        }
      }
    } finally {
      await indexInfo();
      dup.status = 'idle';
      dup.jobId = null;
      dup.resuming = false;
      drawDups();
    }
  }

  async function stopComparison() {
    if (!dup.jobId || dup.pausing) return;
    dup.pausing = true;
    drawDups(true);
    try { await PX.api.cancel(dup.jobId); }
    catch (e) { dup.pausing = false; PX.fail(e); drawDups(true); }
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
      h('p.small.muted', '以下只统计部分尚未比对的同大小文件。内容是否相同还未确认。填入范围后可继续调整，重新查找才会读取文件。文件夹查找可能耗时较长。')));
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
            dupRoot?.querySelector('.dup-scope-box summary')?.focus();
            document.getElementById('main').scrollTop = 0;
          } }, active ? '已填入' : '填入范围')));
    }
  }

  function showReadIssues(stats) {
    const rows = PX.readIssues(stats);
    const counts = PX.readIssueTotals(stats);
    const examples = dup.result.read_examples || [];
    const body = h('div.issue-review',
      h('p', `查重共跳过 ${fmt.count(stats.read_errors)} 处。无法读取一个目录时，目录里的文件数量未知。`),
      counts ? h('div.issue-summary',
        h('div', h('b.num', `${fmt.count(counts.before)} 处`), h('b', '列入候选前'), h('span.small.muted', '未计入候选总数')),
        h('div', h('b.num', `${fmt.count(counts.during)} 个`), h('b', '比对过程中'), h('span.small.muted', '已计入候选总数'))) : null,
      counts?.changed ? PX.notice(`有 ${fmt.count(counts.changed)} 个候选文件在扫描期间发生变化或已不存在。请等下载、编译或同步结束，按原范围重新查找。继续比对不会重试这些文件。`) : null,
      h('p.small.muted', '未核实的文件不会作为重复依据。待比对清单只保留尚未完成的批次。'),
      rows.map((r) => h('div.issue-reason', h('b', r.label), h('span.small.muted', r.phase),
        h('b.num', fmt.count(r.n) + ' 处'), h('div.small', r.help))));
    if (examples.length) body.appendChild(h('details.issue-examples', h('summary', PX.icon('chev'), `查看本机位置（${examples.length} 处，最多显示 30 处）`),
      PX.reviewList(examples, (item) => {
        const cause = rows.find((r) => r.stage === item.stage && r.code === item.reason);
        return h('div.row.dup-ref-result', h('div.cell-main', h('div.mono-path', PX.displayPath(item.path)),
          h('div.small.muted', cause ? cause.phase + ' · ' + cause.label : '未能核实')));
      })));
    body.appendChild(h('p.small.muted', '这里单独统计查重跳过的位置。空间分析的范围不同，两处数字可能重叠，不能相加。'));
    PX.modal({ title: '为什么跳过这些位置', body, actions: [{ label: '返回重复文件' }] });
  }

  function distribution(groups) {
    const buckets = PX.duplicateBuckets(groups, dup.selected);
    const kinds = PRIORITY.filter((key) => buckets[key].length).map((key) => ({
      key, label: KIND_LABELS[key][0], count: buckets[key].length,
      size: buckets[key].reduce((sum, group) => sum + group.wasted, 0),
    })).sort((a, b) => b.size - a.size);
    const total = kinds.reduce((sum, entry) => sum + entry.size, 0);
    const body = h('div', h('p', `如果每组留一份，其余副本合计占用 ${fmt.bytes(total)}。其中可能包含备份、运行组件和工程素材。`),
      h('p.small.muted', '按位置和用途给每组归一类。条形长度表示占用比例，点一行只筛选分组，不会勾选文件。'));
    const modal = PX.modal({ title: '副本空间分布', body, actions: [{ label: '返回重复文件' }] });
    for (const k of kinds) {
      body.appendChild(h('button.dup-kind-line', { type: 'button', onclick: () => { modal.close(); showDups(k.key); } },
        h('span', h('b', k.label), h('span.small.muted', fmt.count(k.count) + ' 组')),
        h('span.capacity-gauge', { 'aria-hidden': 'true' }, h('i', { style: { width: (total ? 100 * k.size / total : 0) + '%' } })),
        h('b.num', fmt.bytes(k.size)), PX.icon('chev')));
    }
  }

  function comparisonSummary(c, stats, changed) {
    const n = stats.deferred_files || 0;
    const resume = n && stats.continuation_id;
    const refMissing = stats.references_complete === false;
    const panel = c.appendChild(h('section.dup-summary.measured', { 'aria-label': '内容比对进度' }));
    const queue = PX.duplicateQueue(stats);
    const title = queue?.staged ? PX.duplicateQueueTitle(stats)
      : n ? `${stats.paused ? '已暂停，还有' : '还有'} ${fmt.count(n)} 个候选文件待比对`
      : stats.file_limit_reached ? '已核对本次列出的候选文件' : stats.candidate_errors ? '比对已结束，部分候选已跳过'
        : stats.candidates ? '同大小候选已全部核对' : '未找到同大小候选';
    const detail = n && !queue?.optional ? (stats.paused ? '保留了已完成的批次' : stats.timed_out ? '首轮已到时间上限'
      : stats.hash_limit ? `首轮最多读取 ${fmt.bytes(stats.hash_limit)}` : '同大小不代表内容相同') : '';
    const label = resume ? (changed ? '按上次清单继续比对' : queue?.optional ? '深入比对' : '继续比对') : '';
    const reuse = stats.saved_reads ? `复用 ${fmt.count(stats.reused_digests)} 条摘要，少读 ${fmt.bytes(stats.saved_reads)}` : '';
    const subtitle = [Number.isInteger(stats.checked_files)
      ? `已核对 ${fmt.count(stats.checked_files)} / ${fmt.count(stats.candidates)} 个候选` : '',
    stats.candidate_errors ? `跳过 ${fmt.count(stats.candidate_errors)} 个候选` : '', detail, reuse, PX.duplicateAdditions(stats)].filter(Boolean).join(' · ');
    panel.appendChild(h('div.dup-summary-head', queue?.optional ? h('span.dup-priority-icon', PX.icon('copy')) : PX.comparisonDial(stats),
      h('div.grow', h('h2', title), h('div.small.muted', subtitle || '仅确认完整内容一致的副本')),
      resume ? h('button.btn.primary', { type: 'button', onclick: () => scanDups(true) }, PX.icon('scan'), label)
        : n || stats.file_limit_reached ? h('button.btn.small', { type: 'button', onclick: () => onlyFolder(false) }, '改为单个文件夹') : null));
    if (queue) panel.appendChild(h('div.dup-next.small', PX.icon('info'),
      h('span', h('b', PX.duplicateQueueDetail(stats) + '。'),
        queue.staged && (queue.outside || stats.checked_files) ? '优先核对的批次中，至少一份在这些目录外。' : '同样的组件可能各有用途。')));
    const recovered = PX.dupReferences.restoredCount(stats);
    const notes = [recovered ? `找到 ${fmt.count(recovered)} 个上次未完的工程位置，可在「工程引用」中核对` : '',
      stats.reference_reused ? `复用 ${fmt.count(stats.reference_reused)} 个已核对文本，少读 ${fmt.bytes(stats.reference_saved_bytes)}` : '',
      stats.recovered_scope ? '已按上次范围重新核对' : '',
      n && dup.cache?.remember && !dup.cache?.warning ? (dup.cache?.resume ? '本机进度已加密保存' : '当前范围不支持重启后恢复') : '',
      n && !resume ? '待比对清单已失效，需重新查找' : '',
      stats.file_limit_reached ? '文件数量已达上限，可缩小范围补查' : '',
      stats.cross_drives === false ? '仅比较同一磁盘内的文件，重新查找会合并范围' : ''].filter(Boolean);
    if (notes.length) panel.appendChild(h('div.small.dup-cautions', notes.join(' · ')));
    const tools = h('div.dup-measures');
    const action = (ic, title, text, onclick, warn) => tools.appendChild(h(onclick ? 'button.measure' : 'div.measure',
      { type: onclick && 'button', onclick, class: warn ? 'attention' : '' }, PX.icon(ic),
      h('span', h('b', title), h('span.small.muted', text)), onclick ? PX.icon('chev') : null));
    const groups = dup.result.groups;
    if (groups.length) action('drive', `副本占用 ${fmt.bytes(stats.wasted)}`, '按每组留一份估算 · 看分布', () => distribution(groups));
    if (stats.reference_locations || refMissing) {
      const total = stats.reference_locations || 0;
      const progress = PX.referenceProgress(stats);
      const done = progress?.done || 0;
      const reviewButton = action('folder', total ? `工程引用 ${fmt.count(done)} / ${fmt.count(total)}` : '工程引用待核实',
        refMissing ? PX.dupReferences.hint(groups) : '已检查限定范围',
        refMissing ? () => PX.dupReferences.workspace(() => drawDups(true)) : null, refMissing && (!total || done + (progress?.protectedCount || 0) < total));
      if (refMissing) {
        const caption = reviewButton.querySelector('.small');
        caption.dataset.reviewHint = caption.textContent;
        if (PX.dupReferences.running()) caption.textContent = '正在补查 · 查看进度与暂停';
      }
    }
    if (stats.read_errors) {
      const rows = PX.readIssues(stats), first = rows[0];
      const cause = first ? `${first.label} ${fmt.count(first.n)} 处${rows.length > 1 ? ' 等' : ''}` : '有位置无法读取或已变化';
      action('warn', `查重跳过 ${fmt.count(stats.read_errors)} 处`, cause, () => showReadIssues(stats), true);
    }
    if (tools.childNodes.length) panel.appendChild(tools);
    const managed = PX.protectedBuildNote(stats);
    if (managed) panel.appendChild(h('div.dup-managed.small.muted', PX.icon('shield'),
      h('span', `另行保护 ${managed}。由开发工具管理，不逐个查重。`)));
  }

  const KIND_LABELS = {
    all: ['全部', '先核对文件用途和各自路径。跨盘副本可能是备份，批量选择会跳过这些组。'],
    ordinary: ['含普通位置', '至少一份在已识别的程序、工程及其周边目录之外。还可能包含跨盘备份和需保留的素材。'],
    loose: ['普通文件', '没有识别到程序或工程标记。请先核对文件来源、用途和各自路径。'],
    mixed: ['混合位置', '普通文件与程序或工程里的文件相同。建议另留一份独立副本。'],
    build: ['构建输出', '建议通过对应工程的构建工具清理。请先确认工程可重新构建，避免手动移走中间文件。'],
    project: ['工程相关', '同一份素材可能被多个工程使用。未搜到文件名也不能排除动态引用。'],
    program: ['程序目录', '不同程序可能需要自己的组件。建议保留，卸载程序时由卸载器处理。'],
    caution: ['特别留意', '先看每份文件的用途。数据库、恢复备份和素材即使内容相同，也可能需要分别保留。'],
    cross: ['跨盘', '这些文件分布在不同磁盘，可能是刻意保存的备份。'],
    refs: ['引用记录', '这些组在查重时未查完工程引用。点上方的“工程引用”查看检查报告、跳过原因和可补查位置。仍有疑问的副本建议保留。'],
    continued: ['续查新增', '这里汇总各轮续查新增、目前仍在列表中的分组。没有把新分组加入原体检方案。'],
    selected: ['已选', '同时列出每组中未勾选的文件，便于核对保留的副本。'],
  };

  function showDups(filter, keepQuery = false) {
    const query = dupSearch.query, media = dup.media, layout = dup.layout;
    resetView();
    if (keepQuery) { dupSearch.query = query; dup.media = media; dup.layout = layout; }
    if (filter === 'selected') dup.layout = 'list';
    dup.filter = filter;
    drawDups();
    const el = document.getElementById('dups-filter-' + filter);
    el?.focus({ preventScroll: true });
    el?.scrollIntoView({ block: 'nearest' });
  }

  function gallery() {
    return dup.layout === 'grid' || (!dup.layout && dup.media === 'image' && (dup.pendingPreview || previewMode()) !== 'manual');
  }

  function groupFilters(c, groups, q) {
    const searched = q ? groups.filter((g) => matchDupGroup(g, q)) : groups;
    const { select, filtered: matches } = PX.dupPreviews.filter(searched, dup.media, type => {
      dup.media = type;
      dup.page = 0;
      dup.expanded.clear();
      drawDups(true);
      dupRoot.querySelector('.dup-type-filter')?.focus({ preventScroll: true });
      if (gallery()) dupRoot.querySelector('.dup-media-tools')?.scrollIntoView({ block: 'start' });
    });
    const layout = PX.seg([['list', '列表'], ['grid', '画廊']], gallery() ? 'grid' : 'list', value => {
      if (gallery() === (value === 'grid')) return;
      dup.layout = value;
      drawDups(true);
      const bar = dupRoot.querySelector('.dup-media-tools');
      bar.querySelector('.seg button.on')?.focus({ preventScroll: true });
      bar.scrollIntoView({ block: 'start' });
    });
    layout.setAttribute('aria-label', '结果视图');
    c.appendChild(h('div.dup-media-tools', select, layout,
      h('span.small.muted', PX.icon('shield'), dup.pendingPreview ? '正在保存预览偏好…' : previewMode() !== 'manual'
        ? '点开后用 ← → 连续浏览，预览仅在本机显示。'
        : '手动预览已开启，点图标仅查看这一组。')));
    const buckets = PX.duplicateBuckets(matches, dup.selected);
    const row = c.appendChild(h('div.dup-filter-row', h('div.plan-filters', { role: 'group', 'aria-label': '按位置或比对状态筛选分组' },
      Object.entries(KIND_LABELS).filter(([key]) => key === dup.filter || key === 'all' || key === 'selected'
        || buckets[key].length && (key !== 'ordinary' || buckets.ordinary.length < matches.length
          && buckets.ordinary.length > Math.max(buckets.loose.length, buckets.mixed.length)))
        .map(([key, [label]]) => h('button', { type: 'button', id: 'dups-filter-' + key, 'aria-pressed': String(dup.filter === key),
          hidden: key === 'selected' && key !== dup.filter && !buckets.selected.length,
          onclick: () => showDups(key, true) }, label, h('span', fmt.count(buckets[key].length) + ' 组'))))));
    let advice = KIND_LABELS[dup.filter][1];
    if (dup.media && !matches.length) {
      advice = '当前条件下没有这种文件。可切换到全部类型或清除搜索。';
    } else if (q && !matches.length) {
      advice = '没有匹配项，试试更短的文件名或文件夹名。';
    } else if (dup.filter === 'all' && !buckets.loose.length) {
      advice = buckets.ordinary.length ? `有 ${fmt.count(buckets.ordinary.length)} 组含普通位置，请先辨别备份和工程素材。`
        : '这些副本都与程序或工程有关。请核对用途，建议保留各自需要的副本。';
    } else if (dup.filter === 'all' && buckets.loose.length < matches.length) {
      const space = buckets.loose.reduce((sum, g) => sum + g.wasted, 0);
      const cross = buckets.loose.filter(PX.acrossDrives).length;
      const caution = cross ? `其中 ${fmt.count(cross)} 组跨盘，可能是备份。` : '程序和工程可能各自需要一份。';
      advice = `可先核对 ${fmt.count(buckets.loose.length)} 组普通文件，每组留一份后其余副本占 ${fmt.bytes(space)}。${caution}`;
    }
    if (gallery() && matches.length && dup.filter === 'all') advice = '每张卡片代表一组相同内容。点“核对副本”回到列表，查看各份文件的路径和用途。';
    if (dup.media === 'image' && dup.filter === 'all' && dup.result?.stats.min_size >= 1048576) {
      advice += ' 想找小图，可单选照片文件夹，选择 100 KB 后再查。';
    }
    row.after(h('div.dup-review-tools', h('div.small.muted.dup-direction', PX.icon('bulb'), advice)));
    return { filteredGroups: buckets[dup.filter], matches };
  }

  function changePage(page) {
    dup.page = page;
    dup.expanded.clear();
    drawDups();
    const pager = dupRoot.querySelector('.dup-pager');
    pager?.focus({ preventScroll: true });
    pager?.scrollIntoView({ block: 'start' });
  }

  function pager(total, start, end) {
    return h('div.dup-pager', { tabindex: '-1', 'aria-label': '结果分页' },
      h('span.small.muted', total ? `第 ${fmt.count(start + 1)}–${fmt.count(end)} 组，共 ${fmt.count(total)} 组` : '0 组'),
      total > PAGE_SIZE ? h('button.btn.quiet.small', { type: 'button', disabled: !start, onclick: () => changePage(dup.page - 1) }, '上一页') : null,
      total > PAGE_SIZE ? h('button.btn.quiet.small', { type: 'button', disabled: end >= total, onclick: () => changePage(dup.page + 1) }, '下一页') : null);
  }

  const previewMode = () => PX.state.init.settings.duplicates.preview_mode;
  function previewModeControl() {
    const mode = dup.pendingPreview || previewMode();
    return h('label.small.dup-thumbnail-toggle',
      { title: '“图片和其他内容”还显示 PDF 首页、文档摘录、压缩包目录、音视频信息和封面。只在本机内存中缓存。选“仅手动”可停止自动加载并清空缓存。' },
      '列表预览', h('select', { 'aria-label': '列表预览', disabled: !!dup.pendingPreview,
        onchange: async event => {
          const choice = event.currentTarget.value;
          const prefs = PX.state.init.settings.duplicates;
          dup.pendingPreview = choice;
          // Never show private excerpts while a change is pending or when saving fails.
          prefs.preview_mode = 'manual';
          PX.dupPreviews.reset(true);
          drawDups(true);
          try {
            const saved = await PX.api.call('settings_save', { changes: { duplicates: { preview_mode: choice } } });
            PX.state.init.settings.duplicates.preview_mode = saved.settings.duplicates.preview_mode;
          } catch {
            PX.toast('未能保存设置，当前已切换为手动预览。', true);
          } finally {
            dup.pendingPreview = false;
            drawDups(true);
            dupRoot?.querySelector('.dup-thumbnail-toggle select')?.focus({ preventScroll: true });
          }
        } },
      [['images', '自动显示图片'], ['rich', '图片和其他内容'], ['manual', '仅手动']].map(([value, label]) =>
        h('option', { value, selected: value === mode }, label))));
  }

  function drawDups(soft, focusPath, focusReference = false) {
    if (!dupRoot || !PX.isCurrent('dups')) return;
    if (dupSearch.composing) return;
    PX.dupPreviews.reset(dup.status === 'scanning');
    const focusSel = dupSearch.captureFocus();
    const main = document.getElementById('main');
    const top = main.scrollTop;
    const c = PX.clear(dupRoot);
    const busy = dup.status === 'scanning';
    const refs = dup.resuming && dup.progress.references;
    c.appendChild(h('div.page-head.dup-title', h('div.grow', h('h1', '重复文件'),
      h('div.sub', dup.result ? `已确认 ${fmt.count(dup.result.groups.length)} 组内容相同。副本占用不等于能释放的空间。`
        : '按文件内容比对，文件名不同也可以找到相同副本。')),
    !busy ? h('div.dup-display', previewModeControl(), dup.result?.groups.length ? [
      !gallery() && h('label.small', h('input', { type: 'checkbox', checked: dup.fullPaths, onchange: (e) => {
        dup.fullPaths = e.target.checked;
        c.querySelector('.copy-groups')?.classList.toggle('show-paths', dup.fullPaths);
      } }), '显示完整路径'), dupSearch.box()] : null) : null));
    if (busy) {
      c.appendChild(h('section.working.dup-working',
        h('div.running-head', h('h2', refs ? '内容比对已结束，正在核对工程引用' : dup.resuming ? '继续比对候选文件' : '查找重复文件'),
          h('button.btn.small', { type: 'button', disabled: !dup.jobId || dup.pausing, onclick: stopComparison },
            dup.pausing ? '正在收尾…' : refs ? '停止查引用' : dup.resuming ? '暂停比对' : '停止')),
        PX.progressBar(dup.progress.fraction, refs ? 'dup-refs' : 'dups'),
        h('div.work-meta', h('span.work-count', { role: 'status' }, dup.progress.text)),
        h('div.running-tip', PX.icon('bulb'), refs
          ? '即使停止核对引用，内容比对结果也会保留。未查完的位置会明确标注。' : dup.resuming
          ? '暂停后保留已完成的批次。未完成的批次下次会重新核对，工程引用未查完时仍需人工确认。'
          : '只在本机检查。停止后仍保留之前的结果。')));
      PX.scanFeed.mount(c);
      return;
    }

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
      h('span.text-link', '范围与缓存')));
    scope.open = (!dup.result && !busy) || !!dup.scopeOpen;
    scope.ontoggle = () => { if (dup.result && scope.isConnected) dup.scopeOpen = scope.open; };
    const scopes = dup.result ? c.appendChild(h('div.dup-scopes')) : c;
    scopes.appendChild(scope);
    scope.appendChild(h('div.small.muted.dup-scope', isDefault
      ? '沿用首页范围，包括所选磁盘和常用位置。' : '这是自选范围。可以恢复到首页所选磁盘和常用位置。',
    '跳过系统、程序、应用数据和缓存。', wholeDisk ? ' 整盘查重设有读取上限。' : ''));
    scope.appendChild(folders);
    const toggle = (key, checked, name, detail) => h('label.dup-split',
      h('input', { type: 'checkbox', checked, id: 'dup-option-' + key, onchange: e => {
        dup[key] = e.target.checked;
        if (dup.result) {
          drawDups(true);
          document.getElementById('dup-option-' + key)?.focus({ preventScroll: true });
        }
      } }), h('span', h('b', name), h('span.small.muted', detail)));
    scope.appendChild(h('div.dup-scan-options', wholeDisk ? toggle('split', splitPreference(), '大批候选分步比对',
      '程序和工程内的候选很多时，优先核对这些目录外的文件，以及与它们同大小的文件。') : null,
      toggle('fast', fastPreference(), '加快工程引用检查', '同一目录最多同时读 2 份小文本。磁盘繁忙时建议关闭。')));
    scope.appendChild(h('div.filters',
      h('button.btn', { type: 'button', disabled: busy, onclick: addFolder }, PX.icon('plus'), '添加文件夹'),
      !isDefault && (dup.defaults || []).length ? h('button.btn.quiet', { type: 'button', disabled: busy,
        onclick: () => { dup.roots = dup.defaults.slice(); drawDups(); } }, '恢复默认范围') : null,
      h('div.filter-label', { role: 'group', 'aria-label': '只比较不小于' }, '只比较不小于', PX.seg([[0.1, '100 KB'], [1, '1 MB'], [10, '10 MB'], [100, '100 MB']], dup.min, (v) => { dup.min = v; drawDups(); }), '的文件'),
      h('div', { style: { flex: 1 } }),
      h('button.btn.primary', { type: 'button', disabled: busy || !(dup.roots || []).length, onclick: scanDups }, dup.result ? '按此范围重新查找' : '开始查找')));
    progressOptions(c, scope);
    const changed = dup.result?.stats.roots && (!sameRoots(dup.roots || [], PX.topRoots(dup.result.stats.roots))
      || (dup.result.stats.min_size && dup.result.stats.min_size !== Math.floor(dup.min * 1024 * 1024))
      || (wholeDisk && typeof dup.result.stats.split_requested === 'boolean' && dup.result.stats.split_requested !== splitPreference())
      || (typeof dup.result.stats.fast_references === 'boolean' && dup.result.stats.fast_references !== fastPreference()));
    if (changed) {
      c.appendChild(PX.notice('查找条件已调整。下方仍是上次的结果，重新查找后才会更新。', 'warn',
        h('button.btn.small', { type: 'button', disabled: !(dup.roots || []).length, onclick: scanDups }, '重新查找')));
    }

    if (!dup.result) {
      c.appendChild(PX.toolIntro('copy', '也可以只查一个文件夹',
        '全盘查重有读取上限。先选照片、下载或备份所在的文件夹，更容易完成内容比对。',
        [['默认保留个人文件', '查找不会自动勾选副本。处理前会重新核对副本和保留文件的内容。'],
          ['同样的内容也可能都有用', '多个工程可能各自依赖一份素材。建议先了解引用情况，需要的副本都可以保留。']],
        h('button.btn', { type: 'button', onclick: () => onlyFolder() }, PX.icon('folder'), '改为单个文件夹')));
      return;
    }
    const { groups, stats } = dup.result;
    const q = dupSearch.query.trim().toLowerCase();
    comparisonSummary(c, stats, changed);
    if (stats.deferred_scopes?.length && !PX.duplicateQueue(stats)?.optional) deferredScopes(scopes, stats);
    if (!groups.length) {
      const optional = PX.duplicateQueue(stats)?.optional;
      c.appendChild(PX.empty(stats.deferred_files ? '目前没有已确认的重复文件' : '暂未找到重复文件',
        optional ? (stats.continuation_id ? '可以在上方深入比对。若只想核对照片或下载，直接选择对应文件夹即可。' : '如需再查，请重新选择范围。')
          : stats.deferred_files ? (stats.continuation_id ? '还有候选未比对，可以在上方继续。' : '原清单已失效，请重新查找。') : '已完成比对的文件中没有发现内容相同的副本。'));
      return;
    }

    const { filteredGroups, matches } = groupFilters(c, groups, q);
    dup.page = Math.min(dup.page, Math.max(0, Math.ceil(filteredGroups.length / PAGE_SIZE) - 1));
    const start = dup.page * PAGE_SIZE;
    const ordered = PX.sortRows(filteredGroups, DUP_SORT, dup.sort, 'wasted');
    const displayed = ordered.slice(start, start + PAGE_SIZE);
    function locate(index, group) {
      if (!dupRoot || dup.result?.stats?.scan_id !== stats.scan_id || !PX.isCurrent('dups')) return;
      const page = Math.floor(index / PAGE_SIZE);
      if (gallery() || dup.page !== page) {
        dup.layout = 'list';
        dup.page = page;
        dup.expanded.clear();
        drawDups(true);
      }
      const badge = dupRoot.querySelector(`.dup-group[data-group="${group.id}"] .dup-badge`);
      badge?.focus({ preventScroll: true });
      badge?.closest('.dup-group')?.scrollIntoView({ block: 'center' });
    }
    const headlineFor = (g) => (q && g.files.find(f => PX.matchesFilePath(f, q))) || g.files[0];
    const previewBadge = PX.dupPreviews.page(stats.scan_id, ordered, previewMode(), locate, headlineFor);
    const visible = new Set();
    const limit = (g) => dup.expanded.get(g.id) || PX.duplicatePreviewSize;
    const batchPage = PX.dupBatch.scope(displayed, limit, q, dup.media);
    const anyAI = groups.some((g) => g.files.some((f) => f.ai));
    c.appendChild(h('div.list-tools.dup-list-tools', pager(filteredGroups.length, start, start + displayed.length),
      filteredGroups.length > 1 ? PX.sortBar(DUP_SORT, dup.sort, (s) => { dup.sort = s; dup.page = 0; drawDups(true); },
        ['priority', 'wasted', 'size', 'count', 'name', 'path', 'mtime', ...(anyAI ? ['ai'] : [])]) : null));
    const list = c.appendChild(h(dup.fullPaths ? 'div.copy-groups.show-paths' : 'div.copy-groups'));
    let focusBox;
    if (!filteredGroups.length) list.appendChild(PX.empty('没有匹配的重复文件', '清除条件可以恢复所有分组，不会改变勾选。',
      h('button.btn', { type: 'button', onclick: () => showDups('all') }, '清除筛选和搜索')));
    if (gallery() && displayed.length) {
      list.classList.add('dup-gallery');
      displayed.forEach((g, i) => {
        const name = fileName(headlineFor(g).path);
        const picked = g.files.filter(f => !f.blocked && dup.selected.has(f.path)).length;
        const badge = previewBadge(g);
        const kind = PX.duplicateKind(g);
        const hint = kind !== 'loose' ? KIND_LABELS[kind][0] : PX.acrossDrives(g) ? '跨盘' : '';
        list.appendChild(h('div.dup-tile', badge,
          h('div.dup-tile-name', { title: name }, name),
          h('div.dup-tile-info.small.muted', h('span', `${fmt.count(g.files.length)} 份 · 每份 ${fmt.bytes(g.size)}`),
            hint ? h('span.dup-tile-flag', hint) : null),
          h('button.btn.quiet.small', { type: 'button', 'aria-label': '核对副本 · ' + name, onclick: () => locate(start + i, g) },
            picked ? `已选 ${picked} 份，核对副本` : '核对副本', PX.icon('chev'))));
      });
      if (filteredGroups.length > PAGE_SIZE) c.appendChild(pager(filteredGroups.length, start, start + displayed.length));
      const count = groups.reduce((n, g) => n + g.files.filter(f => !f.blocked && dup.selected.has(f.path)).length, 0);
      if (count) c.appendChild(h('div.actionbar.review-bar', h('div.grow', h('b', `已选 ${fmt.count(count)} 个副本`),
        h('div.small.muted', '画廊只用于浏览，回到列表核对后再处理。')),
        h('button.btn', { type: 'button', onclick: () => showDups('selected') }, '查看已选')));
      dupSearch.restoreFocus(focusSel);
      if (soft) main.scrollTop = top;
      return;
    }
    // One checkbox need not rebuild the many other groups, their actions and icons.
    // In the selected view the visible rows and pagination may change, so rebuild it.
    function pick(g, grp, path, checked) {
      if (PX.resultLocked?.()) return;
      dup.receipt?.delete(g);
      if (checked) dup.selected.add(path); else dup.selected.delete(path);
      if (dup.filter === 'selected') { drawDups(true, path); return; }
      const count = matches.reduce((n, group) => n + (group.files.some((f) => !f.blocked && dup.selected.has(f.path)) ? 1 : 0), 0);
      const chip = c.querySelector('#dups-filter-selected');
      chip.hidden = !count;
      chip.querySelector('span').textContent = fmt.count(count) + ' 组';
      focusBox = null;
      PX.dupPreviews.release(grp);
      grp.replaceWith(renderGroup(g, path));
      updateChoices(c, visible, batchPage, anyAI);
      focusBox?.focus({ preventScroll: true });
      focusBox?.scrollIntoView({ block: 'nearest' });
    }
    function renderGroup(g, focus) {
      const kind = PX.duplicateKind(g);
      const chosen = g.files.filter((f) => !f.blocked && dup.selected.has(f.path));
      const loose = g.files.filter((f) => !PX.manualFile(f));
      const allPicked = chosen.length === g.files.length;
      const lastLoose = loose.length && loose.every((f) => dup.selected.has(f.path));
      const headline = headlineFor(g);
      const grp = h('div.dup-group', { dataset: { group: g.id } }, h('div.dup-head', previewBadge(g), h('div.dup-caption',
        h('b', { title: fileName(headline.path) }, fileName(headline.path)),
        h('span.small.muted', `${g.files.length} 份 · 每份 ${fmt.bytes(g.size)}`),
        kind !== 'loose' ? PX.tag(KIND_LABELS[kind][0], 'info') : null,
        PX.acrossDrives(g) ? h('span.tag.info', { title: '可能是有意保留的备份，需单独勾选' }, '跨盘') : null,
        g.continued && dup.filter !== 'continued' ? PX.tag('续查新增') : null,
        h('span.size', chosen.length ? `已选 ${chosen.length} 份，保留 ${g.files.length - chosen.length} 份`
          : '其余副本占 ' + fmt.bytes(g.wasted)))));
      if (allPicked) {
        grp.appendChild(PX.notice(`这 ${g.files.length} 份全部勾选了。原位置不会保留任何副本。`, 'warn'));
      } else if (lastLoose) {
        grp.appendChild(PX.notice('你勾选了全部普通文件。剩余副本可能被应用更新、重建或备份轮换覆盖，建议另留一份。', 'warn'));
      } else if (kind !== 'loose' && (dup.filter === 'all' || dup.filter === 'selected' || dup.filter === 'cross')) {
        grp.appendChild(h('div.small.muted.dup-note', KIND_LABELS[kind][1]));
      }
      const copies = PX.duplicatePageCopies(g.files, q, dup.selected, dup.filter === 'selected');
      for (const f of copies.slice(0, limit(g))) {
        visible.add(f.path);
        const checked = !f.blocked && dup.selected.has(f.path);
        const box = h('input', { type: 'checkbox', checked, disabled: !!f.blocked || PX.resultLocked?.(), 'aria-label': '选择 ' + f.path,
          onchange: (e) => pick(g, grp, f.path, e.target.checked) });
        if (f.path === focus) focusBox = box;
        grp.appendChild(h('div.row.dup-file' + (checked ? '' : '.keep'), box,
          h('div.cell-main.ic-cell', PX.fileIcon(f.path), h('div', h('div.name', PX.pathText(f.path)),
            f.blocked ? h('div.small.caution-text', f.blocked) : null,
            f.place || f.manual_reason || f.ai || PX.sizeDifference(f)
              ? h('div.dup-facts', PX.dupReferences.render(f, () => drawDups(true, f.path, true))) : null)),
          h('div.size.muted.small', '修改于 ' + fmt.date(f.mtime)),
          PX.rowActions({ path: f.path, ask: f.account ? null
            : () => PX.ask({ type: 'file', path: f.path }, fileName(f.path), f) })));
      }
      if (copies.length > limit(g)) {
        grp.appendChild(h('button.fold', { type: 'button', onclick: () => { dup.expanded.set(g.id, limit(g) + 40); drawDups(true); } },
          `本组还有 ${fmt.count(copies.length - limit(g))} 份，继续查看`));
      }
      return grp;
    }
    for (const g of displayed) list.appendChild(renderGroup(g, focusPath));
    if (filteredGroups.length > PAGE_SIZE) list.appendChild(pager(filteredGroups.length, start, start + displayed.length));
    updateChoices(c, visible, batchPage, anyAI);
    dupSearch.restoreFocus(focusSel);
    if (soft) main.scrollTop = top;
    if (focusPath) {
      const action = focusReference && focusBox?.closest('.dup-file')?.querySelector('.dup-ref-action');
      const target = action || focusBox || document.getElementById('dups-filter-' + dup.filter);
      target?.focus({ preventScroll: true });
      target?.scrollIntoView({ block: 'nearest' });
    }
  }

  function updateChoices(c, visible, batchPage, anyAI) {
    c.querySelector('.dup-batch')?.remove();
    c.querySelector('.actionbar')?.remove();
    if (PX.resultLocked?.()) return;
    const KEEP_LABELS = { oldest: '最早的', newest: '最新的', shortest: '路径最短的' };
    const rules = PX.dupBatch.plan(batchPage, dup.selected, dup.keep);
    const unclear = PX.duplicateReviewGroups(batchPage.complete);
    const ai = anyAI && PX.dupBatch.plan(batchPage, dup.selected, dup.keep, true);
    if (batchPage.total) {
      const tools = h('details.dup-batch.fold-chart', h('summary', PX.icon('chev'),
        h('b', '本页辅助选择'), h('span.small.muted', [rules.count ? `可预览 ${fmt.count(rules.count)} 份勾选` : '无可批选副本',
          unclear.length ? `${unclear.length} 组可选 AI 复核` : ''].filter(Boolean).join(' · '))));
      c.querySelector('.dup-review-tools').appendChild(tools);
      tools.open = !!dup.actionsOpen;
      tools.ontoggle = () => { if (tools.isConnected) dup.actionsOpen = tools.open; };
      if (rules.count || unclear.length || ai?.count) tools.appendChild(h('div.filters.dup-actions',
        rules.rows.some(row => row.keeper) ? h('div.filter-label', { role: 'group', 'aria-label': '优先保留' }, '优先保留',
          PX.seg(Object.entries(KEEP_LABELS), dup.keep, (v) => { dup.keep = v; drawDups(true); })) : null,
        rules.count ? h('button.btn.small', { type: 'button', disabled: dup.aiBusy, onclick: () => selectCopies(rules, tools) },
          '预览规则勾选') : null,
        unclear.length ? h('button.btn.small', { type: 'button', disabled: dup.aiBusy, onclick: () => askAI(unclear) },
          PX.icon('spark'), dup.aiBusy ? '正在复核…' : `让 AI 看看这 ${unclear.length} 组`) : null,
        ai?.count ? h('button.btn.small', { type: 'button', disabled: dup.aiBusy, onclick: () => selectCopies(ai, tools) },
          `预览 AI 勾选 · ${ai.count} 份`) : null));
      tools.appendChild(h('div.small.muted.bulk-note',
        '只看本页完整展示且全组匹配的副本。批选每组至少留一份独立的普通文件，程序、工程与受保护的素材需单独判断。'));
      if (rules.skip) tools.appendChild(h('div.small.muted.bulk-note', '规则跳过 · ' + rules.skip));
    }
    const sel = [];
    const pickedGroups = [];
    let size = 0;
    for (const g of dup.result.groups) {
      const prior = sel.length;
      for (const f of g.files) if (!f.blocked && dup.selected.has(f.path)) { sel.push(f.path); size += PX.copySize(f, g.size); }
      if (prior !== sel.length) pickedGroups.push(g);
    }
    if (sel.length) {
      const hiddenCount = sel.filter(p => !visible.has(p)).length;
      const undoCount = PX.dupBatch.undoable(dup.receipt, dup.selected).length;
      const bar = c.appendChild(h('div.actionbar.review-bar',
        h('div.grow', h('b', `已选 ${fmt.count(pickedGroups.length)} 组，共 ${fmt.count(sel.length)} 个副本`), PX.hiddenPicks(hiddenCount,
          () => showDups('selected')),
        h('div.small.muted', '移入回收站 ' + fmt.bytes(size) + ' · 暂不释放空间')),
        undoCount ? h('button.btn.undo-batch', { type: 'button', title: '只撤回上次批选中未手动改过的组', onclick: undoBatch },
          `撤回批选 ${fmt.count(undoCount)} 份`) : null,
        h('button.btn', { type: 'button', onclick: () => { dup.receipt = null; for (const p of sel) dup.selected.delete(p); if (dup.filter === 'selected') resetView(); drawDups(true); } }, '取消选择'),
        h('button.btn.primary', { type: 'button', onclick: async () => {
          if (dup.confirming || PX.workBlocked()) return;
          const whole = [];
          const pathWarnings = new Map();
          for (const g of pickedGroups) {
            const paths = new Set(g.files.filter((f) => !f.blocked && dup.selected.has(f.path)).map((f) => f.path));
            if (paths.size === g.files.length) whole.push(g);
            for (const [path, why] of PX.copyWarnings(g.files, paths)) pathWarnings.set(path, why);
          }
          const warnings = [];
          if (hiddenCount) warnings.push(`其中 ${hiddenCount} 份在其他页面、筛选结果外或折叠的列表中。请核对下方全部路径。`);
          if (whole.length) warnings.push(`有 ${whole.length} 组已选中全部副本，原位置一份都不保留，涉及`
            + whole.slice(0, 3).map(g => '「' + fileName(g.files[0].path) + '」').join('、') + (whole.length > 3 ? ' 等' : '') + '。');
          const current = () => bar.isConnected && !PX.resultLocked?.() && sel.every(p => dup.selected.has(p));
          dup.confirming = true;
          let r;
          try {
            r = await PX.deleteFlow({ paths: sel, title: `把 ${sel.length} 个重复副本移到回收站`, allowPermanent: false,
              method: 'dup_delete', params: { paths_to_delete: sel, scan_id: dup.result.stats.scan_id }, pathWarnings,
              warning: warnings.join(' '), current });
          } finally { dup.confirming = false; }
          if (r) {
            dup.receipt = null;
            const gone = new Set(r.done);
            if (gone.size) PX.dupReferences.clear();
            for (const g of dup.result.groups) g.files = g.files.filter((f) => !gone.has(f.path));
            dup.result.groups = dup.result.groups.filter((g) => g.files.length > 1);
            for (const g of dup.result.groups) g.wasted = PX.duplicateWaste(g);
            if (r.dup_coverage) Object.assign(dup.result.stats, r.dup_coverage);
            dup.result.stats.groups = dup.result.groups.length;
            dup.result.stats.wasted = dup.result.groups.reduce((s, g) => s + g.wasted, 0);
            for (const p of gone) dup.selected.delete(p);
            drawDups();
          }
        } }, PX.icon('trash'), '移到回收站…')));
    }
  }

  const rootKey = (p) => String(p).replace(/\//g, '\\').replace(/\\+$/, '').toLowerCase();
  const sameRoots = (a, b) => a.length === b.length && a.every((p) => b.some((q) => rootKey(p) === rootKey(q)));

  PX.pages.dups = {
    leave() { PX.dupPreviews.reset(true); dup.receipt = null; dupRoot = null; },
    async render(container) {
      dup.receipt = null;
      dupRoot = container;
      if (dup.status === 'scanning') { drawDups(); return; }
      const current = () => dupRoot === container && container.isConnected && PX.isCurrent('dups');
      const count = PX.state.nav?.dups?.count;
      container.appendChild(h('section.working.dup-loading', { role: 'status' },
        h('h2', count ? `正在载入 ${fmt.count(count)} 组比对结果` : '正在读取查重范围和已有结果'),
        h('div.small.muted', '正在核对文件的保护状态，不会重新扫描磁盘。'),
        PX.progressBar(null, 'dup-loading')));
      const followDefault = !dup.roots || sameRoots(dup.roots, dup.defaults || []);
      let defaults;
      try { defaults = await PX.api.call('dup_default_roots'); } catch (e) { defaults = dup.defaults || []; }
      await indexInfo();
      if (!current()) return;
      dup.defaults = defaults;
      if (followDefault) dup.roots = dup.defaults.slice();
      if (dup.status !== 'scanning') {
        try {
          const found = await PX.api.call('dup_result');
          if (!current() || dup.status === 'scanning') return;
          if (found) {
            if (dup.result?.stats.scan_id !== found.stats.scan_id || dup.result?.stats.continuation_id !== found.stats.continuation_id
                || dup.result?.groups.length !== found.groups.length) {
              PX.dupReferences.clear();
              resetView();
            }
            dup.result = found;
            // the check-up looks in overlapping places (your folders first, then the disks they are on)
            if (followDefault && found.stats.roots) dup.roots = PX.topRoots(found.stats.roots);
            if (!dup.scopeOpen && found.stats.min_size) dup.min = Number((found.stats.min_size / 1048576).toFixed(1));
          } else { dup.result = null; PX.dupReferences.clear(); resetView(); }
        } catch (e) {
          if (!current()) return;
          dup.result = null;
          PX.dupReferences.clear();
          resetView();
          PX.fail(e);
        }
      }
      if (!dup.result && followDefault) {
        dup.min = (PX.state.init.settings.duplicates || {}).min_size_mb || 1;
      }
      drawDups();
    },
  };
})();
