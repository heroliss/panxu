/* The desktop preview comes from the same GDI drawing plan as the actual meter. */
(function () {
  'use strict';
  const { h } = PX;
  const catalog = /* build:meter-gallery */ {};
  const { styles, palettes, sides, fields, presets } = catalog;
  const btn = (css, children, on, attrs = {}) => h('button.' + css, { type: 'button', onclick: on, ...attrs }, children);
  const pressed = (node, active) => node.setAttribute('aria-pressed', String(active));
  const svgTag = (name, attrs, label) => {
    const el = document.createElementNS('http://www.w3.org/2000/svg', name);
    for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, v);
    if (label != null) el.textContent = label;
    return el;
  };
  const symbols = {
    strip: 'M3 6h18v12H3z M7 14v-4m5 4V9m5 5v-3',
    orb: 'M12 3a9 9 0 1 0 9 9 M12 7a5 5 0 1 0 5 5 M14 3l3 1m3 3 1 2',
    pill: 'M7 7h10a5 5 0 0 1 0 10H7A5 5 0 0 1 7 7ZM7 12h.1m4 0h6',
    board: 'M3 4h18v16H3zM3 14h18 M12 14v6 M6.5 10l3-2 3 2 5-3',
    edge: 'M3 15V5h18v10 M3 17h18v3H3z',
    tray: 'M3 5h18v14H3zM3 15h18 M13 15v4 M16 17h.1m2.4 0h.1',
  };
  function symbol(key) {
    const icon = svgTag('svg', { viewBox: '0 0 24 24', 'aria-hidden': 'true', fill: 'none', stroke: 'currentColor',
      'stroke-width': 1.7, 'stroke-linejoin': 'round', 'stroke-linecap': 'round' });
    icon.appendChild(svgTag('path', { d: symbols[key] }));
    return icon;
  }

  function preview([w, hgt, r, parts], prefs) {
    const p = palettes[prefs.palette], factor = prefs.style === 'tray' ? 1.7 : prefs.scale / 100;
    const svg = svgTag('svg', { width: w * factor, height: hgt * factor, viewBox: [0, 0, w, hgt].join(' '),
      'aria-hidden': 'true', class: 'meter-demo' });
    svg.appendChild(svgTag('rect', { width: w - 1, height: hgt - 1, x: .5, y: .5, rx: r,
      fill: '#' + p.bg, stroke: '#' + p.edge }));
    for (const [type, ...args] of parts) {
      if (type === 'line') {
        const [color, weight, points] = args;
        svg.appendChild(svgTag('polyline', { points: points.map(pt => pt.join(',')).join(' '), fill: 'none',
          'stroke-linecap': 'round', 'stroke-linejoin': 'round', 'stroke-width': weight, stroke: '#' + p[color] }));
      } else if (type === 'text') {
        const [value, x, y, size, color, bold, align] = args;
        svg.appendChild(svgTag('text', { x, y, 'font-size': size, 'font-weight': bold ? 600 : 400,
          'text-anchor': align === 'right' ? 'end' : align === 'left' ? 'start' : 'middle',
          'dominant-baseline': 'central', fill: '#' + p[color] }, value));
      } else if (type === 'brand') {
        svg.appendChild(svgTag('use', { x: args[0], y: args[1], width: args[2], height: args[2], href: '#px-mark' }));
      }
    }
    return svg;
  }

  function illustration(plan, prefs) {
    if (!plan) return sample(prefs);
    return plan.icons ? h('div.meter-tray-preview', plan.icons.map((icon, i) => h('div',
      preview(icon, prefs), h('span', fields[prefs.metrics[i]][0])))) : preview(plan, prefs);
  }

  function enlarge(plan, prefs) {
    const tray = prefs.style === 'tray', vertical = prefs.style === 'edge' && ['left', 'right'].includes(prefs.side);
    const keys = tray ? prefs.metrics.slice(0, prefs.tray_count) : prefs.metrics;
    const list = h('ol.meter-legend', keys.map(key => h('li', h('b', fields[key][0]), h('span', fields[key][3]))));
    const figure = h('div.meter-stage-wrap', illustration(plan, { ...prefs, scale: 150 }));
    const body = h('div.meter-expanded', { dataset: { vertical: String(vertical) } }, figure,
      h('div', h('p.meter-foot-copy', tray
        ? '示例数据。数字下的短线段数对应下方序号，悬停可看完整读数。Windows 可能调整图标顺序或将其收起。'
        : '示例数据。桌面上的实际大小取决于所选尺寸和屏幕缩放。'), list));
    PX.modal({ title: styles[prefs.style][0] + ' · ' + palettes[prefs.palette].name, wide: true,
      body, actions: [{ label: '返回设置' }] });
  }

  function sample(prefs) {
    // Standalone HTML demos lack a native bridge. This intentionally looks schematic.
    const p = palettes[prefs.palette], data = ['62%', '28%', '14%', '12 GB', '20 GB', '60%', '2 GB',
      '59°C', '63°C', '6 MB/s', '1 MB/s', '7 MB/s', '24 MB/s', '6 MB/s', '30 MB/s', '184', '84%'];
    return h('div.meter-sketch', { dataset: { style: prefs.style },
      style: { color: '#' + p.ink, backgroundColor: '#' + p.bg, borderColor: '#' + p.edge } },
    (prefs.style === 'tray' ? prefs.metrics.slice(0, prefs.tray_count) : prefs.metrics).map(k => h('span',
      h('small', { style: { color: '#' + p.sub } }, fields[k][1]), h('b', { style: { color: '#' + p.accent } },
        data[Object.keys(fields).indexOf(k)]))));
  }

  function moved(keys, index, delta) {
    if (index < 0 || index >= keys.length || index + delta < 0 || index + delta >= keys.length) return keys;
    const result = [...keys];
    result.splice(index + delta, 0, result.splice(index, 1)[0]);
    return result;
  }

  PX.meterOptions = function (initial, save) {
    const prefs = { tray_count: 1, ...initial, metrics: [...initial.metrics] }, edits = {};
    let revision = 0, closed = false, rendering = false, activePanel = 'look';
    const stage = h('div.meter-stage'), tips = h('div.meter-tips'), note = h('div.meter-note', { role: 'status' });
    const name = h('strong'), info = h('span'), side = h('div.meter-side'), sideInputs = {};
    const views = {}, panels = {}, styleButtons = {}, colorButtons = {}, sizes = {};
    const sequence = h('div.meter-sequence'), pool = h('div.meter-pool'), fieldButtons = {}, presetButtons = {};
    const count = h('b'), summary = h('span.meter-summary');
    const enabled = h('input', { type: 'checkbox', checked: prefs.widget, onchange: () => change('widget', enabled.checked) });
    let rendered;
    const zoom = btn('text-link meter-zoom', '放大预览', () => {
      if (rendered && !closed) enlarge(rendered, prefs);
    }, { disabled: true });
    const head = h('div.meter-top', h('div.meter-stage-wrap', stage),
      h('div.meter-caption', h('div', name, info, zoom), tips, h('label.check', enabled, '显示桌面监控')));
    function choose(panel) {
      activePanel = panel;
      for (const [key, el] of Object.entries(panels)) {
        el.hidden = key !== panel;
        pressed(views[key], key === panel);
      }
      body.closest('.body').scrollTop = 0;
    }
    const tabs = h('div.meter-tabs', { role: 'group', 'aria-label': '监控设置页面' });
    for (const [key, label] of [['look', '样式与位置'], ['fields', '指标与顺序'], ['behavior', '常驻与整理']]) {
      const el = panels[key] = h('div.meter-pane', { hidden: key !== 'look' });
      const tab = views[key] = btn('meter-tab', key === 'fields' ? [label, count] : label, () => choose(key));
      pressed(tab, !el.hidden);
      tabs.appendChild(tab);
    }
    const body = h('div.meter-config', head, tabs, Object.values(panels));
    const entry = h('div.meter-styles');
    for (const [key, [label, desc]] of Object.entries(styles)) {
      const control = styleButtons[key] = btn('meter-style', [symbol(key), h('span', h('b', label), h('small', desc)),
        PX.icon('check', 'meter-selected')], () => change('style', key));
      entry.appendChild(control);
    }
    const colors = h('div.meter-colors');
    for (const [key, p] of Object.entries(palettes)) {
      const swatch = h('i', { 'aria-hidden': 'true', style: { background: '#' + p.bg, borderColor: '#' + p.edge } },
        h('i', { style: { background: '#' + p.accent } }), h('i', { style: { background: '#' + p.other } }));
      const control = colorButtons[key] = btn('meter-color', [swatch, p.name, PX.icon('check', 'meter-selected')],
        () => change('palette', key));
      colors.appendChild(control);
    }
    const scale = h('div.meter-segment'), scaleRow = h('div.meter-line', h('b', '大小'), scale);
    for (const n of [100, 125, 150]) {
      sizes[n] = btn('meter-pick', n + '%', () => change('scale', n)); scale.appendChild(sizes[n]);
    }
    const edge = h('div.meter-segment');
    for (const [key, label] of Object.entries(sides)) {
      sideInputs[key] = btn('meter-pick', label, () => change('side', key)); edge.appendChild(sideInputs[key]);
    }
    side.append(h('b', '屏幕边缘'), edge);
    const reset = btn('btn.small.quiet', [PX.icon('refresh'), '复位位置'], () => {
      Object.assign(edits, { screen: -1, x: 1000, y: 1000 });
      if (prefs.style === 'edge') change('side', 'bottom');
      reset.disabled = true;
      note.textContent = '保存后回到主屏右下角';
    });
    const position = h('div.meter-geometry', scaleRow, side, reset);
    const slots = h('div.meter-segment'), slotButtons = {};
    const tray = h('div.meter-geometry', h('b', '最多显示'), slots, h('span.muted', '下划线段数对应指标顺序，悬停看名称和单位'));
    for (const n of [1, 2, 3, 4]) {
      slotButtons[n] = btn('meter-pick', n + ' 项', () => change('tray_count', n));
      slots.appendChild(slotButtons[n]);
    }
    panels.look.append(entry, h('div.meter-kicker', '配色'), colors, position, tray,
      h('div.meter-footnote', summary, btn('text-link', '更换指标', () => choose('fields'))));

    const groups = h('div.meter-presets', h('span.muted', '常用组合'));
    for (const [label, keys] of Object.entries(presets)) {
      const apply = presetButtons[label] = btn('meter-pick', label, () => change('metrics', [...keys]));
      groups.appendChild(apply);
    }
    const sensorNote = h('p.meter-foot-copy');
    for (const [key, [label, , , help]] of Object.entries(fields)) {
      const option = fieldButtons[key] = btn('meter-field', [PX.icon('check'), label], () => {
        if (prefs.metrics.includes(key)) {
          if (prefs.metrics.length === 1) { note.textContent = '请先选中另一个指标，再移除最后一项'; return; }
          change('metrics', prefs.metrics.filter(k => k !== key));
        } else change('metrics', [...prefs.metrics, key]);
      }, { title: help, 'aria-label': label + '。' + help });
      pool.appendChild(option);
    }
    panels.fields.append(groups, h('div.meter-arrange',
      h('div', h('div.meter-kicker', '点击添加或移除'), pool),
      h('div', h('div.meter-kicker', '显示顺序 · 首项优先'), sequence)), sensorNote);
    const box = (key, title, desc) => h('label.res-option', h('span', title, desc && h('small', desc)),
      h('input', { type: 'checkbox', checked: prefs[key], onchange: e => change(key, e.target.checked) }));
    const select = (key, label, items) => h('label.res-option', h('span', label),
      h('select', { 'aria-label': label, onchange: e => change(key, Number(e.target.value)) },
        items.map(([n, text]) => h('option', { value: String(n), selected: n === prefs[key] }, text))));
    panels.behavior.append(h('div.meter-behavior',
      h('div', h('div.meter-kicker', '桌面与启动'),
        select('interval', '刷新间隔', [[1, '每秒'], [2, '每 2 秒'], [5, '每 5 秒']]),
        box('fullscreen', '全屏时隐藏悬浮窗', '全屏游戏或播放期间让出画面。'),
        box('locked', '锁定悬浮窗位置', '保留单击查看和右键菜单。'),
        box('start_light', '启动时只显示托盘与桌面监控', '需要时再打开主界面。不添加开机启动项。')),
      h('div', h('div.meter-kicker', '手动整理'),
        select('idle', '连续空闲至少', [[30, '30 秒'], [60, '1 分钟'], [180, '3 分钟']]),
        box('adapt', '保护最近使用和快速回升的应用',
          '前台应用额外保留 5 分钟。整理后占用很快回升的应用本次不再整理。关闭会清除相关观察。'),
        h('p.meter-foot-copy', '只在本次运行中观察。始终需要你先允许应用，再手动整理。不会自动结束程序。'))));

    function drawOrder(focus) {
      const offset = sequence.scrollTop;
      PX.clear(sequence);
      for (const [i, key] of prefs.metrics.entries()) {
        const label = fields[key][0];
        const shift = delta => {
          const next = moved(prefs.metrics, i, delta);
          if (next !== prefs.metrics) change('metrics', next, key);
        };
        const move = (delta, text) => btn('meter-move', PX.icon('up'), () => shift(delta),
          { disabled: !prefs.metrics[i + delta], title: text, 'aria-label': text + label, dataset: { dir: String(delta) } });
        sequence.appendChild(h('div.meter-chosen', { tabindex: 0, dataset: { field: key }, onkeydown: e => {
          if (e.altKey && ['ArrowUp', 'ArrowDown'].includes(e.key)) {
            e.preventDefault(); shift(e.key === 'ArrowUp' ? -1 : 1);
          }
        } }, h('small', i + 1), h('span', label), move(-1, '上移'), move(1, '下移'),
        btn('meter-move', PX.icon('x'), () => change('metrics', prefs.metrics.filter(k => k !== key),
          prefs.metrics[i + 1] || prefs.metrics[i - 1]),
        { disabled: prefs.metrics.length === 1, title: '移除', 'aria-label': '移除' + label })));
      }
      sequence.scrollTop = offset;
      if (focus) sequence.querySelector('[data-field="' + focus + '"]')?.focus({ preventScroll: false });
    }

    async function paint() {
      const request = ++revision;
      const { style, metrics, side: location } = prefs;
      try {
        const plan = await PX.api.call('resource_layout', { style, metrics, side: location, tray_count: prefs.tray_count });
        if (closed || request !== revision) return;
        const image = illustration(plan, prefs);
        rendered = plan;
        zoom.disabled = !plan;
        stage.dataset.side = style === 'edge' ? location : '';
        PX.clear(stage).appendChild(image);
        info.textContent = plan ? (style === 'tray' ? '放大示例' : '示例数据') : '模拟示意';
      } catch {
        if (!closed && request === revision) {
          PX.clear(stage);
          info.textContent = '预览暂不可用';
        }
      }
    }
    function update(focus) {
      const { style, palette, metrics } = prefs;
      name.textContent = styles[style][0] + ' · ' + palettes[palette].name;
      tips.textContent = !prefs.widget ? '监控已隐藏。勾选后显示，托盘仍可打开盘序。'
        : style === 'tray' ? '显示前 ' + Math.min(metrics.length, prefs.tray_count) + ' 项，可从隐藏区拖出。顺序由系统管理。'
          : style === 'edge' ? (prefs.locked ? '已锁定位置。可在下方换边，或右键解锁。' : '拖到任一屏幕边缘即可停靠。右键可切换样式。')
            : style === 'board' ? '趋势图跟随第一项。单击查看详情，右键切换样式。'
              : '单击看详情，右键换样式。' + (prefs.locked ? '位置已锁定。' : '按住可以拖动。');
      count.textContent = String(metrics.length);
      summary.textContent = metrics.slice(0, 5).map(k => fields[k][0]).join('、') + (metrics.length > 5 ? ' 等 ' + metrics.length + ' 项' : '');
      for (const [key, item] of Object.entries(styleButtons)) pressed(item, style === key);
      for (const [key, item] of Object.entries(colorButtons)) pressed(item, palette === key);
      for (const [key, item] of Object.entries(sizes)) pressed(item, prefs.scale === Number(key));
      for (const [key, item] of Object.entries(sideInputs)) pressed(item, prefs.side === key);
      for (const [key, item] of Object.entries(fieldButtons)) pressed(item, metrics.includes(key));
      for (const [key, item] of Object.entries(presetButtons)) pressed(item, presets[key].join() === metrics.join());
      for (const [key, item] of Object.entries(slotButtons)) pressed(item, prefs.tray_count === Number(key));
      tray.hidden = style !== 'tray';
      side.hidden = style !== 'edge';
      position.hidden = style === 'tray';
      drawOrder(focus);
      sensorNote.textContent = metrics.some(k => k.endsWith('_temp'))
        ? '温度约每 5 秒读取一次。GPU 取驱动可读的最高主温度。CPU 需已有的 LibreHardwareMonitor 或 OpenHardwareMonitor 提供封装温度。横线表示暂不可用。'
        : '首项用于面板趋势，任务栏按顺序取前几项。用上下按钮或 Alt + 方向键排序。单独显示内存时无需为它采集显卡、网络或磁盘。';
      rendered = null;
      zoom.disabled = true;
      if (!rendering) {
        rendering = true;
        queueMicrotask(() => { rendering = false; if (!closed) paint(); });
      }
    }
    function change(key, value, focus) {
      prefs[key] = value;
      edits[key] = value;
      note.textContent = '';
      update(focus);
    }
    update();
    PX.modal({ title: '自定义桌面监控', wide: true, body, initialFocus: views[activePanel],
      onClose: () => { closed = true; },
      actions: [{ spacer: true, node: note }, { label: '取消' }, { label: '保存', kind: 'primary', onClick: async () => {
        if (Object.keys(edits).length) await save(edits);
        PX.toast(!prefs.widget ? '已保存，桌面监控保持隐藏' : prefs.style === 'tray'
          ? '已切换到任务栏通知区，可从隐藏图标中拖出盘序。' : '已保存监控选项');
      } }] });
  };
  PX.meterOptions.move = moved;
})();
