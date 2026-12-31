/* Local guidance stays available offline. Only the reviewed backend snapshot can accompany a question. */
(function () {
  'use strict';
  const chart = PX.resourceChart;
  const topics = {
    ram: ['内存够用吗？要看哪些读数？', '现在整理内存会有帮助吗？', '哪些变化值得继续观察？'],
    cpu: ['CPU 是短时冲高还是持续繁忙？', '该如何找到忙碌的应用？', '为什么有时和任务管理器不同？'],
    gpu: ['最忙引擎能说明显卡卡顿吗？', '显存和共享内存怎样区分？', '如何判断是渲染还是视频任务？'],
    disk: ['这组读写速度能判断磁盘忙吗？', '怎样查出哪个程序正在读写？', '和磁盘剩余空间有什么关系？'],
    net: ['收发速度能说明网络慢吗？', '如何区分下载和局域网传输？', '应该再检查哪些读数？'],
  };
  const metricFor = k => ['cpu', 'cpu_temp'].includes(k) ? 'cpu'
    : ['gpu', 'gpu_temp', 'dedicated'].includes(k) ? 'gpu'
      : ['disk', 'read', 'write'].includes(k) ? 'disk'
        : ['network', 'receive', 'send'].includes(k) ? 'net' : 'ram';

  function guide(key, snapshot, seconds) {
    const { advice, sample, history } = snapshot;
    // Always retain a pressure warning even when the user changes tabs.
    if (key === 'ram' || !sample?.total || advice[0] !== 'normal') return advice;
    const label = chart.series[key][0], columns = chart.series[key][3];
    const rows = chart.slots(history, seconds);
    const values = rows.map(row => columns.length === 1 ? row[columns[0]]
      : columns.every(c => Number.isFinite(row[c])) ? row[columns[0]] + row[columns[1]] : null);
    const current = chart.value(key, sample);
    if (!Number.isFinite(current)) return ['waiting', label + ' 暂无读数',
      key === 'gpu' ? '开始监控时需要等待采样。若一直显示横线，显卡驱动可能没有提供计数器。' : '需要连续采样才能计算变化。缺失的数据不会按零计算。'];
    const points = values.filter(Number.isFinite);
    if (points.length < 3) return ['waiting', '正在积累' + label + '样本', '单次读数容易受应用启动或瞬时任务影响，再观察几次。'];
    const mean = chart.format(key, points.reduce((a, b) => a + b, 0) / points.length);
    const peak = Math.max(...points);
    if (columns.length === 2) {
      const [a, b] = chart.series[key][4];
      return ['info', label + ' · ' + a + '与' + b + '合计平均 ' + mean,
        '有效样本峰值 ' + chart.rate(peak) + '。' + (key === 'disk'
          ? '速度不能反映排队时长。卡顿时可在任务管理器中查看磁盘活动时间。'
          : '局域网和虚拟网卡也会计入。判断连接质量还需核对延迟和实际下载速度。')];
    }
    const recent = values.slice(-3);
    if (recent.length === 3 && recent.every(n => Number.isFinite(n) && n >= 90)) {
      return ['watch', label + ' 最近三次都很忙', key === 'cpu'
        ? '可在下方按 CPU 排序，先核对是否有正在处理的任务。' : '请先核对游戏、渲染或视频任务。最忙的引擎无法代表整张显卡。'];
    }
    return ['info', label + ' · 有效样本平均 ' + mean,
      '峰值 ' + chart.pct(peak) + '。' + (key === 'cpu'
        ? '单次升高可能只是启动或加载。持续卡顿时可在下方按 CPU 排序查看。'
        : '显示最忙的引擎。视频解码、渲染和计算都可能使读数上升。')];
  }

  const sensors = {
    cpu_temp: ['CPU 温度', '需已有 LibreHardwareMonitor 或 OpenHardwareMonitor 提供 CPU 封装温度。'],
    gpu_temp: ['GPU 温度', '取驱动可读的最高主温度，可能与最忙引擎来自不同显卡。'],
    battery: ['电池电量', 'Windows 提供的剩余电量。台式机可能没有电池。'],
  };
  function readings(prefs, sample) {
    return (prefs.metrics || []).filter(k => sensors[k]).map(k => {
      const [name, help] = sensors[k];
      const value = Number.isFinite(sample[k]) ? (k === 'battery' ? Math.round(sample[k]) + '%' : sample[k].toFixed(1) + ' °C')
        : sample[k + '_pending'] || !(k in sample) ? '等待读数' : '暂不可用';
      return { name, value, help };
    });
  }

  function questions(key, about) {
    const items = [...topics[key]];
    if ('CPU 封装温度' in about || '可读 GPU 最高主温度' in about) items[2] = '怎样结合温度和负载判断散热表现？';
    return items;
  }

  function process(item) {
    const first = item.protected ? '为什么需要谨慎保留这类应用？'
      : item.action === 'force' || item.wait ? '请求关闭后没退出，先检查什么？'
        : item.allowed ? '整理这个应用的内存有什么影响？' : '这类程序通常在做什么？';
    return [first, '这部分内存占用值得担心吗？', '如何核对后台工作和未保存内容？'];
  }
  PX.resourceInsights = { guide, questions, process, metricFor, readings };
})();
