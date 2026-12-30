/* The chart explains one scan snapshot. No chart action changes PX.sel. */
(function () {
  'use strict';
  const { h, fmt } = PX;
  function percent(bytes, total) {
    if (!(total > 0) || bytes < 0 || bytes > total) return '';
    if (!bytes) return '0%';
    if (bytes === total) return '100%';
    const share = Math.round(bytes / total * 1000);
    return share ? (share < 1000 ? share / 10 + '%' : '>99.9%') : '<0.1%';
  }

  // The smallest rectangles are impossible to label or hit. Keep their total
  // accurate, and make their complete list available from a single tile.
  function compact(items, total, limit) {
    const visible = [];
    let count = 0, size = 0;
    for (const it of items) {
      if (!(it.size > 0)) continue;
      if (it.kind === 'folded' || (it.id != null && visible.length &&
          (visible.length >= limit || it.size < total * .016))) {
        size += it.size;
        count += it.count || 1;
      } else visible.push(it);
    }
    if (size) visible.push({ kind: 'folded', id: null, size, count, name: '其余文件夹' });
    return visible.sort((a, b) => b.size - a.size);
  }
  // In a directory with thousands of similarly sized children a single
  // "rest" tile can occupy the whole canvas. Partition those children by
  // consecutive size ranks. Ranges refer to the scan's descending order.
  function partition(top, folders, total) {
    const rest = top.find((it) => it.kind === 'folded');
    if (!rest || rest.size < total * .48 || rest.count < 20) return top;
    const first = top.filter((it) => it.id != null);
    const offset = first.length === 1 && first[0].size < total * .016 ? 0 : first.length;
    const groups = top.filter((it) => it.kind === 'direct' || (offset && it.id != null));
    const end = first.length + rest.count;
    const step = Math.ceil((end - offset) / 6);
    if (end > folders.length) return top;
    for (let start = offset; start < end; start += step) {
      const stop = Math.min(start + step, end);
      let size = 0;
      for (let i = start; i < stop; i++) size += folders[i].size;
      groups.push({ kind: 'range', start, stop, id: null, size, count: stop - start, name: `第 ${start + 1}–${stop} 名`,
        shade: Math.round((start - offset) / step) });
    }
    return groups.sort((a, b) => b.size - a.size);
  }
  function tone(it) {
    if (it.kind === 'range') return `color-mix(in srgb, var(--cobalt) ${92 - it.shade * 15}%, var(--c-unknown))`;
    if (it.kind === 'direct') return 'var(--space-files)';
    if (it.kind === 'folded') return 'var(--space-rest)';
    return PX.kindColor(it.kind);
  }
  const label = (it) => PX.displayPath(it.name) + (it.id == null && it.kind !== 'range' ? ' · ' + fmt.count(it.count) : '');

  function breakdown(it, siblings, data, focus) {
    const direct = it.kind === 'direct';
    const shown = new Set(siblings.map((c) => c.id));
    const items = direct ? [...data.files].sort((a, b) => b.size - a.size)
      : it.kind === 'range' ? data.children.slice(it.start, it.stop)
        : data.children.filter((r) => r.size > 0 && !shown.has(r.id));
    const live = Math.round(data.files.reduce((sum, f) => sum + f.size, data.more_bytes || 0));
    const total = data.files.length + (data.more_files || 0);
    const note = !direct ? '文件夹按占用从大到小排列。点「定位」可跳到对应列表行。'
      : '仅包括直接放在当前目录下的文件，不含子文件夹。' +
        (data.read_issue ? '打开目录时没有读全，只列出当时能看到的部分。'
          : live !== Math.round(it.size) || total !== it.count
            ? `打开目录时读到 ${fmt.count(total)} 个文件，占用${PX.changeText(live - Math.round(it.size))}。可重新扫描更新空间图。` : '') +
        (data.more_files ? `下方列出最大的 ${fmt.count(items.length)} 个，另有 ${fmt.count(data.more_files)} 个，占 ${fmt.bytes(data.more_bytes)}。` : '');
    const body = h('div', h('div.summary', `扫描时占用 ${fmt.bytes(it.size)} · ${fmt.count(it.count)} 个${direct ? '文件' : '文件夹'}`),
      h('div.muted.small.mono-path', PX.displayPath(data.node.path || data.node.name)), h('p', note),
      items.length ? PX.reviewList(items, (r) => h('div.row', h('div.confirm-item',
        h('div.mono-path', PX.displayPath(r.name)),
        h('div.small.muted', PX.sizeDifference(r) || fmt.bytes(r.size), r.blocked ? ' · ' + r.blocked : '')),
      h('button.btn.small', { type: 'button', onclick: () => { popup.close(); focus(r, true); } }, '定位'))) : null);
    const popup = PX.modal({ title: it.name, body, actions: [{ label: '关闭' }] });
  }

  function create({ data, map, rows, mode, setMode, focus, open, selected }) {
    const area = h('div.treemap', { id: 'treemap', role: 'group' });
    const legend = h('div.legend');
    const cells = new Map();
    const head = h('div.space-chart-head');
    const panel = h('section.space-chart', { 'aria-label': '当前层级的空间构成' }, head, area, legend);
    if (!map?.size || !map.children?.length) {
      area.appendChild(h('div.empty', !map ? '此位置暂时无法读取' : '本层没有已统计到的磁盘占用'));
      return { panel };
    }

    const all = map.children.filter((it) => it.size > 0);
    let active = selected;
    let rankedMap;
    const total = h('b', { title: '基于本次扫描已读到的内容，按实际磁盘占用计算。文件列表会在进入目录时重新读取。' },
      '已统计 ', fmt.bytes(map.size));
    const controls = [['map', '占用图'], ['rank', '大小排行']].map(([id, name]) =>
      h('button', { type: 'button', value: id, class: id === mode ? 'on' : '', 'aria-pressed': String(id === mode),
        onclick: () => {
          if (mode === id) return;
          mode = id;
          setMode(id);
          for (const btn of controls) {
            const on = btn.value === id;
            btn.classList.toggle('on', on);
            btn.setAttribute('aria-pressed', String(on));
          }
          draw();
        } }, name));
    head.appendChild(total);
    head.appendChild(h('div.seg', { role: 'group', 'aria-label': '图表显示' }, controls));

    function highlight(row) {
      active = row;
      const activeIndex = rankedMap && active?.type === 'dir' ? data.children.indexOf(active) : -1;
      for (const [id, cell] of cells) {
        const on = typeof id === 'object' ? rows.has(active?.id) && id.start <= activeIndex && activeIndex < id.stop
          : id === (active?.type === 'file' ? 'direct' : active?.id);
        cell.classList.toggle('focus', on);
        if (typeof id === 'number') cell.setAttribute('aria-pressed', String(on));
      }
    }

    function button(spec, it, siblings, style) {
      const row = it.id == null ? null : rows.get(it.id);
      const name = [label(it), fmt.bytes(it.size), percent(it.size, map.size)].join('  ');
      const btn = h(spec, { type: 'button', style: { ...style, '--tile': tone(it) },
        'aria-label': name + (row ? '，查看详情' : '，展开明细'),
        title: name + (row ? '\n单击查看详情，双击进入' : '\n查看明细'),
        onclick: row ? () => focus(row, true) : () => breakdown(it, siblings, data, focus),
        ondblclick: row ? () => open(row.id) : null });
      cells.set(row ? row.id : it.kind === 'range' ? it : it.kind, btn);
      return btn;
    }

    function drawRank() {
      for (const it of [...all.filter((it) => it.kind !== 'folded'), ...all.filter((it) => it.kind === 'folded')]) {
        const btn = button('button.space-rank', it, all, {});
        btn.appendChild(h('span.name', label(it)));
        btn.appendChild(h('b', fmt.bytes(it.size)));
        btn.appendChild(h('span.space-percent', percent(it.size, map.size)));
        btn.appendChild(h('span.share', h('i', { style: { width: (it.size / map.size * 100) + '%' } })));
        area.appendChild(btn);
      }
    }

    function drawMap() {
      const W = area.clientWidth, H = area.clientHeight;
      const top = partition(compact(all, map.size, W < 400 ? 7 : 10), data.children, map.size);
      rankedMap = top.some((it) => it.kind === 'range');
      if (rankedMap) legend.appendChild(h('span', '文件夹较多，按占用排名分段。点击图块查看明细。'));
      const kinds = new Set();
      const rect = (r) => ({ left: r.x + 'px', top: r.y + 'px', width: r.w + 'px', height: r.h + 'px' });
      for (const r of PX.treemap(top, 0, 0, W, H)) {
        const it = r.item;
        const btn = button('button.tm' + (it.id == null ? '.aggregate' : ''), it, top, rect(r));
        const roomy = r.w >= 57 && r.h >= 28;
        if (roomy) {
          const small = it.kind === 'range' ? (it.start + 1) + '–' + it.stop : it.name;
          btn.appendChild(h('b', it.id == null && r.w < 118 ? small : label(it)));
        }
        if (roomy && r.h >= 48) btn.appendChild(h('span', fmt.bytes(it.size), r.w >= 115 ? ' · ' + percent(it.size, map.size) : ''));
        kinds.add(tone(it));
        if (roomy && r.h > 72 && r.w < 115) btn.appendChild(h('span', percent(it.size, map.size)));
        if (it.children?.length > 1 && r.w > 115 && r.h > 98) {
          const kids = compact(it.children, it.size, 5);
          for (const s of PX.treemap(kids, 3, 46, r.w - 8, r.h - 52)) {
            const sub = s.item;
            if (s.w < 6 || s.h < 6) continue;
            kinds.add(tone(sub));
            btn.appendChild(h('span.tm', { 'aria-hidden': 'true',
              style: { ...rect(s), '--tile': tone(sub) },
              title: `${PX.displayPath(it.name)} › ${label(sub)}  ${fmt.bytes(sub.size)} · 占上层 ${percent(sub.size, it.size)}` +
                (sub.id != null ? '\n双击直接进入' : '\n双击进入上层查看'),
              ondblclick: (e) => { e.stopPropagation(); open(sub.id ?? it.id); } },
            s.w > 53 && s.h > 25 ? h('b', label(sub)) : null,
            s.w > 70 && s.h > 50 ? h('span', fmt.bytes(sub.size)) : null));
          }
        }
        area.appendChild(btn);
      }
      for (const [kind, name] of [...PX.KIND_LEGEND, ['direct', '本层文件'], ['folded', '其余文件夹']]) {
        const color = tone({ kind });
        if (kinds.has(color)) legend.appendChild(h('span', h('span.dot', { style: { background: color } }),
          kind === 'cache' ? '缓存' : name));
      }
    }
    function draw() {
      if (!area.isConnected) return;
      PX.clear(area);
      PX.clear(legend);
      cells.clear();
      area.classList.toggle('ranking', mode === 'rank');
      area.setAttribute('aria-label', mode === 'rank' ? '按占用从大到小排列' : '空间占用图');
      rankedMap = false;
      if (mode === 'rank') drawRank();
      else drawMap();
      highlight(active);
    }
    return { panel, highlight, draw, resize() { if (mode === 'map') draw(); } };
  }

  const areas = { defender: 'Defender 高级威胁防护', volume: '卷系统数据', windows: 'Windows 目录',
    programdata: '程序数据', programs: '程序目录', profile: '当前用户目录', other: '其他位置' };

  function issueRows(content, rows, denied, sampled) {
    const area = (row) => Object.hasOwn(areas, row.area) ? row.area : 'other';
    const groups = new Map();
    if (denied) {
      for (const r of rows) groups.set(area(r), (groups.get(area(r)) || 0) + 1);
    }
    const list = h('div');
    const filters = h('div.space-issue-filter.area-filter', { role: 'group', 'aria-label': '按所在位置筛选' });
    function select(key) {
      const filtered = key ? rows.filter((row) => area(row) === key) : rows;
      for (const el of filters.children) {
        el.setAttribute('aria-pressed', String(el.value === key));
        el.classList.toggle('on', el.value === key);
      }
      PX.clear(list).appendChild(PX.reviewList(filtered, (r) => h('div.row',
        h('div.confirm-item', h('div.mono-path', PX.displayPath(r.path)),
          h('div.small.muted', PX.spaceIssueDetail(r)), r.note ? h('div.small', r.note) : null),
        PX.copyPathButton(r.path, '复制路径', 'button.btn.small'))));
    }
    if (groups.size > 1) {
      const sorted = [...groups].sort((a, b) => b[1] - a[1]);
      for (const [key, n] of [['', rows.length], ...sorted]) {
        filters.appendChild(h('button.btn.small.quiet', { type: 'button', value: key, onclick: () => select(key) },
          (key ? areas[key] : sampled ? '全部示例' : '全部位置') + ' ' + fmt.count(n)));
      }
      content.appendChild(filters);
    }
    content.appendChild(list);
    select('');
  }

  async function showIssues(result, button) {
    button.disabled = true;
    let db;
    try { db = await PX.api.call('space_issues', { scanned_at: result.scanned_at }); }
    catch (e) { PX.fail(e); return; }
    finally { button.disabled = false; }
    if (!button.isConnected) return;
    const content = h('div');
    const tabs = h('div.space-issue-filter', { role: 'group', 'aria-label': '按原因筛选' });
    const groups = Object.entries(db.counts).filter(([, n]) => n > 0).sort((a, b) => b[1] - a[1]);
    if (db.protected?.length) groups.push(['system', db.protected.length]);
    function choose(code) {
      PX.clear(content);
      for (const choice of tabs.children) {
        const on = choice.value === code;
        choice.classList.toggle('on', on);
        choice.setAttribute('aria-pressed', String(on));
      }
      if (code === 'system') {
        content.append(h('p', '盘序按位置跳过已知的系统文件和服务目录，无需提权或重试。每个保护位置只计一次，普通隐藏文件仍会统计。'),
          PX.reviewList(db.protected, (r) => h('div.row',
            h('div.confirm-item', h('b', r.title), h('div.mono-path', PX.displayPath(r.path)),
              h('div.small.muted', r.note)), PX.copyPathButton(r.path, '复制路径', 'button.btn.small'))));
        return;
      }
      const rows = db.items.filter((r) => r.reason === code);
      const advice = code !== 'denied' ? PX.spaceIssueLabel(code)[1]
        : db.before_elevation ? '这些位置在提权前未能读全。可在「空间分析」重新扫描，核对当前权限。'
        : db.admin ? '以管理员权限扫描。部分系统目录只允许特定服务列出内容。请保留原权限，无需反复重试。'
          : '以普通权限扫描。可用管理员模式重扫，部分受保护目录可能仍无法读取。请保留原权限。';
      content.appendChild(h('p', advice));
      content.appendChild(h('div.muted.small', { role: 'status' },
        !rows.length ? '未保留位置示例，可重新扫描查看。' : rows.length < db.counts[code] ? `共 ${fmt.count(db.counts[code])} 处，仅保留 ${rows.length} 个位置示例。`
          : `共 ${fmt.count(rows.length)} 处，已列出全部位置。`));
      if (rows.length) issueRows(content, rows, code === 'denied', rows.length < db.counts[code]);
      content.appendChild(h('div.small.muted', '同一文件夹只记录最先遇到的读取问题。'));
    }
    for (const [code, n] of groups) {
      tabs.appendChild(h('button.btn.small', { type: 'button', value: code, onclick: () => choose(code) },
        (code === 'system' ? '自动保护' : PX.spaceIssueLabel(code)[0]) + ' ' + fmt.count(n)));
    }
    if (groups.length) choose(db.counts.denied ? 'denied' : groups[0][0]);
    PX.modal({ title: '扫描范围说明', wide: true,
      body: h('div.space-issues', h('p', '仅统计已读到的内容。未读部分的大小未知，不计入可释放空间。'),
        tabs, content),
      actions: [{ label: '关闭' }] });
  }
  PX.spaceChart = { percent, compact, partition, create, showIssues };
})();
