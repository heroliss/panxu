/* Local-only duplicate proposals. Nothing enters PX.sel until the preview is accepted. */
(function () {
  'use strict';
  const { h, fmt } = PX;
  const criteria = { oldest: '修改最早', newest: '修改最新', shortest: '路径最短' };
  const reasons = { partial: '未展开全部副本', large: '超过 48 份，需逐项核对', search: '只匹配部分副本',
    cross: '跨盘，可能是备份', chosen: '已有选择', manual: '独立普通文件不足两份',
    advice: '没有可勾选的 AI 建议', protected: '需单独判断或缺少修改时间' };
  const stamp = g => JSON.stringify([g.id, g.content_id, g.size, g.files.map(PX.copyContext)]);
  const touched = (g, selected) => g.files.some(f => selected.has(f.path));
  const filesToPick = row => row.pool.filter(f => f !== row.keeper);
  function scope(groups, limit, query, media) {
    const skipped = {}, complete = [];
    for (const g of groups) {
      let reason;
      if (g.files.length > limit(g)) reason = 'partial';
      else if (g.files.length > 48) reason = 'large';
      else if (g.files.some(f => !PX.matchesFilePath(f, query)
        || (media && PX.dupPreviews.describe({ files: [f], size: g.size }).kind !== media))) reason = 'search';
      if (reason) skipped[reason] = (skipped[reason] || 0) + 1;
      else complete.push(g);
    }
    return { complete, skipped, total: groups.length };
  }
  function plan(page, selected, mode, byAI = false) {
    const skipped = { ...page.skipped }, rows = [];
    let count = 0;
    for (const g of page.complete) {
      let reason;
      if (touched(g, selected)) reason = 'chosen';
      else if (PX.acrossDrives(g)) reason = 'cross';
      else if (g.files.filter(f => !PX.manualFile(f)).length < 2) reason = 'manual';
      else {
        const proposal = PX.copyProposal(g.files, mode, byAI);
        if (proposal) {
          rows.push({ g, enabled: true, ...proposal, original: proposal.keeper });
          count += proposal.pool.length - Number(!!proposal.keeper);
          continue;
        }
        reason = byAI ? 'advice' : 'protected';
      }
      skipped[reason] = (skipped[reason] || 0) + 1;
    }
    const skip = Object.entries(skipped).map(([key, n]) => reasons[key] + ' ' + n + ' 组').join(' · ');
    return { rows, count, mode, byAI, skip, total: page.total };
  }

  // Re-check every participating group first. Apply all choices together or none.
  function apply(draft, selected) {
    const receipt = new Map();
    for (const row of draft.rows) {
      if (!row.enabled) continue;
      const g = row.g;
      if (row.stamp !== stamp(g) || touched(g, selected)) return null;
      const fresh = PX.copyProposal(g.files, draft.mode, draft.byAI);
      if (!fresh || (fresh.keeper ? !fresh.pool.includes(row.keeper) : row.keeper !== null)) return null;
      const picks = fresh.pool.filter(f => f !== row.keeper);
      if (picks.length !== filesToPick(row).length || picks.some(f => !row.pool.includes(f))) return null;
      receipt.set(g, new Set(picks.map(f => f.path)));
    }
    if (!receipt.size) return null;
    for (const paths of receipt.values()) for (const path of paths) selected.add(path);
    return receipt;
  }
  // Edits explicitly detach the whole group, including an uncheck followed by a recheck.
  function undoable(receipt, selected) {
    const paths = [];
    for (const [group, picks] of receipt || []) {
      if (group.files.some(f => selected.has(f.path) !== picks.has(f.path))) receipt.delete(group);
      else paths.push(...picks);
    }
    return paths;
  }
  function explain(f, row, draft) {
    if (PX.manualFile(f)) return PX.fileRiskNote(f) || '需单独判断';
    if (f.ai?.verdict === 'keep') return 'AI 建议保留';
    if (f.ai?.verdict === 'careful') return 'AI 建议谨慎处理';
    if (!row.pool.includes(f)) return '没有明确的移走建议';
    if (f === row.keeper) {
      if (f !== row.original) return '你指定保留';
      return criteria[draft.mode] + (row.tie ? '，并列取第一份' : '');
    }
    return draft.byAI ? 'AI 建议移走' : '';
  }
  function preview(proposal, done) {
    // Cancelling a preview must also discard local opt-outs and keeper swaps.
    const draft = { ...proposal, rows: proposal.rows.map(row => ({ ...row })) };
    const summary = h('span.batch-total', { role: 'status' });
    let submit;
    function total() {
      let count = 0, size = 0, n = 0;
      for (const row of draft.rows) if (row.enabled) {
        n++;
        for (const f of filesToPick(row)) { count++; size += PX.copySize(f, row.g.size); }
      }
      summary.textContent = `${n} 组 · ${fmt.count(count)} 份 · 占用 ${fmt.bytes(size)}`;
      if (submit) submit.disabled = !count;
    }
    function group(row, index) {
      const { g } = row;
      row.stamp = stamp(g);
      const name = PX.displayPath(g.files[0].path).split(/[\\/]/).pop();
      const status = h('span.small.muted');
      const copies = h('div.batch-copies');
      const title = h('label.batch-head',
        h('input', { type: 'checkbox', checked: true, 'aria-label': `包含第 ${index + 1} 组 · ${name}`,
          onchange: e => { row.enabled = e.target.checked; render(); total(); } }),
        h('b', name), status);
      function render(focus) {
        const picks = filesToPick(row);
        status.textContent = row.enabled ? `保留 ${g.files.length - picks.length} 份 · 拟选 ${picks.length} 份` : '已跳过这组';
        copies.hidden = !row.enabled;
        PX.clear(copies);
        if (!row.enabled) return;
        let target;
        for (const f of g.files) {
          const path = PX.displayPath(f.path);
          const pick = picks.includes(f);
          const switcher = row.keeper && pick ? h('button.btn.small', { type: 'button',
            'aria-label': '改为保留 ' + path, onclick: () => { row.keeper = f; render(f); total(); } }, '改留这份') : null;
          const info = [explain(f, row, draft), '修改于 ' + fmt.datetime(f.mtime),
            draft.mode === 'shortest' ? `路径 ${path.length} 个字符` : '', '占用 ' + fmt.bytes(PX.copySize(f, g.size))];
          const el = h('div.batch-copy' + (pick ? '' : '.batch-keep'), { tabindex: -1 },
            h('b', pick ? '拟选' : '保留'),
            h('div', h('div.mono-path', path), h('div.small.muted', info.filter(Boolean).join(' · '))), switcher);
          if (f === focus) target = el;
          copies.appendChild(el);
        }
        target?.focus({ preventScroll: true });
      }
      render();
      return h('div.batch-group', title, copies);
    }
    const canSwap = draft.rows.some(row => row.keeper);
    const body = h('div.batch-review',
      h('div', `本页 ${draft.total} 组中有 ${draft.rows.length} 组可选。`, draft.byAI ? '只选 AI 建议移走的副本。' : '',
        canSwap ? `优先保留${criteria[draft.mode]}的普通文件。` : '每组已有需要保留的普通文件。'),
      h('div.small.muted', '取消组前的勾选可跳过整组。', canSwap ? '「改留这份」会把原先准备保留的文件换入拟选列表。'
        : '需要逐项判断的副本不会在这里勾选。'),
      draft.skip ? h('div.small.batch-skip', '已跳过 · ' + draft.skip) : null,
      draft.rows.map(group));
    PX.modal({ title: draft.byAI ? '预览 AI 建议的勾选' : '预览本页勾选', body, wide: true, onClose: ok => { if (ok) done(draft); },
      actions: [{ spacer: true, node: h('div', summary, h('div.small.muted', '只改变勾选，不移动文件')) },
        { label: '取消', value: false }, { label: '应用勾选', kind: 'primary', ref: el => { submit = el; total(); } }] });
  }

  PX.dupBatch = { scope, plan, preview, apply, undoable };
})();
