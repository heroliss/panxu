/* Local review is separate from the plan and from AI. All requests carry scan IDs, never paths. */
(function () {
  'use strict';
  const { h, fmt } = PX;
  const reports = new Map(), unavailable = new Set();
  const heading = (root) => h('div.mono-path.dup-ref-root', PX.displayPath(root));
  const caution = '找到同名引用不代表正在使用这一份。未找到也不能排除动态加载。';
  let session = null, revision = 0, scanId, progressView = null;

  const summary = (report) => {
    const copies = Object.values(report.copies);
    return { hits: copies.filter((refs) => refs.count).length, copies: copies.length,
      issues: [...new Set(copies.flatMap((refs) => refs.issues || []))] };
  };
  const canResume = (key) => session?.keys.includes(key) && !reports.get(key)?.finished && !unavailable.has(key);
  const actionFor = (key) => PX.referenceAction(reports.get(key), canResume(key));
  const primary = (label, onclick) => h('button.btn.small.primary', { type: 'button', onclick }, label);

  function showReport(report, file, refresh) {
    const rows = Object.entries(report.copies);
    const { hits, issues } = summary(report);
    rows.sort(([a, x], [b, y]) => Number(b === file.path) - Number(a === file.path) || y.count - x.count);
    const body = h('div', heading(report.root),
      h('p', `已查阅 ${fmt.count(report.searched)} 个文件（${fmt.bytes(report.bytes)}）。核对 ${fmt.count(rows.length)} 份副本，${fmt.count(hits)} 份找到同名引用。`),
      report.omitted ? h('p', `另有 ${fmt.count(report.omitted)} 份副本受保护或已排除，未纳入补查。`) : null,
      report.complete ? null : PX.notice(PX.referenceGaps({ issues }) + (canResume(file.ref_key) ? '，可以接着查。' : '。') + '建议保留相关副本。', 'warn'),
      PX.reviewList(rows, ([path, refs]) => h('div.row.dup-ref-result', h('div.cell-main',
        h('div.mono-path', PX.displayPath(path)),
        h('div.small' + (refs.count ? '.caution-text' : '.muted'), refs.count
          ? `有 ${fmt.count(refs.count)} 个文件提到此名称，建议保留` : '本次查阅的文件里未找到同名引用'),
        (refs.found || []).map((name) => h('div.small.mono-path.muted', name))))),
      h('p.small.muted', caution + ' 重新查找或继续比对内容后清除补查记录。原方案与勾选不变。'));
    const modal = PX.modal({ title: '工程引用补查结果', wide: true, body, actions: [{ label: '返回重复文件' }] });
    if (canResume(file.ref_key)) body.prepend(h('p', primary(resumeLabel(), () => {
      modal.close(); run(session.files, refresh, true);
    })));
    else if (actionFor(file.ref_key) === 'restart' && !unavailable.has(file.ref_key) && PX.canReviewRefs(file)) {
      body.prepend(h('p', primary('重新补查这个位置', () => { modal.close(); run([file], refresh); }),
        ' 上次未查完，续查进度已失效。'));
    }
  }

  function resumeLabel() {
    return session?.keys.length > 1 ? `继续补查本批（剩 ${session.remaining} 个位置）` : '继续补查这个位置';
  }

  async function run(files, refresh, resume = false, multiple = false) {
    if (PX.workBlocked() || !files.length || (resume && !session)) return;
    const generation = revision, previous = session, keys = files.map((f) => f.ref_key);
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
      h('p.small.muted', '可收起进度或随时暂停。走完可查范围、没有进展或达到上限时自动停止。'));
    const ok = await PX.confirm({ title: resume ? '接着核对工程引用' : single ? '只补查这个位置的引用' : `补查 ${keys.length} 个工程位置`,
      ok: resume ? '继续补查' : '开始补查', wide: !single, body: h('div',
        previous && !resume ? PX.notice('开始新一批后，上一批未查完的位置会回到待补查列表，需要从头查起。已有报告仍可查看。', 'warn') : null,
        h('p', resume ? '从上次停下的文件接着查。之前查阅的内容不重读，工程有变动时请重新查找。'
          : '在选定位置的代码、文本和设置里搜索副本名称。只在本机读取，不调用 AI，不删除或勾选文件。'),
        choices,
        single ? heading(files[0].place_root) : h('details.issue-examples',
          { open: files.length <= 3 }, h('summary', PX.icon('chev'), `核对 ${keys.length} 个位置`),
          PX.reviewList(files, (f) => h('div.row.dup-ref-result', h('div.mono-path', PX.displayPath(f.place_root))))),
        h('p.small.muted', '每轮最多 2 万个文件、200 MB、约 45 秒。跳过超过 2 MB 的单个文件、依赖、构建目录、受保护和已排除位置。进度保留到本次会话结束或范围变更。'),
        h('p.small.muted', caution)) });
    if (!ok || generation !== revision || !PX.isCurrent('dups') || PX.workBlocked() || previous !== session) return;
    let id, stopping = false, dialog = null, foreground;
    const status = h('p.small.muted', { role: 'status' }, '正在检查可读取范围…');
    const phase = h('b', '准备核对所选位置');
    const meter = h('progress.ref-meter', { max: keys.length, 'aria-label': '已走完的工程位置' });
    const body = h('div', single ? heading(files[0].place_root) : null, phase, meter, status,
      h('p.small.muted', '收起后可继续浏览结果，从顶部查看进度或暂停。关闭盘序会结束本次补查。'));
    const updateHint = (running) => {
      for (const hint of document.querySelectorAll('[data-review-hint]')) {
        hint.textContent = running ? '正在补查 · 查看进度与暂停' : hint.dataset.reviewHint;
      }
    };
    progressView = () => {
      if (dialog) return;
      dialog = PX.modal({ title: '正在补查工程引用', body, onClose: () => { dialog = null; },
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
      const params = { ref_keys: keys, resume_id: resume ? previous.token : '', continuous: mode !== 'once',
        extended: mode === 'extended' };
      result = await PX.api.run('dup_references', params, (p) => {
        const current = p.batches > 1 ? `第 ${p.batch} 轮，上限 ${p.batches} 轮 · ` : '';
        phase.textContent = current + (p.total ? `已走完 ${p.done || 0} / ${p.total} 个可查位置` : '正在查阅工程文件');
        if (p.total && !single) { meter.max = p.total; meter.value = p.done || 0; }
        status.textContent = `已查阅 ${fmt.count(p.searched || 0)} 个文件 · ${fmt.bytes(p.bytes || 0)}`
          + (p.steps > p.searched ? ` · 已处理 ${fmt.count(p.steps)} 个文件和目录` : '');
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
    for (const [key, report] of Object.entries(result.reports)) reports.set(key, report);
    for (const key of result.skipped) { reports.delete(key); unavailable.add(key); }
    session = result.resume_id ? { keys, files, token: result.resume_id, remaining: result.remaining, mode } : null;
    if (PX.isCurrent('dups')) refresh();
    if (!foreground || !PX.isCurrent('dups')) {
      const next = result.remaining ? `剩余 ${fmt.count(result.remaining)} 个位置可继续`
        : result.complete ? '限定范围已查完' : '仍有跳过项，建议保留相关副本';
      PX.toast(`工程引用${result.paused ? '已暂停' : '补查结束'} · ${next}`, false, {
        label: '查看', onClick: () => PX.isCurrent('dups') ? workspace(refresh) : PX.go('dups', { top: true }) });
      return;
    }
    if (single && result.reports[keys[0]]) { showReport(result.reports[keys[0]], files[0], refresh); return; }
    const complete = Object.values(result.reports).filter((r) => r.complete).length;
    const gaps = Object.values(result.reports).filter((r) => r.finished && !r.complete).length;
    const message = [result.paused ? '已暂停' : result.remaining && result.added_steps === 0 ? '没有进展，已停止' : '',
      `本次新增查阅 ${fmt.count(result.added_files)} 个文件`, `限定范围查完 ${complete} 个位置`,
      gaps ? `${gaps} 个有跳过项` : '', result.remaining ? `${result.remaining} 个可继续` : '',
      result.shared_files ? `同批嵌套位置已复用 ${fmt.count(result.shared_files)} 次查阅` : '',
      result.skipped.length ? `${result.skipped.length} 个位置受保护或无法访问` : ''].filter(Boolean).join(' · ');
    workspace(refresh, message);
  }

  function workspace(refresh, message = '') {
    if (progressView) { progressView(); return; }
    const rows = PX.reviewLocations(PX.dupsResult()?.groups || []);
    const ready = rows.filter((r) => r.file && !unavailable.has(r.key) && ['start', 'restart'].includes(actionFor(r.key)));
    const restarts = ready.filter((r) => reports.has(r.key)).length;
    const finished = rows.filter((r) => reports.get(r.key)?.complete).length;
    const partial = rows.filter((r) => reports.get(r.key)?.finished && !reports.get(r.key).complete).length;
    const unavailableCount = rows.filter((r) => !r.file || unavailable.has(r.key)).length;
    const body = h('div.ref-workspace', message ? PX.notice(message) : null,
      h('p', `查重时有 ${fmt.count(rows.length)} 个位置未查完。`, finished ? `已补查完其中 ${fmt.count(finished)} 个位置。` : ''),
      h('div.ref-counts', PX.tag(`待补查 ${ready.length}`), session ? PX.tag(`可继续 ${session.remaining}`, 'info') : null,
        partial ? PX.tag(`有跳过项 ${partial}`, 'warn') : null,
        unavailableCount ? PX.tag(`无法补查 ${unavailableCount}`, 'warn') : null),
      restarts ? h('p.small.muted', `待补查里有 ${restarts} 个位置的续查进度已失效，重新补查会从头读取。`) : null,
      h('p.small.muted', '同一批里的嵌套工程会共享查阅结果，每个位置单独统计，文件数不宜相加。补查只在本机进行，不改动原方案。' + caution));
    const toolbar = body.appendChild(h('div.ref-actions'));
    const modal = PX.modal({ title: '工程引用补查', wide: true, body, actions: [{ label: '返回重复文件' }] });
    const launch = (files, resume = false, multiple = false) => { modal.close(); run(files, refresh, resume, multiple); };
    if (session) toolbar.appendChild(primary(resumeLabel(), () => launch(session.files, true)));
    if (ready.length && !session) {
      const series = ready.slice(0, 256).map((r) => r.file);
      const label = series.length > 64 ? '连续补查' : '补查';
      toolbar.appendChild(primary(`${label} ${series.length} 个位置`, () => launch(series, false, series.length > 1)));
    }
    if (ready.length > 64 || session && ready.length > 1) toolbar.appendChild(h('button.btn.small', { type: 'button',
      onclick: () => launch(ready.slice(0, 64).map((r) => r.file)) }, ready.length > 64 ? '补查下一批 64 个位置' : `补查 ${ready.length} 个位置`));
    const list = body.appendChild(h('div.ref-folders'));
    const draw = (choice) => {
      const shown = choice === 'all' ? rows : choice === 'ready' ? ready : rows.filter((r) => reports.has(r.key));
      PX.clear(list);
      if (rows.length > 1) list.appendChild(PX.seg([['all', '全部位置'], ['ready', '待补查'], ['done', '已有报告']], choice, draw));
      if (!shown.length) { list.appendChild(h('p.small.muted', '此分类暂无位置。')); return; }
      list.appendChild(PX.reviewList(shown, (r) => {
        const report = reports.get(r.key);
        const facts = report && summary(report);
        const note = report ? [`已查阅 ${fmt.count(report.searched)} 个文件`, `${fmt.count(facts.hits)} 份有同名线索`,
          report.complete ? '限定范围已查完' : PX.referenceGaps(facts)].filter(Boolean).join(' · ')
          : unavailable.has(r.key) ? '位置受保护、已排除或不可访问'
            : PX.referenceGaps({ issues: [...r.issues] }) || '覆盖不足';
        return h('div.row.dup-ref-result',
          h('div.cell-main', h('div.mono-path', PX.displayPath(r.root)),
            h('div.small.muted', `${fmt.count(r.files.length)} 份副本 · ${note}`)),
          report && r.file && actionFor(r.key) === 'restart' ? h('button.btn.small', { type: 'button',
            onclick: () => launch([r.file]) }, '重新补查') : null,
          report ? h('button.btn.small', { type: 'button', onclick: () => {
            modal.close(); showReport(report, r.file || r.files[0], refresh);
          } }, '查看报告')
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
    pending() { return !!session; },
    workspace,
    render(file, refresh) {
      if (!PX.canReviewRefs(file)) return PX.copyFacts(file);
      const report = reports.get(file.ref_key);
      const latest = report?.copies[file.path];
      const shown = latest && latest.count >= file.refs.count ? { ...file, refs: latest } : file;
      const facts = PX.copyFacts(shown);
      facts.push(h('button.btn.quiet.small.dup-ref-action', { type: 'button', title: PX.displayPath(file.place_root),
        onclick: () => latest ? showReport(report, file, refresh) : run([file], refresh),
        disabled: unavailable.has(file.ref_key) }, latest ? '查看补查结果' : unavailable.has(file.ref_key) ? '无法补查' : '补查这个位置'));
      return facts;
    },
  };
})();
