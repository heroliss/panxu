/* System counters are live. A working-set request is confined to a reviewed, per-instance grant. */
(function () {
  'use strict';
  const { h, fmt, resourceChart: chart, resourceInsights: insights } = PX;
  const call = (name, params) => PX.api.call('resource_' + name, params);
  const button = (label, on, icon, style = '') => h('button.btn' + style, { type: 'button', onclick: on },
    icon ? PX.icon(icon) : null, label);
  const size = fmt.bytes;
  let current, meter = {}, seen = 0;
  const state = { selected: 'ram', range: 60, filter: 'all', order: 'working' };
  const facts = {
    ram: ['内存读数怎样看', [
      ['可用内存', 'Windows 可立即复用的物理内存，已包括待机缓存。系统缓存和可用内存有重叠，不能相加。'],
      ['已提交 / 上限', '系统已承诺提供的内存和当前上限，包含分页文件支持的部分。缩减应用工作集不会解除这项承诺。'],
      ['非分页池', '需要常驻物理内存的系统数据。盘序不清空系统缓存、待机列表或驱动内存。'],
      ['提示依据', '可用量低于两成且不足 4 GiB 时提示留意。连续三次低于一成且不足 2 GiB，提示持续偏低。提交量达上限的九成时优先提醒。只作参考，不会自动整理。'],
    ]],
    cpu: ['CPU 读数怎样看', [
      ['整机使用率', '统计两次采样间所有逻辑处理器的忙碌时间比例。与按频率修正的工具读数可能不同。'],
      ['应用列', '每次观察计算一次该主进程的 CPU 时间，不包含子进程。为避免误判，即使整机百分比很小，单个核心的明显活动也会阻止整理。'],
    ]],
    gpu: ['显卡读数怎样看', [
      ['最忙引擎', '把同一 GPU 引擎上各进程的负载合并，显示所有显卡中最忙的一个。它可能在执行 3D、解码或计算任务。'],
      ['显存', '专用和共享占用分别汇总所有可读适配器。共享部分使用系统内存，不能再次加到整机占用。'],
      ['读数缺失', '首次采集需要等待。系统或驱动未提供性能计数器时显示横线，不代表占用为零。'],
    ]],
    disk: ['磁盘读写怎样看', [
      ['整机吞吐量', '按两次采样间的读写字节差计算。总速率是所有可读磁盘的读取与写入之和。'],
      ['与空间的关系', '这里反映读写速度。查找哪些文件占用磁盘，请使用「空间分析」。'],
    ]],
    net: ['网络读数怎样看', [
      ['接收和发送', '统计网络接口的字节速率。虚拟网卡、局域网和内部转发都可能计入，数值与运营商带宽不一定一致。'],
      ['隐私', '盘序不检查通信内容、网址或连接对象，也不会自动把这些读数发送给模型。'],
    ]],
  };
  const explain = (key) => PX.modal({ title: facts[key][0], body: h('div.res-help',
    facts[key][1].map(([label, copy]) => h('div', h('b', label), h('p', copy)))), actions: [{ label: '知道了' }] });

  function details(key, sample, history, range) {
    const s = sample, recent = chart.slots(history, range), period = range / 60 + ' 分钟';
    const peak = i => { const values = recent.map(row => row[i]).filter(Number.isFinite); return values.length ? Math.max(...values) : null; };
    const pair = (a, b) => a != null && b != null ? size(a) + ' / ' + size(b) : '—';
    switch (key) {
      case 'cpu': return [['当前负载', chart.pct(s.cpu)], ['近 ' + period + '峰值', chart.pct(peak(2))],
        ['进程', s.processes ? fmt.count(s.processes) : '—'], ['线程', s.threads ? fmt.count(s.threads) : '—']];
      case 'gpu': return [['最忙引擎', chart.pct(s.gpu)], ['近 ' + period + '峰值', chart.pct(peak(3))],
        ['专用显存', size(s.dedicated)], ['共享显存', size(s.shared)]];
      case 'net': case 'disk': {
        const [, , , [one, two], [a, b]] = chart.series[key];
        return [[a, chart.rate(key === 'net' ? s.receive : s.read)], [b, chart.rate(key === 'net' ? s.send : s.write)],
          [a + '峰值 · ' + period, chart.rate(peak(one))], [b + '峰值 · ' + period, chart.rate(peak(two))]];
      }
      default: return [['可用内存', size(s.available)], ['已用 / 总量', pair(s.total - s.available, s.total)],
        ['提交量 / 上限', pair(s.commit, s.limit)], ['系统缓存', size(s.cache)]];
    }
  }

  async function save(changes) {
    const prefs = await call('settings', { changes });
    PX.state.init.settings.monitor = prefs;
    current?.controls(prefs);
    current?.refresh(true);
    return prefs;
  }

  function options() {
    PX.meterOptions(PX.state.init.settings.monitor, save);
  }

  async function ask() {
    const source = current, key = state.selected;
    if (!source || source.preparing) return;
    source.preparing = true;
    try {
      const snapshot = await call('preview', { metric: key, seconds: state.range });
      if (source !== current || source.hidden()) return;
      const captured = new Date().toLocaleTimeString('zh-CN');
      const where = PX.state.init.sandbox ? '演练环境只使用模拟回答。' : '点「发送」才会把你的问题和以下整机数字交给所选模型。';
      if (!await PX.confirm({ title: '向 AI 咨询这次读数', ok: '去提问', wide: true,
        body: h('div.res-help', h('p', where, '快照保留 10 分钟。'),
          h('div.res-facts.res-snapshot', Object.entries(snapshot.about).map(([k, v]) => h('div', h('span', k), h('b', v)))),
          h('p.muted', '不附应用名称、文件路径或使用记录。AI 只能解释读数，无法更改允许列表或执行整理。')) })) return;
      if (source !== current || source.hidden()) return;
      PX.ask({ type: 'performance', token: snapshot.token }, chart.series[key][0] + ' · ' + captured, null,
        { about: snapshot.about, questions: insights.questions(key, snapshot.about) });
    } catch (error) { if (source === current) PX.fail(error); }
    finally { source.preparing = false; }
  }

  const candidates = rows => rows.filter(row => row.allowed && !row.protected && !row.reason && row.grant);
  const duration = n => n < 60 ? n + ' 秒' : Math.floor(n / 60) + ' 分' + (n % 60 ? n % 60 + ' 秒' : '钟');
  function reason(row, prefs) {
    if (row.reason === 'observing') return '空闲 ' + duration(row.idle) + '，需 ' + duration(prefs.idle);
    if (row.reason === 'panxu') return '盘序自身受保护';
    if (row.reason === 'system') return '系统或受保护应用';
    if (row.reason === 'busy') return '仍有后台活动';
    if (row.reason === 'visible') return '窗口未最小化';
    if (row.reason === 'foreground') return '正在使用';
    if (row.reason === 'small') return '占用较小';
    if (!row.reason) return row.allowed ? (row.grant ? '可整理' : '等待复查') : '已空闲';
    return row.status;
  }

  async function permission(row) {
    const allow = !row.allowed;
    if (allow && !await PX.confirm({ title: '允许整理这个应用？', ok: '本次允许',
      body: h('div.res-help', h('b.res-identity', row.name, ' · PID ', row.pid),
        h('p', '只允许当前这一个主进程。所有窗口最小化且持续空闲后，点「一键整理」才会尝试缩减工作集。不会关闭应用或删除文件。'),
        h('p', '未使用的内存页由 Windows 管理。切回应用时可能需要重新读盘，实际收益会变化。'),
        h('p.muted', '允许后可随时撤回。应用或盘序重启后失效，不会交给 AI。')) })) return;
    try {
      await call('allow', { token: row.token, allowed: allow });
      if (!allow) current?.revoked(row.token);
      PX.toast(allow ? '已加入本次允许列表，尚未整理' : '已撤回允许');
      current?.refresh(true);
    } catch (error) { PX.fail(error); }
  }

  function outcome(result) {
    const delta = result.before != null && result.after != null ? result.after - result.before : null;
    const change = delta == null ? '无法比较整机读数' : delta ? '整机可用内存' + (delta > 0 ? '增加 ' : '减少 ') +
      size(Math.abs(delta)) : '整机可用内存未变化';
    const list = h('details.res-receipt', h('summary',
      h('b', '上次整理 · ' + result.done + ' / ' + result.items.length + ' 项'), h('span', change), h('small', '查看明细')),
    h('p.small.muted', fmt.datetime(result.time), '  ·  整机可用 ', size(result.before), ' → ', size(result.after),
      '。其他应用也在活动，净变化不等于本次释放量。'),
    result.items.map(item => h('div.res-receipt-line', h('b', item.name), item.reason === 'ok'
      ? h('span', '工作集 ', size(item.before), ' → ', size(item.after))
      : h('span', item.status))),
    h('p.small.muted', '工作集是此刻驻留在物理内存中的页面，应用再次访问时可重新加载。这里仅保留本次运行的最近一条记录。'));
    return list;
  }

  function render(root, opts = {}) {
    let snapshot = null, previous = '', paused = false, busy = false, loading = false, refreshAgain = false, epoch = 0;
    let timer = 0, observer = null, saving = false, measuring = false, failed = false, lastReceipt = '', lastTable = '';
    let invalidateDetail, askAfterReading = opts.section === 'advice';
    const session = current = { controls, refresh, leave, revoked, visibility, requestAdvice, hidden: () => hidden(),
      disposable: () => !session.preparing && !paused && !saving && !measuring && !search.input.value && state.filter === 'all' };
    const valid = () => current === session;
    const hidden = () => document.hidden || meter.background;
    const pause = button('暂停', togglePause, 'pause', '.quiet');
    const rate = h('span'), pulse = h('span.res-signal', rate);
    const widget = button('显示桌面监控', toggleWidget, 'meter');
    const help = button('监控选项', options, 'sliders');
    const header = h('div.page-head.res-head',
      h('div.res-title', h('h1', '性能监控'), pulse), h('div.actions', pause, help, widget));
    const issue = h('div.res-status', { role: 'status', hidden: true });
    const cards = {}, strip = h('div.res-cards', { role: 'group', 'aria-label': '选择查看的性能指标' });
    for (const [key, [label, icon]] of Object.entries(chart.series)) {
      const number = h('strong', '—'), canvas = h('canvas', { 'aria-hidden': 'true' });
      const tab = h('button.res-card', { type: 'button', dataset: { metric: key },
        onclick: () => { state.selected = key; drawGraphs(); } },
      h('span', PX.icon(icon), label), number, canvas);
      strip.appendChild(tab); cards[key] = { tab, number, canvas };
    }
    const graph = chart.graph();
    const range = h('select.res-range', { 'aria-label': '趋势范围', onchange: e => {
      state.range = Number(e.target.value); drawGraphs();
    } }, [60, 300].map(n => h('option', { selected: state.range === n, value: String(n) }, n === 60 ? '近 1 分钟' : '近 5 分钟')));
    const readings = h('div.res-readings');
    const explainLink = button('读数说明', () => explain(state.selected), 'info', '.quiet.small');
    root.append(header, issue, strip, h('section.res-panel.res-focus',
      h('div.res-graph-wrap', graph.root, range), h('aside.res-summary', readings, explainLink)));

    const sensorLine = h('summary'), sensorHelp = h('div'), sensors = h('details.res-sensors', { hidden: true }, sensorLine, sensorHelp);
    root.appendChild(sensors);
    const advice = h('b', '正在读取内存'), tip = h('p'), shield = h('span.res-report-icon', PX.icon('pulse'));
    const ai = button('AI 解读', ask, 'spark', '.small');
    ai.disabled = true;
    const banner = h('div.res-advice', shield, h('div.grow', advice, tip), ai);
    root.appendChild(banner);
    const scope = h('span.small.muted'), clear = button('全部撤回', async () => {
      try { await call('revoke'); revoked(); await refresh(true); PX.toast('已撤回本次所有允许'); } catch (error) { PX.fail(error); }
    }, null, '.quiet.small');
    const tidy = button('一键整理', organize, 'memory', '.primary');
    tidy.disabled = true; clear.hidden = true;
    const receipt = h('div'), filters = h('div.res-filter', { role: 'group', 'aria-label': '筛选应用' });
    const filterButtons = {};
    for (const key of ['all', 'allowed', 'ready']) {
      const item = button('', () => { state.filter = key; drawApps(true); }, null, '.small');
      filterButtons[key] = filters.appendChild(item);
    }
    const sort = h('select', { 'aria-label': '应用排序', onchange: e => { state.order = e.target.value; drawApps(true); } },
      [['working', '按内存'], ['cpu', '按 CPU'], ['name', '按名称']].map(([id, label]) =>
        h('option', { value: id, selected: state.order === id }, label)));
    const search = PX.makeSearch('搜索应用名或 PID', () => drawApps(true));
    search.input.type = 'search';
    search.input.spellcheck = false;
    const query = h('div.search-box', PX.icon('search', 'search-ic'), search.input);
    const body = h('div.res-list'), placeholder = h('div.res-empty', '正在核对桌面应用…');
    const records = new Map();
    const self = button('盘序占用', measureSelf, 'meter', '.quiet.small');
    async function measureSelf() {
      measuring = self.disabled = true;
      try {
        const info = await call('own_memory');
        if (!valid()) return;
        const data = [[info.partial ? '已核实部分' : '合计', size(info.host + info.views)],
          ['盘序主进程', size(info.host)], ['WebView2 界面 · ' + info.count + ' 个进程', info.count ? size(info.views) : '—']];
        PX.modal({ title: '盘序自身占用', body: h('div.res-help',
          h('p', PX.state.init.sandbox ? '以下为演练示例。' : '刚刚测量了专用驻留内存（USS）。',
            '盘序和它的界面进程始终受保护。'),
          h('div.res-facts', data.map(([label, value]) => h('div', h('span', label), h('b', value)))),
          info.partial && h('p.muted', '部分界面进程未能核实或已退出，合计可能偏低。'),
          h('p', '这里只算各进程独占的物理内存。下方列表的工作集还包括共享页面，所以数字会有差异。'),
          h('p.muted', '收起后会自动降低占用。几秒后，若没有任务、结果、草稿或整理授权需要保留，就会释放整个主界面。')),
        actions: [{ label: '知道了' }] });
      } catch (error) { if (valid()) PX.fail(error); }
      finally { measuring = false; if (valid()) drawApps(); }
    }
    const appHelp = button('整理规则', () => PX.modal({ title: '一键整理如何保护应用', body: h('div.res-help',
      h('p', '只请求 Windows 缩减当前允许且符合条件的主进程工作集。不结束应用，不清空待机列表，不修改虚拟内存。'),
      h('p', '盘序、界面子进程、系统和高权限进程始终受保护。仅列出当前账户能核实的桌面窗口主进程，不合计子进程。'),
      h('p', '所有窗口须最小化，工作集至少 64 MiB。持续观察 CPU、读写和可用的 GPU 负载。检测不到的后台任务仍可能存在，运行重要任务的应用请勿允许。'),
      h('p', '已允许的应用在悬浮窗运行时也会复查。等待时间不包含监控中断。整理后的 5 分钟内会跳过，快速恢复占用时会按偏好保护。'),
      h('p.muted', 'CPU 按整机能力折算。列表按工作集排序，共享内存可能在多个进程中出现，不能直接相加。')),
    actions: [{ label: '知道了' }] }), 'shield', '.quiet.small');
    root.appendChild(h('section.res-panel.res-apps', h('div.res-app-head', h('div.grow', h('div.inline', h('h2', '桌面应用与内存整理'), appHelp, self), scope),
      h('div.actions', clear, tidy)), receipt, h('div.res-filter-row', filters, h('div.actions', query, sort)),
    h('div.res-columns.res-labels', h('span', '主进程 · 点击查看详情'), h('span', '工作集'), h('span', 'CPU'),
      h('span', '当前状态'), h('span', '整理权限')), body, placeholder,
    h('p.res-foot', '只列出能核实的桌面窗口主进程，约每 4 至 5 秒更新。关闭应用需在详情中另行确认。')));
    function controls(prefs) {
      if (!prefs || !valid()) return;
      const active = prefs.widget && !meter.error;
      const noun = prefs.style === 'tray' ? '通知区读数' : '悬浮窗';
      const text = (active ? '隐藏' : meter.error ? '重试' : '显示') + noun;
      if (text !== widget.textContent) PX.clear(widget).append(PX.icon('meter'), text);
      widget.setAttribute('aria-pressed', String(active));
      widget.disabled = saving || meter.available === false;
      widget.title = meter.available === false ? '桌面版可使用原生监控'
        : prefs.style === 'tray' ? '悬停查看名称和读数，右键切换样式' : '单击查看详情，按住拖动，右键设置';
      const message = paused ? '已暂停' : failed ? '正在重试' : '每 ' + prefs.interval + ' 秒';
      if (rate.textContent !== message) rate.textContent = message;
      pulse.classList.toggle('off', paused || failed);
    }
    async function toggleWidget() {
      saving = widget.disabled = true;
      try {
        const prefs = await save({ widget: !!meter.error || !PX.state.init.settings.monitor.widget });
        PX.toast(!prefs.widget ? '已隐藏桌面监控' : prefs.style === 'tray'
          ? '可从任务栏的隐藏图标中找到盘序，拖出后常显。' : '已开启。单击看详情，右键切换样式。');
      } catch (error) { PX.fail(error); }
      finally { saving = false; controls(PX.state.init.settings.monitor); }
    }
    function togglePause() {
      paused = !paused;
      PX.clear(pause).append(PX.icon(paused ? 'play' : 'pause'), paused ? '继续' : '暂停');
      controls(PX.state.init.settings.monitor);
      if (paused) { stopPolling(); drawApps(true); }
      else { drawApps(true); refresh(true); }
    }
    function drawGraphs() {
      const sample = snapshot?.sample || {}, rows = snapshot?.history || [];
      for (const [key, card] of Object.entries(cards)) {
        card.tab.setAttribute('aria-pressed', String(key === state.selected));
        card.number.textContent = chart.format(key, chart.value(key, sample));
        chart.mini(card.canvas, key, rows);
      }
      graph.update(state.selected, rows, state.range, sample);
      if (snapshot) {
        const [level, title, copy] = insights.guide(state.selected, snapshot, state.range);
        banner.dataset.level = level;
        if (advice.textContent !== title) advice.textContent = title;
        if (tip.textContent !== copy) tip.textContent = copy;
        const extra = insights.readings(snapshot.prefs, sample);
        sensors.hidden = !extra.length;
        const key = extra.map(item => item.name).join();
        if (sensors.dataset.keys !== key) {
          sensors.dataset.keys = key;
          PX.clear(sensorLine); PX.clear(sensorHelp);
          for (const field of extra) {
            sensorLine.appendChild(h('span', field.name, h('b')));
            sensorHelp.appendChild(h('p', h('b', field.name + '　'), field.help));
          }
          sensorLine.appendChild(h('small', '读数来源'));
        }
        extra.forEach((field, i) => {
          const cell = sensorLine.children[i].lastChild;
          if (cell.textContent !== field.value) cell.textContent = field.value;
        });
      }
      const items = details(state.selected, sample, rows, state.range);
      if (!readings.children.length) for (const _ of items) readings.appendChild(h('div', h('span'), h('b')));
      items.forEach(([label, number], index) => {
        const row = readings.children[index];
        row.firstChild.textContent = label; row.lastChild.textContent = number;
      });
    }

    function requestAdvice() {
      if (paused || failed) { PX.toast('请先恢复性能读数，再查看当前负载。'); return; }
      if (!snapshot?.sample?.total) { askAfterReading = true; return; }
      askAfterReading = false;
      if (document.querySelector('.backdrop') || hidden()) return;
      if (ai.disabled) { PX.toast('暂时无法取得有效快照，请稍后再试。'); return; }
      state.selected = insights.metricFor(snapshot.prefs.metrics?.[0]);
      drawGraphs();
      ask();
    }

    function revoked(token) {
      if (!valid()) return;
      for (const row of snapshot?.apps || []) {
        if (!token || token === row.token) { row.allowed = false; row.grant = ''; }
      }
      drawApps(true);
    }
    function makeRow(row) {
      const name = h('b'), pid = h('span'), value = h('b'), bar = h('i'), cpu = h('span.num');
      const state = h('span.res-reason'), lock = h('span.res-lock', PX.icon('shield'), '保护中');
      const action = button('', () => permission(record.row), null, '.small');
      const inspect = h('button.res-process', { type: 'button', onclick: () => {
        invalidateDetail = PX.resourceDetail(record.row, () => valid() && !paused && !hidden(), () => refresh(true));
      } },
      PX.processBadge?.(row) || PX.icon('apps'), h('div', name, h('span', pid, h('em', '查看详情'))));
      const node = h('div.res-columns.res-row',
        inspect,
        h('div.res-amount', value, h('div', bar)), cpu, state, h('div.res-permission', lock, action));
      const record = { node, name, pid, value, bar, cpu, state, lock, action, inspect };
      return record;
    }
    function drawApps(force = false) {
      const rows = snapshot?.apps || [], list = rows.filter(row => row.allowed);
      const blocked = failed || snapshot?.error || snapshot?.app_error;
      const locked = paused || busy || blocked;
      const ready = paused || blocked ? [] : candidates(rows);
      const prefs = PX.state.init.settings.monitor;
      ai.disabled = paused || failed || snapshot?.error || !snapshot?.sample?.total;
      self.disabled = measuring || paused || failed || !snapshot?.sample?.total;
      pause.disabled = busy;
      clear.hidden = !list.length;
      const action = busy ? '正在复查…' : ready.length && !locked ? '一键整理 ' + ready.length + ' 项' : '一键整理';
      tidy.disabled = !!locked || !ready.length;
      if (tidy.textContent !== action) PX.clear(tidy).append(PX.icon('memory'), action);
      scope.textContent = paused ? (prefs.widget ? '页面已暂停，桌面监控仍在更新。可随时撤回允许。' : '已暂停。继续监控后重新核实空闲状态。')
        : blocked ? '等待读数恢复后才可整理，仍可撤回允许。'
          : !list.length ? '先允许需要整理的应用。只处理已最小化且持续空闲的主进程。'
            : ready.length ? '已允许 ' + list.length + ' 项，符合条件 ' + ready.length + ' 项。不会关闭应用。'
              : '已允许 ' + list.length + ' 项。还没有符合条件的应用，可在下方查看原因。';
      const groups = { all: ['全部', rows], allowed: ['已允许', list], ready: ['可整理', ready] };
      for (const [key, [text, items]] of Object.entries(groups)) {
        const tab = filterButtons[key], label = text + ' ' + items.length;
        if (tab.textContent !== label) tab.textContent = label;
        tab.setAttribute('aria-pressed', String(state.filter === key));
      }
      const id = [snapshot?.apps_seq, list.length, ready.length, prefs?.idle, locked, state.order, state.filter,
        snapshot?.sample?.total, blocked].join('-');
      if (!force && id === lastTable) return;
      lastTable = id;
      const needle = search.query.trim().toLowerCase();
      const filtered = groups[state.filter][1].filter(row => !needle || row.name.toLowerCase().includes(needle)
        || String(row.pid).includes(needle) || ('pid ' + row.pid).includes(needle));
      filtered.sort((a, b) => (state.order === 'name' ? a.name.localeCompare(b.name, 'zh-CN')
        : (b[state.order] ?? -1) - (a[state.order] ?? -1)) || a.pid - b.pid);
      const max = Math.max(1, ...rows.map(row => row.working));
      const visible = new Set(filtered.map(row => row.token));
      for (const [key, record] of records) {
        if (!visible.has(key)) {
          PX.processBadge?.remove?.(record.node);
          record.node.remove(); records.delete(key);
        }
      }
      placeholder.hidden = !!filtered.length;
      if (!filtered.length) placeholder.textContent = needle ? '当前筛选范围没有匹配的桌面应用。'
        : state.filter === 'allowed' ? '在「全部」中选择要允许的应用。'
        : state.filter === 'ready' ? '暂时没有允许且持续空闲的应用。'
          : blocked ? '等待读数恢复…' : !snapshot?.apps_seq ? '正在核对桌面应用…' : '没有可核实的桌面应用。';
      // Keep rows in place under the pointer or keyboard focus during a live refresh.
      const hold = !force && (body.matches(':hover') || body.contains(document.activeElement));
      filtered.forEach((row, i) => {
        let r = records.get(row.token);
        if (!r) { r = makeRow(row); records.set(row.token, r); body.appendChild(r.node); }
        r.row = row;
        if (!hold && body.children[i] !== r.node) body.insertBefore(r.node, body.children[i]);
        r.name.textContent = r.name.title = row.name;
        r.pid.textContent = 'PID ' + row.pid;
        r.inspect.disabled = !!locked;
        r.inspect.setAttribute('aria-label', '查看 ' + row.name + ' · PID ' + row.pid + ' 的进程详情');
        r.value.textContent = size(row.working);
        r.value.title = '驻留内存 ' + size(row.working) + ' · 专用提交 ' + size(row.private);
        r.bar.style.width = (row.working / max * 100) + '%';
        r.cpu.textContent = Number.isFinite(row.cpu) ? row.cpu.toFixed(1) + '%' : '—';
        const pending = row.allowed && (paused ? '已暂停 · 可撤回' : blocked ? '等待读数恢复'
          : busy && ready.includes(row) ? '正在复查…' : '');
        r.state.textContent = pending || reason(row, prefs);
        r.state.title = pending || (row.allowed && !row.reason && !row.grant ? '等待复查' : row.status);
        r.node.dataset.ready = String(!locked && ready.includes(row));
        r.action.hidden = row.protected;
        r.lock.hidden = !row.protected;
        r.action.disabled = !!locked && !row.allowed;
        r.action.textContent = row.allowed ? '撤回' : '允许';
        r.action.dataset.allowed = String(row.allowed);
        r.action.setAttribute('aria-label', r.action.textContent + '整理 ' + row.name + ' · PID ' + row.pid);
      });
    }
    async function organize() {
      if (tidy.disabled || busy || paused || PX.workBlocked?.()) return;
      const grants = candidates(snapshot?.apps || []).map(row => row.grant);
      if (!grants.length) return;
      busy = true; drawApps(true);
      try {
        const result = await PX.api.run('resource_tidy', { grants });
        PX.toast(result.done ? '已请求整理 ' + result.done + ' 项，可展开查看实际变化' : '应用状态已变化，已全部跳过');
      } catch (error) { PX.fail(error); }
      finally {
        busy = false;
        if (valid()) {
          for (const row of snapshot?.apps || []) row.grant = '';
          drawApps(true); refresh(true);
        }
      }
    }
    function report() {
      const notes = [];
      if (failed || snapshot?.error) notes.push('读数暂不可用，正在重试。旧读数仅供参考。');
      else if (snapshot?.app_error) notes.push('暂时无法核实应用状态，已暂停整理。');
      if (meter.error) notes.push('桌面监控未能显示，请重试或在监控选项中更换样式。');
      issue.hidden = !notes.length;
      if (issue.textContent !== notes.join(' ')) issue.textContent = notes.join(' ');
    }
    async function refresh(force = false) {
      if (!valid() || paused || hidden()) return;
      if (loading) { refreshAgain = true; return; }
      const started = epoch;
      loading = true; clearTimeout(timer);
      try {
        const data = await call('status', { previous: force || failed ? '' : previous });
        if (!valid() || started !== epoch || paused || hidden() || data.same) return;
        if (data.background) {
          meter = { ...meter, background: true };
          stopPolling();
          return;
        }
        previous = data.revision; snapshot = data;
        PX.state.init.settings.monitor = data.prefs;
        failed = false;
        controls(data.prefs);
        if (data.outcome && data.outcome.time !== lastReceipt) {
          lastReceipt = data.outcome.time;
          PX.clear(receipt).appendChild(outcome(data.outcome));
        }
        drawGraphs(); drawApps(force); report();
        if (askAfterReading && data.sample?.total) requestAdvice();
      } catch (error) {
        if (!valid() || started !== epoch) return;
        if (!failed) console.warn('Performance view unavailable', error);
        failed = true; controls(PX.state.init.settings.monitor); report(); drawApps(true);
      } finally {
        loading = false;
        if (valid() && !paused && !hidden()) {
          const again = refreshAgain; refreshAgain = false;
          timer = setTimeout(() => refresh(again), again ? 0 : failed ? 3500 : !snapshot?.sample?.total ? 350 : 1000);
        }
      }
    }
    function stopPolling() {
      epoch++;
      invalidateDetail?.();
      clearTimeout(timer);
      call('leave').catch(() => {});
      for (const row of snapshot?.apps || []) row.grant = '';
    }
    function visibility() {
      if (hidden()) stopPolling();
      else if (!paused) { drawApps(true); refresh(true); }
    }
    let frame;
    function repaint() {
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(() => { if (valid() && !hidden()) drawGraphs(); });
    }
    const theme = new MutationObserver(repaint);
    function leave() {
      if (!valid()) return;
      current = null; stopPolling();
      PX.processBadge?.forget?.();
      document.removeEventListener('visibilitychange', visibility);
      cancelAnimationFrame(frame);
      observer?.disconnect(); theme.disconnect();
    }
    session.report = report;
    document.addEventListener('visibilitychange', visibility);
    observer = new ResizeObserver(repaint); observer.observe(strip); observer.observe(graph.root);
    theme.observe(document.documentElement, { attributeFilter: ['data-theme'] });
    controls(PX.state.init.settings.monitor);
    drawGraphs(); drawApps(); report(); refresh(true);
    if (opts.section === 'options') options();
  }

  PX.pages.resources = { render, leave: () => current?.leave() };
  PX.resources = { candidates, options, disposable: () => !!current?.disposable(), onMeter(next) {
    if (!next) return;
    const changed = !!meter.background !== !!next.background;
    meter = next;
    if (changed) current?.visibility();
    if (meter.background) return;
    if (next.prefs) {
      PX.state.init.settings.monitor = next.prefs;
      current?.controls(next.prefs);
    }
    current?.report?.();
    if (next.open && next.open !== seen && PX.currentPage() && !document.querySelector('.backdrop')) {
      seen = next.open;
      PX.advisor?.close();
      if (next.target === 'options' || next.target === 'advice') {
        if (PX.currentPage() === 'resources') (next.target === 'options' ? options : current?.requestAdvice)?.();
        else PX.go('resources', { top: true, section: next.target });
      } else if (PX.currentPage() === 'resources') document.getElementById('main')?.scrollTo({ top: 0 });
      else PX.go('resources', { top: true });
    }
  } };
})();
