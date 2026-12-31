/* Shared UI helpers: element builder, icons, formatting, modal, toast, treemap layout. */
(function () {
  'use strict';
  const PX = (window.PX = window.PX || {});
  PX.pages = {};
  PX.state = {};
  if (typeof document !== 'undefined' && document.documentElement && !document.documentElement.dataset.theme && window.matchMedia) {
    document.documentElement.dataset.theme = window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
  }

  // h('div.row.junk', {onclick}, child, 'text', [more]) — text is always set as text, never HTML.
  function h(spec, attrs, ...children) {
    const [tag, ...classes] = spec.split('.');
    const el = document.createElement(tag || 'div');
    if (classes.length) el.className = classes.join(' ');
    if (attrs != null && (typeof attrs !== 'object' || attrs instanceof Node || Array.isArray(attrs))) {
      children.unshift(attrs);
      attrs = null;
    }
    if (attrs) {
      for (const [k, v] of Object.entries(attrs)) {
        if (v === undefined || v === null || v === false) continue;
        if (k === 'class') el.className += (el.className ? ' ' : '') + v;
        else if (k === 'style' && typeof v === 'object') {
          for (const [prop, value] of Object.entries(v)) {
            if (prop.startsWith('--')) el.style.setProperty(prop, value); else el.style[prop] = value;
          }
        }
        else if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
        else if (k === 'dataset') Object.assign(el.dataset, v);
        // Unlike an input, a textarea has no HTML value attribute for its displayed text.
        else if (tag === 'textarea' && k === 'value') el.value = v;
        else if (k in el && typeof v !== 'string') el[k] = v;
        else el.setAttribute(k, v === true ? '' : v);
      }
    }
    append(el, children);
    return el;
  }
  function append(el, children) {
    for (const c of children) {
      if (c === null || c === undefined || c === false) continue;
      if (Array.isArray(c)) append(el, c);
      else el.appendChild(c instanceof Node ? c : document.createTextNode(String(c)));
    }
    return el;
  }
  PX.h = h;
  PX.clear = (el) => { while (el.firstChild) el.removeChild(el.firstChild); return el; };

  // --- icons (static, trusted markup) ---
  const P = {
    pulse: '<path d="M2 12h5l3-8 4 16 3-8h5"/>',
    meter: '<rect x="3" y="4" width="18" height="14" rx="3"/><path d="M8 21h8M7 11h2l2-4 3 8 1-4h2"/>',
    memory: '<rect x="2" y="6" width="20" height="12" rx="2"/><path d="M6 9v4m4-4v4m4-4v4m4-4v4M5 18v2m4-2v2m6-2v2m4-2v2"/>',
    chip: '<rect x="5" y="5" width="14" height="14" rx="2"/><rect x="9" y="9" width="6" height="6" rx="1"/><path d="M9 2v3m6-3v3M9 19v3m6-3v3M2 9h3m-3 6h3m14-6h3m-3 6h3"/>',
    gpu: '<rect x="3" y="6" width="18" height="12" rx="2"/><circle cx="10" cy="12" r="3"/><path d="M17 10v4M3 4v16m5-2v2h7v-2"/>',
    network: '<path d="M7 20V4m-4 4 4-4 4 4m6-4v16m-4-4 4 4 4-4"/>',
    pause: '<path d="M8 5v14M16 5v14" stroke-width="3"/>',
    play: '<path d="m6 4 13 8-13 8z"/>',
    mark: '<use href="#px-mark" width="24" height="24" stroke="none"/>',
    // Type art for unopened files. Static paths only, never the contents of a file.
    coverApp: '<rect x="1.5" y="3" width="21" height="18" rx="3.5" fill="currentColor" stroke="none"/><path fill="#fff" opacity=".22" stroke="none" d="M2 8h20v10a2.5 2.5 0 0 1-2.5 2.5h-15A2.5 2.5 0 0 1 2 18Z"/><path stroke="white" stroke-width="1.4" d="M4.4 5.6h.1m2.3 0h.1m2.3 0h.1"/><path fill="white" stroke="none" d="M6 11h5v6H6zm7 0h5v2h-5zm0 4h4v2h-4z"/>',
    coverZip: '<path fill="currentColor" stroke="none" d="M2 6a2 2 0 0 1 2-2h5l2.3 2H20a2 2 0 0 1 2 2v10.5a2.5 2.5 0 0 1-2.5 2.5h-15A2.5 2.5 0 0 1 2 18.5Z"/><path fill="white" opacity=".16" stroke="none" d="M2 9h20v9a3 3 0 0 1-3 3H5a3 3 0 0 1-3-3Z"/><path stroke="white" stroke-width="1.4" d="M14 7h1.4m.1 2h1.4M14 11h1.4m.1 2h1.4m-2.5 2h2.4l.5 3h-3.4Z"/>',
    coverFont: '<rect x="1.5" y="3" width="21" height="18" rx="3.5" fill="currentColor" stroke="none"/><path d="m4 16 4-9 4 9m-7-2.5h6m7.7 2.5v-5m-.2 2.5a2.5 2.5 0 1 0-5 0 2.5 2.5 0 1 0 5 0" stroke-width="1.45" stroke="white"/>',
    coverDatabase: '<path fill="currentColor" stroke="none" d="M3 6C3 1 21 1 21 6v12c0 5-18 5-18 0Z"/><ellipse cx="12" cy="6" rx="9" ry="3.5" fill="white" opacity=".3" stroke="none"/><path stroke="white" stroke-width="1.25" d="M3.5 7c2 3.5 15 3.5 17 0m-17 6c2 3.5 15 3.5 17 0"/>',
    coverModel: '<path fill="currentColor" stroke="none" d="M12 1 22 6v12l-10 5-10-5V6Z"/><path stroke="white" stroke-width="1.4" d="m3.5 7 8.5 4.2L20.5 7M12 11.2v10"/><path fill="white" opacity=".28" stroke="none" d="m2 6 10-5 10 5-10 5.2Z"/>',
    coverDoc: '<path fill="currentColor" stroke="none" d="M4 4a2 2 0 0 1 2-2h8l6 6v12a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2z"/><path d="M14 2v4a2 2 0 0 0 2 2h4z" fill="white" opacity=".5" stroke="none"/><path d="M8 12h8m-8 3h8m-8 3h4" stroke="white" stroke-width="1.35"/>',
    coverText: '<rect x="2" y="3" width="20" height="18" rx="3.5" fill="currentColor" stroke="none"/><path stroke="white" stroke-width="1.6" d="m8.5 9-3 3 3 3m7-6 3 3-3 3m-2-8-3 10"/>',
    coverPhoto: '<rect x="1.5" y="3" width="21" height="18" rx="3.5" fill="currentColor" stroke="none"/><circle cx="8" cy="8.5" r="2.1" fill="white" stroke="none"/><path fill="white" opacity=".82" stroke="none" d="m3.5 17 4.4-4 3 2.2 5.4-6.1 4.2 5.2V17q0 2-2 2h-13q-2 0-2-2"/>',
    coverFilm: '<rect x="1.5" y="3" width="21" height="18" rx="3.5" fill="currentColor" stroke="none"/><path fill="white" stroke="none" d="M9.5 8l6.5 4-6.5 4Z"/><path stroke="white" opacity=".75" d="M4.5 7v.3m0 4.5v.3m0 4.5v.3m15-10v.3m0 4.5v.3m0 4.5v.3"/>',
    coverAudio: '<circle cx="12" cy="12" r="10.5" fill="currentColor" stroke="none"/><path stroke="white" d="M6 11v2m3-5v8m3-10v12m3-9v6m3-4v2"/>',
    photo: '<rect x="3" y="4" width="18" height="16" rx="3"/><circle cx="8.5" cy="9" r="1.5"/><path d="m4 17 5-5 3 3 4-5 5 6"/>',
    video: '<rect x="3" y="4" width="18" height="16" rx="3"/><path d="m10 9 5 3-5 3z"/>',
    audio: '<path d="M3 10v4m4-7v10m5-14v18m5-14v10m4-7v4"/>',
    archive: '<rect x="3" y="4" width="18" height="5" rx="1.5"/><path d="M5 9v10a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1V9m-9 4h4"/>',
    document: '<path d="M5 3h10l4 4v14H5zM9 8h3m-3 4h6m-6 4h5"/>',
    scan: '<path d="M3 8V5q0-2 2-2h3m8 0h3q2 0 2 2v3m0 8v3q0 2-2 2h-3m-8 0H5q-2 0-2-2v-3M3 12h18"/>',
    arrow: '<path d="M4 12h16m-6-6 6 6-6 6"/>',
    sliders: '<path d="M3 7h3m6 0h9M3 17h9m6 0h3"/><circle cx="9" cy="7" r="3"/><circle cx="15" cy="17" r="3"/>',
    bulb: '<path d="M9 18h6m-5 3h4M9 15c0-2-3.5-3-3.5-6.5a6.5 6.5 0 0 1 13 0C18.5 12 15 13 15 15"/>',
    windows: '<path fill="currentColor" stroke="none" d="M3 3h8v8H3zm10 0h8v8h-8zM3 13h8v8H3zm10 0h8v8h-8z"/>',
    home: '<path d="M3 10.5 12 3l9 7.5V20a1 1 0 0 1-1 1h-5v-6h-6v6H4a1 1 0 0 1-1-1z"/>',
    broom: '<path d="M14 4l6 6M12.5 5.5l6 6-4 4-6-6zM8.5 9.5 4 14c-1 1-1 3 0 4l2 2c1 1 3 1 4 0l4.5-4.5"/><path d="M6 15l3 3"/>',
    map: '<rect x="3" y="3" width="18" height="18" rx="2"/><path d="M12 3v18M12 12h9M3 9h9M16 12v9"/>',
    big: '<path d="M14 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9z"/><path d="M14 3v6h6M9 15l3-3 3 3M12 12v6"/>',
    copy: '<rect x="8" y="8" width="13" height="13" rx="2"/><path d="M16 8V5a2 2 0 0 0-2-2H5a2 2 0 0 0-2 2v9a2 2 0 0 0 2 2h3"/>',
    power: '<path d="M12 3v9M6.3 6.3a8 8 0 1 0 11.4 0"/>',
    history: '<path d="M3 12a9 9 0 1 0 3-6.7L3 8"/><path d="M3 3v5h5M12 7v5l3 3"/>',
    gear: '<circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.6 1.6 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.6 1.6 0 0 0-1.8-.3 1.6 1.6 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.6 1.6 0 0 0-1-1.5 1.6 1.6 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.6 1.6 0 0 0 .3-1.8 1.6 1.6 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.6 1.6 0 0 0 1.5-1 1.6 1.6 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.6 1.6 0 0 0 1.8.3H9a1.6 1.6 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.6 1.6 0 0 0 1 1.5 1.6 1.6 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.6 1.6 0 0 0-.3 1.8V9a1.6 1.6 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.6 1.6 0 0 0-1.5 1z"/>',
    shield: '<path d="M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6z"/><path d="M9 12l2 2 4-4"/>',
    folder: '<path d="M3 6a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>',
    file: '<path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"/><path d="M14 3v5h5"/>',
    spark: '<path d="M12 3l1.8 5.2L19 10l-5.2 1.8L12 17l-1.8-5.2L5 10l5.2-1.8zM19 16l.8 2.2L22 19l-2.2.8L19 22l-.8-2.2L16 19l2.2-.8z"/>',
    refresh: '<path d="M21 12a9 9 0 1 1-2.6-6.4L21 8"/><path d="M21 3v5h-5"/>',
    trash: '<path d="M4 7h16M9 7V4h6v3M6 7l1 13a1 1 0 0 0 1 1h8a1 1 0 0 0 1-1l1-13"/>',
    open: '<path d="M14 4h6v6M20 4l-9 9M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5"/>',
    check: '<path d="M5 12.5l4.5 4.5L19 7.5"/>',
    x: '<path d="M6 6l12 12M18 6 6 18"/>',
    chev: '<path d="M9 5l7 7-7 7"/>',
    up: '<path d="M12 19V5M6 11l6-6 6 6"/>',
    warn: '<path d="M12 3 2 20h20zM12 10v4M12 17h.01"/>',
    info: '<circle cx="12" cy="12" r="9"/><path d="M12 11v5M12 8h.01"/>',
    lock: '<rect x="5" y="11" width="14" height="10" rx="2"/><path d="M8 11V8a4 4 0 0 1 8 0v3"/>',
    plus: '<path d="M12 5v14M5 12h14"/>',
    search: '<circle cx="11" cy="11" r="6.5"/><path d="M16 16l4.5 4.5"/>',
    apps: '<rect x="3" y="3" width="7" height="7" rx="1.5"/><rect x="14" y="3" width="7" height="7" rx="1.5"/><rect x="3" y="14" width="7" height="7" rx="1.5"/><rect x="14" y="14" width="7" height="7" rx="1.5"/>',
    user: '<circle cx="12" cy="8" r="4"/><path d="M4 21c0-4.4 3.6-7 8-7s8 2.6 8 7"/>',
    drive: '<rect x="3" y="13" width="18" height="7" rx="2"/><path d="M5 13l2.5-8h9L19 13M16.5 16.5h.01"/>',
  };
  PX.icon = function (name, cls) {
    const span = document.createElement('span');
    const path = Object.prototype.hasOwnProperty.call(P, name) ? P[name] : '';
    span.innerHTML = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' + path + '</svg>';
    const svg = span.firstChild;
    if (cls) svg.setAttribute('class', cls);
    return svg;
  };

  // --- formatting ---
  PX.fmt = {
    bytes(n, digits) {
      if (n === null || n === undefined || isNaN(n)) return '—';
      const u = ['B', 'KB', 'MB', 'GB', 'TB'];
      let i = 0, v = Math.max(0, n);
      while (v >= 1024 && i < u.length - 1) { v /= 1024; i++; }
      const d = digits !== undefined ? digits : (i <= 1 ? 0 : v >= 100 ? 0 : 1);
      return v.toFixed(d) + ' ' + u[i];
    },
    split(n) { // ['12.4', 'GB'] for big figures
      const s = PX.fmt.bytes(n).split(' ');
      return [s[0], s[1] || ''];
    },
    count(n) { return (n || 0).toLocaleString('zh-CN'); },
    date(ts) {
      if (!ts) return '—';
      const d = new Date(ts * 1000);
      return d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-' + String(d.getDate()).padStart(2, '0');
    },
    datetime(ts) {
      if (!ts) return '—';
      const d = new Date(ts * 1000);
      return PX.fmt.date(ts) + ' ' + String(d.getHours()).padStart(2, '0') + ':' + String(d.getMinutes()).padStart(2, '0');
    },
    ago(ts) {
      if (!ts) return '—';
      const days = (Date.now() / 1000 - ts) / 86400;
      if (days < 1) return '今天';
      if (days < 30) return Math.floor(days) + ' 天前';
      if (days < 365) return Math.floor(days / 30) + ' 个月前';
      const years = days / 365;
      return (years < 10 ? years.toFixed(1).replace(/\.0$/, '') : Math.floor(years)) + ' 年前';
    },
    seconds(s) {
      s = Math.round(s || 0);
      return s < 60 ? s + ' 秒' : Math.floor(s / 60) + ' 分 ' + (s % 60) + ' 秒';
    },
    pct(a, b) { return b ? Math.round((a / b) * 100) : 0; },
    // 'C:\Users\me\Documents\项目A' -> '文档\项目A' (names as Explorer shows them); other paths unchanged
    place(path, home) {
      if (!path || !home) return PX.displayPath(path || '');
      const h = home.replace(/[\\/]+$/, '');
      if (path.toLowerCase() !== h.toLowerCase() && !path.toLowerCase().startsWith(h.toLowerCase() + '\\')) return PX.displayPath(path);
      const parts = path.slice(h.length + 1).split('\\').filter(Boolean);
      if (!parts.length) return '用户文件夹';
      const names = { desktop: '桌面', documents: '文档', downloads: '下载', pictures: '图片', videos: '视频', music: '音乐' };
      parts[0] = names[parts[0].toLowerCase()] || parts[0];
      return parts.join('\\');
    },
  };
  // The main figure is disk usage. Explain a sparse/compressed file's declared length only when it differs.
  PX.sizeDifference = function (row) {
    if (!row || !Number.isFinite(row.size) || !Number.isFinite(row.logical_size) || row.size === row.logical_size) return '';
    return `标称 ${PX.fmt.bytes(row.logical_size)}，实际占用 ${PX.fmt.bytes(row.size)}`;
  };
  // A move to the bin frees no space yet. Count only Windows' permanent fallback
  // or a later recorded empty operation, never both a move and its empty.
  PX.historyReleased = (entry) => entry.kind === 'recycle'
    ? Math.max(0, entry.details?.permanent_bytes || 0) : Math.max(0, entry.freed || 0);
  PX.historyBinned = (entry) => entry.kind !== 'recycle' || entry.state ? 0
    : Math.max(0, (entry.freed || 0) - PX.historyReleased(entry) - (entry.details?.unconfirmed_bytes || 0));
  PX.binCaution = '文件已离开原位置，尚未确认是否进入回收站。请先打开回收站核对，暂勿清空。这部分不计入释放量。';
  PX.recycleSummary = function (bin) {
    if (!bin) return '';
    const head = `回收站原估算 ${PX.fmt.bytes(bin.estimate)}`;
    const values = Object.values(bin.free_delta || {});
    const delta = values.reduce((a, b) => a + b, 0);
    const measured = !values.length ? '未能测得可用空间变化'
      : `${bin.measured ? '' : '部分磁盘'}可用空间${PX.changeText(delta)}`;
    const status = !bin.remaining ? '未能复核' : bin.remaining[0] || bin.remaining[1]
      ? `仍有 ${PX.fmt.count(bin.remaining[1])} 项` : '已复核为空';
    return `${head}，${measured}，${status}。`;
  };
  PX.changeText = (delta) => !Number.isSafeInteger(delta) ? '未能完整测量' : !delta ? '未变化'
    : (delta > 0 ? '增加 ' : '减少 ') + PX.fmt.bytes(Math.abs(delta));

  // Accounted file bytes, the scan estimate and the drive readings have different meanings.
  PX.spaceChange = (change, mode = 'junk') => {
    if (!change || !Array.isArray(change.drives)) return null;
    const recycled = mode === 'recycle';
    const heading = recycled ? '移动期间的可用空间' : '清理期间的可用空间';
    const size = (n) => Number.isSafeInteger(n) && n >= 0
      ? h('span.num', { title: PX.fmt.count(n) + ' 字节' }, PX.fmt.bytes(n, n >= 1024 ** 2 ? 2 : 0))
      : h('span.muted', '未测得');
    const estimate = Number.isSafeInteger(change.estimate)
      ? PX.directEstimate({ direct: change.estimate, unmeasured: change.unknown }) : '';
    const rows = change.drives.filter(r => r && /^[A-Z]:$/.test(r.drive));
    const parts = [recycled ? '移到回收站的文件仍占用空间。'
      : '按文件统计时，压缩、硬链接和已保留的项目都会影响结果。',
    change.system ? '系统工具处理的部分按执行期间可用空间的变化估算。' : '',
    '磁盘读数也包含同期下载、同步和其他程序的写入。',
    change.delta == null ? '部分读数缺失或磁盘已更换，未合计变化量。' : ''].join('');
    return h('details.space-change',
      h('summary', PX.icon('drive'), h('span', heading),
        h('b.num' + (change.delta > 0 ? '.gained' : ''), PX.changeText(change.delta)),
        estimate ? h('span.measure-estimate', '扫描预计 ' + estimate) : null,
        h('span.measure-toggle', '明细', PX.icon('chev'))),
      rows.length ? h('div.measure-grid', { role: 'table', 'aria-label': heading + '明细' },
        h('div.measure-line.measure-head', { role: 'row' }, ['磁盘', '之前', '之后', '可用空间变化'].map(s =>
          h('span', { role: 'columnheader' }, s))),
        rows.map(row => h('div.measure-line', { role: 'row' },
          h('b', { role: 'rowheader' }, row.drive),
          h('span', { role: 'cell' }, size(row.before)), h('span', { role: 'cell' }, size(row.after)),
          h('b.num' + (row.delta > 0 ? '.gained' : ''), { role: 'cell',
            title: Number.isSafeInteger(row.delta) ? PX.fmt.count(row.delta) + ' 字节' : '' },
          PX.changeText(row.delta))))) : null,
      h('p.small.muted', parts));
  };
  // Duplicate groups match by content length; individual copies can occupy different amounts of disk space.
  PX.copySize = (file, groupSize) => (Number.isFinite(file.size) ? file.size : groupSize);
  PX.manualFile = (f) => !!(f.blocked || f.manual_only || f.manual_reason || f.account || f.disk_image
    || f.place || f.refs?.count || f.refs?.complete === false || (f.dup_files && PX.acrossDrives({ files: f.dup_files })));
  PX.fileRiskNote = (file) => {
    if (!file) return '';
    if (file.blocked) return '此项受保护，请勿自行删除。';
    if (file.place === 'program') return '程序可能从此路径加载这份文件。内容一样也要保留，建议通过所属程序管理。';
    if (file.refs?.count) return '已找到' + PX.refKind(file.refs) + '线索。请保留并在原工程中确认实际依赖。';
    if (PX.onlyProtected(file.refs)) return PX.protectedHint(file.refs);
    if (file.refs?.complete === false) return '工程引用未完整核实。请先保留，未发现同名引用也不能排除动态加载。';
    if (file.manual_reason) return file.manual_reason;
    if (file.place) return '工程或构建过程可能依赖这份文件，建议先在原工程中确认。';
    if (file.disk_image || file.account || file.manual_only) return '请单独核对用途和备份，暂时保留。';
    return '';
  };
  // Software updates and project rebuilds can remove managed copies. Keep an independent original.
  PX.copyProposal = (copies, keepMode, byAI = false) => {
    const loose = copies.filter((f) => !PX.manualFile(f));
    if (loose.length < 2 || PX.acrossDrives({ files: copies })) return null;
    const pool = loose.filter((f) => f.ai?.verdict === 'delete' || (!byAI && !f.ai));
    if (!pool.length) return null;
    // A fixed keeper (e.g. AI suggested keeping it) can never be swapped into the selection.
    if (pool.length < loose.length) return { pool, keeper: null };
    if (keepMode !== 'shortest' && pool.some((f) => !Number.isFinite(f.mtime))) return null;
    const measure = keepMode === 'shortest' ? f => PX.displayPath(f.path).length
      : keepMode === 'newest' ? f => -f.mtime : f => f.mtime;
    const keeper = pool.reduce((a, b) => measure(b) < measure(a) ? b : a);
    return { pool, keeper, tie: pool.some(f => f !== keeper && measure(f) === measure(keeper)) };
  };
  PX.bulkCopies = (copies, keepMode, byAI = false) => {
    const proposal = PX.copyProposal(copies, keepMode, byAI);
    return proposal ? proposal.pool.filter(f => f !== proposal.keeper) : [];
  };
  // Skip whole groups with explicit choices so a shortcut never replaces the user's keepers.
  PX.suggestCopies = (groups, selected, mode, byAI = false) => groups
    .filter((g) => !g.files.some((f) => selected.has(f.path)))
    .flatMap((g) => PX.bulkCopies(g.files, mode, byAI));
  // Notes and AI advice can mention a different filename. Keep the search and review scope tied to the file itself.
  PX.matchesFilePath = (file, q) => !q || [file.name, PX.displayPath(file.path)]
    .some((text) => text && text.toLowerCase().includes(q.replaceAll('/', '\\').toLowerCase()));
  PX.duplicateReviewGroups = (displayed) => displayed.filter((g) => g.files.some((f) => f.place)
    && g.files.some((f) => !f.ai) && g.files.every((f) => !f.blocked && !f.account));
  PX.reviewableFindings = (findings) => findings.filter((f) => f.kind !== 'empty_folders')
    .map((f) => ({ id: f.id, files: f.files.filter((x) => !x.blocked && !x.account) })).filter((f) => f.files.length);
  PX.copyContext = f => JSON.stringify([f.path, f.size, f.mtime, f.place, f.place_root, f.manual_reason,
    !!f.manual_only, !!f.disk_image, f.blocked || '', f.account || '', f.refs?.count || 0,
    f.refs?.complete === false, f.ai?.verdict, PX.manualFile(f)]);
  // A narrower scan can omit a keeper or reveal a new reason to retain a copy.
  // Only carry a decision across the same content, members and protection context.
  PX.reconcileCopies = (before, after, selected) => {
    if (!before || !after || !selected.size) return 0;
    const previous = new Map();
    for (const g of before.groups) for (const f of g.files) if (selected.has(f.path)) previous.set(f.path, g);
    let cleared = 0;
    for (const g of after.groups) {
      const members = new Map(g.files.map((f) => [f.path, f]));
      const sameContext = (a, b) => !!b && PX.copyContext(a) === PX.copyContext(b);
      const checked = new Map();
      for (const f of g.files) {
        const old = previous.get(f.path);
        if (!old) continue;
        if (!checked.has(old)) checked.set(old, !!g.content_id && g.content_id === old.content_id
          && g.size === old.size && members.size === g.files.length && members.size === old.files.length && old.files.every((x) => sameContext(x, members.get(x.path))));
        if ((f.blocked || !checked.get(old)) && selected.delete(f.path)) cleared++;
        previous.delete(f.path);
      }
    }
    for (const path of previous.keys()) if (selected.delete(path)) cleared++;
    return cleared;
  };
  PX.actionableFolders = (suggestions, selected) => suggestions.filter((s) =>
    !s.blocked && !s.expanded && ['clean', 'review'].includes(s.verdict) && selected.has(s.path));
  PX.hiddenPicks = (n, show) => n ? h('button.text-link.hidden-selection', { type: 'button', onclick: show },
    `其中 ${n} 项未显示，查看已选`) : null;
  PX.bulkPlanItem = (it) => !PX.manualFile(it) && !it.review_changed
    && (!!it.eligible || (it.personal === true && it.action === 'recycle')) && ['delete', 'recycle'].includes(it.action);
  PX.manualSelectionTag = (item, checked) => {
    const text = checked ? (item.review_changed ? '范围更新 · 已手选' : '已手选')
      : item.review_changed ? '范围已变，请核对' : '需单独选择';
    return PX.tag(text, checked ? 'info' : 'warn');
  };
  // An inaccessible location is not an empty one. Only candidates which can be
  // selected now count towards the estimate, even when other rows have sizes.
  PX.junkStatus = (rule, result, admin) => {
    const r = result || {};
    const locked = rule.admin && !admin;
    let reason = '';
    if (r.scope_blocked) reason = r.error || '已排除';
    else if (locked) reason = '需要管理员权限';
    else if (r.available && r.running?.length) reason = '请先关闭 ' + rule.name;
    else if (r.blocked) reason = r.blocked;
    else if (!r.available) {
      if (r.held?.length || r.busy_files) reason = '正在使用或无法确认占用';
      else if (r.needs_admin) reason = '需要管理员权限';
      else if (r.vanished && r.vanished === r.unreadable && !r.error) reason = '扫描时内容有变化，请重新扫描';
      else if (r.error || r.unreadable) reason = r.error || '部分位置无法读取';
    }
    const visible = !!result && (!!reason || !!r.available);
    const ready = visible && !reason && !!r.available;
    return { visible, reason, ready, bulk: ready && !!r.eligible && !r.review_changed,
      unknown: ready && (rule.id === 'component_store' || !Number.isFinite(r.size)) };
  };
  PX.duplicateWaste = (group) => group.files.slice(1).reduce((sum, file) => sum + PX.copySize(file, group.size), 0);
  // The original groups explain a recommendation. The filter bar reflects today's shared selection.
  PX.planFilter = (it, chosen) => {
    if (it.status !== 'pending') return null;
    if (it.blocked) return 'blocked';
    if (it.group === 'info') return 'info';
    return chosen && !['none', 'uninstall'].includes(it.action) ? 'selected' : 'review';
  };
  PX.planImpact = (items) => {
    const totals = { direct: 0, directCount: 0, unmeasured: 0, bin: 0, binCount: 0, changes: 0 };
    for (const it of items || []) {
      if (it.blocked || (it.status && it.status !== 'pending')) continue;
      if (it.action === 'delete') {
        totals.directCount++;
        if (it.rule === 'component_store' || !Number.isFinite(it.size)) totals.unmeasured++;
        else totals.direct += it.size;
      } else if (it.action === 'recycle') {
        totals.bin += it.size || 0;
        totals.binCount++;
      } else if (it.action === 'disable' || it.action === 'service') totals.changes++;
    }
    return totals;
  };
  PX.directEstimate = (totals) => totals.unmeasured
    ? totals.direct ? PX.fmt.bytes(totals.direct) + ' + 未知' : '无法估算'
    : PX.fmt.bytes(totals.direct);
  PX.retainedFiles = (n) => `已保留 ${PX.fmt.count(n)} 个扫描后新增或变化的文件`;
  PX.junkIssue = (row) => {
    if (!row || typeof row !== 'object') return null;
    if (row.error) return { tone: 'bad', text: row.error, code: row.error_code || '', advice: row.advice || '' };
    const notes = [];
    if (row.skipped) notes.push(row.skipped);
    if (row.restart_required) notes.push('清理完成，需重启 Windows');
    if (row.partial_admin) notes.push('系统目录需管理员权限');
    const busy = row.in_use || 0;
    const errors = Math.max(0, (row.failed || 0) - busy);
    if (errors) notes.push(`${PX.fmt.count(errors)} 个文件未能清理`);
    if (busy) notes.push(`${PX.fmt.count(busy)} 个文件正在使用，已保留`);
    if (row.held?.length) {
      const held = row.held.slice(0, 5).map(x => String(x.app || x).split('\\').pop()).join('、');
      notes.push(`${row.held.length} 个程序正在运行或无法确认占用，已保留缓存（${held}${row.held.length > 5 ? ' 等' : ''}）`);
    }
    if (row.partial_reason && (row.recycle || (!notes.length && !row.outside_review))) notes.push(row.partial_reason);
    const warning = notes.length > 0;
    if (row.unmeasured) notes.push('未取得完整的磁盘读数，此项未计入释放量');
    if (row.outside_review) notes.push(PX.retainedFiles(row.outside_review) + '。如需处理，请重新扫描并确认');
    return notes.length ? { tone: errors ? 'bad' : warning ? 'warn' : 'info', text: notes.join('。') } : null;
  };
  PX.junkIssueLine = (row, issue, action) => h('div.junk-issue.' + issue.tone,
    PX.icon(issue.tone === 'info' ? 'info' : 'warn'), h('div.grow', h('div.junk-issue-title',
      h('strong', row.name), issue.code ? h('code', '错误码 ' + issue.code) : null, action || null),
    h('div.junk-reason', issue.text), issue.advice ? h('div.junk-advice', issue.advice) : null,
    row.freed > 0 ? h('div.small', '本项已释放 ' + PX.fmt.bytes(row.freed)) : null));

  PX.componentMaintenance = (name) => !!name && PX.state.init.rules?.some(r => r.id === 'component_store' && r.name === name);
  PX.componentWait = 'Windows 正在维护组件，可能需要几分钟。请保持供电，当前系统操作无法立即停止。';
  PX.junkOutcome = (rules = [], freed = 0, cancelled = false) => {
    const rows = (Array.isArray(rules) ? rules : []).filter(r => r && typeof r === 'object');
    const issues = rows.map(row => ({ row, issue: PX.junkIssue(row) })).filter(x => x.issue)
      .sort((a, b) => Number(b.issue.tone === 'bad') - Number(a.issue.tone === 'bad'));
    const errors = issues.filter(x => x.issue.tone === 'bad').length;
    const none = rows.length && rows.every(row => row.skipped || row.error) && !freed;
    let title = '清理完成', tone = 'good';
    if (errors) {
      const noSuccess = !freed && rows.every(row => row.skipped || row.error || (row.failed && !row.files));
      title = noSuccess ? '清理未完成' : `部分完成 · ${errors} 项出错`;
      tone = noSuccess ? 'bad' : 'warn';
    } else if (issues.length && issues.every(x => x.issue.tone === 'info')) {
      tone = 'info';
      title = issues.some(x => x.row.unmeasured) ? '清理结束，部分空间变化未能测量'
        : freed ? '清理完成，已保留变动文件' : '文件有变动，本次已保留';
    } else if (issues.length) {
      tone = 'warn';
      title = none ? '本次未清理' : issues.every(x => x.row.restart_required)
        ? '清理完成，需重启 Windows' : `清理结束 · ${issues.length} 项需留意`;
    }
    if (cancelled) {
      title = errors ? '已停止，部分项目出错' : '已停止清理';
      if (tone === 'good') tone = 'info';
    }
    return { title, tone, issues, errors };
  };
  PX.completedImpact = (result) => {
    const freed = (result.deleted?.bytes || 0) + (result.permanent?.bytes || 0);
    const bin = result.recycled?.bytes || 0;
    const issues = (result.failures?.length || 0) + (result.skipped?.length || 0);
    const parts = [result.cancelled ? '已停止处理' : issues ? '处理结束，有跳过或未完成的项目' : '处理完成'];
    if (result.restart_required) parts.push('需重启 Windows');
    if (result.outside_review) parts.push(PX.retainedFiles(result.outside_review));
    if (freed) parts.push('直接释放 ' + PX.fmt.bytes(freed));
    if (bin || result.recycled?.count) parts.push(`移入回收站 ${PX.fmt.bytes(bin)}（尚未释放）`);
    if (result.unconfirmed?.count) parts.push(`${result.unconfirmed.count} 项还原状态待核实`);
    return parts.join(' · ');
  };
  // Keep classification separate from deletion eligibility. A mixed group can still have two loose copies.
  PX.duplicateKind = (group) => {
    const files = group.files;
    if (files.some((f) => f.blocked || f.account)) return 'caution';
    if (files.every((f) => f.place === 'build')) return 'build';
    if (files.some((f) => (!f.place && PX.manualFile(f)) || f.manual_reason)) return 'caution';
    const managed = files.filter((f) => f.place);
    if (!managed.length) return 'loose';
    if (managed.length < files.length) return 'mixed';
    return managed.every((f) => f.place === 'program') ? 'program' : 'project';
  };
  const driveOfCopy = (f) => PX.displayPath(f.path).replaceAll('/', '\\').match(/^(?:[a-z]:|\\\\[^\\]+\\[^\\]+)/i)?.[0].toLowerCase();
  PX.acrossDrives = (group) => new Set(group.files.map(driveOfCopy).filter(Boolean)).size > 1;
  // Two duplicates can share a folder or have identical filenames. Use just enough
  // of each path to distinguish the two sides, leaving full paths in the detail.
  PX.copyPlanNote = (it) => {
    const keep = it.keeps || (it.keep ? [it.keep] : []);
    const move = it.paths || [];
    if (!keep.length || !move.length || (it.status && it.status !== 'pending')) return it.why || '';
    const all = [...keep, ...move].map((p) => PX.displayPath(p).replaceAll('/', '\\').split('\\'));
    const folded = all.map((names) => names.map((part) => part.toLowerCase()));
    const describe = (i, count) => {
      const names = all[i];
      let n = 1;
      for (let j = 0; j < folded.length; j++) {
        if (j === i) continue;
        let depth = 1;
        while (depth < names.length && folded[i].at(-depth) === folded[j].at(-depth)) depth++;
        n = Math.max(n, depth);
      }
      return '「' + names.slice(-n).join('\\') + '」' + (count > 1 ? `等 ${PX.fmt.count(count)} 份` : '');
    };
    const note = `保留${describe(0, keep.length)}，确认后移走${describe(keep.length, move.length)}`;
    return note.length <= 96 ? note : `保留 ${PX.fmt.count(keep.length)} 份，确认后移走 ${PX.fmt.count(move.length)} 份。展开核对完整路径。`;
  };
  // Keep the local evidence beside the exact paths in the final confirmation,
  // even if the user has changed the search or collapsed the group.
  PX.copyWarnings = (copies, chosen) => {
    const reasons = new Map();
    const across = PX.acrossDrives({ files: copies });
    const loose = copies.filter((f) => !PX.manualFile(f));
    const last = loose.length && loose.every((f) => chosen.has(f.path)) && copies.some((f) => !chosen.has(f.path));
    for (const f of copies) {
      if (!chosen.has(f.path)) continue;
      const why = f.manual_reason || (f.refs?.count ? '找到' + PX.refKind(f.refs) + '线索，建议保留。'
        : PX.onlyProtected(f.refs) ? PX.protectedHint(f.refs)
        : f.refs?.complete === false ? '工程引用没有查完，请先保留。'
          : f.place === 'program' ? '程序可能依赖这个位置的副本。'
            : f.place === 'build' ? '属于构建输出，建议通过工程工具清理。'
              : f.place ? '请先核对素材来源和工程依赖。'
                : last ? '这组将不再保留独立的普通副本。' : '');
      const message = [why, across ? '同组文件分布在不同磁盘，请确认备份用途。' : ''].filter(Boolean).join(' ');
      if (message) reasons.set(f.path, message);
    }
    return reasons;
  };
  // This is a location filter, independent of protection and recommendations.
  PX.hasOrdinaryCopy = group => group.files.some(f => !f.place);
  PX.duplicateBuckets = (groups, selected) => {
    const out = { all: groups, ordinary: [], loose: [], mixed: [], project: [], program: [], build: [], caution: [],
      cross: [], continued: [], refs: [], selected: [] };
    for (const g of groups) {
      out[PX.duplicateKind(g)].push(g);
      if (PX.hasOrdinaryCopy(g)) out.ordinary.push(g);
      if (PX.acrossDrives(g)) out.cross.push(g);
      if (g.continued) out.continued.push(g);
      if (g.files.some((f) => f.refs?.complete === false)) out.refs.push(g);
      if (g.files.some((f) => !f.blocked && selected.has(f.path))) out.selected.push(g);
    }
    return out;
  };
  PX.duplicatePageCopies = (files, query, selected, selectedOnly) => {
    // Keep search hits and selected copies first. When a long group is collapsed,
    // show representatives of other drives before more copies on the same drive.
    const rank = (f) => (query && PX.matchesFilePath(f, query) ? 2 : 0)
      + (selectedOnly && !f.blocked && selected.has(f.path) ? 1 : 0);
    const ordered = query || selectedOnly ? [...files].sort((a, b) => rank(b) - rank(a)) : files;
    if (ordered.length <= PX.duplicatePreviewSize) return ordered;
    const seen = new Set(), first = [], rest = [];
    for (const f of ordered) {
      const key = driveOfCopy(f);
      if (!seen.has(key) || rank(f)) first.push(f);
      else rest.push(f);
      seen.add(key);
    }
    return first.concat(rest);
  };
  PX.duplicatePreviewSize = 6;
  // The denominator is the candidate list. Reaching a read limit is not 100%.
  PX.comparisonRatio = (stats) => {
    const n = stats?.candidates, done = stats?.checked_files;
    if (!Number.isSafeInteger(n) || n <= 0 || !Number.isSafeInteger(done) || done < 0 || done > n) return null;
    const pct = 100 * done / n;
    return { fraction: done / n, text: pct > 0 && pct < 1 ? '<1%' : `${Math.floor(pct)}%` };
  };
  PX.comparisonDial = (stats) => {
    const value = PX.comparisonRatio(stats);
    if (!value) return PX.icon('copy');
    const detail = `已核对 ${PX.fmt.count(stats.checked_files)} / ${PX.fmt.count(stats.candidates)} 个候选文件`;
    return h('span.check-dial' + (value.fraction === 1 ? '.full' : ''), { title: detail, role: 'img',
      'aria-label': detail, style: { '--ratio': String(value.fraction) } }, h('b.num', value.text));
  };
  const ISSUE_PHASE = { directory: '列出目录', entry: '读取属性', identity: '核对文件信息', sample: '抽样比对', full: '完整比对' };
  const ISSUE_CAUSE = {
    denied: ['拒绝访问', '保留目录权限。若为软件的保护目录，无需处理。'],
    busy: ['正在占用', '先保存工作，正常退出相关应用后再查。'],
    missing: ['位置已不存在', '文件可能已移动或临时文件已被清理。'],
    mtime: ['修改时间不一致', '可能仍在写入，或目录记录尚未更新。文件大小相同也会跳过。'],
    size: ['文件大小变化', '等待写入完成后再查。'],
    protected: ['受保护或离线', '可能经过链接、未下载到本地或无法确认位置。请保留。'],
    replaced: ['原文件已被替换', '路径相同，但文件标识变了。下次查找会重新核对。'],
    unreadable: ['未能读完', '无法确认内容相同，建议先保留。'],
  };
  PX.folderReadNote = (data) => {
    const reason = data?.read_issue;
    if (!reason) return '';
    const detail = ({ link: '路径已变为链接', offline: '内容未在本机就绪', excluded_path: '已在排除范围内' })[reason]
      || ISSUE_CAUSE[reason]?.[0] || '未能读完';
    return data.unavailable ? `当前文件夹无法列出（${detail}）。已隐藏上次扫描的子目录，请核对位置后重新扫描。`
      : `文件列表未能完整读取（${detail}）。只展示已读到的部分，文件夹大小来自上次扫描。`;
  };
  PX.spaceIssueLabel = (code) => code === 'unreadable'
    ? ['未能读完', '未能确定原因。请确认设备仍连接、位置可用，在文件停止变动后重新扫描。']
    : ISSUE_CAUSE[code] || ['读取受限', '请核对后再处理。'];
  PX.spaceReadNote = (stats, admin, beforeElevation = false) => {
    const omitted = stats?.protected ? `已自动跳过 ${PX.fmt.count(stats.protected)} 个保护位置。` : '';
    if (!stats?.denied) return omitted;
    const reasons = Object.entries(stats.read_issues || {}).filter(([code, n]) =>
      ['denied', 'busy', 'missing', 'unreadable'].includes(code) && Number.isSafeInteger(n) && n > 0);
    const detail = reasons.map(([code, n]) => ISSUE_CAUSE[code][0] + ' ' + PX.fmt.count(n) + ' 处').join('、');
    return `${PX.fmt.count(stats.denied)} 个文件夹未能完整读取${detail ? '（' + detail + '）' : ''}。` + omitted +
      (beforeElevation ? '这是提权前的扫描结果，重新扫描可核对当前权限。' :
        !stats.read_issues?.denied ? '' : admin ? '管理员也可能无法列出受保护目录，无需修改权限。'
          : '如需核对权限受限的系统目录，可用管理员模式重新扫描。');
  };
  PX.spaceIssueDetail = (row) => {
    const stage = { attributes: '读取目录属性', list: '列出目录', enumerate: '列出目录时中断',
      entry: row.entry ? '读取这一项的属性' : '读取目录内某一项的属性' };
    const text = Object.hasOwn(stage, row.operation) ? stage[row.operation] : row.entry ? '读取这一项' : '读取文件夹';
    const code = Number.isInteger(row.winerror) && row.winerror > 0 && row.winerror <= 0xffffffff
      ? ' · Windows 错误 ' + row.winerror : '';
    return (row.operation === 'enumerate' ? text : text + '失败') + code;
  };
  PX.readIssues = (stats) => Object.entries(stats?.read_issue_counts || {}).flatMap(([key, n]) => {
    const [stage, code] = key.split(':');
    if (!Object.hasOwn(ISSUE_PHASE, stage) || !Object.hasOwn(ISSUE_CAUSE, code) || !Number.isInteger(n) || n < 1) return [];
    const [label, help] = ISSUE_CAUSE[code];
    return [{ stage, phase: ISSUE_PHASE[stage], code, label, help, n, inBatch: ['sample', 'full'].includes(stage) }];
  }).sort((a, b) => b.n - a.n);
  PX.readIssueTotals = (stats) => {
    const rows = PX.readIssues(stats);
    if (!rows.length || rows.reduce((sum, r) => sum + r.n, 0) !== stats.read_errors) return null;
    const count = (condition) => rows.reduce((sum, r) => sum + (condition(r) ? r.n : 0), 0);
    return { before: count((r) => !r.inBatch), during: count((r) => r.inBatch),
      changed: count((r) => r.inBatch && ['size', 'replaced', 'mtime', 'missing'].includes(r.code)) };
  };
  PX.protectedBuildNote = (stats) => {
    const builds = stats?.managed_build_counts;
    const count = (n) => Number.isSafeInteger(n) && n > 0 ? n : 0;
    const unity = count(builds?.unity), rust = count(builds?.cargo) + count(builds?.external_cargo);
    const python = count(builds?.venv), node = count(builds?.node);
    return [unity && `${PX.fmt.count(unity)} 个 Unity 工程缓存`, rust && `${PX.fmt.count(rust)} 个 Rust 构建目录`,
      python && `${PX.fmt.count(python)} 个 Python 虚拟环境`, node && `${PX.fmt.count(node)} 个 Node.js 依赖目录`]
      .filter(Boolean).join('、');
  };
  PX.reviewLocations = (groups) => {
    const locations = new Map();
    for (const group of groups) {
      const ordinary = PX.hasOrdinaryCopy(group);
      for (const f of group.files) {
        if (!f.place_root || f.refs?.complete !== false) continue;
        const id = f.ref_key || f.place_root.toLowerCase();
        if (!locations.has(id)) locations.set(id, { root: f.place_root, key: f.ref_key, files: [], issues: new Set(), exclusions: new Set() });
        const row = locations.get(id);
        row.files.push(f);
        if (ordinary) row.ordinary = true;
        if (!row.file && PX.canReviewRefs(f)) row.file = f;
        if (!row.largeFile && PX.canReviewLarge(f)) row.largeFile = f;
        for (const reason of f.refs.issues || []) row.issues.add(reason);
        for (const code of f.refs.exclusions || []) row.exclusions.add(code);
      }
    }
    for (const row of locations.values()) {
      if (row.files.every(f => f.ref_boundary)) row.boundary = row.files[0].ref_boundary;
    }
    return [...locations.values()].sort((a, b) => Number(!!b.file) - Number(!!a.file)
      || Number(!!b.ordinary) - Number(!!a.ordinary) || b.files.length - a.files.length);
  };
  // An unfinished report can outlive the only resumable cursor when a different batch starts.
  PX.referenceAction = (report, resumable) => report?.finished ? 'report' : resumable ? 'resume' : report ? 'restart' : 'start';
  PX.duplicateSkips = (stats) => {
    const n = stats?.read_errors, k = stats?.candidate_errors;
    if (!n) return '';
    const count = PX.fmt.count;
    if (n === k) return `查重跳过 ${count(k)} 个候选`;
    return `查重跳过 ${count(n)} 处` + (k > 0 && k < n ? `（含 ${count(k)} 个候选）` : '');
  };
  // These are remaining candidates, never duplicate groups or a savings estimate.
  PX.duplicateQueue = (stats) => {
    const pending = stats?.deferred_files, inside = stats?.deferred_managed_files;
    if (!Number.isSafeInteger(pending) || !Number.isSafeInteger(inside) || inside < 1 || inside > pending) return null;
    const outside = pending - inside, upper = stats.read_upper_bytes, internalBytes = stats.deferred_managed_bytes;
    const valid = Number.isSafeInteger(upper) && Number.isSafeInteger(internalBytes)
      && internalBytes >= 0 && internalBytes <= upper;
    const staged = stats.split_managed === true;
    return { inside, outside, staged, optional: staged && !outside, outsideBytes: valid ? upper - internalBytes : null };
  };
  PX.duplicateQueueTitle = (stats) => {
    const queue = PX.duplicateQueue(stats);
    if (!queue?.staged) return '';
    if (queue.outside) return `优先批次还有 ${PX.fmt.count(queue.outside)} 个候选待比对`;
    if (!stats.checked_files && !stats.candidate_errors) return '本次候选都在程序或工程内';
    if (stats.paused) return '已暂停，剩余候选都在程序或工程内';
    return stats.candidate_errors ? '优先批次已结束，部分文件跳过' : '优先批次已比对';
  };
  PX.duplicateQueueDetail = (stats) => {
    const queue = PX.duplicateQueue(stats);
    if (!queue) return '';
    return `${PX.fmt.count(queue.inside)} 个候选仅在程序或工程内，${queue.staged && stats.continuation_id && !stats.superseded ? '可按需比对' : '尚未比对'}`;
  };
  const comparisonCounts = (stats) => {
    if (!Number.isFinite(stats?.checked_files)) return [];
    const count = PX.fmt.count;
    const queue = PX.duplicateQueue(stats);
    const pending = queue?.staged ? queue.outside : stats.deferred_files;
    const counts = [`同大小候选 ${count(stats.candidates)} 个`, `已核对 ${count(stats.checked_files)} 个`,
      pending ? `${queue?.staged ? '优先批次' : ''}待比对 ${count(pending)} 个` : ''].filter(Boolean).join(' · ');
    return [counts, queue?.staged ? PX.duplicateQueueDetail(stats) : '',
      stats.candidate_errors ? `${count(stats.candidate_errors)} 个已变化或无法读取` : ''];
  };
  PX.duplicateCoverage = stats => comparisonCounts(stats).filter(Boolean).join(' · ');
  PX.duplicateOutcome = ({ stats, groups }, resume = false) => {
    const result = resume ? `本轮新确认 ${PX.fmt.count(stats.added_groups)} 组相同文件`
      : groups.length ? `已确认 ${PX.fmt.count(groups.length)} 组重复文件` : '尚未确认重复组';
    const optional = PX.duplicateQueue(stats)?.optional;
    if (stats.paused) return '已暂停，' + result;
    if (stats.deferred_files) {
      if (optional && stats.continuation_id) return result + '，程序和工程内的文件可按需深入比对';
      return result + `，还有 ${PX.fmt.count(stats.deferred_files)} 个候选待比对`;
    }
    if (stats.candidate_errors || stats.read_errors || stats.file_limit_reached) return result + '，部分文件或位置跳过';
    if (resume) return '续查完成，' + result;
    return groups.length ? result + '，请核对副本用途' : '已比对的文件中没有发现副本';
  };
  PX.duplicateAdditions = (stats) => {
    if (!Number.isFinite(stats?.added_groups)) return '';
    const last = stats.added_groups, total = stats.supplemental_groups;
    return Number.isFinite(total) && total !== last
      ? `续查累计新增 ${PX.fmt.count(total)} 组，本轮新增 ${PX.fmt.count(last)} 组`
      : `续查新增 ${PX.fmt.count(last)} 组`;
  };
  PX.duplicateLimits = (stats) => {
    if (!stats) return '';
    const parts = [];
    const counted = Number.isFinite(stats.checked_files);
    if (stats.file_limit_reached) parts.push(`达到 ${PX.fmt.count(stats.file_limit)} 个文件的上限`);
    if (stats.paused && stats.deferred_files) parts.push('已暂停');
    else if (stats.timed_out) parts.push('本轮内容比对时间已用完');
    const optional = PX.duplicateQueue(stats)?.optional;
    if (stats.deferred_files && !optional) {
      const cap = stats.hash_limit && !stats.paused && !stats.timed_out ? `首轮读取上限 ${PX.fmt.bytes(stats.hash_limit)}` : '';
      if (!counted) parts.push(`${cap && cap + '，'}${PX.fmt.count(stats.deferred_files)} 个候选文件暂未完成比对`);
      else if (cap) parts.push(cap);
    }
    if (stats.truncated && !optional && !parts.length) parts.push('部分内容未比对');
    const other = (stats.read_errors || 0) - (counted ? stats.candidate_errors || 0 : 0);
    if (other > 0) {
      const rows = PX.readIssues(stats).filter((r) => !counted || !r.inBatch);
      parts.push(rows.length && rows.reduce((a, r) => a + r.n, 0) === other
        ? rows.map((r) => `${r.phase}时${r.label} ${PX.fmt.count(r.n)} 处`).join('、')
        : `${PX.fmt.count(other)} 处无法读取或文件已变化`);
    }
    return parts.join(' · ');
  };
  PX.referencePass = (stats) => {
    if (!stats) return '';
    const { reference_completed: done, reference_finished_with_gaps: limited, reference_cut_short: stopped } = stats;
    if (![done, limited, stopped].every(n => Number.isSafeInteger(n) && n >= 0)
        || done + limited + stopped !== stats.reference_locations || !stats.reference_locations) return '';
    return [done && `限定范围查完 ${PX.fmt.count(done)} 个`, limited && `遍历结束但有跳过项 ${PX.fmt.count(limited)} 个`,
      stopped && `到达上限或暂停 ${PX.fmt.count(stopped)} 个`].filter(Boolean).join(' · ');
  };
  PX.referenceProgress = (stats) => {
    const total = stats?.reference_locations, initial = stats?.reference_completed;
    if (!Number.isSafeInteger(total) || total <= 0 || !Number.isSafeInteger(initial) || initial < 0 || initial > total) return null;
    const review = stats.superseded ? null : PX.dupReferences?.progress(stats.scan_id);
    const done = Math.min(total, initial + (review?.complete || 0));
    const protectedCount = Math.min(total - done, review?.protectedCount ?? stats.reference_protected ?? 0);
    return { done, total, reviewed: !!review, partial: review?.partial || 0, waiting: review?.waiting || 0,
      protectedCount, counts: review?.counts };
  };
  PX.referenceNote = (stats, labeled = false) => {
    if (stats?.references_complete !== false) return '';
    const current = PX.referenceProgress(stats);
    if (!current) return labeled ? '部分位置未核对完' : '部分工程引用未核对完';
    const pass = !current.reviewed && PX.referencePass(stats);
    if (pass) return `${labeled ? '' : '工程引用'}共 ${PX.fmt.count(current.total)} 个位置 · ${pass}`;
    const scope = current.reviewed ? (labeled ? '补查后' : '工程引用补查后') : (labeled ? '查重时' : '查重时的工程引用检查');
    const more = current.counts ? current.counts.filter(([id]) => id !== 'checked').map(([, label, n]) => label + ' ' + PX.fmt.count(n))
      : [current.waiting && `${PX.fmt.count(current.waiting)} 个可继续`, current.protectedCount && `按规则跳过 ${PX.fmt.count(current.protectedCount)}`,
        current.partial && !current.protectedCount && `${PX.fmt.count(current.partial)} 个有跳过项`].filter(Boolean);
    return [`${scope}完成了 ${PX.fmt.count(current.done)} / ${PX.fmt.count(current.total)} 个位置`, ...more].join(' · ');
  };
  const REF_GAPS = { budget: '达到本轮读取上限', timeout: '达到时间上限', stopped: '提前停止',
    excluded: '跳过了排除或受保护的位置', unreadable: '有文件或目录无法读取', changed: '文件已变化',
    denied: '系统拒绝访问', busy: '文件正被占用', missing: '位置或文件已不存在',
    offline: '跳过了云端占位或特殊文件', link: '位置经过链接', large: '有文件超过 2 MiB，未检查较大文本',
    oversized: '有 16 至 128 MiB 的文本可另查', too_large: '有文本超过 128 MiB',
    project_config: '可另查指定工程配置', unity_limit: '达到 Unity 标识检查上限', encoding: '有文本无法完整解码',
    location_limit: '达到单个位置的读取上限' };
  const boundaries = { private_config: '可能含凭据的配置', excluded_path: '排除范围', dot_path: '点号开头的文件或目录', managed_path: '工具或应用管理的位置',
    other_account: '其他账户', protected_path: '系统或账户保护', practice: '演练目录', protected_copy: '受保护的副本' };
  const boundaryCodes = (refs) => [...new Set(refs?.exclusions || [])].filter((key) => Object.hasOwn(boundaries, key));
  PX.refKind = (refs, index = 0) => ({ unity: 'Unity 资源标识', path: '工程相对路径' })[refs?.kinds?.[index]] || '同名引用';
  PX.refSources = refs => (refs?.found || []).map((file, i) => PX.refKind(refs, i) + ' · ' + file).join('\n');
  PX.onlyProtected = refs => !!refs?.issues?.length && refs.issues.every(k => k === 'excluded');
  PX.protectedHint = refs => '按规则跳过' + (boundaryCodes(refs).length ? '了' + boundaryCodes(refs).map(k => boundaries[k]).join('、') : '了受保护的位置')
    + '，无需重复补查。请先保留相关副本。';
  PX.referenceGaps = (refs) => {
    const reasons = boundaryCodes(refs);
    return [...(refs?.issues || [])].map((code) => code === 'excluded' && reasons.length
      ? '跳过了' + reasons.map((why) => boundaries[why]).join('、') : REF_GAPS[code]).filter(Boolean).join('、');
  };
  PX.referenceBoundaryHint = (code) => ({
    dot_path: '这类文件可能是隐藏配置或本地凭据。补查会继续跳过它们，请在工程工具中核对后再决定。',
    managed_path: '这些目录由工具或应用管理。重新补查仍会跳过，建议在对应软件中核对用途。',
    protected_path: '操作系统和账户保护仍然有效。请保留相关副本，管理员权限也不会取消这些限制。',
    practice: '演练数据不参与正式检查，不必为了这些目录反复补查。',
    protected_copy: '部分副本受保护，本轮不会读取。请保留这些副本。',
    excluded_path: '排除范围内的内容仍会跳过。可在「设置 → 排除目录」查看自己的排除列表。',
    other_account: '工程位于其他账户中，盘序不会跨账户补查。请保留相关副本。',
    outside_scope: '工程根目录在这次选择的文件夹之外。如需核对，可选择完整工程目录重新查找。',
    denied: 'Windows 拒绝访问。请保留副本，无需为查重修改目录权限。',
    busy: '文件正被程序占用，保存工作并正常退出对应应用后再检查。',
    missing: '可能已移动或清理。请核对工程位置，重新查找后再决定。',
    unavailable: '暂时无法确认位置，请保留相关副本。',
    changed: '请先等下载、编译或同步结束，再重新查找该工程。',
    offline: '不自动下载云端文件。如需检查，请先在对应服务中确认文件已在本机可用。',
    link: '不会沿链接进入其他位置。请先确认链接实际指向哪里。',
    unreadable: '文件可能正被使用，或盘序没有访问权限。请保留副本，等原因消除后再查。',
    oversized: '可单独将查阅上限扩大至 128 MiB。大文本分块读取，可能需要更多时间。',
    too_large: '单个文本超过 128 MiB，请用工程工具查找引用。',
    encoding: '有文本的编码无法识别，请在原工程中检查。盘序不会改写文件。',
    private_config: '已跳过可能存有令牌、密码或本机设置的文件。无需为此重复补查。',
    unity_limit: '工程中的资源标识较多。可缩小范围，或在 Unity 编辑器中核对资源引用。',
    large: '可单独补查 2 到 16 MiB 的文本。盘序会保留已经找到的线索。',
  })[code];
  PX.canReviewRefs = (f) => !!(f.ref_key && f.place_root && !f.ref_boundary && !f.blocked && !f.account && f.refs?.complete === false
    && (f.refs.issues || []).some((code) => ['timeout', 'budget', 'location_limit', 'stopped', 'project_config', 'changed', 'unreadable', 'busy'].includes(code)));
  PX.canReviewLarge = (f) => !!(f.ref_key && f.place_root && !f.ref_boundary && !f.blocked && !f.account && f.refs?.complete === false
    && f.refs.inventory && f.refs.issues?.some(k => k === 'large' || k === 'oversized') && !PX.canReviewRefs(f));
  const gapLabels = { ...boundaries, excluded: '受保护或已排除', large: '2 至 16 MiB', oversized: '16 至 128 MiB', too_large: '超过 128 MiB',
    encoding: '无法解码', unity_limit: '资源标识上限', link: '链接', offline: '云端或特殊文件',
    outside_scope: '工程超出所选范围', denied: 'Windows 拒绝访问', missing: '位置已不存在', busy: '正在占用',
    unreadable: '读取失败', changed: '文件已变化', unavailable: '位置不可用', unknown: '其他限制' };
  PX.boundaryLabel = code => Object.hasOwn(gapLabels, code) ? gapLabels[code] : gapLabels.unavailable;
  PX.reviewBoundary = (row, unavailable) => {
    if (!unavailable.has(row.key)) return row.boundary;
    const code = unavailable.get?.(row.key);
    return Object.hasOwn(gapLabels, code) ? code : 'unavailable';
  };
  // Each root contributes to exactly one bar segment. Reason filters can overlap.
  PX.referenceReview = (rows, reports = new Map(), unavailable = new Set(), resumeKeys = []) => {
    const ready = [], resuming = [], skipped = [], larger = [], protectedRows = [], limited = [], attention = [];
    const causes = new Map(), cursor = new Set(resumeKeys);
    let complete = 0;
    for (const r of rows) {
      const report = reports.get(r.key);
      if (report?.complete) { complete++; continue; }
      const boundary = PX.reviewBoundary(r, unavailable);
      const allowed = !boundary && (r.file || r.largeFile);
      if (allowed && cursor.has(r.key) && !report?.finished) {
        resuming.push(r);
        continue;
      }
      if (allowed && r.file && !report?.finished && !report?.large_only) {
        ready.push(r);
        continue;
      }
      skipped.push(r);
      const issues = report ? Object.values(report.copies).flatMap((c) => c.issues || []) : [...r.issues];
      if (report?.omitted) issues.push('excluded');
      const canQuery = allowed && (report ? report.large_only
        ? !report.finished || !report.extended_size && issues.includes('oversized')
        : report.finished && issues.some(k => k === 'large' || k === 'oversized') : r.largeFile);
      if (canQuery) larger.push(r);
      else if (boundary && Object.hasOwn(boundaries, boundary)) protectedRows.push(r);
      else if (boundary && ['outside_scope', 'link', 'offline'].includes(boundary)) limited.push(r);
      else if (boundary || issues.some(k => ['changed', 'unreadable', 'encoding', 'denied', 'missing', 'busy'].includes(k))) attention.push(r);
      else if (PX.onlyProtected({ issues })) protectedRows.push(r);
      else limited.push(r);
      const codes = new Set(boundary ? [boundary] : issues.filter((k) => Object.hasOwn(gapLabels, k)));
      if (codes.has('excluded')) {
        const reasons = report ? [...new Set(Object.values(report.copies).flatMap(boundaryCodes))] : boundaryCodes(r);
        if (reasons.length) {
          codes.delete('excluded');
          for (const code of reasons) codes.add(code);
        }
      }
      if (!codes.size) codes.add('unknown');
      for (const code of codes) {
        if (!causes.has(code)) causes.set(code, { code, label: gapLabels[code], rows: [] });
        causes.get(code).rows.push(r);
      }
    }
    const hint = resuming.length ? `${PX.fmt.count(resuming.length)} 个位置可继续`
      : ready.length ? `${PX.fmt.count(ready.length)} 个位置可补查`
        : larger.length ? `${PX.fmt.count(larger.length)} 个位置可另查较大文本`
          : attention.length ? `${PX.fmt.count(attention.length)} 个位置需核对 · 查看原因`
            : limited.length ? `${PX.fmt.count(limited.length)} 个位置有跳过项 · 查看原因`
              : protectedRows.length ? `${PX.fmt.count(protectedRows.length)} 个位置按规则跳过 · 查看原因`
                : complete ? '已补查限定范围 · 查看报告' : '本次没有可补查的位置';
    return { ready, resuming, skipped, larger, complete, protectedRows, limited, attention, hint,
      causes: [...causes.values()].sort((a, b) => b.rows.length - a.rows.length) };
  };
  PX.referenceBreakdown = (stats, review) => {
    const listed = review.complete + review.ready.length + review.resuming.length + review.skipped.length;
    const initial = stats?.reference_completed;
    const full = Number.isSafeInteger(initial) && initial >= 0 && listed + initial === stats.reference_locations;
    const counts = [
      ['checked', '查完', review.complete + (full ? initial : 0)], ['waiting', '可继续', review.resuming.length],
      ['ready', '待补查', review.ready.length], ['larger', '可另查大文本', review.larger.length],
      ['protected', '按规则跳过', review.protectedRows.length], ['skipped', '其他限制', review.limited.length],
      ['attention', '需核对', review.attention.length],
    ].filter(([, , n]) => n);
    return { counts, total: full ? stats.reference_locations : listed, full };
  };
  PX.filterReferenceRows = (rows, ready, query) => {
    const key = String(query || '').trim().toLowerCase().replaceAll('/', '\\');
    const shown = key ? rows.filter((r) => r.root.toLowerCase().replaceAll('/', '\\').includes(key)) : rows;
    const allowed = new Set(ready);
    return { shown, actionable: shown.filter((row) => allowed.has(row)) };
  };
  PX.referenceOutcome = (r, largeOnly) => {
    const count = PX.fmt.count;
    const covered = Object.keys(r.reports || {}).length;
    const title = ({
      paused: '已暂停补查', stalled: '最后一轮没有进展，已停止重试',
      time_limit: '已到本次时间上限', round_limit: `已到本次 ${count(r.slices)} 轮上限`,
      unavailable: r.skipped?.length === 1 && r.skipped_reasons
        ? PX.boundaryLabel(r.skipped_reasons[r.skipped[0]]) : '无法进入所选位置，请查看原因',
      finished: r.complete ? `本批 ${count(covered)} 个位置已查完限定范围` : '本批可读范围已查完，仍有跳过项',
    })[r.stop_reason] || '补查结束';
    const next = r.remaining ? `还有 ${count(r.remaining)} 个位置可继续`
      : r.complete ? '' : '建议保留相关副本';
    const detail = [
      `本次查阅 ${count(r.added_files)} 个${largeOnly ? '较大文本' : '文件'}（${PX.fmt.bytes(r.added_bytes)}）`,
      r.saved_locations ? `已加密记录 ${count(r.saved_locations)} 个未完工程的目录标识` : '',
      r.reused ? `累计复用 ${count(r.reused)} 个未变化文本，少读 ${PX.fmt.bytes(r.saved_bytes)}` : '',
      r.shared_files ? `嵌套位置累计复用 ${count(r.shared_files)} 次查阅` : '',
    ].filter(Boolean).join(' · ');
    return { reason: title, title: [title, next].filter(Boolean).join('，'), detail,
      warn: ['stalled', 'unavailable'].includes(r.stop_reason) };
  };
  // A single large project can outlast hundreds of small ones. Show measured
  // progress for this run, including work on folders with no eligible text.
  PX.referencePace = (started) => {
    const history = [];
    return (p, now) => {
      const elapsed = Math.max(0, Math.floor((now - started) / 1000));
      const time = elapsed < 3600 ? PX.fmt.clock(elapsed)
        : `${Math.floor(elapsed / 3600)}:${PX.fmt.clock(elapsed % 3600).padStart(5, '0')}`;
      const files = p.searched || 0, steps = p.steps || 0, bytes = p.bytes || 0;
      if (history.length && (files < history.at(-1).files || steps < history.at(-1).steps)) history.length = 0;
      if (!history.length || elapsed !== history.at(-1).elapsed) history.push({ elapsed, files, steps, bytes });
      while (history.length > 1 && history[1].elapsed <= elapsed - 15) history.shift();
      const first = history[0], span = elapsed - first.elapsed;
      let recent = '';
      if (span >= 2) {
        if (files > first.files) recent = `近 ${span} 秒新查阅 ${PX.fmt.count(files - first.files)} 个文件`
          + (bytes > first.bytes ? ` · ${PX.fmt.bytes(bytes - first.bytes)}` : '');
        else if (steps > first.steps) recent = `近 ${span} 秒新检查 ${PX.fmt.count(steps - first.steps)} 个目录或文件`;
        else if (span >= 15) recent = `近 ${span} 秒暂无新计数，等待本机读取`;
      }
      return { time, recent };
    };
  };
  // Same stages as checkup.dup_progress. Quick checks and full reads alternate by size.
  PX.duplicateProgress = (p, previous = 0, resuming = false) => {
    const count = PX.fmt.count, part = p.total ? Math.min(1, (p.done || 0) / p.total) : 0;
    if (resuming && p.phase === 'refs') return { references: true,
      text: `已核对 ${count(p.done || 0)} / ${count(p.total || 0)} 个位置 · 已查阅 ${count(p.searched || 0)} 个文件`,
      fraction: p.total ? part : null };
    if (resuming) return p.total_files ? {
      text: `本轮已检查 ${count(p.completed_files || 0)} / ${count(p.total_files)} 个候选 · 新确认 ${count(p.confirmed || 0)} 组 · 已读 ${PX.fmt.bytes(p.bytes_done || 0)}`,
      fraction: Math.min(1, (p.completed_files || 0) / p.total_files) }
      : { text: '正在核对上次的待比对清单…', fraction: null };
    if (p.phase === 'refs') return { text: `正在核对工程引用，已查阅 ${count(p.searched || 0)} 个文件`,
      fraction: Math.max(previous, 0.95 + 0.05 * part) };
    if (p.phase === 'full') return { text: `正在比对内容，已读 ${PX.fmt.bytes(p.bytes_done || 0)}`,
      fraction: Math.max(previous, 0.5 + 0.45 * (p.bytes_total ? Math.min(1, (p.bytes_done || 0) / p.bytes_total) : 0)) };
    if (p.phase === 'quick') return { text: `正在快速比对 ${count(p.done || 0)} / ${count(p.total || 0)}`,
      fraction: Math.max(previous, 0.3 + 0.2 * part) };
    return { text: `已找到 ${count(p.files || 0)} 个文件`, fraction: null };
  };
  // a program's icon, or its initial on a colour derived from the name
  PX.avatar = function (name, icon, key) {
    if (icon) return h('img.app-icon', { src: icon, alt: '' });
    let hash = 0;
    for (const ch of name || '?') hash = (hash * 31 + ch.codePointAt(0)) % 360;
    const letter = [...(name || '?').replace(/^(microsoft|the)\s+/i, '')][0] || '?';
    const el = h('span.app-icon.letter', { style: { background: `hsl(${hash} 48% 40%)` }, 'aria-hidden': 'true' }, letter.toUpperCase());
    if (key) el.dataset.avatarKey = key;
    return el;
  };
  PX.patchAvatars = function (scope, got) {
    if (!scope || !got) return;
    for (const el of scope.querySelectorAll('[data-avatar-key]')) {
      const url = got[el.dataset.avatarKey];
      if (url) el.replaceWith(h('img.app-icon', { src: url, alt: '' }));
    }
  };
  PX.searchBox = function (input, query, onClear) {
    if (!input.dataset.escBound) {
      input.dataset.escBound = '1';
      input.addEventListener('keydown', (e) => {
        if (e.key === 'Escape' && input.value && !e.isComposing) {
          e.preventDefault(); e.stopPropagation(); input.value = ''; onClear();
        }
      });
    }
    return h('div.search-box', PX.icon('search', 'search-ic'), input,
      query ? h('button.search-clear', { type: 'button', title: '清除搜索（Esc）', 'aria-label': '清除搜索',
        onclick: () => { input.value = ''; onClear(); input.focus({ preventScroll: true }); } }, PX.icon('x')) : null);
  };
  // IME-safe live search box that preserves focus and caret selection across full DOM redraws
  PX.makeSearch = function (placeholder, onQuery) {
    let query = '', composing = false, pending = false;
    const input = h('input', { type: 'text', placeholder, 'aria-label': placeholder });
    const fire = () => { query = input.value; onQuery(query); };
    input.addEventListener('compositionstart', () => { composing = true; });
    input.addEventListener('compositionend', () => {
      composing = false;
      if (pending || input.value !== query) { pending = false; fire(); }
    });
    input.addEventListener('input', () => { if (!composing) fire(); else pending = true; });
    return {
      input,
      get query() { return query; },
      set query(v) { query = v || ''; if (input.value !== query) input.value = query; },
      get composing() { return composing && typeof document !== 'undefined' && document.activeElement === input; },
      box() { return PX.searchBox(input, query, () => { query = ''; onQuery(''); }); },
      captureFocus() {
        if (typeof document !== 'undefined' && document.activeElement === input) return [input.selectionStart, input.selectionEnd];
        if (input.value !== query) input.value = query;
        return null;
      },
      restoreFocus(sel) {
        if (!sel || !input.isConnected) return;
        input.focus({ preventScroll: true });
        if (sel[0] !== null) { try { input.setSelectionRange(sel[0], sel[1]); } catch (e) { /* ignore */ } }
      },
    };
  };
  // [barClass, tagText, tagKind] when a drive is running low on free space
  PX.driveHealth = function (d) {
    if (!d || !d.total || d.total <= 0 || !Number.isFinite(d.free)) return ['', '', ''];
    const ratio = d.free / d.total;
    const GB = 1024 ** 3;
    if (ratio < 0.05 || (d.system && d.free < 8 * GB)) return ['crit', '空间告急', 'bad'];
    if (ratio < 0.12 || (d.system && d.free < 20 * GB)) return ['tight', '空间紧张', 'warn'];
    return ['', '', ''];
  };
  PX.runOptions = (settings = {}, localOnly = false, configured = true) => ({
    ...settings, ...(localOnly || !configured ? { use_ai: false } : {}),
  });
  PX.spaceAdvice = (chosen) => {
    if (!chosen.length) return { title: '只检查常用位置', detail: '要了解整块磁盘的占用，请先勾选磁盘。你也可以单独整理个人文件。',
      page: 'mine', action: '打开我的文件' };
    const measured = chosen.filter((d) => d.total > 0 && Number.isFinite(d.free));
    if (!measured.length) return { title: '暂无可用容量数据', detail: '检查磁盘是否已连接，再到空间分析中选择可访问的目录。',
      page: 'space', action: '打开空间分析' };
    const rank = (d) => ({ crit: 0, tight: 1 })[PX.driveHealth(d)[0]] ?? 2;
    const d = measured.sort((a, b) => rank(a) - rank(b) || a.free / a.total - b.free / b.total)[0];
    const label = d.letter || PX.displayPath(d.root).replace(/\\$/, '');
    const [, warning] = PX.driveHealth(d);
    if (warning) return { title: `${label} ${warning}`, detail: `仅余 ${PX.fmt.bytes(d.free)}。先检查可重建的缓存，再核对下载目录。不要直接删除系统文件。`,
      page: 'junk', action: '检查垃圾文件' };
    const pct = PX.fmt.pct(d.total - d.free, d.total);
    return { title: `${label} 已用 ${pct}%`, detail: (measured.length > 1 ? '它在所选磁盘中的使用率最高。' : '') +
      '查看占用最大的文件夹，优先整理下载和旧安装包。', page: 'space', action: '打开空间分析' };
  };

  // In the 演练环境 the drives are folders; show 'C:\Users\demo' rather than the folder's real location.
  // Real drives have root === letter + '\', so they pass through unchanged.
  PX.displayPath = function (path) {
    const drives = (PX.state.init && PX.state.init.drives) || [];
    if (!path) return path || '';
    const low = path.toLowerCase();
    for (const d of drives) {
      if (!d.letter) continue;
      const root = d.root.replace(/[\\/]+$/, '');
      if (root.toLowerCase() === d.letter.toLowerCase()) continue;
      if (low === root.toLowerCase()) return d.letter + '\\';
      if (low.startsWith(root.toLowerCase() + '\\')) return d.letter + path.slice(root.length);
    }
    return path;
  };

  // the same inside free text such as a command line ("C:\...\sb\C\Program Files\x.exe" /tray)
  PX.displayText = function (text) {
    let out = text || '';
    for (const d of (PX.state.init && PX.state.init.drives) || []) {
      if (!d.letter) continue;
      const root = d.root.replace(/[\\/]+$/, '');
      if (root.toLowerCase() === d.letter.toLowerCase()) continue;
      let i = out.toLowerCase().indexOf(root.toLowerCase());
      while (i >= 0) {
        out = out.slice(0, i) + d.letter + out.slice(i + root.length);
        i = out.toLowerCase().indexOf(root.toLowerCase(), i + d.letter.length);
      }
    }
    return out;
  };

  // 建议清理度: kept 0-100 for sorting, shown as 0-10 points in three bands
  PX.points = (s) => (s === null || s === undefined ? null : Math.floor(s / 10 + 0.5));
  PX.scoreLevel = (s) => { const p = PX.points(s); return p >= 8 ? 'hi' : p >= 5 ? 'mid' : 'lo'; };
  PX.scoreLabel = (s) => { const p = PX.points(s); return p >= 8 ? '建议清理' : p >= 5 ? '可以考虑' : '看你需要'; };
  // 按分数勾选 (首页): what a threshold, or 'none' (全不选), does to one plan item. true/false: tick/untick;
  // null: a guard holds it back (saves, programs in use, no undo; your files unless included), the user decides
  PX.scoreTick = (it, t, withMine) => {
    if (t === 'none') return false;
    if (PX.manualFile(it) || it.review_changed) return null;
    if (!(it.eligible || (withMine && it.personal))) return null;
    return PX.points(it.score) >= t;
  };
  // which of `order` the current ticks follow (the first that agrees with every item), or null: ticked by hand
  PX.scoreMatch = (items, ticked, withMine, order) => order.find((t) => t !== null && t !== undefined
    && items.every((it) => { const want = PX.scoreTick(it, t, withMine); return want === null || ticked(it) === want; })) || null;
  PX.score = function (score, title) {
    if (score === null || score === undefined) return h('span.score.none');
    const p = PX.points(score);
    const label = `建议清理度 ${p} 分（${PX.scoreLabel(score)}）`;
    const bar = h('i');
    for (let k = 1; k <= 5; k++) bar.appendChild(h('b' + (p >= k * 2 ? '.on' : p >= k * 2 - 1 ? '.half' : '')));
    return h('span.score.' + PX.scoreLevel(score), { title: title ? label + '\n' + title : label, role: 'img', 'aria-label': label },
      bar, h('span.v', String(p)));
  };

  // One selection for the whole app: ticking a junk rule or a file is the same tick on 首页 and on its
  // own page. Junk rules by id, files/folders/duplicate copies by path, startup items by plan id.
  PX.checkupDriveRoots = (drives, options = {}) => {
    const key = (p) => String(p).replace(/\\/g, '/').replace(/\/+$/, '').toLowerCase();
    const roots = options.selected_drives;
    const chosen = roots == null ? null : new Set(Array.isArray(roots) ? roots.filter((p) => typeof p === 'string').map(key) : []);
    return drives.filter((d) => chosen ? chosen.has(key(d.root)) : d.fixed === true)
      .map((d) => d.root);
  };
  PX.checkupAIScopes = [['space', '陌生目录与残留'], ['files', '个人文件'], ['duplicates', '重复副本'], ['startup', '开机启动项'],
    ['apps', '应用卸载建议'], ['services', '第三方服务']];
  // the home switch an AI scope needs (switched off, the scope has nothing to look at) and what to say then
  PX.checkupScopeParent = { space: ['space_scan', '空间扫描已关'], duplicates: ['duplicates', '查重已关'],
    apps: ['apps_services', '应用与服务已关'], services: ['apps_services', '应用与服务已关'] };

  // A check-up's coverage is tied to that run, never to switches changed afterwards.
  PX.checkupCoverage = (plan, continuing = false) => {
    const opts = plan.options || {}, cov = plan.coverage || {}, ai = plan.ai?.scopes || [];
    const space = cov.space, dup = cov.duplicates, startup = cov.startup;
    const refNote = PX.referenceNote(dup, true), limits = PX.duplicateLimits(dup);
    const reference = PX.referenceProgress(dup);
    const optional = PX.duplicateQueue(dup)?.optional && dup.continuation_id && !dup.superseded;
    const missing = (dup?.deferred_files && !optional) || dup?.candidate_errors || limits || (refNote && (!reference || reference.done + reference.protectedCount < reference.total));
    const personal = plan.personal_scan || {};
    const [counts, deferred, skipped] = comparisonCounts(dup);
    const scope = opts.cross_drive_duplicates === false ? '只比较同一磁盘内的副本' : '包括跨盘副本';
    const details = opts.duplicates === false || continuing ? [] : [
      ['内容比对', [scope, counts].filter(Boolean).join(' · ')],
      ['分步保留', deferred],
      ['读取限制', [skipped, limits].filter(Boolean).join(' · ')],
      ['工程引用', refNote],
      ['另行保护', PX.protectedBuildNote(dup)],
      ['体检记录', dup?.superseded ? '以上是体检时的记录，工具页已重新查找' : ''],
    ].filter(([, text]) => text);
    return [
      { page: 'junk', name: '垃圾清理', status: cov.junk?.unavailable ? '有跳过项' : '已检查',
        note: `按缓存和临时文件规则检查${cov.junk ? ` · ${cov.junk.rules} 条规则` : ''}`
          + (cov.junk?.refreshed_at ? ' · 单独重扫于 ' + PX.fmt.datetime(cov.junk.refreshed_at) : '') },
      { page: 'space', name: '空间分析 · 大文件', status: !space ? '未检查'
        : space.incomplete && (space.denied || !space.protected) ? '有跳过项' : '已检查',
        note: space ? [space.files != null && `已统计 ${PX.fmt.count(space.files)} 个文件`,
          space.denied > 0 && `${PX.fmt.count(space.denied)} 处无法读取`,
          space.cloud_files > 0 && `跳过 ${PX.fmt.count(space.cloud_files)} 个云端占位文件`,
          space.protected > 0 && `自动跳过 ${PX.fmt.count(space.protected)} 个保护位置`,
          space.incomplete && !space.protected && !space.denied && !space.cloud_files && '部分位置已跳过',
          '大文件复用本次扫描'].filter(Boolean).join(' · ') : '本次未启用空间扫描', skipped: !space, extra: ['large', '大文件'] },
      { page: 'mine', name: '我的文件', status: personal.truncated || personal.accounts_denied?.length ? '部分完成' : '已检查',
        note: `已查看 ${PX.fmt.count(personal.files || plan.stats?.insight_files || 0)} 个文件 · 个人文件由你决定`
          + ((personal.accounts || []).length ? ` · 含其他账户：${personal.accounts.join('、')}` : '') },
      { page: 'dups', name: '重复文件', status: opts.duplicates === false ? '未检查' : continuing ? '正在比对' : missing ? '部分完成' : optional ? '可深入比对' : reference?.protectedCount ? '有保护项' : '已检查',
        note: opts.duplicates === false ? '本次未启用查重' : continuing
          ? `本轮开始时有 ${PX.fmt.count(dup.deferred_files)} 个候选文件待比对，完成或暂停后更新统计。`
          : details.map(([key, value]) => key + ' ' + value).join(' · '),
        details,
        action: continuing ? '查看进度' : dup?.superseded ? '查看新结果' : '', skipped: opts.duplicates === false },
      startupRow(startup, cov.services, ai),
      appsRow(cov.apps, ai),
    ];
  };
  // 开机与服务: the startup items always, third-party services when 「检查应用与服务」 was on
  function startupRow(startup, services, ai) {
    const first = startup?.error ? '启动项读取失败' : `开机启动项${startup ? ` ${startup.count} 个` : '已读取'}`
      + (ai.includes('startup') ? `，AI 解释了 ${startup?.ai_count || 0} 个` : '，未进行 AI 复核');
    const second = !services ? '服务需单独检查' : services.error ? '服务读取失败'
      : `第三方服务 ${services.count} 个` + (ai.includes('services') ? `，AI 解释了 ${services.ai_count || 0} 个` : '')
        + (services.suggested ? `，${services.suggested} 个建议改为手动` : '') + (ai.includes('services') ? '' : '，未进行 AI 复核');
    return { page: 'startup', name: '开机与服务', note: first + '；' + second, action: '查看启动项', extra: ['services', '查看服务'],
      status: !services ? '部分覆盖' : startup?.error || services.error ? '有跳过项' : '已检查' };
  }
  // 应用: residues and registrations come from the space scan; the programs themselves with 「检查应用与服务」
  function appsRow(apps, ai) {
    if (!apps) return { page: 'apps', name: '应用', status: '未覆盖', note: '应用占用、使用情况和卸载建议需单独检查', skipped: true };
    const listed = typeof apps.listed === 'number';
    const parts = [listed ? `${apps.listed} 个程序` + (ai.includes('apps') ? `，AI 解释了 ${apps.ai_count || 0} 个` : '，未进行 AI 复核')
      + (apps.suggested ? `，${apps.suggested} 个可以考虑卸载` : '') : null,
    apps.residues ? `软件残留 ${apps.folders} 项` : '本次未扫描残留目录', `可疑登记 ${apps.registry} 项`].filter(Boolean);
    return listed
      ? { page: 'apps', name: '应用', status: apps.error ? '有跳过项' : apps.residues ? '已检查' : '部分覆盖', action: '查看应用', extra: ['residues', '软件残留'], note: parts.join('、') }
      : { page: 'residues', name: '应用', status: '部分覆盖', action: '查看残留', extra: ['apps', '应用列表'], note: parts.join('、') + '；卸载建议需单独分析' };
  }
  // What the navigation says next to a tool: [mark, tooltip, kind]. mark: a short figure, true (checked, nothing
  // to put a number on) or null (no results yet). Only 垃圾清理's figure is space you get back (green); the others
  // are 「found, worth a look」 and stay quiet. ``junkTicked``: the junk page's own total of what is ticked.
  PX.planRuleBytes = (plan, rules) => plan.items.reduce((sum, it) =>
    it.kind === 'rule' && it.status === 'pending' && !it.blocked && rules.has(it.rule)
      ? sum + (it.size || 0) : sum, 0);
  PX.navMark = (id, info, junkTicked) => {
    if (!info) return [null, '', ''];
    const size = (n) => (n >= 1024 * 1024 ? PX.fmt.bytes(n) : null);
    const items = (n) => (n ? `${n} 项` : null);
    if (id === 'junk') {
      const explicit = junkTicked != null;
      const ticked = explicit ? junkTicked : info.size;
      const label = explicit ? '已选' : '建议清理';
      if (explicit && !ticked && info.found) return [true, `已检查 · 发现 ${PX.fmt.bytes(info.found)}，当前未选中可估算的清理项`, ''];
      if (ticked && !size(ticked)) return [true, `已检查 · ${label} ${PX.fmt.bytes(ticked)}`, ''];
      return size(ticked) ? [size(ticked), `已检查 · ${label} ${size(ticked)}` + (info.found > ticked ? `，共发现 ${PX.fmt.bytes(info.found)}` : ''), 'gain']
        : [true, size(info.found) ? `已检查 · 发现 ${size(info.found)}，都需要你确认` : '已检查 · 没有发现可清理的垃圾', ''];
    }
    if (id === 'mine') return size(info.size) ? [size(info.size), `已整理 · ${info.count} 个文件值得看看，共 ${size(info.size)}`, '']
      : [true, info.count ? `已整理 · ${info.count} 项值得看看` : '已整理 · 没有需要注意的文件', ''];
    if (id === 'dups') {
      const label = info.count ? `${PX.fmt.count(info.count)} 组` : '';
      const tip = label ? `已确认 ${label}重复文件` + (size(info.size) ? `，每组留一份时其余副本约占 ${size(info.size)}` : '')
        : info.pending ? '尚未确认重复组' : '已比对的文件中没有发现副本';
      if (info.pending && info.split_managed && info.pending === info.internal && info.can_continue) {
        return [info.incomplete ? '有遗漏' : label || '可深查',
          `${tip} · ${PX.fmt.count(info.internal)} 个程序或工程内的候选可按需比对` + (info.incomplete ? ' · 有未检查的位置或文件' : ''), ''];
      }
      if (info.pending) return [info.can_continue ? '可续查' : '待复查',
        `${tip} · ${PX.fmt.count(info.pending)} 个候选文件待比对` + (info.can_continue ? '' : '，需重新查找'), ''];
      if (info.incomplete) return [label || '有遗漏', tip + ' · 有未检查的位置或文件', ''];
      return [label || true, tip, ''];
    }
    if (id === 'apps') return items(info.count) ? [items(info.count), `已检查 · ${info.count} 项可以考虑卸载或清理残留` + (size(info.size) ? `（残留 ${size(info.size)}）` : ''), '']
      : [true, '已检查 · 没有卸载或残留方面的建议', ''];
    if (id === 'startup') return items(info.count) ? [items(info.count), `已检查 · ${info.count} 项建议不必开机自动运行`, '']
      : [true, '已检查 · 没有需要调整的启动项或服务', ''];
    if (id === 'space') return [true, '已扫描' + (size(info.size) ? ` · 统计了 ${size(info.size)}` : ''), ''];
    if (id === 'large') return [true, '已有结果 · 来自空间扫描', ''];
    return [null, '', ''];
  };
  PX.checkupAIReady = (init) => {
    const ai = init.settings.ai;
    const preset = init.presets?.find((p) => p.id === ai.preset);
    if (!(ai.model || '').trim()) return false;
    if (preset?.requires_login || ai.preset === 'chatgpt') return !!init.has_login;
    return !!init.has_key || preset?.needs_key === false || ai.preset === 'ollama';
  };
  PX.configureModel = async () => {
    const ai = PX.state.init.settings.ai;
    const preset = PX.state.init.presets.find((p) => p.id === ai.preset);
    const message = preset?.requires_login ? '请先授权使用 ChatGPT 订阅，并选择可用的模型。'
      : preset?.local ? '请先启动本机模型服务，在设置中读取模型列表并选择模型。'
        : '可以连接本机模型、授权使用 ChatGPT 订阅，或配置服务商的 API Key。';
    if (await PX.confirm({ title: '先配置模型', body: h('div', message), ok: '去设置' })) PX.go('settings', { top: true, section: 'ai' });
  };
  // A strict allowlist of numeric counters. No paths, user-entered text, provider data or filenames.
  PX.inquirySummary = (plan, dups, impact) => {
    const space = plan?.coverage?.space;
    const original = plan?.coverage?.duplicates;
    const fresh = dups?.stats && (!plan || original?.superseded || (original?.scan_id && dups.stats.scan_id === original.scan_id));
    const stats = fresh ? dups.stats : original?.superseded ? null : original;
    const coverage = PX.referenceProgress(stats);
    const lines = ['我在 Windows 上用盘序检查磁盘。请帮我判断下一步先核对什么，并解释风险。'];
    const count = (name, value) => {
      if (Number.isSafeInteger(value) && value >= 0) lines.push(`${name} ${value}${name.endsWith('组数') ? ' 组' : ''}`);
    };
    const bytes = (name, value) => {
      if (Number.isSafeInteger(value) && value > 0) lines.push(`${name}约 ${PX.fmt.bytes(value)}`);
    };
    count('已统计文件数', space?.files);
    count('空间检查无法读取的位置', space?.denied);
    if (plan && impact) {
      count('方案中已选的永久清理项数', impact.directCount);
      bytes('其中可估算的直接释放量', impact.direct);
      if (impact.unmeasured) count('另有无法估算的项目数', impact.unmeasured);
      if (impact.binCount) count('已选移入回收站的项目数（不会立即释放空间）', impact.binCount);
      bytes('移入回收站的文件合计', impact.bin);
      if (impact.changes) count('已选的系统设置变更数', impact.changes);
    }
    count('已确认内容相同的组数', fresh ? dups.groups?.length ?? stats.groups : stats?.groups);
    count('同大小候选数', stats?.candidates);
    count('已核对的候选数', stats?.checked_files);
    count('待比对候选文件数', stats?.deferred_files);
    if (PX.duplicateQueue(stats)) count('其中仅在程序或工程内的候选数', stats.deferred_managed_files);
    count('查重读取异常数', stats?.read_errors);
    const issues = PX.readIssueTotals(stats);
    if (issues?.before) count('其中列入候选前跳过的位置数', issues.before);
    if (issues?.changed) count('其中已变化或消失的候选数', issues.changed);
    count('工程引用在限定范围内查完的位置数', coverage?.done ?? stats?.reference_completed);
    count('工程引用涉及位置数', stats?.reference_locations);
    if (!coverage?.reviewed && PX.referencePass(stats)) {
      count('工程遍历结束但有跳过项的位置数', stats.reference_finished_with_gaps);
      count('工程引用到达上限或暂停的位置数', stats.reference_cut_short);
    }
    if (coverage?.protectedCount) count('工程引用仅按规则跳过的位置数', coverage.protectedCount);
    if (coverage?.partial) count('补查后仍有跳过项的位置数', coverage.partial);
    if (coverage?.waiting) count('可继续补查的位置数', coverage.waiting);
    if (Number.isSafeInteger(stats?.wasted) && stats.wasted > 0) {
      lines.push(`每组留一份后其他副本合计约 ${PX.fmt.bytes(stats.wasted)}，其中可能包括需要保留的程序和工程文件。`);
    }
    if (lines.length === 1) lines.push('暂时没有可用的扫描统计，请先给出检查步骤。');
    lines.push('请优先给出可撤销的做法。不要假设重复副本可以删除，缺少依据时说明还需核对什么。');
    return lines.join('\n');
  };
  PX.checkupAIEnabled = (options = {}) => options.use_ai !== false && PX.checkupAIScopes.some(([key]) =>
    options.ai_scopes?.[key] !== false && (!PX.checkupScopeParent[key] || options[PX.checkupScopeParent[key][0]] !== false));

  PX.sel = {
    rules: new Set(), paths: new Set(), items: new Set(),
    export() { return Object.fromEntries(['rules', 'paths', 'items'].map((k) => [k, [...this[k]]])); },
    restore(value) {
      for (const k of ['rules', 'paths', 'items']) this.replace(this[k], (value?.[k] || []).filter((v) => typeof v === 'string'));
    },
    reconcileRules(rows) {
      const stable = new Set(rows.filter((r) => r.available && !r.blocked && !r.scope_blocked
        && !(r.reset_pick ?? r.review_changed))
        .map((r) => r.id));
      for (const id of this.rules) if (!stable.has(id)) this.rules.delete(id);
    },
    keyOf(it) {
      if (it.kind === 'rule') return ['rules', it.rule];
      if (it.kind === 'paths' && it.paths && it.paths.length === 1) return ['paths', it.paths[0]];
      return ['items', it.id];
    },
    has(it) {
      if ((it.kind === 'paths' || it.kind === 'dup') && it.paths && it.paths.length) return it.paths.every((p) => this.paths.has(p));
      const [s, k] = this.keyOf(it); return this[s].has(k);
    },
    set(it, on) {
      if ((it.kind === 'paths' || it.kind === 'dup') && it.paths && it.paths.length) {
        for (const p of it.paths) { if (on) this.paths.add(p); else this.paths.delete(p); }
        return;
      }
      const [s, k] = this.keyOf(it); if (on) this[s].add(k); else this[s].delete(k);
    },
    replace(set, values) { set.clear(); for (const v of values) set.add(v); },
  };

  // horizontal bars, one row per category, each split into stacked parts (magnitude + part-to-whole);
  // rows: [{label, parts: [{value, cls, title}], onclick}], legend: [[cls, label]]
  PX.barList = function (rows, legend) {
    const max = Math.max(1, ...rows.map((r) => r.parts.reduce((s, p) => s + p.value, 0)));
    const wrap = h('div.barlist');
    if (legend && legend.length > 1) {
      wrap.appendChild(h('div.barlist-legend', legend.map(([cls, label]) => h('span', h('i.sw.' + cls), label))));
    }
    for (const r of rows) {
      const total = r.parts.reduce((s, p) => s + p.value, 0);
      const track = h('div.bl-track');
      for (const p of r.parts) {
        if (p.value > 0) track.appendChild(h('i.' + p.cls, { style: { width: (p.value / max) * 100 + '%' }, title: p.title || '' }));
      }
      wrap.appendChild(h(r.onclick ? 'button.bl-row' : 'div.bl-row.static', { type: r.onclick ? 'button' : null, onclick: r.onclick,
        title: [r.label, ...r.parts.map((p) => p.title)].filter(Boolean).join('\n') },
        h('span.bl-label', r.icon || null, h('span.bl-text', r.label)), track, h('span.bl-value', r.valueText || PX.fmt.bytes(total))));
    }
    return wrap;
  };

  // a headline number with a caption and a thin part-of bar
  PX.statTile = function ({ cls, label, value, sub, part, onclick }) {
    return h((onclick ? 'button.stat-tile' : 'div.stat-tile.static') + (cls ? '.' + cls : ''), { type: onclick ? 'button' : null, onclick },
      h('div.st-label', cls ? h('i.sw.' + cls) : null, label), h('div.st-value', value), h('div.st-sub', sub),
      part !== undefined ? h('div.st-bar', h('i', { style: { width: Math.round(Math.max(0, Math.min(1, part)) * 100) + '%' } })) : null);
  };
  // a chart card: title, an optional note after it, then the chart
  PX.chartCard = (title, note, chart) => h('div.ov-chart', h('div.ov-chart-title', title, note ? h('span.ov-note', note) : null), chart);
  // a thin bar under a size, relative to the largest one in the list
  PX.meter = (frac, cls) => h('i.meter', h('i' + (cls ? '.' + cls : ''), { style: { width: Math.max(2, Math.round(Math.min(1, frac || 0) * 100)) + '%' } }));
  // bring a row or section into view and mark it for a moment (chart rows jump to what they stand for)
  PX.flash = function (el) {
    if (!el) return;
    el.scrollIntoView({ block: 'start', behavior: 'smooth' });
    el.classList.remove('flash');
    void el.offsetWidth;
    el.classList.add('flash');
  };
  // A path on one line. When it does not fit, its middle gives way: the start (drive, top folders) and the
  // file or folder name stay, as in Explorer's address tooltips -- cutting the end would hide the name. The whole
  // path is in the tooltip, and copying the text copies all of it.
  PX.pathText = function (path, shown) {
    const text = shown || PX.displayPath(path || '');
    const cut = text.lastIndexOf('\\', text.length - 2);
    return h('span.path-text', { title: PX.displayPath(path || '') },
      cut > 0 ? h('span.pt-head', text.slice(0, cut)) : null, h('span.pt-tail', cut > 0 ? text.slice(cut) : text));
  };

  // 「在资源管理器中显示」: a file is selected in its folder, a folder opened; a path that is gone (cleaned,
  // in the Recycle Bin) opens the nearest folder that is still there
  PX.reveal = async function (path) {
    try {
      const r = await PX.api.call('reveal', { path });
      if (r && r.missing) PX.toast('它已经不在原来的位置了，打开了它所在的文件夹');
    } catch (e) { PX.fail(e); }
  };
  PX.revealButton = (path, label) => h('button.btn.quiet.small.reveal', { type: 'button', title: '在资源管理器中显示',
    'aria-label': '在资源管理器中显示', onclick: (e) => { e.stopPropagation(); PX.reveal(path); } }, PX.icon('folder'), label || null);
  PX.copyText = async function (text, msg = '已复制路径') {
    if (!text) return;
    try {
      await navigator.clipboard.writeText(text);
    } catch (e) {
      const area = document.body.appendChild(h('textarea', { style: { position: 'fixed', opacity: '0' } }));
      area.value = text;
      area.select();
      document.execCommand('copy');
      area.remove();
    }
    PX.toast(msg);
  };
  PX.copyPathButton = (path, label, spec = 'button.btn.quiet.small.reveal') => (path ? h(spec, { type: 'button',
    title: '复制路径', 'aria-label': '复制路径',
    onclick: (e) => { e.stopPropagation(); PX.copyText(PX.displayPath(path), '已复制路径'); } },
  PX.icon('copy'), label || null) : null);
  PX.excludeButton = function (path, onChanged, label = '加入排除') {
    if (!path) return null;
    return h('button.btn.quiet.small', {
      type: 'button',
      title: '加入「设置 > 排除的位置」，以后不再建议清理',
      onclick: async (e) => {
        e.stopPropagation();
        const wasTicked = PX.sel.paths.has(path);
        try {
          const r = await PX.api.call('exclude_path', { path });
          PX.dupReferences?.clear();
          if (r && r.settings) PX.state.init.settings = r.settings;
          PX.sel.paths.delete(path);
          if (onChanged) await onChanged(r);
          PX.toast('已加入排除位置，以后不再建议清理', false, {
            label: '撤销',
            onClick: async () => {
              try {
                const u = await PX.api.call('unexclude_path', { path: (r && r.path) || path });
                PX.dupReferences?.clear();
                if (u && u.settings) PX.state.init.settings = u.settings;
                if (wasTicked) PX.sel.paths.add(path);
                if (onChanged) await onChanged(u);
                PX.toast('已取消排除');
              } catch (err) { PX.fail(err); }
            },
          });
        } catch (err) { PX.fail(err); }
      },
    }, PX.icon('lock'), label);
  };

  // 「打开」: like a double-click in Explorer -- for documents, pictures, video, archives. Opening a program, an
  // installer, a script or a shortcut would run it, so those have no 「打开」 (the same list as api.RUNS_CODE)
  const RUNS_CODE = new Set(['.exe', '.com', '.scr', '.pif', '.cpl', '.msi', '.msix', '.msixbundle', '.msp', '.appx',
    '.appxbundle', '.application', '.appref-ms', '.bat', '.cmd', '.ps1', '.psm1', '.ps2', '.msh', '.vbs', '.vbe', '.js',
    '.jse', '.wsf', '.wsh', '.hta', '.jar', '.lnk', '.url', '.reg', '.inf', '.msc', '.sys', '.dll', '.ocx', '.py', '.pyw',
    '.pyz', '.sh', '.chm', '.diagcab', '.scf', '.settingcontent-ms', '.library-ms', '.searchconnector-ms', '.xll', '.xbap']);
  PX.canOpen = (path) => !RUNS_CODE.has(((path || '').replace(/[. ]+$/, '').match(/\.[^.\\/]+$/) || [''])[0].toLowerCase());
  PX.openPath = async function (path) {
    try { await PX.api.call('open_path', { path }); } catch (e) { PX.fail(e); }
  };
  PX.openButton = (path, label) => (PX.canOpen(path) ? h('button.btn.quiet.small.open-btn', { type: 'button',
    title: '打开（和在资源管理器里双击一样）', 'aria-label': '打开', onclick: (e) => { e.stopPropagation(); PX.openPath(path); } },
  PX.icon('open'), label || null) : null);
  // the two buttons a file gets (a folder: just showing it, which opens it)
  PX.pathButtons = (path, isDir) => h('div.row-actions', isDir ? null : PX.openButton(path), PX.revealButton(path));

  // the icon Explorer shows for a file or folder: a placeholder now, the real icon once loaded (type icons by
  // extension; programs and shortcuts their own icon)
  const iconCache = new Map();
  const iconWanted = new Set();
  let iconTimer = null;
  const iconKey = (path, isDir) => {
    if (isDir) return 'folder';
    const ext = ((path || '').match(/\.[^.\\/]{1,16}$/) || [''])[0].toLowerCase();
    return ext === '.exe' || ext === '.lnk' ? 'file:' + path : ext || '.';
  };
  function iconImg(url) { return h('img.file-ic', { src: url, alt: '', 'aria-hidden': 'true', draggable: false }); }
  async function loadIcons() {
    iconTimer = null;
    const keys = [...iconWanted].slice(0, 180);
    for (const k of keys) iconWanted.delete(k);
    const types = keys.filter((k) => !k.startsWith('file:'));
    const files = keys.filter((k) => k.startsWith('file:')).map((k) => k.slice(5));
    let got = {};
    try {
      const [t, f] = await Promise.all([types.length ? PX.api.call('type_icons', { kinds: types }) : {},
        files.length ? PX.api.call('file_icons', { files }) : {}]);
      got = Object.assign({}, t, Object.fromEntries(Object.entries(f).map(([p, u]) => ['file:' + p, u])));
      // a program without an icon of its own: the one Explorer shows for any program (or shortcut)
      const bare = files.filter((p) => !got['file:' + p]);
      const exts = [...new Set(bare.map((p) => p.slice(p.lastIndexOf('.')).toLowerCase()))];
      if (exts.length) {
        const generic = await PX.api.call('type_icons', { kinds: exts });
        for (const p of bare) got['file:' + p] = generic[p.slice(p.lastIndexOf('.')).toLowerCase()];
      }
    } catch (e) { /* placeholders stay */ }
    for (const k of keys) {
      iconCache.set(k, got[k] || null);
      if (iconCache.size > 768) iconCache.delete(iconCache.keys().next().value);
    }
    for (const el of document.querySelectorAll('[data-icon-key]')) {
      const url = got[el.dataset.iconKey];
      if (url) el.replaceWith(iconImg(url));
    }
    if (iconWanted.size && !iconTimer) iconTimer = setTimeout(loadIcons, 30);
  }
  PX.fileIcon = function (path, isDir) {
    const key = iconKey(path, isDir);
    const url = iconCache.get(key);
    if (url) return iconImg(url);
    const ph = PX.icon(isDir ? 'folder' : 'file', 'file-ic');
    if (url === undefined) {
      ph.dataset.iconKey = key;
      iconWanted.add(key);
      if (!iconTimer) iconTimer = setTimeout(loadIcons, 30);
    }
    return ph;
  };

  // the score bands as chart parts (colours match the score pips)
  PX.SCORE_LEGEND = [['s-hi', '8–10 建议清理'], ['s-mid', '5–7 可以考虑'], ['s-lo', '0–4 看你需要']];
  PX.big = function (n, cls) {
    const [v, u] = PX.fmt.split(n);
    return h('span.num' + (cls ? '.' + cls : ''), v, h('small', u));
  };

  PX.kindColor = function (kind) {
    const map = { system: '--c-system', program: '--c-program', personal: '--c-personal', appdata: '--c-appdata',
      cache: '--c-cache', cloud: '--c-cloud', vdisk: '--c-other', game: '--c-other', dev: '--c-other' };
    return 'var(' + (map[kind] || '--c-unknown') + ')';
  };
  PX.KIND_LEGEND = [['system', '系统'], ['program', '程序'], ['personal', '个人文件'], ['appdata', '应用数据'],
    ['cache', '可清理'], ['cloud', '云同步'], ['dev', '开发 / 游戏 / 虚拟磁盘'], ['unknown', '未识别']];

  // --- toast ---
  let toastWrap;
  // action: {label, onClick} -- a button in the message (it then stays a little longer)
  PX.toast = function (msg, isError, action) {
    if (!toastWrap) toastWrap = document.body.appendChild(h('div.toast-wrap', { role: 'status', 'aria-live': 'polite' }));
    // slides in; fades out before it is removed
    const leave = () => { if (!t.classList.contains('out')) { t.classList.add('out'); setTimeout(() => t.remove(), 200); } };
    const t = toastWrap.appendChild(h('div.toast' + (isError ? '.err' : ''), h('span', msg),
      action ? h('button.toast-btn', { type: 'button', onclick: () => { leave(); action.onClick(); } }, action.label) : null));
    setTimeout(leave, action ? 9000 : isError ? 6000 : 3200);
  };
  PX.fail = (err) => PX.toast(err && err.message ? err.message : String(err), true);

  // --- modal ---
  // locked: a dialog about work in progress -- a click beside it or Esc must not hide it (the work goes on unseen)
  // A fast click can arrive before the bridge returns a job id. Latch it for that job only.
  PX.cancelOnStart = (line, waiting, cancel = (id) => PX.api.cancel(id)) => {
    let id, clicked, sent = false;
    const send = async () => {
      if (!id || !clicked || sent) return;
      sent = true;
      try {
        if (await cancel(id) === false) line.textContent = '任务已结束，正在读取结果…';
      } catch (err) {
        line.textContent = '未能请求停止，请重试。';
        clicked.disabled = false;
        sent = false;
        clicked = null;
      }
    };
    return {
      started(value) { id = value; return send(); },
      async stop(button) {
        if (!clicked) {
          clicked = button;
          button.disabled = true;
          line.textContent = waiting;
          await send();
        }
        return false;
      },
    };
  };

  PX.modal = function ({ title, body, actions, wide, onClose, locked, initialFocus, canClose }) {
    const layer = document.getElementById('layer');
    const modalInert = (value) => {
      // Keep the native caption controls usable during a locked progress dialog.
      const targets = document.body.classList.contains('native-controls')
        ? '#main, #rail, #appbar > :not(.window-controls, .appbar-drag)' : '#app';
      if (value) {
        for (const el of document.querySelectorAll(targets)) {
          if (!el.inert) { el.inert = true; el.dataset.modalInert = '1'; }
        }
      } else {
        for (const el of document.querySelectorAll('[data-modal-inert]')) {
          el.inert = false;
          delete el.dataset.modalInert;
        }
      }
    };
    const prevFocus = document.activeElement;
    const under = layer.querySelector('.backdrop:not([inert])');
    modalInert(true);
    if (under) under.inert = true;
    const foot = h('div.foot');
    const box = h('div.modal' + (wide ? '.wide' : ''), { role: 'dialog', tabindex: -1, 'aria-modal': 'true', 'aria-label': title },
      h('h3', title), h('div.body', body), foot);
    const back = h('div.backdrop', box);
    let closed = false, pending = false;
    function close(value) {
      if (closed) return;
      closed = true;
      const wasActive = !back.inert;
      back.remove();
      document.removeEventListener('keydown', onKey);
      const remaining = [...layer.querySelectorAll('.backdrop')].pop();
      if (remaining) remaining.inert = false;
      else modalInert(false);
      if (wasActive) {
        if (prevFocus?.isConnected && !prevFocus.closest('[inert]')) prevFocus.focus({ preventScroll: true });
        else (remaining?.querySelector('.modal') || document.getElementById('main'))?.focus({ preventScroll: true });
      }
      if (onClose) onClose(value);
    }
    function onKey(e) {
      if (back.inert || closed || e.isComposing || e.defaultPrevented) return;
      if (e.key === 'Escape' && !locked && !pending && (!canClose || canClose())) { e.preventDefault(); close(false); return; }
      if (e.key !== 'Tab') return;
      const stops = [...box.querySelectorAll('button,input,textarea,select,summary,a[href],[tabindex]')]
        .filter((el) => el.tabIndex >= 0 && !el.disabled && el.getClientRects().length && !el.closest('[inert]'));
      const at = stops.indexOf(document.activeElement);
      if (at < 0 || (e.shiftKey ? at === 0 : at === stops.length - 1)) {
        e.preventDefault();
        (stops[e.shiftKey ? stops.length - 1 : 0] || box).focus();
      }
    }
    document.addEventListener('keydown', onKey);
    back.addEventListener('mousedown', (e) => { if (e.target === back && !locked && !pending && (!canClose || canClose())) close(false); });
    for (const a of actions || []) {
      if (a.spacer) { foot.appendChild(h('div.grow', a.node || null)); continue; }
      const btn = h('button.btn' + (a.kind ? '.' + a.kind : ''), { type: 'button', disabled: !!a.disabled }, a.label);
      btn.addEventListener('click', async () => {
        if (closed || pending) return;
        pending = true;
        foot.setAttribute('aria-busy', 'true');
        try {
          if (a.onClick && await a.onClick(btn) === false) return;
          close(a.value !== undefined ? a.value : true);
        } catch (err) { PX.fail(err); }
        finally { pending = false; foot.removeAttribute('aria-busy'); }
      });
      foot.appendChild(btn);
      a.ref?.(btn);
    }
    layer.appendChild(back);
    // Start on the safe action. Pressing Enter as a confirmation opens must not execute it.
    (initialFocus || foot.querySelector('.btn:not(:disabled)') || box).focus({ preventScroll: true });
    return { close, box };
  };
  PX.confirm = function ({ title, body, ok = '确定', okKind = 'primary', cancel = '取消', wide }) {
    return new Promise((resolve) => {
      PX.modal({ title, body, wide, onClose: resolve,
        actions: [{ label: cancel, value: false }, { label: ok, kind: okKind, value: true }] });
    });
  };

  // The complete list stays available even for a very large selection.
  PX.reviewList = (items, render, pageSize = 50) => {
    const list = h('div.confirm-list', { tabIndex: 0, role: 'region', 'aria-label': `待核对明细，共 ${items.length} 项` });
    let shown = 0;
    function more() {
      const end = Math.min(shown + pageSize, items.length);
      const button = list.querySelector(':scope > .fold');
      const wasFocused = button && button === document.activeElement;
      button?.remove();
      while (shown < end) list.appendChild(render(items[shown++]));
      if (end < items.length) list.appendChild(h('button.fold', { type: 'button', onclick: more },
        `显示更多（已显示 ${end} / ${items.length}）`));
      if (wasFocused) list.focus({ preventScroll: true });
    }
    more();
    return list;
  };

  // --- generic pieces ---
  PX.tag = (text, kind, icon) => h('span.tag' + (kind ? '.' + kind : ''), icon ? PX.icon(icon) : null, text);
  // where a duplicate copy lives (duplicates.place_of, the same words as duplicates.place_label): a program or a
  // code project may load its own copy, so deleting it there can break it; a build output is written again
  PX.placeText = function (f) {
    if (!f || !f.place) return '';
    // two levels: 「萍萍瑜伽故事\代码工程」 tells two projects apart whose own folder has the same name
    const name = (f.place_root || '').replace(/[\\/]+$/, '').split(/[\\/]/).filter((p) => p && !p.endsWith(':')).slice(-2).join('\\');
    if (f.place === 'build') return `工程「${name}」的构建输出`;
    if (f.place === 'near') return `「${name}」里的代码工程旁边`;
    return (f.place === 'program' ? '程序文件夹' : '代码工程') + `「${name}」`;
  };
  const PLACE_HINT = { build: '通常由构建工具生成，请先确认能否重新构建', near: '可能是旁边那个工程的素材来源，例如脚本从这里读取',
    program: '这个程序可能用到自己的这一份，删掉可能让它不能运行', project: '这个工程可能引用自己的这一份，删掉可能让它出问题' };
  PX.placeTag = (f) => (f && f.place ? h('span.tag' + (f.place === 'build' ? '' : '.warn'), { title: PLACE_HINT[f.place] || '' },
    '在' + PX.placeText(f) + (f.place === 'near' ? '' : '里')) : null);
  // what is known about one duplicate copy: where it is, whether its project mentions it (duplicates.check_references)
  // and the model's advice; ``brief`` leaves out the model's reason (shown in the 评分依据 instead)
  const AI_KIND = { delete: 'good', careful: '', keep: 'warn' };
  PX.copyFacts = function (f, brief) {
    if (!f) return [];
    const out = [PX.placeTag(f)];
    if (f.manual_reason) out.push(h('span.small.caution-text', f.manual_reason));
    const size = PX.sizeDifference(f);
    if (size) out.push(h('span.small.muted', size));
    const refs = f.refs;
    if (refs && refs.count) {
      out.push(h('span.tag.warn', { title: PX.refSources(refs) },
        refs.found?.length ? `${PX.refKind(refs)} · ${refs.found[0]}${refs.count > 1 ? ` 等 ${refs.count} 个文件` : ''}`
          : `${PX.fmt.count(refs.count)} 个文件含引用线索`));
    } else if (f.ref_boundary) {
      out.push(h('span.small.muted', PX.boundaryLabel(f.ref_boundary) + '，请先保留'));
    } else if (PX.onlyProtected(refs)) {
      out.push(h('span.small.muted', PX.protectedHint(refs)));
    } else if (refs && refs.complete) {
      out.push(h('span.small.muted', { title: `搜索了 ${refs.searched} 个代码和设置文件；运行时拼出来的文件名搜不到` }, '已搜索的代码和设置中未找到引用线索，仍需确认'));
    } else if (refs) {
      const reason = PX.referenceGaps(refs);
      out.push(h('span.small.muted', reason ? `工程引用未查完（${reason}），请先保留`
        : refs.searched ? '工程引用只核对了一部分，请先保留' : '尚未核对工程引用，请先保留'));
    }
    if (f.ai) {
      out.push(PX.tag('AI：' + f.ai.verdict_label, AI_KIND[f.ai.verdict] || '', 'spark'));
      if (!brief && f.ai.reason) out.push(h('span.small.muted', f.ai.reason));
    }
    return out.filter(Boolean);
  };
  // ---- an expanded row, laid out the same everywhere: a warning band; short facts on the left (是什么, what
  // happens after, ...); the 建议清理度 card on the right (its reasons, then the decision); the places at the bottom.
  // facts: [[label, text, kind]]; score: {score, basis}; places: {title, note, rows, more}
  const DECISION = /^(自动勾选|没有自动勾选|没有勾选|提权补查)/;
  // reasons that hold an item back or ask for care (checkup.py's guards and duplicates.removal_score), as opposed to
  // evidence for cleaning it (「可能是旧版本留下的」 is evidence)
  const CAUTION = /优先保留|还有改动|可能是存档|可能是程序本身|仍在使用|只能由你|由你决定|无法恢复|默认不勾|各自引用|出问题|有文件提到|可能引用|素材来源|请你|不能运行|没有经过|拿不准|不到 ?\d|没有完整|无法读取|很快重建|成本较高|仍可能需要|不能据此|尚未|不代表|失去.*机会|无法重新下载|工程需要它|不等于|不知道最近|一份都不剩|受保护的位置|只看了文件名/;
  PX.basisKind = (line) => (CAUTION.test(line) ? 'warn' : /^AI(：|\s*建议)/.test(line) ? 'ai' : 'plus');
  // what a cleanup does, in one line: [icon, what, the one thing to know about it]
  PX.ACTIONS = { delete: ['trash', '永久删除', '不经过回收站'], recycle: ['trash', '移到回收站', '需要时可以还原'],
    disable: ['power', '禁用开机启动', '随时可以重新启用'], service: ['power', '改为手动启动', '需要它的程序仍能按需启动，随时可以改回'],
    uninstall: ['apps', '运行它自己的卸载程序', '逐个确认，不会和其他项目一起执行'] };
  PX.detailPanel = function ({ warn, action, facts, score, places, actions, enter }) {
    const panel = h('div.dp' + (enter ? '.enter' : ''));
    const act = PX.ACTIONS[action];
    if (act) panel.appendChild(h('div.dp-action.' + action, PX.icon(act[0]), h('b', act[1]), h('span', act[2])));
    if (warn) panel.appendChild(h('div.dp-warn', PX.icon('warn'), h('span', warn)));
    const left = (facts || []).filter((f) => f && f[1]).map(([label, text, kind]) =>
      h('div.dp-fact' + (kind ? '.' + kind : ''), h('div.dp-label', kind === 'ai' ? PX.icon('spark') : null, label), h('div.dp-body', text)));
    let card = null;
    if (score && score.score !== null && score.score !== undefined) {
      const lines = [...new Set((score.basis || []).filter((line) => line !== warn))];
      let decision = lines.length && DECISION.test(lines[lines.length - 1]) ? lines.pop() : null;
      if (warn && decision === '没有自动勾选：' + warn) decision = '需单独确认，不会自动勾选';
      const level = PX.scoreLevel(score.score);
      card = h('div.dp-score.lv-' + level,
        h('div.dp-score-head', h('span.dp-label', '建议清理度'), PX.score(score.score),
          h('span.dp-points', String(PX.points(score.score))), h('span.dp-unit', '分'), h('span.dp-level', PX.scoreLabel(score.score))),
        lines.length ? h('ul.dp-basis', lines.map((line) => h('li.b-' + PX.basisKind(line), line))) : null,
        decision ? h('div.dp-decision' + (decision.startsWith('自动勾选') ? '.on' : ''),
          PX.icon(decision.startsWith('自动勾选') ? 'check' : 'info'), h('span', decision)) : null);
    }
    if (left.length || card) panel.appendChild(h('div.dp-top' + (left.length && card ? '' : '.single'), left.length ? h('div.dp-facts', left) : null, card));
    if (places && places.rows.length) {
      panel.appendChild(h('div.dp-places', h('div.dp-label', places.title, places.note ? h('span.dp-note', places.note) : null),
        places.rows, places.more || null));
    }
    const extraBtns = (actions || []).filter(Boolean);
    if (extraBtns.length) panel.appendChild(h('div.dp-actions', extraBtns));
    return panel;
  };
  // one place in a detail panel: [☐ 保留] icon path (facts below it) 打开 / 复制路径 / 打开位置; ``pick`` {checked, onchange}
  // lets the user choose (a duplicate's copies: ticked goes to the Recycle Bin)
  PX.placeRow = (path, o) => h('div.dp-place' + (o && o.pick ? '.pickable' : ''),
    o && o.pick ? h('label.dp-pick', h('input', { type: 'checkbox', checked: !!o.pick.checked, disabled: !!o.pick.disabled,
      'aria-label': '移到回收站：' + path, onchange: (e) => o.pick.onchange(e.target.checked, e.target) }), o.badge ? PX.tag(o.badge[0], o.badge[1]) : null)
      : o && o.badge ? PX.tag(o.badge[0], o.badge[1]) : h('span'),
    PX.fileIcon(path, !!(o && o.folder)),
    h('div.dp-path', PX.pathText(path)),
    h('div.row-actions', o && o.folder ? null : PX.openButton(path, '打开'), PX.copyPathButton(path), PX.revealButton(path, '打开位置')),
    o && o.facts && o.facts.length ? h('div.dp-place-facts', o.facts) : null);

  // the apps a rule that finds caches by their structure covers (junk.RuleScan.apps): the biggest by name
  PX.appsText = function (apps) {
    if (!apps || !apps.length) return '';
    const name = (a) => a.name.split('\\').pop();
    return apps.slice(0, 6).map((a) => `${name(a)} ${PX.fmt.bytes(a.size)}`).join('、')
      + (apps.length > 6 ? ` 等 ${apps.length} 个程序` : apps.length > 1 ? `，共 ${apps.length} 个程序` : '');
  };
  // the checkbox in front of a group's title: ticked when every row is, a dash when some are, empty when none; a
  // click ticks them all, or unticks them all when all were ticked (``onset(on)``)
  PX.groupBox = function (total, ticked, onset, label) {
    const all = total > 0 && ticked >= total;
    const box = h('input.group-box', { type: 'checkbox', checked: all, disabled: !total || (PX.currentPage?.() !== 'home' && PX.resultLocked?.()), 'aria-label': label,
      title: !total ? '这一组只能逐项选择' : all ? `取消这组中可批量选择的 ${total} 项`
        : `批量选择 ${total} 项，已选 ${ticked} 项。需单独决定的项目不受影响。`,
      onclick: (e) => e.stopPropagation(), onchange: (e) => onset(e.target.checked) });
    box.indeterminate = ticked > 0 && !all;
    return box;
  };
  // ---- long lists fold the same way on every page: up to FOLD_SHOW rows, the rest behind 「显示其余 N 项」 (and
  // 「收起」 once open). A list only a couple of rows longer is shown whole: hiding two rows saves nothing.
  PX.FOLD_SHOW = 5;
  PX.FOLD_SLACK = 2;
  PX.foldCount = (total, open) => (open || total <= PX.FOLD_SHOW + PX.FOLD_SLACK ? total : PX.FOLD_SHOW);
  // the button under a folded (or unfolded) list, or null when the list is short; ``toggle(open)``
  PX.foldButton = function (total, open, toggle, unit) {
    if (total <= PX.FOLD_SHOW + PX.FOLD_SLACK) return null;
    return h('button.fold', { type: 'button', 'aria-expanded': open ? 'true' : 'false',
      onclick: (e) => { e.stopPropagation(); toggle(!open); } },
    PX.icon('chev', 'fold-chev'), open ? '收起' : `显示其余 ${total - PX.FOLD_SHOW} ${unit || '项'}`);
  };
  // the buttons at the end of a row, each in its own slot so that they line up down the list whichever a row has:
  // 打开 (files that do not run code) · 在资源管理器中显示 · 问 AI. ``ask``: a click handler, or null
  PX.rowActions = function ({ path, isDir, ask, extra }) {
    return h('div.row-actions.slots',
      h('span.slot', path && !isDir ? PX.openButton(path) : null),
      h('span.slot', path ? PX.revealButton(path) : null),
      h('span.slot.wide', ask ? h('button.btn.quiet.small', { type: 'button', title: '问 AI',
        onclick: (e) => { e.stopPropagation(); ask(); } }, PX.icon('spark'), '问 AI') : null),
      extra || null);
  };
  // a file that belongs to another account on this PC (shown to an administrator who asked for it)
  PX.accountTag = (name) => (name ? h('span.tag.account', { title: `这是账户「${name}」的文件，不是你的。只由你手动勾选，不会发送给 AI` },
    PX.icon('user'), name) : null);
  // the header of a card that folds away: a click (or Enter / Space) on it toggles; a checkbox inside is its own
  PX.foldHead = function (spec, open, toggle, ...children) {
    return h(spec + '.gc-fold', { role: 'button', tabindex: '0', 'aria-expanded': open ? 'true' : 'false',
      onclick: (e) => { if (!e.target.closest('input, button, a')) toggle(!open); },
      onkeydown: (e) => { if ((e.key === 'Enter' || e.key === ' ') && e.target === e.currentTarget) { e.preventDefault(); toggle(!open); } } },
    children, PX.icon('chev', 'gc-chev'));
  };
  PX.switchEl = function (checked, onchange, disabled, label) {
    const input = h('input', { type: 'checkbox', role: 'switch', checked: !!checked, disabled: !!disabled, 'aria-label': label || null, onchange });
    return h('label.switch', input, h('span'));
  };
  // Pages redraw every few hundred milliseconds while a job runs, so a bar is a new element each time. With a
  // ``key`` it starts where the last one of that key stopped and glides to the new value (never backwards: a new
  // run snaps to its start); an unknown amount sweeps in step with a clock instead of restarting every redraw.
  const lastBar = {};
  const SWEEP_MS = 1400;
  PX.progressBar = function (fraction, key) {
    const known = Number.isFinite(fraction);
    const bar = h('div.progress' + (known ? '' : '.indeterminate'),
      { role: 'progressbar', 'aria-label': '当前任务进度', 'aria-valuemin': '0', 'aria-valuemax': '100' }, h('i'));
    const fill = bar.firstChild;
    if (!known) {
      fill.style.animationDelay = -(performance.now() % SWEEP_MS) + 'ms';
      return bar;
    }
    const to = Math.round(Math.max(0, Math.min(1, fraction)) * 1000) / 10;
    bar.setAttribute('aria-valuenow', String(to));
    const from = key && lastBar[key] !== undefined && lastBar[key] <= to ? lastBar[key] : to;
    fill.style.width = from + '%';
    if (key) {
      lastBar[key] = to;
      if (from !== to) requestAnimationFrame(() => requestAnimationFrame(() => { fill.style.width = to + '%'; }));
    }
    return bar;
  };
  // 1:05 for an elapsed time; how long is left in words, rounded so it does not twitch
  PX.fmt.clock = (s) => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, '0')}`;
  PX.fmt.left = (s) => (s < 15 ? '马上就好' : s < 50 ? '还要不到 1 分钟' : s < 100 ? '还要约 1 分钟' : `还要约 ${Math.round(s / 60)} 分钟`);
  PX.seg = function (options, value, onpick) {
    const wrap = h('div.seg', { role: 'group' });
    for (const [v, label] of options) {
      wrap.appendChild(h('button' + (v === value ? '.on' : ''), { type: 'button', 'aria-pressed': v === value ? 'true' : 'false',
        onclick: () => onpick(v) }, label));
    }
    return wrap;
  };
  // ---- sorting a list by one of its columns
  // keys: { id: { label, get(row) -> value, kind: 'num' | 'date' | 'text' | 'rank', dir: 'asc' | 'desc' (the first
  // click; text 'asc', otherwise 'desc'), words: [asc, desc] } }; sort: { key, dir }. Missing values (null, undefined,
  // '') go last whichever way; ties follow ``then`` (another key, in its own first direction), then the given order.
  const collator = typeof Intl !== 'undefined' ? new Intl.Collator('zh-CN', { numeric: true, sensitivity: 'base' }) : null;
  const absent = (v) => v === null || v === undefined || v === '' || (typeof v === 'number' && Number.isNaN(v));
  // names A→Z; dates oldest first (what has not been touched for long is what a cleanup looks for); numbers largest first
  const firstDir = (k) => k.dir || (k.kind === 'text' || k.kind === 'date' ? 'asc' : 'desc');
  function compareKey(a, b, sign) {
    const ma = absent(a), mb = absent(b);
    if (ma || mb) return ma === mb ? 0 : ma ? 1 : -1;
    const c = typeof a === 'number' && typeof b === 'number' ? a - b
      : collator ? collator.compare(String(a), String(b)) : String(a).localeCompare(String(b));
    return c * sign;
  }
  PX.sortRows = function (rows, keys, sort, then) {
    const key = sort && keys[sort.key];
    if (!key) return rows.slice();
    const sign = sort.dir === 'asc' ? 1 : -1;
    const next = then && then !== sort.key ? keys[then] : null;
    const nextSign = next && firstDir(next) === 'asc' ? 1 : -1;
    return rows.map((row, i) => ({ row, i, v: key.get(row), w: next ? next.get(row) : null }))
      .sort((x, y) => compareKey(x.v, y.v, sign) || (next ? compareKey(x.w, y.w, nextSign) : 0) || x.i - y.i)
      .map((x) => x.row);
  };
  // clicking a column: the same one turns its direction round, another starts in its own first direction
  PX.sortPick = (keys, sort, id) => (sort && sort.key === id ? { key: id, dir: sort.dir === 'asc' ? 'desc' : 'asc' }
    : { key: id, dir: firstDir(keys[id]) });
  const SORT_WORDS = { num: ['从小到大', '从大到小'], date: ['最早的在前', '最近的在前'], text: ['按名称顺序', '倒序'],
    rank: ['建议保留的在前', 'AI 建议处理的在前'] };
  PX.sortWords = (k, dir) => (k.words || SORT_WORDS[k.kind] || SORT_WORDS.num)[dir === 'asc' ? 0 : 1];
  function sortButton(keys, sort, id, onpick, spec, text) {
    const k = keys[id];
    const on = !!sort && sort.key === id;
    const dir = on ? sort.dir : firstDir(k);
    return h(spec + (on ? '.on' : ''), { type: 'button', 'aria-pressed': on ? 'true' : 'false',
      title: on ? `按${k.label}排序：${PX.sortWords(k, dir)}。再点一次反过来` : `按${k.label}排序（${PX.sortWords(k, dir)}）`,
      onclick: (e) => { e.stopPropagation(); onpick(PX.sortPick(keys, sort, id)); } },
    text || k.label, on ? h('span.sort-dir', { 'aria-hidden': 'true' }, dir === 'asc' ? '↑' : '↓') : null);
  }
  // a row of choices above a list without column headings; ``only``: the ids to offer, in this order
  PX.sortBar = (keys, sort, onpick, only) => h('div.sort-bar', { role: 'group', 'aria-label': '排序方式' },
    h('span.sort-label', '排序'), (only || Object.keys(keys)).map((id) => sortButton(keys, sort, id, onpick, 'button.sort-opt')));
  // a column heading that sorts (``cls`` 'r': a right-aligned column)
  PX.sortHead = (keys, sort, id, onpick, cls, text) => sortButton(keys, sort, id, onpick, 'button.sort-head' + (cls ? '.' + cls : ''), text);

  // 建议保留 / 可以删除 / ... as a rank for sorting: what the model would let go of first
  PX.AI_RANK = { delete: 3, uninstall: 3, disable: 3, clean: 3, archive: 2, optional: 2, review: 1, careful: 1, keep: 0 };
  PX.aiRank = (info) => (info && info.verdict !== undefined ? PX.AI_RANK[info.verdict] ?? 1
    : info && info.suggestion !== undefined ? PX.AI_RANK[info.suggestion] ?? 1 : null);

  // the folders to look in, without those inside another one of them (C:\ covers C:\Users\me\Documents)
  PX.topRoots = function (list) {
    const key = (p) => String(p || '').replace(/\//g, '\\').replace(/\\+$/, '').toLowerCase();
    const keys = list.map(key);
    const inside = (p, root) => p === root || p.startsWith(root + '\\');
    return list.filter((p, i) => keys[i] && !keys.some((r, j) => j !== i && r && inside(keys[i], r) && (keys[i] !== r || j < i)));
  };

  // Limit DOM work even in a folder containing thousands of child directories.
  // A chart selection jumps straight to the page containing that row.
  PX.spacePage = (sorted, current, focus, limit = 120) => {
    const last = Math.max(0, Math.ceil(sorted.length / limit) - 1);
    const index = focus && last ? sorted.findIndex((r) => r.path === focus) : -1;
    const page = index >= 0 ? Math.floor(index / limit) : Math.max(0, Math.min(last, current));
    const start = page * limit;
    return { page, start, last, items: sorted.slice(start, start + limit) };
  };
  PX.spaceSelection = (node, search, searching, selected) => {
    const rows = searching ? (search?.items || []) : [...(node?.children || []), ...(node?.files || [])];
    const checked = rows.filter((x) => !x.blocked && selected.has(x.path));
    const paths = checked.map((x) => x.path);
    // A search can return both a parent and its children. Count and move each subtree once.
    const targets = searching ? PX.topRoots(paths) : paths;
    const unique = new Set(targets);
    const bytes = checked.reduce((n, row) => n + (unique.has(row.path) ? row.size || 0 : 0), 0);
    return { paths, targets, bytes };
  };

  PX.toolIntro = (icon, title, text, tips, actions) => h('section.tool-intro',
    h('div.intro-main', h('div.intro-symbol', PX.icon(icon)),
      h('h2', title), h('p', text), actions ? h('div.actions', actions) : null),
    h('div.intro-tips', tips.map(([label, content]) => h('div', h('b', label), h('p', content)))));
  PX.helpButton = (topic, label) => h('button.btn.quiet', { type: 'button',
    onclick: () => PX.guide.open(topic) }, PX.icon('bulb'), label);
  PX.empty = (title, text, actions) => h('div.empty', h('h2', title), text ? h('div', text) : null,
    actions ? h('div.actions', actions) : null);
  PX.notice = (text, kind, extra) => h('div.notice' + (kind ? '.' + kind : ''), PX.icon(kind === 'info' ? 'info' : 'warn'),
    h('div.grow', text), extra || null);

  // --- squarified treemap layout (Bruls, Huizing, van Wijk) ---
  PX.treemap = function (items, x, y, w, hgt) {
    const total = items.reduce((s, it) => s + it.size, 0);
    const out = [];
    if (!total || w <= 0 || hgt <= 0) return out;
    const scale = (w * hgt) / total;
    const list = items.filter((it) => it.size > 0).map((it) => ({ item: it, area: it.size * scale }));
    let rect = { x, y, w, h: hgt };
    let row = [];
    const worst = (r, side) => {
      if (!r.length) return Infinity;
      const s = r.reduce((a, b) => a + b.area, 0);
      let max = -Infinity, min = Infinity;
      for (const c of r) { max = Math.max(max, c.area); min = Math.min(min, c.area); }
      return Math.max((side * side * max) / (s * s), (s * s) / (side * side * min));
    };
    const layout = (r) => {
      const s = r.reduce((a, b) => a + b.area, 0);
      if (rect.w >= rect.h) {
        const cw = s / rect.h;
        let cy = rect.y;
        for (const c of r) { const ch = c.area / cw; out.push({ item: c.item, x: rect.x, y: cy, w: cw, h: ch }); cy += ch; }
        rect = { x: rect.x + cw, y: rect.y, w: rect.w - cw, h: rect.h };
      } else {
        const rh = s / rect.w;
        let cx = rect.x;
        for (const c of r) { const cw = c.area / rh; out.push({ item: c.item, x: cx, y: rect.y, w: cw, h: rh }); cx += cw; }
        rect = { x: rect.x, y: rect.y + rh, w: rect.w, h: rect.h - rh };
      }
    };
    for (const c of list) {
      const side = Math.min(rect.w, rect.h);
      if (!row.length || worst(row.concat([c]), side) <= worst(row, side)) row.push(c);
      else { layout(row); row = [c]; }
    }
    if (row.length) layout(row);
    return out;
  };

  if (typeof module !== 'undefined') module.exports = PX; // node tests
})();
