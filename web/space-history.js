/* Read-only, point-in-time comparisons. A stored directory name is never a command. */
(function () {
  'use strict';
  const { h, fmt } = PX;
  const value = n => (n > 0 ? '+' : n < 0 ? '−' : '') + fmt.bytes(Math.abs(n));
  const exact = n => fmt.count(n) + ' 字节';
  const sign = n => n > 0 ? 'up' : n < 0 ? 'down' : 'level';
  const moment = ts => fmt.datetime(ts) + ':' + String(new Date(ts * 1000).getSeconds()).padStart(2, '0');
  const rootName = row => PX.displayPath(row.root);
  const btn = (text, action, opts = {}) => h('button.btn.small', { type: 'button', onclick: action, ...opts }, text);
  const form = (label, options, selected, change, key) => {
    const control = h('select', { 'aria-label': label, dataset: { focus: key },
      onchange: e => change(e.target.value) },
    options.map(([id, text]) => h('option', { value: id, selected: id === selected }, text)));
    control.value = selected;
    return h('label.sh-pick', h('span.small.muted', label), control);
  };
  const title = info => info.remember ? '本机加密保存' : '仅本次运行';

  function manage(info, changed) {
    const change = async (mode) => {
      const clear = mode === 'clear';
      const on = mode === 'enable';
      if (!on && !await PX.confirm({ title: clear ? '清除全部空间变化记录？' : '关闭保存并清除全部空间变化记录？',
        body: h('div', h('p', '本次运行和本机保存的比较记录将被清除，无法撤销。扫描结果、操作记录和你的文件会保留。'),
          h('p.muted', clear && info.remember ? '下次扫描将重新开始保存。' : '下次扫描将从一条新记录开始。')),
        ok: clear ? '清除记录' : '关闭并清除', okKind: 'destructive' })) return false;
      const next = await PX.api.call(clear ? 'space_history_clear' : 'space_history_configure', clear ? {} : { remember: on });
      if (PX.state.init?.settings) PX.state.init.settings.remember_space = next.remember;
      changed(next);
      PX.toast(next.warning || (clear ? '空间变化记录已清除' : on ? '已开启本机加密保存' : '已关闭保存并清除记录'), !!next.warning);
    };
    const actions = [{ label: '返回' }];
    if (info.frames || info.bytes || info.warning) actions.push({ label: '清除记录…', onClick: () => change('clear') });
    if (info.allow_disk) actions.push(info.remember
      ? { label: '关闭保存…', onClick: () => change('disable') }
      : { label: '开启本机加密保存', kind: 'primary', onClick: () => change('enable') });
    PX.modal({ title: '管理空间变化记录', actions, body: h('div.sh-manage',
      h('div.sh-state', PX.icon(info.remember ? 'lock' : 'history'), h('div', h('b', title(info)),
        h('div.small.muted', `共 ${fmt.count(info.frames)} 条 · 已保存 ${fmt.count(info.stored)} 条 · 本机占用 ${fmt.bytes(info.bytes)}`))),
      info.warning ? PX.notice(info.warning, 'warn') : null,
      h('p', '完成空间分析或含空间分析的体检时记录一次。默认只在本次运行中比较，退出后丢弃。不会后台扫描。'),
      h('p', '开启后，用当前 Windows 账户加密保存本次及后续扫描的固定磁盘记录。包括目录相对名称、占用、文件数、读取范围、时间和整盘可用空间。不会保存单个文件名或文件内容，也不会发给 AI。'),
      h('div.small.muted', `只在相同位置、磁盘、权限和排除范围内比较。保留 ${info.days} 天内每个范围最近 ${info.per_scope} 次，合计最多 ${info.total} 条、${fmt.bytes(info.max_bytes)}。超出限制时优先留存新记录。`),
      !info.allow_disk ? h('p.small.muted', '当前环境仅支持本次运行，跨次保存需要使用自己的 Windows 账户。') : null) });
  }

  function settings() {
    const host = h('div.sh-settings', h('span.small.muted', '正在读取空间记录…'));
    const update = info => {
      PX.clear(host).appendChild(h('div.sh-status', h('span', title(info)),
        h('span.small.muted', `${info.frames} 条 · 已保存 ${fmt.bytes(info.bytes)}`),
        btn('管理记录', () => manage(info, update))));
      if (info.warning) host.appendChild(h('div.small.caution-text', info.warning));
    };
    const load = () => PX.api.call('space_history').then(update).catch(() => {
      PX.clear(host).appendChild(btn('重新读取记录', load));
    });
    load();
    return host;
  }

  function chart(series, selected, choose) {
    const sizes = series.map(v => v.size), low = Math.min(...sizes), high = Math.max(...sizes);
    const points = sizes.map((v, i) => [i * 100 / (sizes.length - 1), high === low ? 50 : 90 - (v - low) * 80 / (high - low)]);
    const svg = (tag, props) => {
      const el = document.createElementNS('http://www.w3.org/2000/svg', tag);
      for (const [k, v] of Object.entries(props)) el.setAttribute(k, v);
      return el;
    };
    const graph = svg('svg', { viewBox: '0 0 100 100', preserveAspectRatio: 'none', 'aria-hidden': 'true' });
    const trace = points.map(([x, y]) => x + ',' + y).join(' ');
    graph.appendChild(svg('polygon', { points: '0,100 ' + trace + ' 100,100', fill: 'currentColor', opacity: '.09' }));
    graph.appendChild(svg('polyline', { points: trace, fill: 'none', stroke: 'currentColor', 'stroke-width': '2',
      'stroke-linejoin': 'round', 'vector-effect': 'non-scaling-stroke' }));
    const caption = h('span.small.muted.sh-chart-hint');
    const reset = () => {
      caption.textContent = series.length > 2 ? `${series.length} 次扫描 · 点击空心圆切换对比时间` : '空心圆为上次，实心圆为本次';
    };
    reset();
    const canvas = h('div.sh-canvas', graph, points.map(([x, y], i) => {
      const frame = series[i], latest = i === series.length - 1, active = frame.id === selected;
      const tip = moment(frame.at) + ' · ' + fmt.bytes(frame.size, 2);
      const hover = () => { caption.textContent = tip; };
      return h('button.sh-dot' + (latest ? '.latest' : active ? '.selected' : ''), {
        type: 'button', title: tip, 'aria-label': (latest ? '本次 ' : '对比 ') + tip, 'aria-pressed': String(active),
        'aria-disabled': String(latest || active), dataset: { focus: 'point-' + frame.id },
        style: { left: x + '%', top: y + '%' }, onmouseenter: hover, onfocus: hover, onmouseleave: reset, onblur: reset,
        onclick: () => { if (!latest && !active) choose(frame.id, 'point-' + frame.id); } });
    }));
    return h('div.sh-chart', { role: 'group', 'aria-label': '扫描占用趋势，横轴按扫描次序排列' },
      h('div.sh-axis', h('span', '占用走势'), h('span.num', low === high ? fmt.bytes(low) : fmt.bytes(low, 2) + ' – ' + fmt.bytes(high, 2))),
      canvas, caption);
  }

  function totals(scope, data, choose) {
    const prev = data.previous, free = data.free_delta;
    return h('div.sh-board',
      h('div.sh-total', h('div.small.muted', '已统计占用变化'),
        h('b.num.sh-metric.' + sign(data.delta), { title: exact(data.delta) }, value(data.delta)),
        h('div.sh-pair.num', { title: exact(prev.size) + ' → ' + exact(scope.size) },
          fmt.bytes(prev.size, 2), PX.icon('arrow'), fmt.bytes(scope.size, 2))),
      chart(data.trend, prev.id, choose),
      h('div.sh-free', h('div.small.muted', free == null ? '本次文件数' : '整盘可用空间变化'),
        h('b.num', { title: free == null ? '' : exact(free) }, free == null ? fmt.count(scope.files) : value(free)),
        h('div.small.muted', free == null ? '文件夹单独统计' : '当前可用 ' + fmt.bytes(scope.free, 2))));
  }

  function explanation(scope, data) {
    const unknown = data.unknown, limited = scope.limited || data.previous.limited;
    const gap = unknown.after - unknown.before;
    const totals = `可比部分增加 ${fmt.bytes(data.increase)}，减少 ${fmt.bytes(data.decrease)}`;
    const note = unknown.areas ? (gap ? ' · 未归因 ' + value(gap) : ' · 有未完整读取的位置') : '';
    return h('details.sh-explain', h('summary', totals + note + ' · 统计说明'),
      h('div.small.muted',
        h('p', '每个位置只计一次。「本层文件」只算直接放在这里的文件。目录按位置比较，移动或改名可能同时出现增加和减少。'),
        limited ? h('p', '优先展示占用较大的目录。两次记录展开深度不同的部分合并到「本层及其余」，可以针对该目录单独扫描两次查看细节。') : null,
        unknown.areas ? h('p', '权限、链接、云端占位或排除项会限制读取。涉及这些位置的差额未纳入下方排行，已统计占用仍包含读到的部分。') : null,
        h('p', '文件占用按扫描时可见的路径统计，硬链接可能重复。同盘移入回收站仍占空间，系统文件和其他程序写入也会影响整盘可用空间。增加的占用不一定能清理。')));
  }

  const kinds = { own: '本层文件', rest: '本层及其余', appeared: '本次出现', absent: '本次未见' };
  function changeRow(row, largest, open) {
    const name = PX.displayPath(row.path);
    const bin = /^[a-z]:[\\/]\$Recycle\.Bin[\\/]?$/i.test(name);
    const label = bin ? '回收站' : name.split(/[\\/]/).filter(Boolean).pop() || name;
    const target = row.kind === 'absent' ? '查看上级' : '查看目录';
    const amount = value(row.delta);
    return h('button.sh-row.' + sign(row.delta), { type: 'button', title: name + '\n' + exact(row.before) + ' → ' + exact(row.after),
      'aria-label': `${bin ? '回收站，' : ''}${name}，${kinds[row.kind]}，${amount}，${target}`, onclick: () => open(row.node_id) },
    h('span.sh-folder', PX.icon(bin ? 'trash' : 'folder')),
    h('span.sh-name', h('span.sh-label', h('b', label), h('span.sh-kind', kinds[row.kind])),
      h('span.small.muted.sh-path', name)),
    h('span.sh-count', h('b.num', amount), h('span.num.muted', fmt.bytes(row.before) + ' → ' + fmt.bytes(row.after))),
    h('span.sh-bar', { 'aria-hidden': 'true' }, h('i', { style: { width: Math.max(1, Math.abs(row.delta) * 100 / largest) + '%' } })),
    h('span.sh-jump', target, PX.icon('chev')));
  }

  function list(data, direction, update, open) {
    const tabs = [['all', '全部'], ['up', '增加'], ['down', '减少']];
    const total = data.counts[direction];
    const paging = total > data.limit;
    const count = fmt.count(total);
    return h('div.sh-breakdown', h('div.sh-list-head', h('h2', '变化明细'),
      h('div.seg', { role: 'group', 'aria-label': '变化方向' }, tabs.map(([id, name]) =>
        h('button' + (direction === id ? '.on' : ''), { type: 'button', 'aria-pressed': String(id === direction),
          dataset: { focus: 'filter-' + id }, onclick: () => update(id, 0, 'filter-' + id) }, name + ' ' + fmt.count(data.counts[id])))),
      h('span.sh-spacer'), paging ? h('div.sh-pages',
        btn('上一页', () => update(direction, Math.max(0, data.offset - data.limit), 'prev'), {
          disabled: !data.offset, dataset: { focus: 'prev' } }),
        h('span.small.muted', `${data.offset + 1}–${data.offset + data.items.length} / ${count}`),
        btn('下一页', () => update(direction, data.offset + data.limit, 'next'), {
          disabled: data.offset + data.limit >= total, dataset: { focus: 'next' } }))
        : h('span.small.muted', '按变化量排序')),
    data.items.length ? h('div.sh-rows', data.items.map(row => changeRow(row, data.largest, open)))
      : h('div.sh-no-rows', data.counts.all ? '这个方向没有可显示的变化。'
        : data.unknown.areas ? '可比范围内没有占用变化。未完整读取的位置无法判断。' : '两次扫描中可比目录的占用相同。'));
  }

  // Keep only the active range and page. A later scan invalidates all navigation IDs.
  let view = {}, generation = 0;
  function mount(host, result, actions) {
    const info = result.history;
    const section = host.appendChild(h('section.space-history', { 'aria-label': '占用变化' }));
    if (!info) {
      section.appendChild(PX.notice('本次未取得占用记录，请重新扫描要比较的磁盘或文件夹。', 'info'));
      return;
    }
    const scopes = info.scopes;
    if (!scopes.some(row => row.id === view.token)) {
      const scope = scopes.find(row => row.prior) || scopes[0];
      view = { token: scope?.id, baseline: null, direction: 'all', offset: 0 };
    }
    const scope = scopes.find(row => row.id === view.token);
    const current = ++generation;
    const alive = () => generation === current && section.isConnected && actions.active();
    const pick = next => {
      if (!alive()) return;
      view = { token: next, baseline: null, direction: 'all', offset: 0 };
      actions.redraw();
    };
    const manageHere = () => manage(info, next => {
      if (alive()) {
        result.history = next;
        actions.redraw();
      }
    });
    const rescan = () => { if (alive() && scope) actions.scan(scope.root); };
    const options = scopes.map(row => [row.id, rootName(row) + (row.prior ? '' : ' · 首次')]);
    const head = section.appendChild(h('div.sh-head',
      scopes.length > 1 ? form('范围', options, view.token, pick, 'scope')
        : scope ? h('div.sh-focus', PX.icon('drive'), h('b.mono-path', { title: rootName(scope) }, rootName(scope))) : null,
      h('span.sh-spacer'),
      btn([PX.icon(info.remember ? 'lock' : 'history'), title(info), ' · 管理'], manageHere, { class: 'quiet' }),
      scope && scope.prior ? btn([PX.icon('refresh'), '重扫此位置'], rescan) : null));
    if (result.stats.denied) section.appendChild(h('div.sh-issues',
      h('span.small.muted', `本次扫描有 ${fmt.count(result.stats.denied)} 处未读完，相关差额会单独列出。`),
      btn('查看未读位置', e => { if (alive()) PX.spaceChart.showIssues(result, e.currentTarget); }, { class: 'quiet' })));
    if (info.warning) section.appendChild(PX.notice(info.warning, 'warn'));
    if (!scope) {
      const available = (result.stats.roots || []).filter(Boolean);
      const target = result.root.path || (available.length === 1 ? available[0] : '');
      section.appendChild(h('div.sh-start', PX.icon('history'), h('div',
        h('b', info.stale ? '重新扫描，取得最新的占用记录' : '本次没有可比较的范围'),
        h('p.muted', info.stale ? '记录已清除或扫描结果已更新。选择要比较的磁盘或文件夹，完成扫描后查看。'
          : '无法核实磁盘或文件夹的身份，或根目录未能读取。请选择本机可读的位置重新扫描。')),
      target ? btn('重新扫描', () => actions.scan(target)) : null));
      return;
    }
    if (info.skipped) section.appendChild(h('div.small.muted.sh-tip', `另有 ${info.skipped} 个位置未能完整记录，已跳过。`));
    if (info.remember && !scope.fixed) section.appendChild(h('div.small.muted.sh-tip', '此位置不在固定磁盘上，仅在本次运行中比较。'));
    if (!scope.prior) {
      section.appendChild(h('div.sh-start', PX.icon('history'), h('div', h('b', '已记下第一次扫描'),
        h('p', h('span.num', fmt.bytes(scope.size, 2)), ' · ' + fmt.count(scope.files) + ' 个文件 · ' + moment(scope.at)),
        scope.different ? h('p.small.muted', '磁盘、目录身份、权限或排除项与之前不同，已分开记录。') : null,
        h('p.muted', '下次扫描相同位置，就能看到哪些目录变大或变小。'
          + (scope.saved ? '关闭程序后仍可比较。' : '退出程序后不保留这条记录。'))),
      btn([PX.icon('refresh'), '再次扫描并比较'], rescan, { class: 'primary' })));
      if (!info.remember && info.allow_disk) section.appendChild(h('div.sh-wish', PX.icon('lock'),
        '想看看几天后的变化？', btn('设置本机保存', manageHere, { class: 'quiet' })));
      return;
    }

    const timeSlot = h('div.sh-time');
    head.insertBefore(timeSlot, head.querySelector('.sh-spacer'));
    const content = section.appendChild(h('div.sh-content', { 'aria-live': 'polite' }, h('div.small.muted', '正在对比两次扫描…')));
    let serial = 0;
    async function refresh(next, focusKey) {
      if (!alive()) return;
      const ticket = ++serial;
      const request = { ...view, ...next };
      content.setAttribute('aria-busy', 'true');
      try {
        const data = await PX.api.call('space_history_detail', request);
        if (!alive() || ticket !== serial || data.id !== request.token) return;
        view = { ...request, baseline: data.previous.id };
        const choose = (id, key) => refresh({ baseline: id, offset: 0 }, key || 'baseline');
        const ranges = data.trend.slice(0, -1).reverse().map((row, i) => [row.id, (i ? '' : '上次 · ') + moment(row.at)]);
        PX.clear(timeSlot).appendChild(ranges.length === 1 ? h('span.small.muted', '对比上次 ' + moment(data.previous.at))
          : form('对比', ranges, view.baseline, choose, 'baseline'));
        const open = node => { if (alive() && ticket === serial) actions.open(node, scope.id); };
        const filter = (direction, offset, key) => refresh({ direction, offset }, key);
        PX.clear(content).appendChild(h('div',
          h('div.small.muted.sh-at', '本次 ' + moment(scope.at) + ' · ' + fmt.count(scope.files) + ' 个文件'),
          totals(scope, data, choose), explanation(scope, data), list(data, view.direction, filter, open)));
        if (focusKey) {
          const target = section.querySelector('[data-focus="' + focusKey + '"]');
          (target && !target.disabled ? target : section.querySelector('.sh-list-head .on'))?.focus({ preventScroll: true });
        }
      } catch (error) {
        if (!alive() || ticket !== serial) return;
        PX.clear(content).appendChild(PX.notice(error.message || '未能比较这两次扫描。', 'warn',
          btn('刷新记录', actions.reload)));
      } finally {
        if (ticket === serial) content.removeAttribute('aria-busy');
      }
    }
    refresh();
  }

  PX.spaceHistory = { mount, settings, value };
})();
