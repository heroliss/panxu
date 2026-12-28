/* Trial and checkup receipts never include real file names from another review. */
(function () {
  'use strict';
  const { h, fmt } = PX;
  const categories = { space: '文件夹', files: '个人文件', dups: '重复副本', startup: '开机启动项', apps: '应用', services: '服务' };

  function exampleRow(file, complete) {
    const note = file.refs ? file.refs.complete ? `已有 ${file.refs.count} 处引用` : '引用未查完'
      : file.place === 'program' ? '程序可能需要' : '';
    const label = file.advice?.verdict_label;
    return h('div.sample-copy' + (complete ? '.answered' : ''), h('div.sample-path', file.path),
      complete ? h('div.sample-reason.small.muted', file.advice?.reason || '暂时没有判断依据') : null,
      complete ? h('span.sample-judgment', { dataset: { verdict: file.advice?.verdict || 'missing' } }, label || '未评估')
        : note ? h('span.small.muted', note) : null);
  }

  function examples(groups, complete = false) {
    return h('div.sample-groups', groups.map((g) => h('section',
      h('div.sample-name', h('b', g.name), h('span.muted', '每份 ' + fmt.bytes(g.size))),
      g.files.map((f) => exampleRow(f, complete)))));
  }

  function showResults(result, simulated, plan) {
    const partial = result.answered < result.total || result.errors.length;
    const u = result.usage || {};
    const stats = [result.model, simulated ? '模拟回答' : `${result.requests} 次请求`];
    if (u.input_tokens || u.output_tokens) stats.push(`输入 ${u.input_tokens || 0} · 输出 ${u.output_tokens || 0} tokens`);
    const body = h('div', h('div.inline', h('span.small.muted', stats.join('　·　')),
      plan ? h('span.small.muted', '使用 ChatGPT 订阅') : null, plan ? PX.connections.usage() : null),
      h('p.small', '仅使用虚构副本。盘序会拦下针对程序组件、已引用文件或引用未查完文件的删除建议。'),
      partial ? PX.notice(result.errors[0] || '没有得到所有回答。缺少判断的副本保留为未评估。', 'info') : null,
      examples(result.groups, true));
    PX.modal({ title: `${simulated ? '演练' : '示例'}复核 · 已评估 ${result.answered} / ${result.total} 份`, body, wide: true,
      actions: [{ label: '关闭', kind: 'primary' }] });
  }

  PX.tryReview = async () => {
    const info = await PX.api.call('ai_sample_preview');
    const init = PX.state.init, ai = init.settings.ai;
    const provider = init.presets.find((x) => x.id === ai.preset);
    const plan = !info.simulated && provider?.requires_login;
    const target = info.simulated ? '模拟模型' : (provider?.name || '当前服务') + ' · ' + ai.base_url;
    const body = h('div', h('p', '只用下面的虚构数据试一次，不读取你的文件，也不改变勾选。'),
      h('div.sample-to', h('b', info.model), h('div.small.muted', target),
        h('div.small', info.simulated ? '演练使用模拟回答，不联网、不消耗额度。'
          : '发送判断规则、示例路径、大小和引用统计，最多请求一次。' +
            (provider?.requires_login ? '使用 ChatGPT 套餐或点数。' : provider?.local ? '是否转发到云端取决于本机服务。' : '按服务商规则计费。'))),
      plan ? PX.connections.usage() : null, examples(info.groups));
    if (!await PX.confirm({ title: '用示例试复核', body, wide: true, ok: info.simulated ? '开始演练' : '发送示例' })) return;
    const line = h('p', info.simulated ? '正在模拟逐份判断…' : '正在等待模型回答，最多发一次请求…');
    const cancel = PX.cancelOnStart(line, info.simulated || provider?.local ? '已请求停止，正在等待本轮结束。'
      : '已请求停止。正在等本次请求结束，已发出的请求可能计入用量。');
    const modal = PX.modal({ title: '正在复核 3 组示例', locked: true, body: h('div', line, PX.progressBar(null)),
      actions: [{ label: '停止等待', onClick: cancel.stop }] });
    let result;
    try {
      result = await PX.api.run('ai_sample_review', { signature: info.signature }, null, cancel.started);
    } catch (e) {
      if (e.cancelled) PX.toast('已停止示例复核');
      else throw e;
    } finally {
      modal.close();
      PX.aiStatus?.refresh().catch(() => {});
    }
    if (result) showResults(result, info.simulated, plan);
  };

  PX.reviewReceipt = (ai) => {
    if (!ai?.breakdown?.length) return null;
    const cached = ai.breakdown.reduce((n, x) => n + x.cached, 0);
    const remaining = ai.breakdown.some((x) => x.remaining);
    const totals = `请求 ${ai.attempts} / ${ai.limit} 次` + (cached ? ` · 复用 ${cached} 项` : '');
    const preset = PX.state.init.presets.find((p) => p.id === ai.preset);
    const label = [preset?.name, ai.model, PX.state.init.sandbox ? '模拟用量' : ''].filter(Boolean).join(' · ');
    const u = ai.usage || {};
    return h('details.review-receipt',
      h('summary', h('span', PX.icon('spark'), h('b', 'AI 复核'), h('span', totals)),
        h('span', remaining || ai.errors?.length ? '部分未评估' : '查看明细'), PX.icon('chev')),
      h('div.receipt-body',
      h('div.inline', h('b', label || '本次复核'),
        preset?.requires_login && !PX.state.init.sandbox ? PX.connections.usage() : null),
      h('div.small.muted', u.input_tokens || u.output_tokens ?
        `输入 ${fmt.count(u.input_tokens || 0)} · 输出 ${fmt.count(u.output_tokens || 0)} tokens。` : '',
      '请求次数包含兼容性重试。未评估项仍可按本地检查结果逐项查看。'),
      h('table', h('thead', h('tr', ['类别', '请求次数', '新判断', '用缓存', '未评估'].map((x) => h('th', { scope: 'col' }, x)))),
        h('tbody', ai.breakdown.map((x) => h('tr', h('th', { scope: 'row' }, categories[x.scope] || '其他'),
          [x.requests, x.answered, x.cached, x.remaining].map((n) => h('td', String(n))))))),
      ai.errors?.length ? h('ul', ai.errors.map((e) => h('li', e))) : null,
      h('button.text-link', { type: 'button', onclick: () => PX.go('settings', { section: 'ai', top: true }) }, '调整请求上限与隐私设置')));
  };
})();
