/* The x axis is elapsed sample time. Missing counters and sleep gaps never plot as zero. */
(function () {
  'use strict';
  const { h } = PX;
  const pct = (n) => Number.isFinite(n) ? Math.round(n) + '%' : '—';
  const rate = n => !Number.isFinite(n) ? '—' : PX.fmt.bytes(n) + '/s';
  const sum = (a, b) => Number.isFinite(a) && Number.isFinite(b) ? a + b : null;
  const series = {
    ram: ['内存', 'memory', '物理内存使用率', [1]],
    cpu: ['CPU', 'chip', '处理器使用率', [2]],
    gpu: ['GPU', 'gpu', '最忙 GPU 引擎', [3]],
    disk: ['磁盘', 'drive', '磁盘吞吐量', [4, 5], ['读取', '写入']],
    net: ['网络', 'network', '网络传输速率', [6, 7], ['接收', '发送']],
  };
  const value = (key, sample) => key === 'disk' ? sum(sample.read, sample.write)
    : key === 'net' ? sum(sample.receive, sample.send) : sample[key];
  const format = (key, n) => (series[key][4] ? rate : pct)(n);
  const scaleOf = (key, data) => {
    if (!series[key][4]) return 100;
    const high = Math.max(1024, ...data.flatMap(row => series[key][3].map(column => row[column] || 0)));
    return 2 ** Math.ceil(Math.log2(high));
  };
  const slots = (rows, seconds) => (rows || []).filter(r => Number.isFinite(r[0]) && r[0] >= 0 && r[0] <= seconds);
  function paint(canvas, key, rows, seconds, mini, cursor) {
    const w = canvas.clientWidth, height = canvas.clientHeight;
    if (!w || !height || !canvas.getContext) return;
    const ratio = Math.min(2, window.devicePixelRatio || 1), g = canvas.getContext('2d');
    if (!g) return;
    if (canvas.width !== Math.round(w * ratio) || canvas.height !== Math.round(height * ratio)) {
      canvas.width = Math.round(w * ratio); canvas.height = Math.round(height * ratio);
    }
    g.setTransform(ratio, 0, 0, ratio, 0, 0);
    g.clearRect(0, 0, w, height);
    const css = getComputedStyle(canvas);
    const max = scaleOf(key, rows);
    const inset = mini ? 2 : 5, x = r => inset + (1 - r[0] / seconds) * (w - 2 * inset);
    const y = n => height - inset - Math.max(0, Math.min(1, n / max)) * (height - 2 * inset);
    if (!mini) {
      g.strokeStyle = css.getPropertyValue('--rule'); g.lineWidth = 1;
      g.setLineDash([3, 4]); g.beginPath();
      for (let i = 0; i <= 4; i++) { const py = Math.floor(y(max * i / 4)) + 0.5; g.moveTo(0, py); g.lineTo(w, py); }
      g.stroke(); g.setLineDash([]);
      if (cursor) {
        g.strokeStyle = css.getPropertyValue('--ink-3');
        g.beginPath(); g.moveTo(x(cursor), 0); g.lineTo(x(cursor), height); g.stroke();
      }
    }
    const columns = series[key][3];
    for (let c = 0; c < columns.length; c++) {
      const column = columns[c];
      const color = css.getPropertyValue(c ? '--res-alt' : '--res-color').trim() || '#5779D3';
      g.strokeStyle = color; g.lineJoin = 'round'; g.lineCap = 'round'; g.lineWidth = mini ? 1.55 : 2;
      const fill = g.createLinearGradient(0, 0, 0, height);
      fill.addColorStop(0, color + (columns.length > 1 ? '30' : '46'));
      fill.addColorStop(1, color + '03');
      const line = [];
      const flush = () => {
        if (!line.length) return;
        const first = x(line[0]), last = x(line[line.length - 1]);
        g.setLineDash(c ? [5, 3] : []);
        g.beginPath(); g.moveTo(first, y(line[0][column]));
        for (const r of line) g.lineTo(x(r), y(r[column]));
        g.stroke(); g.setLineDash([]);
        g.lineTo(last, height); g.lineTo(first, height); g.closePath(); g.fillStyle = fill; g.fill();
        line.length = 0;
      };
      for (const row of rows) {
        if (!Number.isFinite(row[column])) { flush(); continue; }
        if (line.length && line[line.length - 1][0] - row[0] > 10) flush();
        line.push(row);
      }
      flush();
      const dot = cursor || rows[rows.length - 1];
      if (dot && Number.isFinite(dot[column])) {
        g.fillStyle = color; g.beginPath(); g.arc(x(dot), y(dot[column]), mini ? 1.5 : 3.5, 0, Math.PI * 2); g.fill();
      }
    }
  }

  function graph() {
    let key = 'ram', rows = [], seconds = 60, age = null;
    const title = h('b'), readout = h('span.res-live-value');
    const top = h('span'), mid = h('span'), from = h('span'), legend = h('div.res-legend');
    const canvas = h('canvas.res-main-chart', { tabIndex: 0, role: 'img' });
    const hint = h('span.res-point', { hidden: true }), empty = h('span.res-chart-empty', '等待第一份读数…');
    const root = h('div.res-graph', h('div.res-chart-heading', title, readout, legend),
      h('div.res-plot', h('div.res-axis', top, mid, h('span', '0')),
        h('div.res-canvas', canvas, hint, empty)), h('div.res-time', from, h('span', '最新')));
    function draw() {
      const point = age === null ? null : rows.reduce((p, r) => !p || Math.abs(r[0] - age) < Math.abs(p[0] - age) ? r : p, null);
      paint(canvas, key, rows, seconds, false, point);
      const [, , name, columns, labels] = series[key];
      const summary = row => columns.map((col, i) => (labels ? labels[i] + ' ' : '') + format(key, row[col])).join('  ·  ');
      const line = point ? (Math.round(point[0]) ? '约 ' + Math.round(point[0]) + ' 秒前' : '最新') + '  ' + summary(point) : '';
      hint.hidden = !line;
      if (line) {
        hint.textContent = line;
        hint.style.left = Math.max(0, Math.min(canvas.clientWidth - hint.offsetWidth,
          (1 - point[0] / seconds) * canvas.clientWidth - hint.offsetWidth / 2)) + 'px';
      }
      const last = rows[rows.length - 1];
      canvas.setAttribute('aria-label', name + '，' + (line || (last ? summary(last) : '尚无读数')) + '。方向键逐点查看，Esc 回到最新。');
    }
    canvas.addEventListener('pointermove', e => {
      const rect = canvas.getBoundingClientRect();
      age = seconds * (1 - (e.clientX - rect.left) / rect.width); draw();
    });
    for (const event of ['pointerleave', 'blur']) canvas.addEventListener(event, () => { age = null; draw(); });
    canvas.addEventListener('keydown', e => {
      if (!['ArrowLeft', 'ArrowRight', 'Escape', 'Home', 'End'].includes(e.key) || !rows.length) return;
      e.preventDefault();
      if (e.key === 'Escape') age = null;
      else if (e.key === 'Home') age = rows[0][0];
      else if (e.key === 'End') age = 0;
      else {
        const index = rows.findIndex(r => r[0] <= (age ?? 0));
        const at = index < 0 ? rows.length - 1 : index;
        age = rows[Math.max(0, Math.min(rows.length - 1, at + (e.key === 'ArrowLeft' ? -1 : 1)))][0];
      }
      draw();
    });
    return { root, draw, update(next, history, range, sample) {
      if (next !== key || seconds !== range) age = null;
      key = next; seconds = range; rows = slots(history, range);
      const [, , name, columns, labels] = series[key];
      root.dataset.metric = key;
      title.textContent = name;
      readout.textContent = format(key, value(key, sample));
      const max = scaleOf(key, rows);
      top.textContent = labels ? PX.fmt.bytes(max, 0) + '/s' : '100%';
      mid.textContent = labels ? PX.fmt.bytes(max / 2, 0) + '/s' : '50%';
      const hasValue = rows.some(row => columns.some(c => Number.isFinite(row[c])));
      empty.hidden = hasValue;
      empty.textContent = rows.length < 3 ? '正在收集读数…' : key === 'gpu' ? 'Windows 暂未提供 GPU 负载' : '此项计数器暂不可用';
      from.textContent = range === 60 ? '1 分钟前' : '5 分钟前';
      if (legend.dataset.key !== key) {
        legend.dataset.key = key; PX.clear(legend);
        labels?.forEach(label => legend.appendChild(h('span', label)));
      }
      draw();
    } };
  }
  PX.resourceChart = { graph, series, pct, rate, value, format, scaleOf, slots,
    mini: (canvas, key, points) => paint(canvas, key, slots(points, 60), 60, true, null) };
})();
