/* A requested, local second look at one project's reference evidence.
   Keep this separate from the check-up, its choices and any earlier model advice. */
(function () {
  'use strict';
  const { h, fmt } = PX;
  const reports = new Map();
  const heading = (root) => h('div.mono-path.dup-ref-root', PX.displayPath(root));
  const caution = '文件名相同不能证明引用的就是这一份。未找到同名引用也不能排除动态加载。';

  function showReport(report, file) {
    const rows = Object.entries(report.copies);
    const hits = rows.filter(([, refs]) => refs.count).length;
    const issues = [...new Set(rows.flatMap(([, refs]) => refs.issues || []))];
    rows.sort(([a, x], [b, y]) => Number(b === file.path) - Number(a === file.path) || y.count - x.count);
    const body = h('div', heading(report.root),
      h('p', `查阅 ${fmt.count(report.searched)} 个代码、文本和设置文件，读取 ${fmt.bytes(report.bytes)}。核对 ${fmt.count(rows.length)} 份副本，其中 ${fmt.count(hits)} 份找到同名引用。`),
      report.complete ? null : PX.notice('仍有未查完的部分。' + PX.referenceGaps({ issues }) + '。建议保留相关副本。', 'warn'),
      PX.reviewList(rows, ([path, refs]) => h('div.row.dup-ref-result', h('div.cell-main',
        h('div.mono-path', PX.displayPath(path)),
        h('div.small' + (refs.count ? '.caution-text' : '.muted'), refs.count
          ? `有 ${fmt.count(refs.count)} 个文件提到此名称，建议保留` : '本次查阅的文件里未找到同名引用'),
        (refs.found || []).map((name) => h('div.small.mono-path.muted', name))))),
      h('p.small.muted', caution + ' 结果仅供本页核对，重新查找或续查后清除。原方案与勾选不变。'));
    PX.modal({ title: '工程引用补查结果', wide: true, body, actions: [{ label: '返回重复文件' }] });
  }

  async function review(file, refresh) {
    if (PX.workBlocked()) return;
    const previous = reports.get(file.ref_key);
    if (previous?.copies[file.path]) { showReport(previous, file); return; }
    const ok = await PX.confirm({ title: '只补查这个位置的引用', ok: '开始补查',
      body: h('div', heading(file.place_root),
        h('p', '在这个目录的代码、文本和设置中，重新搜索引用未查完的副本名称。只在本机读取，不调用 AI，不删除或勾选文件。'),
        h('p.small.muted', '本次最多查阅 2 万个文件、200 MB，约 45 秒后停止。跳过超过 2 MB 的单个文件和排除位置。'),
        h('p.small.muted', caution)) });
    if (!ok || !PX.isCurrent('dups') || PX.workBlocked()) return;
    let id, stopping = false;
    const status = h('p.small.muted', { role: 'status' }, '正在查找支持的文件…');
    const dialog = PX.modal({ title: '正在补查工程引用', locked: true,
      body: h('div', heading(file.place_root), PX.progressBar(null, 'dup-ref-check'), status),
      actions: [{ label: '停止补查', onClick: async (button) => {
        stopping = true;
        if (id) await PX.api.cancel(id);
        button.disabled = true;
        button.textContent = '正在停止…';
        return false;
      } }] });
    let report;
    try {
      report = await PX.api.run('dup_references', { ref_key: file.ref_key }, (p) => {
        status.textContent = `已查阅 ${fmt.count(p.searched || 0)} 个文件`;
      }, (job) => { id = job; if (stopping) PX.api.cancel(job).catch(PX.fail); });
    } catch (e) {
      if (e.cancelled) PX.toast('已停止补查，原结果未改变。');
      else PX.fail(e);
    } finally { dialog.close(); }
    if (!report) return;
    reports.set(file.ref_key, report);
    if (PX.isCurrent('dups')) {
      refresh();
      showReport(report, file);
    }
  }

  PX.dupReferences = {
    clear() { reports.clear(); },
    count() { return reports.size; },
    render(file, refresh) {
      if (!PX.canReviewRefs(file)) return PX.copyFacts(file);
      const latest = reports.get(file.ref_key)?.copies[file.path];
      // Preserve earlier positive evidence even when a later search doesn't find it.
      const shown = latest && latest.count >= file.refs.count ? { ...file, refs: latest } : file;
      const facts = PX.copyFacts(shown);
      facts.push(h('button.btn.quiet.small.dup-ref-action', { type: 'button', title: PX.displayPath(file.place_root),
        onclick: () => review(file, refresh) }, latest ? '查看补查结果' : '补查这个位置'));
      return facts;
    },
  };
})();
