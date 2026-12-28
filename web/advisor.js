/* 问 AI: one drawer for the whole app. Any row's 「问 AI」 opens it with that object as context;
   the conversation lives here (the backend keeps no history) and can be continued. */
(function () {
  'use strict';
  const { h } = PX;
  const FIRST = '这是什么？可以清理吗？';
  const GLOBAL_HINTS = ['我的 C 盘为什么快满了？', '哪些东西最值得清理？', '「建议你看看」里的项目该怎么选？'];
  const TARGET_PROMPTS = {
    startup: ['这是什么？可以禁用吗？', '禁用后会影响哪些软件？'],
    service: ['这是什么服务？可以改为手动或禁用吗？', '停用后会影响哪些功能？'],
    app: ['这是什么软件？可以卸载吗？', '其他程序会依赖它吗？'],
    rule: ['这项清理删的是什么？', '清理后会有什么影响？'],
  };
  const firstFor = (target) => (TARGET_PROMPTS[(target || {}).type] || [FIRST])[0];
  const hintsFor = (target) => (!target || target.type === 'global' ? GLOBAL_HINTS
    : TARGET_PROMPTS[target.type] || [FIRST, '删除后会有什么影响？']);
  const READABLE_EXT = /\.(txt|md|csv|json|yaml|yml|toml|ini|xml|html|htm|log|tex|py|js|ts|java|c|cpp|h|go|rs|sql|sh|ps1|bat|docx|pptx|xlsx)$/i;
  const talks = new Map(); // key -> {target, label, messages: [{role, content}], busy, error, content, draft}
  let current = null;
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

  async function send(t, text) {
    text = (text || '').trim();
    if (!text || t.busy) return;
    if (talks.get(keyOf(t.target)) !== t) {
      current = talk(t.target, t.label);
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
      if (text !== firstFor(t.target)) t.draft = text;
      t.error = e.message;
    }
    t.busy = false;
    if (t === current) draw();
  }

  // the model may still use a little Markdown; show it as plain text
  const plain = (s) => String(s || '').replace(/\*\*(.+?)\*\*/g, '$1').replace(/^#{1,4}\s+/gm, '').replace(/^\s*[-*]\s+/gm, '• ');

  function draw() {
    if (!drawer || !current) return;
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
    if (needsKey()) {
      body.appendChild(PX.empty('选择咨询方式', '可连接本机模型、登录 ChatGPT 或使用 API 服务。也可以复制数字摘要，在自己的网页订阅中咨询。',
        [h('button.btn.primary', { type: 'button', onclick: () => { close(); PX.go('settings', { top: true, section: 'ai' }); } }, '设置模型'),
          h('button.btn', { type: 'button', onclick: PX.connections.manual }, '手动咨询')]));
      return;
    }
    const ai = PX.state.init.settings.ai;
    const provider = PX.state.init.presets.find((p) => p.id === ai.preset);
    if (!t.messages.length && !t.busy) {
      body.appendChild(h('div.small.muted', '点击发送时，会附上当前对象的摘要。' +
        (ai.anonymize_paths === false ? '路径可能包含用户名。' : '个人目录前缀会替换，文件名仍可能可见。')));
      const hints = hintsFor(t.target);
      body.appendChild(h('div.hints', hints.map((q) => h('button.chip', { type: 'button', onclick: () => { t.draft = q; draw(); } }, q))));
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
    if (t.error) body.appendChild(PX.notice(t.error));
    const foot = c.appendChild(h('div.drawer-foot'));
    const simulated = PX.state.init.sandbox;
    foot.appendChild(h('div.ask-destination.small', h('span.grow', simulated ? '演练环境 · 模拟回答' : provider?.requires_login
      ? `使用 ChatGPT 订阅 · ${ai.model}` : `${provider?.name || '模型'} · ${ai.model}`),
    provider?.requires_login && !simulated ? PX.connections.usage() : null,
    h('button.btn.small.quiet', { type: 'button', onclick: PX.connections.manual }, '手动咨询')));
    if (canReadDoc(t)) {
      foot.appendChild(h('label.small.muted.inline-check', h('input', { type: 'checkbox', checked: t.content,
        onchange: (e) => { t.content = e.target.checked; } }), '仅这次附上文档开头，最多 800 字'));
    }
    const input = h('textarea', { rows: 2, value: t.draft || '', placeholder: t.messages.length ? '继续追问…' : '输入你的问题', 'aria-label': '问题',
      oninput: (e) => { t.draft = e.target.value; },
      onkeydown: (e) => { if (e.key === 'Enter' && !e.shiftKey && !e.isComposing && e.keyCode !== 229) { e.preventDefault(); send(t, input.value); } } });
    foot.appendChild(h('div.ask-line', input, h('button.btn.primary', { type: 'button', disabled: t.busy, onclick: () => send(t, input.value) }, '发送')));
    foot.appendChild(h('div.faint.small', 'AI 的判断仅供参考。删除前请确认，个人文件只会移到回收站。'));
    body.scrollTop = body.scrollHeight;
    if (!t.busy) input.focus();
  }

  function open(target, label, autoAsk, file) {
    if (!drawer) {
      drawer = document.body.appendChild(h('aside.drawer', { role: 'dialog', 'aria-label': 'AI 顾问' }));
      document.addEventListener('keydown', (e) => { if (e.key === 'Escape' && drawer.classList.contains('on') && !document.querySelector('.backdrop')) close(); });
    }
    current = talk(target, label);
    current.risk = PX.fileRiskNote(file);
    if (autoAsk && !current.messages.length && !current.draft) current.draft = firstFor(current.target);
    drawer.classList.add('on');
    document.body.classList.add('drawer-open');
    draw();
  }
  function close() {
    if (current) current.content = false;
    if (drawer) drawer.classList.remove('on');
    document.body.classList.remove('drawer-open');
  }

  PX.ask = (target, label, file) => open(target, label, true, file);
  PX.advisor = { open: () => open(null), close };
})();
