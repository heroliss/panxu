/* Local one-instance inspection. There is deliberately no action on the live list to end an app. */
(function () {
  'use strict';
  const { h, fmt } = PX;
  const call = (name, params) => PX.api.call('resource_' + name, params);
  const size = n => Number.isFinite(n) ? fmt.bytes(n) : '—';
  const pct = n => Number.isFinite(n) ? n.toFixed(1) + '%' : '—';
  const facts = pairs => h('div.res-facts.res-snapshot', pairs.map(([label, value]) =>
    h('div', h('span', label), h('b', value == null ? '—' : String(value)))));
  const meter = (label, value, note) => h('div', h('span', label), h('b', value), h('small', note));
  const identity = data => h('b.res-identity', data.name, ' · PID ', data.pid);

  function evidence(data) {
    const delta = Number.isFinite(data.delta) && data.span > 0
      ? data.span + ' 秒内 ' + (data.delta > 0 ? '+' : data.delta < 0 ? '−' : '') + size(Math.abs(data.delta))
      : '等待下一次读数';
    const basics = [
      ['程序自报名称', data.product || '未提供'], ['公司信息', data.company || '未提供'],
      ['启动时间', data.started ? fmt.datetime(data.started) : '—'], ['桌面窗口', data.windows],
      ['窗口状态', data.minimized ? '已最小化' : '仍有窗口未最小化'], ['整理状态', data.status],
      ['线程数', data.threads], ['句柄数', data.handles],
    ];
    const children = data.children || [];
    return h('div.task-evidence',
      h('div.task-stats',
        meter('驻留内存 · 工作集', size(data.working), delta), meter('专用提交', size(data.private), '含未驻留部分'),
        meter('CPU', pct(data.cpu), '按整机能力折算'),
        meter('I/O 读写', Number.isFinite(data.io_rate) ? size(data.io_rate) + '/s' : '—', '包括文件和其他设备')),
      h('div.task-interpret', h('b', '建议先做什么'), h('p', data.effect),
        data.signals.map(text => h('p.muted', text))),
      h('details', h('summary', '程序来源与技术信息'),
        h('p.task-path', data.path), data.description_file && h('p', data.description_file),
        facts(basics), h('p.small.muted', '名称与公司信息来自程序文件，未经签名核验。线程负责执行任务，句柄用于引用系统资源，数量多不一定异常。'),
        h('p.small.muted', '工作集是当前留在物理内存中的部分，包含共享页。专用提交是系统为该进程单独承诺的内存。两项可能重叠，不能相加。')),
      h('details', h('summary', '直接子进程 · 已核实 ' + children.length + ' 项'),
        children.map(child => h('div.task-child', h('b', child.name), h('span', 'PID ', child.pid), h('span', size(child.working)))),
        h('p.small.muted', data.omitted == null ? '暂时无法核对子进程。'
          : data.omitted ? '另有 ' + data.omitted + ' 项未列出。仅展示核实过的最多 8 项。'
            : '仅供查看。子进程可能承担不同任务，主进程退出后也可能继续运行。')));
  }

  function confirmAction(data) {
    if (data.action === 'close') return PX.confirm({ title: '向这个窗口请求正常关闭？', ok: '请求正常关闭',
      body: h('div.res-help', identity(data), h('p', data.effect),
        h('p', '会发出与关闭窗口相同的请求。请先保存工作，有的应用不会询问就退出，有的会收进托盘。'),
        h('p.muted', '请求被接受后会撤回此进程的整理权限。不会自动强制结束。')) });
    return new Promise(resolve => {
      const check = h('input', { type: 'checkbox' });
      let accept;
      check.addEventListener('change', () => { accept.disabled = !check.checked; });
      PX.modal({ title: '强制结束这个进程？', body: h('div.res-help', identity(data),
        h('p', '未保存的内容会丢失，正在写入的文件可能损坏。此操作无法撤销。'),
        h('p', data.effect), h('p', '只处理上面这个主进程，其他实例和子进程不会被逐个结束。'),
        h('label.task-confirm', check, '我已核对保存提示和任务，接受未保存内容丢失的风险。')),
        actions: [{ label: '取消', value: false }, { label: '确认强制结束', kind: 'destructive', disabled: true,
          ref: button => { accept = button; }, onClick: () => check.checked === true }],
        onClose: result => resolve(result === true && check.checked === true) });
    });
  }

  PX.resourceDetail = function (row, current, changed) {
    const token = row.token;
    const content = h('section.task-detail'), message = h('div.task-message', { role: 'status', hidden: true });
    const body = h('div', message, content);
    let open = true, pending = false, data, timer, refresh, ask, generation = 0, finished = false;
    const valid = () => open && current();
    const panel = PX.modal({ title: '进程详情', body, wide: true,
      canClose: () => !pending || !data,
      actions: [{ label: '返回列表' }, { spacer: true },
        { label: '刷新读数', ref: b => { refresh = b; }, onClick: async () => { await load(); return false; } },
        { label: 'AI 解读', ref: b => { ask = b; }, onClick: consult, disabled: true }],
      onClose: () => { open = false; clearTimeout(timer); } });

    function status(text, warn = false) {
      message.hidden = !text; message.textContent = text || '';
      message.dataset.warn = String(warn);
    }
    function lock(value) {
      pending = value; refresh.disabled = value || finished;
      ask.disabled = value || !data;
    }
    function receipt(outcome, wait) {
      const notes = {
        exited: '已确认这个主进程退出。',
        background: '原进程仍在运行，当前无法核实主窗口。应用可能在保存或已收起到托盘，请先到应用中查看。',
        running: 'Windows 仍在处理结束请求。未确认退出前，请先等待。',
        unknown: '已发出请求，Windows 暂时无法核实退出状态。请返回应用检查。',
      };
      data = null;
      finished = outcome === 'exited';
      PX.clear(content).append(identity(row));
      status(notes[outcome] || notes.unknown, outcome === 'unknown');
      message.dataset.done = String(finished);
      if (finished) {
        refresh.hidden = ask.hidden = true;
        changed();
      } else if (wait) timer = setTimeout(load, wait * 1000 + 150);
    }
    function invalidate() {
      if (!open || finished) return;
      ++generation;
      clearTimeout(timer);
      data = null;
      ask.disabled = true;
      PX.clear(content);
      status('页面已暂停或收起。请刷新读数，重新核对当前窗口。');
    }
    function draw() {
      const item = data;
      const action = item.action === 'force' ? '强制结束…' : '请求关闭…';
      const control = item.action && h('button.btn.small' + (item.action === 'force' ? '.task-force' : ''),
        { type: 'button', onclick: () => execute(item) }, action);
      const stamp = new Date(Date.now() - item.age * 1000).toLocaleTimeString('zh-CN');
      PX.clear(content).append(h('div.task-identity', PX.processBadge?.(row) || PX.icon('apps'), h('div.grow', identity(item),
        h('p.muted', item.description)), h('span', item.role)),
      h('div.task-caption', '按名称推测用途，仅作参考。', '读数采于 ', stamp, '，可手动刷新。'),
      evidence(item),
      h('div.task-action', h('div.grow', h('b', item.action === 'force' ? '最后手段' : item.wait ? '等待应用响应' : '窗口操作'),
        h('p', item.note)), control || null));
    }
    async function load() {
      if (!valid() || finished) return;
      if (pending) { timer = setTimeout(load, 500); return; }
      const reading = ++generation;
      clearTimeout(timer); data = null; lock(true);
      status('正在核对程序和窗口…');
      PX.clear(content);
      try {
        const item = await call('detail', { token });
        if (!open || reading !== generation) return;
        if (item.outcome && valid()) { receipt(item.outcome, item.wait); return; }
        if (!valid() || item.pid !== row.pid || item.name !== row.name) throw new Error('应用状态已变化，请返回列表重新查看。');
        data = item; status(''); draw();
        if (data.wait) timer = setTimeout(load, data.wait * 1000 + 150);
      } catch (error) {
        if (open && reading === generation) status(error.message || '暂时无法核对这个窗口。', true);
      } finally { if (open) lock(false); }
    }
    async function execute(item) {
      if (!valid() || pending || data !== item || !['close', 'force'].includes(item.action)) return;
      if (PX.workBlocked?.()) return;
      lock(true);
      try {
        if (!await confirmAction(item) || !valid() || item !== data) return;
        const result = await call('control', { token, ticket: item.ticket, operation: item.action,
          confirm: true, accept_loss: item.action === 'force' });
        if (!open) return;
        if (result.exited) { receipt('exited'); return; }
        changed();
        data = null;
        PX.clear(content).append(identity(item));
        if (item.action === 'force') {
          status('已请求 Windows 结束主进程，正在确认退出状态。');
        } else {
          status('已请求正常关闭。请先回到应用处理保存提示。正在复查，不会自动强制结束。');
        }
        timer = setTimeout(load, 900);
      } catch (err) {
        data = null;
        PX.clear(content);
        status(err.message || '无法确认操作结果，请刷新读数。', true);
      } finally { if (open) lock(false); }
    }
    async function consult() {
      if (!data || !valid() || pending) return false;
      const item = data;
      lock(true);
      try {
        const snap = await call('detail_preview', { token, ticket: data.ticket });
        if (!valid() || data !== item) return false;
        const allowed = await PX.confirm({ title: '向 AI 咨询进程读数', ok: '去提问', wide: true,
          body: h('div.res-help', h('p', PX.state.init.sandbox ? '演练使用模拟回答。' : '点击「发送」时，才会把问题和以下内容交给所选模型。'),
            facts(Object.entries(snap.about)),
            h('p.muted', '不附程序名、路径、PID、窗口标题和子进程信息。快照保留 10 分钟。AI 不能关闭应用或修改权限。')) });
        if (allowed && valid() && data === item) {
          panel.close();
          PX.ask({ type: 'process', token: snap.token }, '进程快照 · ' + item.role, null,
            { about: snap.about, questions: PX.resourceInsights.process(item) });
        }
      } catch (err) { if (open) status(err.message || '请刷新后再试。', true); }
      finally { if (open) lock(false); }
      return false;
    }
    load();
    return invalidate;
  };
})();
