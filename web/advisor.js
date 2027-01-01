/* 问 AI: one drawer for the whole app. Any row's 「问 AI」 opens it with that object as context;
   the conversation lives here (the backend keeps no history) and can be continued. */
(function () {
  'use strict';
  const { h } = PX;
  const FIRST = '这是什么？可以清理吗？';
  const GLOBAL_HINTS = ['我的 C 盘为什么快满了？', '哪些东西最值得清理？', '「建议你看看」里的项目该怎么选？'];
  const TARGET_PROMPTS = {
    performance: ['这组读数说明有内存压力吗？', '电脑有点卡，应该先检查什么？', '整理内存会影响什么？'],
    process: ['这个类型的应用通常在做什么？', '这些读数值得担心吗？', '关闭前应该确认什么？'],
    startup: ['这是什么？可以禁用吗？', '禁用后会影响哪些软件？'],
    service: ['这是什么服务？可以改为手动或禁用吗？', '停用后会影响哪些功能？'],
    app: ['这是什么软件？可以卸载吗？', '其他程序会依赖它吗？'],
    rule: ['这项清理删的是什么？', '清理后会有什么影响？'],
  };
  const hintsFor = (target) => (!target || target.type === 'global' ? GLOBAL_HINTS
    : TARGET_PROMPTS[target.type] || [FIRST, '删除后会有什么影响？']);
  const READABLE_EXT = /\.(txt|md|csv|json|yaml|yml|toml|ini|xml|html|htm|log|tex|py|js|ts|java|c|cpp|h|go|rs|sql|sh|ps1|bat|docx|pptx|xlsx)$/i;
  const talks = new Map(); // key -> {target, label, messages: [{role, content}], busy, error, content, draft}
  let current = null;
  let lastReading = null;
  const expired = t => t?.reading && Date.now() - t.reading.at >= 600000;
  function prune() {
    const recent = [...talks].reverse().filter(([, t]) => t.reading);
    recent.forEach(([k, t], index) => {
      // The source can expire while the user is still editing a question.
      if ((index >= 6 || (expired(t) && !t.draft)) && !t.busy && t !== current) talks.delete(k);
    });
  }
  let drawer = null;

  const keyOf = (target) => {
    const ai = PX.state.init.settings.ai;
    return JSON.stringify([ai.preset, ai.chatgpt_account, ai.base_url, ai.model,
      PX.aiStatus?.signature(), target || { type: 'global' }]);
  };

  function talk(target, label) {
    const key = keyOf(target);
    if (!talks.has(key)) talks.set(key, { target: target || { type: 'global' }, label, messages: [], busy: false, error: '', content: false, draft: '' });
    else if (label) talks.get(key).label = label;
    return talks.get(key);
  }

  function needsKey() {
    const init = PX.state.init;
    return !PX.checkupAIReady(init) || !(init.settings.ai.base_url || '').trim();
  }

  const canReadDoc = (t) => t.target.type === 'file' && READABLE_EXT.test(t.target.path || '') && !!(PX.state.init && PX.state.init.settings.ai.send_file_content);

  async function send(t, draft) {
    const text = draft.trim();
    if (!text || t.busy) return;
    if (expired(t)) {
      t.error = '快照已过期，请回到性能监控核对新读数。原问题仍可复制。';
      draw();
      return;
    }
    if (talks.get(keyOf(t.target)) !== t) {
      current = talk(t.target, t.label);
      if (t.reading) current.reading = t.reading;
      draw();
      PX.toast('模型连接已变更，请重新确认问题再发送。');
      return;
    }
    const includeContent = !!(t.content && canReadDoc(t));
    t.content = false;
    t.messages.push({ role: 'user', content: text });
    t.draft = '';
    t.busy = true;
    t.error = '';
    if (t === current) draw();
    try {
      const page = document.querySelector('.nav-item.active span');
      const r = await PX.api.run('ai_ask', { messages: t.messages, target: t.target, page: page ? page.textContent : '',
        include_content: includeContent, connection_signature: PX.aiStatus?.signature() });
      t.messages.push({ role: 'assistant', content: r.answer, cached: r.cached });
    } catch (e) {
      t.messages.pop();
      t.draft = draft;
      t.error = e.message || '未能发送，问题已保留。请检查连接后重试。';
    }
    t.busy = false;
    if (t === current) draw();
  }

  // the model may still use a little Markdown; show it as plain text
  const plain = (s) => String(s || '').replace(/\*\*(.+?)\*\*/g, '$1').replace(/^#{1,4}\s+/gm, '').replace(/^\s*[-*]\s+/gm, '• ');

  function composer(t) {
    const input = h('textarea', { rows: 2, value: t.draft, readOnly: t.busy, 'aria-label': '问题',
      placeholder: t.busy ? '正在等待回答…' : t.messages.length ? '继续追问…' : '输入问题，或点选上方的常用问题',
      oninput: () => { replaced = ''; sync(); },
      onkeydown: (e) => {
        if (e.key !== 'Enter' || e.shiftKey || e.isComposing || e.keyCode === 229) return;
        e.preventDefault();
        send(t, input.value);
      } });
    const submit = h('button.btn.primary', { type: 'button', onclick: () => send(t, input.value) }, '发送');
    const choices = t.busy ? [] : (t.reading?.questions || hintsFor(t.target)).filter(q =>
      !t.messages.some(m => m.role === 'user' && m.content === q));
    const status = h('span.small.muted', { role: 'status' });
    let replaced = '';
    const undo = h('button.btn.quiet.small', { type: 'button', onclick: () => {
      const old = replaced;
      replaced = '';
      fill(old);
    } }, '撤销替换');
    const buttons = choices.map((question) => h('button.chip', { type: 'button', onclick: () => {
      if (input.value.trim() && !choices.includes(input.value)) replaced = input.value;
      fill(question);
    } }, PX.icon('check'), question));

    // Keep the editor in place. Redrawing the drawer used to drop the visible draft.
    function sync() {
      t.draft = input.value;
      submit.disabled = t.busy || !t.draft.trim();
      const active = choices.indexOf(t.draft);
      buttons.forEach((button, i) => button.setAttribute('aria-pressed', String(i === active)));
      undo.hidden = !replaced;
      const hint = active >= 0 ? '已填入，可修改后发送' : '点选填入，不会自动发送';
      if (status.textContent !== hint) status.textContent = hint;
    }
    function fill(text) {
      input.value = text;
      sync();
      input.focus();
      input.setSelectionRange(text.length, text.length);
    }
    sync();
    const prompts = choices.length ? h('div.ask-prompts',
      h('div.ask-prompt-head', h('b.small', t.messages.length ? '还可以问' : '常用问题'), status, undo),
      h('div.hints', { role: 'group', 'aria-label': '常用问题' }, buttons)) : null;
    return { input, prompts, line: h('div.ask-line', input, submit) };
  }

  function keyReadings(about) {
    const selected = about['本次关注'];
    const keys = ({
      CPU: ['CPU 使用率', 'CPU 样本均值', 'CPU 封装温度', 'CPU 观测峰值', '可用内存'],
      GPU: ['最忙 GPU 引擎', '可读 GPU 最高主温度', '专用显存占用', 'GPU 样本均值', 'GPU 观测峰值'],
      内存: ['内存使用率', '可用内存', '期间最低可用内存', '物理内存'],
      磁盘读写: ['磁盘读写合计', '磁盘读写 样本均值', '磁盘读写 观测峰值'],
      网络收发: ['网络传输合计', '网络收发 样本均值', '网络收发 观测峰值'],
    })[selected] || ['工作集', '主进程 CPU', '专用提交'];
    const labels = { '可读 GPU 最高主温度': 'GPU 主温度', '期间最低可用内存': '最低可用内存',
      '最忙 GPU 引擎': '最忙引擎', '专用显存占用': '专用显存' };
    const present = keys.filter(key => about[key] != null).slice(0, 3);
    if (!present.length) return null;
    return h('div.ask-key-readings', { role: 'group', 'aria-label': '快照中的关键读数' },
      present.map(key => h('div', h('small', { title: key }, labels[key] || key.replace(/^(磁盘读写|网络收发) /, '')),
        h('b', about[key]))));
  }

  function draw() {
    if (!drawer?.classList.contains('on') || !current) return;
    const t = current;
    const c = PX.clear(drawer);
    c.appendChild(h('div.drawer-head',
      h('div.grow', h('b', 'AI 顾问'), h('div.small.muted', t.target.type === 'global' ? '关于这台电脑' : '关于：' + (t.label || ''))),
      t.messages.length && !t.busy ? h('button.btn.quiet.small', { type: 'button',
        onclick: () => { t.messages = []; t.error = ''; draw(); } }, '清空') : null,
      t.target.type !== 'global' ? h('button.btn.quiet.small', { type: 'button', onclick: () => open(null) }, '整体问题') : null,
      h('button.btn.quiet.small', { type: 'button', 'aria-label': '关闭', onclick: close }, PX.icon('x'))));
    if (t.risk) c.appendChild(h('div.ask-risk.small', PX.icon('shield'),
      h('div', h('b', '盘序本机检查'), h('div', t.risk))));
    const body = c.appendChild(h('div.drawer-body'));
    // No disk summary or clipboard side effects when inspecting a performance snapshot.
    const copySnapshot = () => PX.copyText(Object.entries(t.reading.about)
      .map(([key, value]) => key + '　' + value).join('\n'), '已复制核对过的读数');
    const manual = () => h('button.btn' + (needsKey() ? '' : '.small.quiet'),
      { type: 'button', onclick: t.reading ? copySnapshot : PX.connections.manual }, t.reading ? '复制本次读数' : '手动咨询');
    if (t.reading) {
      const pairs = Object.entries(t.reading.about);
      const focus = keyReadings(t.reading.about);
      if (focus && !t.messages.length) body.appendChild(focus);
      body.appendChild(h('details.ask-local.ask-snapshot',
        h('summary', expired(t) ? '快照已过期 · 查看原读数' : '查看本次快照 · ' + pairs.length + ' 项'),
        h('div', pairs.map(([key, value]) => h('div', h('span', key), h('b', value))))));
    }
    if (needsKey()) {
      body.appendChild(PX.empty('选择咨询方式', '可连接本机模型、登录 ChatGPT 或使用 API 服务。也可以复制数字摘要，在自己的网页订阅中咨询。',
        [h('button.btn.primary', { type: 'button', onclick: () => { close(); PX.go('settings', { top: true, section: 'ai' }); } }, '设置模型'),
          manual()]));
      return;
    }
    const ai = PX.state.init.settings.ai;
    const provider = PX.state.init.presets.find((p) => p.id === ai.preset);
    const { input, prompts, line } = composer(t);
    if (!t.messages.length && t.target.type === 'rule') {
      const rule = PX.state.init.rules?.find((r) => r.id === t.target.id);
      if (rule?.description) body.appendChild(h('div.ask-local',
        h('b.small.muted', '盘序内置说明'), h('div', rule.description),
        rule.note ? h('div.small.muted', rule.note) : null));
    }
    for (const m of t.messages) {
      const text = m.role === 'assistant' ? plain(m.content) : (m.content || '');
      body.appendChild(h('div.msg.' + m.role, text,
        m.role === 'assistant' ? h('div.msg-foot',
          m.cached ? h('span.faint.small', '30 天内问过，直接复用回答') : h('span'),
          h('button.btn.quiet.small.reveal', { type: 'button', title: '复制回答',
            onclick: () => PX.copyText(text, '已复制回答') }, PX.icon('copy'), '复制')) : null));
    }
    if (t.busy) body.appendChild(h('div.msg.assistant.wait', PX.progressBar(null)));
    if (prompts) {
      if (!t.messages.length) prompts.appendChild(h('div.small.muted.ask-privacy', t.target.type === 'process'
        ? '发送时只附上已预览的类别和读数。没有程序名、PID 或路径，快照不会自动刷新。'
        : t.target.type === 'performance'
        ? '发送时只附上刚才核对的整机数字。没有进程名或路径，快照不会自动刷新。'
        : '发送时会附上' +
        (t.target.type === 'global' ? '本机摘要。' : '当前对象的摘要。') +
        (ai.anonymize_paths === false ? '路径可能包含用户名。' : '个人目录前缀会替换，文件名仍可能可见。')));
      body.appendChild(prompts);
    }
    if (t.error) body.appendChild(PX.notice(t.error));
    const foot = c.appendChild(h('div.drawer-foot'));
    const simulated = PX.state.init.sandbox;
    foot.appendChild(h('div.ask-destination.small', h('span.grow', simulated ? '演练环境 · 模拟回答' : provider?.requires_login
      ? `使用 ChatGPT 订阅 · ${ai.model}` : `${provider?.name || '模型'} · ${ai.model}`),
    provider?.requires_login && !simulated ? PX.connections.usage() : null,
    manual()));
    if (canReadDoc(t)) {
      foot.appendChild(h('label.small.muted.inline-check', h('input', { type: 'checkbox', checked: t.content,
        onchange: (e) => { t.content = e.target.checked; } }), '仅这次附上文档开头，最多 800 字'));
    }
    foot.appendChild(line);
    foot.appendChild(h('div.faint.small', ['performance', 'process'].includes(t.target.type)
      ? 'AI 只提供解释，不能授权、整理内存或结束进程。'
      : 'AI 的判断仅供参考。删除前请确认，个人文件只会移到回收站。'));
    body.scrollTop = t.messages.length ? body.scrollHeight : 0;
    if (!t.busy) input.focus();
  }

  function open(target, label, file, reading) {
    if (!drawer) {
      drawer = document.body.appendChild(h('aside.drawer', { role: 'dialog', 'aria-label': 'AI 顾问' }));
      document.addEventListener('keydown', (e) => { if (e.key === 'Escape' && drawer.classList.contains('on') && !document.querySelector('.backdrop')) close(); });
    }
    if (current) current.content = false;
    current = talk(target, label);
    if (reading && ['performance', 'process'].includes(target?.type)) {
      current.reading = { at: Date.now(), about: { ...reading.about }, questions: [...reading.questions] };
      lastReading = current;
      prune();
    }
    current.risk = PX.fileRiskNote(file);
    drawer.classList.add('on');
    document.body.classList.add('drawer-open');
    draw();
  }
  function close() {
    if (current) current.content = false;
    if (drawer) drawer.classList.remove('on');
    document.body.classList.remove('drawer-open');
  }

  PX.ask = open;
  PX.advisor = { open: () => {
    if (PX.currentPage?.() === 'resources' && lastReading && (lastReading.draft || !expired(lastReading))
      && talks.get(keyOf(lastReading.target)) === lastReading) open(lastReading.target, lastReading.label);
    else open(null);
  }, close, hasWork: () =>
    [...talks.values()].some(t => t.busy || t.draft || (!expired(t) && (t.messages.length || t.error))) };
})();
