/* Local review is separate from the plan and from AI. All requests carry scan IDs, never paths. */
(function () {
  'use strict';
  const { h, fmt } = PX;
  const reports = new Map(), unavailable = new Set();
  const heading = (root) => h('div.mono-path.dup-ref-root', PX.displayPath(root));
  const caution = '同名引用只是一条线索，没找到也可能是动态加载。';
  let session = null, revision = 0, scanId, progressView = null;

  const summarizeReport = (report) => {
    const copies = Object.values(report.copies);
    return { hits: copies.filter((refs) => refs.count).length, copies: copies.length,
      issues: [...new Set(copies.flatMap((refs) => refs.issues || []))],
      exclusions: [...new Set(copies.flatMap((refs) => refs.exclusions || []))] };
  };
  const canResume = (key) => session?.keys.includes(key) && !reports.get(key)?.finished && !unavailable.has(key);
  const actionFor = (key) => PX.referenceAction(reports.get(key), canResume(key));
  const primary = (label, onclick) => h('button.btn.small.primary', { type: 'button', onclick }, label);

  function outcomeNote(outcome) {
    return outcome && PX.notice(h('div', { role: 'status' }, h('b', outcome.title),
      h('div.small', outcome.detail)), outcome.warn ? 'warn' : 'info');
  }

  function showReport(report, file, refresh, parent, resumed) {
    const rows = Object.entries(report.copies);
    const { hits, issues, exclusions } = summarizeReport(report);
    rows.sort(([a, x], [b, y]) => Number(b === file.path) - Number(a === file.path) || y.count - x.count);
    const gaps = report.stop ? issues.filter(code => !['timeout', 'budget', 'stopped'].includes(code)) : issues;
    const note = [report.stop, PX.referenceGaps({ issues: gaps, exclusions })].filter(Boolean).join('。');
    const what = report.large_only ? '较大文本' : '文件';
    const body = h('div', heading(report.root),
      h('p', resumed ? resumed.detail + '。' : '',
        `累计查阅 ${fmt.count(report.searched)} 个${what}（${fmt.bytes(report.bytes)}）。`,
        report.large_only ? '合并先前的线索后，' : '',
        `核对 ${fmt.count(rows.length)} 份副本，${fmt.count(hits)} 份找到同名引用。`),
      report.omitted ? h('p', `另有 ${fmt.count(report.omitted)} 份副本受保护或已排除，未纳入补查。`) : null,
      report.complete ? null : PX.notice((note || '部分范围未核实') + '。建议保留相关副本。', 'warn'),
      PX.reviewList(rows, ([path, refs]) => h('div.row.dup-ref-result', h('div.cell-main',
        h('div.mono-path', PX.displayPath(path)),
        h('div.small' + (refs.count ? '.caution-text' : '.muted'), refs.count
          ? `有 ${fmt.count(refs.count)} 个文件提到此名称，建议保留` : '本次查阅的文件里未找到同名引用'),
        (refs.found || []).map((name) => h('div.small.mono-path.muted', name))))),
      h('p.small.muted', caution + ' 重新查找或继续比对内容后清除补查记录。原方案与勾选不变。'));
    const modal = PX.modal({ title: '工程引用补查结果', wide: true, body, actions: [{ label: parent ? '返回位置列表' : '返回重复文件' }] });
    if (canResume(file.ref_key)) body.prepend(h('p', primary(resumeLabel(), () => {
      modal.close(); run(session.files, refresh, { resume: true, parent });
    })));
    else if (!unavailable.has(file.ref_key) && (report.large_only ? !report.finished : report.finished && issues.includes('large'))) {
      body.prepend(h('p', primary('补查较大文本', () => { modal.close(); run([file], refresh, { largeOnly: true, parent }); }),
        report.large_only ? ' 上次进度已失效，将重新查阅较大文本。' : ' 只读大于 2 MiB 且不超过 16 MiB 的文本。'));
    }
    else if (actionFor(file.ref_key) === 'restart' && !unavailable.has(file.ref_key) && PX.canReviewRefs(file)) {
      body.prepend(h('p', primary('重新补查这个位置', () => { modal.close(); run([file], refresh, { parent }); }),
        ' 上次未查完，续查进度已失效。'));
    }
  }

  function resumeLabel() {
    const what = session?.largeOnly ? '较大文本' : '本批';
    return session?.keys.length > 1 ? `继续补查${what}（剩 ${session.remaining} 个位置）`
      : session?.largeOnly ? '继续补查较大文本' : '继续补查这个位置';
  }

  async function run(files, refresh, { resume = false, multiple = false, parent, largeOnly = false } = {}) {
    if (PX.workBlocked() || !files.length || (resume && !session)) return;
    const generation = revision, previous = session, keys = files.map((f) => f.ref_key);
    if (resume) largeOnly = previous.largeOnly;
    const single = keys.length === 1;
    const many = keys.length > 64;
    let mode = resume ? previous.mode : many || multiple ? 'continuous' : 'once';
    const modes = [
      ['once', '补查一轮', '约 45 秒以内'],
      ['continuous', '连续补查', '最多 12 轮，约 9 分钟'],
      ['extended', '尽量查完', '最多 160 轮，约 2 小时'],
    ].filter(([value]) => !many || value !== 'once');
    const choices = h('fieldset.ref-options', h('legend', '本次查多久'),
      h('div.ref-modes', modes.map(([value, label, detail]) => h('label',
        h('input', { type: 'radio', name: 'review-mode', checked: value === mode, 'aria-label': label,
          onchange: () => { mode = value; } }),
        h('span', h('b', label), h('span.small.muted', detail))))),
      h('p.small.muted', '可以收起进度或随时暂停。查完可读范围、整轮没有进展或达到上限时停止。'),
      !largeOnly ? h('p.small.muted', '连续补查时，同一目录最多同时读取 4 个小文件。若电脑正忙，可先缩小补查范围。') : null);
    const ok = await PX.confirm({ title: largeOnly ? `${resume ? '继续' : '补查'}较大文本 · ${keys.length} 个位置`
      : resume ? '接着核对工程引用' : single ? '只补查这个位置的引用' : `补查 ${keys.length} 个工程位置`,
      ok: resume ? '继续补查' : largeOnly ? '开始查阅较大文本' : '开始补查', wide: !single, body: h('div',
        previous && !resume ? PX.notice('开始新一批后，上一批未查完的位置会回到待补查列表，需要从头查起。已有报告仍可查看。', 'warn') : null,
        h('p', largeOnly ? '只在本机读取大于 2 MiB 且不超过 16 MiB 的代码、文本和配置，搜索副本名称。不会重读小文件正文、调用 AI 或改变勾选。'
          : resume ? '从上次停下的文件接着查。之前查阅的内容不重读，工程有变动时请重新查找。'
          : '在选定位置的代码、文本和设置里搜索副本名称。只在本机读取，不调用 AI，不删除或勾选文件。'),
        choices,
        single ? heading(files[0].place_root) : h('details.issue-examples',
          { open: files.length <= 3 }, h('summary', PX.icon('chev'), `核对 ${keys.length} 个位置`),
          PX.reviewList(files, (f) => h('div.row.dup-ref-result', h('div.mono-path', PX.displayPath(f.place_root))))),
        h('p.small.muted', '每轮最多 2 万个文件、200 MiB、约 45 秒。跳过依赖、构建目录、受保护和已排除位置。',
          largeOnly ? '保留之前找到的引用线索。两次检查之间发现文件变化时会提示重新查找。' : '单个文本超过 2 MiB 会跳过，之后可单独补查至 16 MiB。'),
        h('p.small.muted', caution)) });
    if (!ok || generation !== revision || !PX.isCurrent('dups') || PX.workBlocked() || previous !== session) return;
    parent?.close();
    let id, stopping = false, dialog = null, foreground;
    const phase = h('b', { role: 'status' }, '准备核对所选位置');
    const round = h('span.small.muted.num');
    const location = h('div.ref-current.small.muted', { hidden: true });
    const pace = PX.referencePace(performance.now());
    const activity = h('div.ref-pace.small.num', '正在检查可读取范围…');
    const filesRead = h('b.num', '0'), volume = h('b.num', '0 B'), elapsed = h('b.num', '0:00');
    const meter = single ? null : h('progress.ref-meter', { max: keys.length, value: 0, 'aria-label': '已遍历的工程位置' });
    const stat = (label, value) => h('div', h('dt.small.muted', label), h('dd', value));
    const body = h('div.ref-progress', single ? heading(files[0].place_root) : null,
      h('div.ref-counts', phase, round), meter,
      h('dl.ref-metrics', stat('本次查阅文件', filesRead), stat('本次读取量', volume), stat('本次用时', elapsed)),
      activity, location,
      !single ? h('p.small.muted', '进度条只计算位置。检查大工程时，文件数和读取量会继续变化。') : null,
      h('p.small.muted', '收起后仍会继续，可从顶部查看进度或暂停。退出盘序会结束补查。'));
    const updateHint = (running) => {
      for (const hint of document.querySelectorAll('[data-review-hint]')) {
        hint.textContent = running ? '正在补查 · 查看进度与暂停' : hint.dataset.reviewHint;
      }
    };
    progressView = () => {
      if (dialog) return;
      dialog = PX.modal({ title: largeOnly ? '正在补查工程引用 · 较大文本' : '正在补查工程引用 · 普通文本', body, onClose: () => { dialog = null; },
        actions: [{ label: '收起进度' }, { label: stopping ? '正在暂停…' : '暂停补查', disabled: stopping,
          onClick: async (button) => {
            stopping = true;
            button.disabled = true;
            button.textContent = '正在暂停…';
            try { if (id) await PX.api.cancel(id); }
            catch (err) { stopping = false; button.disabled = false; button.textContent = '暂停补查'; throw err; }
            return false;
          } }] });
    };
    progressView();
    updateHint(true);
    let result;
    try {
      const params = { ref_keys: keys, resume_id: resume ? previous.token : '', mode, large_only: largeOnly };
      result = await PX.api.run('dup_references', params, (p) => {
        const title = !single && p.total ? `已遍历 ${p.done || 0} / ${p.total} 个可查位置` : '正在查阅工程文件';
        if (phase.textContent !== title) phase.textContent = title;
        if (p.total && meter) { meter.max = p.total; meter.value = p.done || 0; }
        round.textContent = p.batch ? `第 ${p.batch} 轮 · 最多 ${p.batches} 轮` : '';
        const { time, recent } = pace(p, performance.now());
        filesRead.textContent = fmt.count(p.searched);
        volume.textContent = fmt.bytes(p.bytes || 0);
        elapsed.textContent = time;
        activity.textContent = recent || (p.steps ? `已检查 ${fmt.count(p.steps)} 个目录或文件` : '正在检查可读取范围…');
        if (!single && !!p.current) {
          const path = PX.displayPath(p.current);
          location.hidden = false;
          location.title = path;
          location.textContent = '当前位置　' + path;
        } else location.hidden = true;
      }, (job) => { id = job; if (stopping) PX.api.cancel(job).catch(PX.fail); });
    } catch (err) {
      if (resume) {
        session = null;
        if (PX.isCurrent('dups') && generation === revision) refresh();
      }
      if (err.cancelled) PX.toast('已暂停补查，原结果未改变。');
      else PX.fail(err);
    } finally {
      foreground = !!dialog;
      progressView = null;
      updateHint(false);
      dialog?.close();
    }
    if (!result || generation !== revision) return;
    scanId = PX.dupsResult()?.stats.scan_id;
    const outcome = PX.referenceOutcome(result, largeOnly);
    for (const [key, report] of Object.entries(result.reports)) {
      reports.set(key, report.finished ? report : { ...report, stop: outcome.reason });
    }
    for (const key of result.skipped) { reports.delete(key); unavailable.add(key); }
    session = result.resume_id ? { keys, files, token: result.resume_id, remaining: result.remaining, mode, largeOnly } : null;
    if (PX.isCurrent('dups')) refresh();
    if (!foreground || !PX.isCurrent('dups')) {
      PX.toast(outcome.title, outcome.warn, {
        label: '查看', onClick: () => PX.isCurrent('dups') ? workspace(refresh, outcome) : PX.go('dups', { top: true }) });
      return;
    }
    if (single && result.reports[keys[0]]) {
      showReport(reports.get(keys[0]), files[0], refresh, null, resume && outcome);
      return;
    }
    workspace(refresh, outcome);
  }

  const review = (rows) => PX.referenceReview(rows, reports, unavailable, session?.keys);

  function coverageStrip(stats, state) {
    const { counts, total, full } = PX.referenceBreakdown(stats, state);
    if (!total) return null;
    return h('div.ref-overview',
      h('div.ref-counts', h('b', `${full ? '全部' : '列表内'} ${fmt.count(total)} 个位置`),
        counts.map(([id, label, n]) => h('span.ref-part.' + id, h('i'), label, h('b.num', fmt.count(n))))),
      h('div.ref-track', { 'aria-hidden': 'true' }, counts.map(([id, , n]) => h('i.' + id, { style: { flex: n } }))));
  }

  function workspace(refresh, outcome) {
    if (progressView) { progressView(); return; }
    const result = PX.dupsResult();
    const rows = PX.reviewLocations(result?.groups || []);
    const state = review(rows);
    const { ready, resuming, skipped, larger, complete, causes } = state;
    const restarts = ready.filter((r) => reports.has(r.key)).length;
    const actionable = ready.length || session || larger.length;
    const largeHint = n => session
      ? `本批还剩 ${fmt.count(session.remaining)} 个位置。完成本批后，可为 ${fmt.count(n)} 个位置批量补查较大文本。`
      : `${fmt.count(n)} 个位置可另查较大文本。补查只在本机进行。`;
    const status = larger.length ? largeHint(larger.length)
      : actionable ? '补查只在本机进行，不改动清理方案。'
      : skipped.length ? '当前没有可继续补查的位置，建议保留有跳过项的副本。'
        : complete ? '已查完这些位置的限定范围。' : '当前结果没有可显示的工程位置。';
    const scopeStatus = h('span', { role: 'status' }, status);
    const body = h('div.ref-workspace', coverageStrip(result?.stats, state),
      outcomeNote(outcome),
      h('p', scopeStatus, h('span.small.muted', ' ' + caution)),
      restarts ? h('p.small.muted', `待补查里有 ${restarts} 个位置的续查进度已失效，重新补查会从头读取。`) : null,
      rows.length > 1 ? h('p.small.muted', `首轮有 ${fmt.count(rows.length)} 个位置未查完。`,
        session ? '继续时仍按原批次查阅。' : actionable ? '可筛选后补查。嵌套工程的文件数可能重叠。' : '') : null);
    const toolbar = body.appendChild(h('div.ref-actions'));
    const modal = PX.modal({ title: actionable ? '工程引用补查' : '工程引用检查结果', wide: true, body, actions: [{ label: '返回重复文件' }] });
    const launch = (files, opts) => run(files, refresh, { ...opts, parent: modal });
    function controls(candidates, additional) {
      PX.clear(toolbar);
      if (session) toolbar.appendChild(primary(resumeLabel(), () => launch(session.files, { resume: true })));
      if (candidates.length && !session) {
        const series = candidates.slice(0, 256).map((r) => r.file);
        const label = series.length > 64 ? '连续补查' : '补查';
        toolbar.appendChild(primary(`${label} ${series.length} 个位置`, () => launch(series, { multiple: series.length > 1 })));
      }
      if (candidates.length > 64 || session && candidates.length > 1) toolbar.appendChild(h('button.btn.small', { type: 'button',
        onclick: () => launch(candidates.slice(0, 64).map((r) => r.file)) }, candidates.length > 64 ? '补查下一批 64 个位置' : `补查 ${candidates.length} 个位置`));
      if (additional.length && !session) {
        const series = additional.slice(0, 256).map((r) => r.largeFile || r.file);
        toolbar.appendChild(h('button.btn.small', { type: 'button',
          onclick: () => launch(series, { largeOnly: true, multiple: series.length > 1 }) }, `补查较大文本 · ${series.length} 个位置`));
      }
    }
    const list = body.appendChild(h('div.ref-folders'));
    const tabs = [['all', '全部记录', rows], ['ready', '待补查', ready], ['resume', '可继续', resuming],
      ['skip', '有跳过项', skipped], ['done', '已有报告', rows.filter((r) => reports.has(r.key))]]
      .filter(([key, , items]) => key === 'all' || items.length && items.length < rows.length);
    let active = 'all';
    const search = PX.makeSearch('搜索工程目录', () => draw(active));
    const draw = (choice, focus = false) => {
      active = choice;
      const caret = search.captureFocus();
      const entries = tabs.find(([key]) => key === choice)?.[2] || causes.find((c) => c.code === choice)?.rows || rows;
      const { shown, actionable } = PX.filterReferenceRows(entries, ready, search.query);
      const extra = PX.filterReferenceRows(entries, larger, search.query).actionable;
      controls(actionable, extra);
      const filtered = search.query || choice !== 'all';
      const filteredHint = !shown.length ? '没有匹配的目录，试试其他名称或清除筛选。'
        : session ? (extra.length ? largeHint(extra.length) : '继续时仍按原批次查阅。')
          : actionable.length || extra.length ? [actionable.length && `可补查 ${fmt.count(actionable.length)} 个`,
            extra.length && `可另查较大文本 ${fmt.count(extra.length)} 个`].filter(Boolean).join('，') + '。'
            : '当前筛选内没有可补查的位置。';
      scopeStatus.textContent = filtered ? `筛选后显示 ${fmt.count(shown.length)} / ${fmt.count(rows.length)} 个位置。${filteredHint}` : status;
      PX.clear(list);
      if (tabs.length > 1 || rows.length > 8) list.appendChild(h('div.ref-filters',
        tabs.length > 1 ? PX.seg(tabs, choice, (key) => draw(key, true)) : null,
        rows.length > 8 ? search.box() : null));
      search.restoreFocus(caret);
      if (causes.length && rows.length > 1) {
        const byCause = list.appendChild(h('div.ref-causes', { role: 'group', 'aria-label': '按跳过原因筛选位置' }));
        byCause.appendChild(h('span.small.muted', '跳过原因'));
        for (const c of causes) {
          byCause.appendChild(h('button.btn.small', { type: 'button', 'aria-pressed': String(choice === c.code),
            onclick: () => draw(choice === c.code ? 'all' : c.code, c.code) }, c.label, h('b.num', fmt.count(c.rows.length))));
        }
        if (causes.reduce((n, c) => n + c.rows.length, 0) > skipped.length) {
          byCause.appendChild(h('span.small.muted', '同一位置可能有多个原因'));
        }
      }
      const hint = PX.referenceBoundaryHint(choice);
      if (hint) list.appendChild(h('p.ref-update.small', { role: 'status' }, PX.icon('info'), hint));
      if (focus) {
        const target = typeof focus === 'string' ? list.querySelectorAll('.ref-causes button')[causes.findIndex((c) => c.code === focus)]
          : list.querySelector('.seg .on');
        target?.focus({ preventScroll: true });
      }
      if (!shown.length) return;
      list.appendChild(PX.reviewList(shown, (r) => {
        const report = reports.get(r.key);
        const facts = report && summarizeReport(report);
        const note = report ? [report.large_only ? `另查 ${fmt.count(report.searched)} 个较大文本` : `已查阅 ${fmt.count(report.searched)} 个文件`, `${fmt.count(facts.hits)} 份有同名线索`,
          report.complete ? '限定范围已查完' : PX.referenceGaps(facts)].filter(Boolean).join(' · ')
          : unavailable.has(r.key) ? '位置受保护、已排除或不可访问'
            : PX.referenceGaps(r) || '覆盖不足';
        return h('div.row.dup-ref-result',
          h('div.cell-main', h('div.mono-path', PX.displayPath(r.root)),
            h('div.small.muted', `${fmt.count(r.files.length)} 份副本 · ${note}`)),
          report && !report.large_only && r.file && !unavailable.has(r.key) && actionFor(r.key) === 'restart' ? h('button.btn.small', { type: 'button',
            onclick: () => launch([r.file]) }, '重新补查') : null,
          report ? h('button.btn.small', { type: 'button', onclick: () => showReport(report, r.file || r.files[0], refresh, modal) }, '查看报告')
            : canResume(r.key) ? PX.tag('本批可继续', 'info')
              : r.largeFile && !unavailable.has(r.key) ? h('button.btn.small', { type: 'button',
                onclick: () => launch([r.largeFile], { largeOnly: true }) }, '只查较大文本')
              : r.file && !unavailable.has(r.key) ? h('button.btn.small', { type: 'button', onclick: () => launch([r.file]) }, '单独补查')
              : PX.tag('建议保留', 'warn'));
      }, 24));
    };
    draw('all');
  }

  PX.dupReferences = {
    running() { return !!progressView; },
    showProgress() { if (!progressView) return false; progressView(); return true; },
    clear() { reports.clear(); unavailable.clear(); session = null; scanId = undefined; revision++; },
    count() { return reports.size + unavailable.size; },
    progress(id) {
      if (!id || id !== scanId) return null;
      const rows = [...reports.values()];
      return { complete: rows.filter((r) => r.complete).length, partial: rows.filter((r) => r.finished && !r.complete).length,
        waiting: session?.remaining || 0 };
    },
    hint(groups) { return review(PX.reviewLocations(groups)).hint; },
    workspace,
    render(file, refresh) {
      const largeOnly = PX.canReviewLarge(file);
      if (!PX.canReviewRefs(file) && !largeOnly) return PX.copyFacts(file);
      const report = reports.get(file.ref_key);
      const latest = report?.copies[file.path];
      const shown = latest && latest.count >= file.refs.count ? { ...file, refs: latest } : file;
      const facts = PX.copyFacts(shown);
      facts.push(h('button.btn.quiet.small.dup-ref-action', { type: 'button', title: PX.displayPath(file.place_root),
        onclick: () => latest ? showReport(report, file, refresh) : canResume(file.ref_key)
          ? run(session.files, refresh, { resume: true }) : run([file], refresh, { largeOnly }),
        disabled: unavailable.has(file.ref_key) }, latest ? '查看补查结果' : unavailable.has(file.ref_key) ? '无法补查'
          : canResume(file.ref_key) ? resumeLabel() : largeOnly ? '只查较大文本' : '补查这个位置'));
      return facts;
    },
  };
})();
