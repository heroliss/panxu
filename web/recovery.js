/* On-demand bin check. The Windows shell owns every real restore. */
(function () {
  'use strict';
  const { h, fmt } = PX;
  const states = {
    found: ['已匹配', 'good', '原路径、删除时间与记录相符'],
    missing: ['未匹配', '', '可能已经还原、清空，或回收站记录不可读'],
    ambiguous: ['多条匹配', 'warn', '请在回收站核对原位置和删除时间'],
    unavailable: ['无法核对', 'warn', '请确认磁盘已连接，并在原账户的回收站核对'],
    limited: ['未查完', 'warn', '回收站内容较多，请手动查找'],
    split: ['分项移入', '', '请按原文件夹和时间查找里面的项目'],
    manual: ['需手动核对', '', '记录不完整，请按原位置查找'],
    permanent: ['已永久删除', 'bad', '不能从回收站还原'],
  };
  const bucket = (row) => ['found', 'permanent'].includes(row.status) ? row.status : 'review';
  const available = (entry) => entry.kind === 'recycle' && entry.state !== 'running' &&
    (entry.item_count || entry.items?.length || 0) > (entry.details?.permanent_count || entry.details?.permanent?.length || 0);
  const canUndo = (entry) => !!(entry.revert && !entry.state && !entry.undo_blocked && !entry.followup?.reverted);
  const timestamp = (time) => time ? fmt.datetime(time) + ':' + String(new Date(time * 1000).getSeconds()).padStart(2, '0') : '—';
  const bin = () => PX.state.init.sandbox ? PX.sandbox.showBin()
    : PX.api.call('open_system_page', { page: 'recyclebin' }).catch(PX.fail);

  function undoNote(entry) {
    const edit = entry.revert;
    if (edit.action === 'startup') return edit.enabled ? '恢复为开机启动。下次登录时该程序可以自动运行。'
      : '恢复为禁止开机启动。已经运行的程序不受影响。';
    if (edit.action === 'service') {
      const target = PX.state.init.start_types?.[edit.start_type] || edit.start_type;
      return `将启动类型改回「${target}」。本次只改启动类型，不启动或停止服务。`;
    }
    if (edit.action === 'hibernate') return edit.enabled ? '重新开启休眠，系统盘将重新分配休眠文件。'
      : '关闭休眠并删除休眠文件，快速启动也会关闭。';
    return '恢复修改前的设置。';
  }

  function open(id, query = '') {
    const demo = !!PX.state.init.sandbox;
    const body = h('div.recovery');
    let report, kind = '', closed = false, busy = false, refresh;
    const search = PX.makeSearch('在本次记录中查找', () => draw());
    search.query = query;
    const restored = new Set();

    async function restore(row, btn) {
      if (busy || !demo || !row.sandbox_id || row.status !== 'found') return;
      const ok = await PX.confirm({ title: '还原演练文件', ok: '还原到原位置', body: h('div',
        h('p.mono-path', PX.displayPath(row.path)), '只影响演练目录。同名文件已存在时会停止。') });
      if (!ok || closed || !btn.isConnected) return;
      btn.disabled = true;
      try {
        await PX.api.call('sandbox_restore', { item_id: row.sandbox_id });
        restored.add(row.path);
        PX.sandbox.refresh();
        PX.toast('已还原到演练目录，重新扫描可更新分析结果');
        await load();
      } catch (e) { PX.fail(e); btn.disabled = false; }
    }

    function item(row) {
      const done = restored.has(row.path) && row.status === 'missing';
      const [name, tone, hint] = done ? ['已在演练中还原', 'good', '已还原到原位置'] : states[row.status] || states.manual;
      const path = PX.displayPath(row.path);
      const file = path.split(/[\\/]/).pop() || path;
      return h('div.row.recovery-item',
        h('div.confirm-item', h('div.recovery-name', PX.tag(name, tone), h('b.mono-path', file)),
          h('div.mono-path.muted.small', path),
          h('div.small.muted', row.deleted_at ? '删除时间 ' + timestamp(row.deleted_at) : hint,
            row.uncertain && !done ? ' · 清理时未确认去向' : '')),
        h('div.recovery-actions',
          h('button.btn.small', { type: 'button', onclick: () => PX.copyText(file, '已复制名称，可到回收站搜索') }, '复制名称'),
          PX.copyPathButton(row.path, null, 'button.btn.small'),
          demo && row.sandbox_id && row.status === 'found' ? h('button.btn.small.primary',
            { type: 'button', onclick: (e) => restore(row, e.currentTarget) }, '还原演练文件') : null));
    }

    function draw() {
      if (!report || closed) return;
      const pos = search.captureFocus();
      const rows = report.items;
      const counts = { found: 0, review: 0, permanent: 0 };
      for (const row of rows) counts[bucket(row)]++;
      if (kind && !counts[kind]) kind = '';
      const q = search.query.trim().toLowerCase();
      const shown = rows.filter((r) => (!kind || bucket(r) === kind) &&
        (!q || PX.displayPath(r.path).toLowerCase().includes(q)));
      const tabs = [['', '全部', rows.length], ['found', '已匹配', counts.found],
        ['review', '需核对', counts.review], ['permanent', '永久删除', counts.permanent]];
      const controls = h('div.chips', { role: 'group', 'aria-label': '按回收站核对结果筛选' });
      for (const [value, label, n] of tabs) {
        if (value && !n) continue;
        controls.appendChild(h('button.chip' + (kind === value ? '.on' : ''), { type: 'button', 'aria-pressed': String(kind === value),
          onclick: () => { kind = value; draw(); body.querySelector('[aria-pressed=true]')?.focus({ preventScroll: true }); } },
        label + ' ' + fmt.count(n)));
      }
      PX.clear(body);
      body.appendChild(h('div.recovery-head', h('b', '操作于 ' + timestamp(report.time)),
        h('span.muted.small', '核对于 ' + timestamp(report.checked_at))));
      body.appendChild(h('div.recovery-help', demo ? '演练数据只在模拟目录中还原。遇到同名项目会保留原文件。'
        : '复制名称，在回收站搜索。确认原位置和删除时间后，右键选「还原」。同名冲突时请先取消，避免覆盖。',
      h('div.small', demo ? '已匹配表示在演练回收站找到了对应记录。' : '匹配依据是原路径与删除时间。未匹配可能是已经还原或记录不可读，请暂勿清空回收站。')));
      if (report.state === 'interrupted') body.appendChild(PX.notice('处理曾中断。下方是原计划，不能确定每项是否已移走。', 'warn'));
      if (report.total > rows.length) body.appendChild(h('p.small.muted',
        `当次共 ${fmt.count(report.total)} 项，只能核对日志保留的 ${fmt.count(rows.length)} 项。`));
      body.appendChild(h('div.recovery-tools', controls, search.box()));
      body.appendChild(h('div.recovery-count.small.muted', { role: 'status' },
        q || kind ? `筛选结果共 ${fmt.count(shown.length)} 项` : demo ? '仅核对演练回收站'
          : '仅核对当前账户、本机固定磁盘的回收站'));
      body.appendChild(shown.length ? PX.reviewList(shown, item, 30) : h('div.empty', '没有匹配项，请换个名称或筛选条件。'));
      search.restoreFocus(pos);
    }

    async function load() {
      if (closed || busy) return;
      refresh.disabled = busy = true;
      report = null;
      PX.clear(body);
      body.appendChild(h('div', { role: 'status' }, '正在核对本次操作的回收站记录…', PX.progressBar(null)));
      try {
        const result = await PX.api.call('recovery', { entry_id: id });
        if (closed) return;
        if (!result || result.id !== id) throw new Error('操作记录已变化，请重新核对');
        report = result;
        draw();
      } catch (e) {
        if (!closed) PX.clear(body).appendChild(PX.notice(e.message || '核对未完成，请手动查看回收站。', 'warn'));
      } finally { refresh.disabled = busy = false; }
    }

    PX.modal({ title: '找回这批文件', wide: true, body, onClose: () => { closed = true; }, actions: [
      { label: '关闭' }, { spacer: true },
      { label: '重新核对', ref: (btn) => { refresh = btn; }, onClick: () => { load(); return false; } },
      { label: demo ? '演练回收站' : '打开回收站', kind: 'primary', onClick: () => { bin(); return false; } },
    ] });
    load();
  }
  function choose(result) {
    const entries = result.entries || [];
    if (result.entry_id || entries.length === 1) return open(result.entry_id || entries[0].id);
    const body = PX.reviewList(entries, (entry) => h('div.row', h('div.confirm-item',
      h('div.mono-path', entry.name), h('div.muted.small', `${fmt.count(entry.count)} 项`)),
    h('button.btn.small', { type: 'button', onclick: () => open(entry.id) }, '核对这批')));
    PX.modal({ title: '选择要核对的批次', body, actions: [{ label: '关闭' }] });
  }
  PX.recovery = { open, bin, choose, available, canUndo, bucket, undoNote };
})();
