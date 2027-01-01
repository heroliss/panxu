/* Model choices are explicit. Only aggregated numbers enter the separate clipboard workflow. */
(function () {
  'use strict';
  const { h } = PX;
  const channels = [
    ['api', 'gear', 'API 服务', 'DeepSeek、Claude 等'],
    ['local', 'drive', '本机模型', 'Ollama、LM Studio 等'],
    ['chatgpt', 'spark', 'ChatGPT 订阅', '在浏览器中授权'],
  ];
  const channel = (p) => p?.local ? 'local' : p?.requires_login ? 'chatgpt' : 'api';
  const byChannel = new Map();
  let subscription = null;
  let refreshAccounts = null;
  let catalog = null;
  let readAfterLogin = '';
  const btn = (label, onclick, cls = '', attrs = {}) => h('button.btn' + cls, { type: 'button', onclick, ...attrs }, label);
  const openPage = async (page) => {
    try {
      const result = await PX.api.call('open_ai_page', { page });
      if (result?.simulated) PX.toast('演练模式不会打开外部网页');
    } catch (err) { PX.fail(err); }
  };
  const usage = (primary = false) => btn('管理用量', () => openPage('usage'), primary ? '.small.primary' : '.small.quiet');
  const choose = (choices, active, name, onchange) => {
    const el = h('select', { 'aria-label': name }, choices.map(([key, label]) => h('option', { value: key }, label)));
    el.value = active;
    el.addEventListener('change', () => onchange(el.value));
    return el;
  };

  function manual() {
    const summary = PX.inquirySummary(PX.home?.state.plan, PX.dupsResult?.(), PX.home?.selectedImpact());
    const draft = h('textarea.inquiry-draft', { rows: 8, 'aria-label': '可编辑的咨询摘要', spellcheck: 'false' });
    draft.value = summary;
    const copy = btn('复制这段文字', () => PX.copyText(draft.value, '已复制，粘贴前请再次确认内容'), '.primary');
    const body = h('div.inquiry', h('p', PX.state.init.sandbox ? '以下数字来自演练数据。网页按钮只演示操作，不打开外部网站。'
      : '可在自己的 Claude 或 ChatGPT 网页里提问，使用对应账号的额度。'),
      h('div.small.muted', '初稿只包含汇总数字和问题。不会收集文件名、路径或内容，编辑后请自行检查隐私。'),
      draft, h('div.inline', copy, btn('恢复初稿', () => { draft.value = summary; draft.focus(); }, '.quiet')),
      h('div.inquiry-sites', h('b', '打开网页后，手动粘贴并发送'),
        h('div.inline', btn('打开 Claude', () => openPage('claude')), btn('打开 ChatGPT', () => openPage('chatgpt')))),
      h('div.small.muted', '打开网页时不附带这段文字。网页里的回答不会改变勾选或执行清理。'));
    PX.modal({ title: '用订阅手动咨询', wide: true, body, actions: [{ label: '关闭' }] });
  }

  function welcome() {
    if (PX.state.init.sandbox) {
      PX.modal({ title: '已连接演练账号', body: h('div', h('p', '登录、模型列表和回答均为模拟，不会连接个人账号或使用订阅额度。'),
        h('p', '选择一个演练模型，就能试用体检复核和问答。')), actions: [{ label: '知道了', kind: 'primary' }] });
      return;
    }
    PX.modal({ title: '已连接 ChatGPT 订阅', body: h('div',
      h('p', '在盘序中测试模型或使用 AI 时，符合条件的请求会计入你的 ChatGPT 套餐或点数。'),
      h('p', '盘序会读取你可用的模型。选好模型后，可用虚构文件试复核。普通体检可以完全在本机进行。'),
      usage()), actions: [{ label: '知道了', kind: 'primary' }] });
  }

  function accountPicker({ pane, ai, init, save, redraw, field, message }) {
    const holder = pane.appendChild(h('div.connection-accounts'));
    const active = () => holder.isConnected && PX.state.init.settings.ai.preset === 'chatgpt';
    async function run(kind, ident) {
      const loggingIn = kind === 'chatgpt_login';
      if (!loggingIn && !await PX.confirm({ title: init.sandbox ? '退出演练账号' : '退出这个 ChatGPT 账号', ok: '退出',
        body: h('div', h('p', init.sandbox ? '只会退出模拟账号。' : '盘序会尝试撤销这次授权，清除本机凭证，保留账号对应关系。'),
          h('p', '启动检测、体检 AI 复核和读取文档权限将关闭。下次登录后可按需重新开启。')) })) return;
      const line = h('p', init.sandbox ? '只操作演练账号，不会打开浏览器。'
        : loggingIn ? '请在系统浏览器里登录，并确认是否允许盘序使用订阅。' : '正在撤销授权并清除凭证…');
      const cancel = PX.cancelOnStart(line, '正在取消登录，请关闭用于登录的浏览器标签页。');
      const elapsed = h('span.num', '0 秒');
      const since = Date.now();
      const timer = loggingIn && !init.sandbox ? setInterval(() => {
        elapsed.textContent = Math.floor((Date.now() - since) / 1000) + ' 秒';
      }, 1000) : null;
      const modal = PX.modal({ title: init.sandbox ? '演练账号' : loggingIn ? '正在等待 ChatGPT 授权' : '退出 ChatGPT', body: h('div', line,
        loggingIn && !init.sandbox ? h('div', PX.progressBar(null),
          h('p.small.muted', '已等待 ', elapsed, '。单次浏览器授权最多等待 3 分钟。'),
          h('p.small.muted', '没有看到网页时，请查看默认浏览器。请勿把密码、验证码或令牌粘贴到盘序。')) : null),
      locked: true, actions: loggingIn ? [{ label: '取消登录', onClick: cancel.stop }] : [] });
      let result;
      try {
        result = await PX.api.run(kind, { account: ident }, null, cancel.started);
      } catch (err) {
        if (err.cancelled) PX.toast('已取消授权');
        else PX.fail(err);
        return;
      } finally { clearInterval(timer); modal.close(); }
      if (!result) return;
      subscription = result.accounts;
      catalog = null;
      const current = PX.state.init.settings.ai;
      if (current.preset === 'chatgpt') {
        const account = loggingIn ? result.selected : current.chatgpt_account;
        const changed = loggingIn || account === ident;
        const same = loggingIn && account === current.chatgpt_account &&
          subscription.some((a) => a.id === account && a.enabled);
        if (changed && !same && !await save({ ai: { chatgpt_account: account, model: '' },
          ai_check_on_start: false, checkup: { use_ai: false } })) return;
        if (same && !await save({ ai: { chatgpt_account: account } })) return;
        if (loggingIn && subscription.some((a) => a.id === account && a.enabled)) readAfterLogin = account;
      }
      if (active()) redraw();
      if (result.welcome) welcome();
      else if (!init.sandbox && !loggingIn && !result.revoked) {
        PX.modal({ title: '本机已退出，远端撤销未确认', body: h('div', h('p', '请到 ChatGPT 设置中断开盘序的访问权限。'), usage()),
          actions: [{ label: '关闭' }] });
      } else PX.toast(loggingIn ? '账号已更新，请选择可用模型' : '已退出账号');
    }

    function show() {
      PX.clear(holder);
      const selected = subscription.find((a) => a.id === ai.chatgpt_account);
      if (subscription.length) {
        const options = subscription.map((a, i) => [a.id, `${i + 1} · ${a.label}${a.signed_in ? '' : '（已退出）'}`]);
        if (!selected) options.unshift(['', '选择已保存账号']);
        const account = choose(options, selected?.id || '', 'ChatGPT 账号', async (id) => {
          if (await save({ ai: { chatgpt_account: id, model: '' } })) {
            catalog = null;
            redraw();
          }
        });
        holder.appendChild(field('ChatGPT 账号', h('div.inline', account,
          selected?.enabled && !selected.paused ? btn(init.sandbox ? '模拟重新授权' : '重新授权', () => run('chatgpt_login', selected.id), '.quiet') : null,
          selected?.signed_in ? btn('退出', () => run('chatgpt_logout', selected.id), '.quiet') : null)));
      }
      const login = (id, label) => btn(label, () => run('chatgpt_login', id), '.siwc',
        { 'data-oai-siwc-button': '', 'aria-label': label });
      const limited = selected?.pause_code === 429;
      const pauseHint = { 401: '授权失效，请重新登录', 403: '请检查订阅和工作区权限', 429: '已暂停调用，检查用量后可手动测试' };
      const desc = init.sandbox ? '模拟操作，不消耗订阅额度' : selected?.enabled ? (pauseHint[selected.pause_code] || '使用 ChatGPT 订阅')
        : selected?.signed_in ? '已登录，尚未授权订阅用量' : '登录后可以读取账号下可用的模型';
      holder.appendChild(h('div.subscription-actions',
        !selected?.enabled || (selected?.paused && !limited)
          ? init.sandbox ? btn('模拟登录 ChatGPT', () => run('chatgpt_login', selected?.id || ''), '.primary')
            : login(selected?.id || '', selected?.signed_in && !selected.enabled ? '授权订阅用量' : 'Continue with ChatGPT') : null,
        selected ? btn('添加账号或工作区', () => run('chatgpt_login', ''), '.small') : null,
        h('span.small.muted', desc), init.sandbox ? null : usage(limited)));
      pane.querySelector('[data-ai-health-check]')?.classList.toggle('primary', !limited);
    }
    if (subscription) show();
    else holder.appendChild(h('div.small.muted', '正在读取本机账号状态…'));
    let sequence = 0;
    refreshAccounts = async () => {
      if (!active()) return;
      const request = ++sequence;
      try {
        const status = await PX.api.call('chatgpt_status');
        if (!active() || request !== sequence) return;
        const changed = JSON.stringify(status.accounts) !== JSON.stringify(subscription);
        subscription = status.accounts;
        if (changed || !holder.childElementCount) show();
        const ok = !!subscription.find((a) => a.id === ai.chatgpt_account)?.enabled;
        if (init.has_login !== ok) { init.has_login = ok; redraw(); }
      } catch (err) {
        if (active() && request === sequence) { PX.clear(holder); message(err.message, true); }
      }
    };
    queueMicrotask(refreshAccounts);
  }

  function render(pane, save, redraw, field, syncSwitches) {
    refreshAccounts = null;
    const init = PX.state.init, ai = init.settings.ai;
    const preset = init.presets.find((p) => p.id === ai.preset) || init.presets[0];
    const mode = channel(preset);
    const plan = mode === 'chatgpt', local = mode === 'local';
    const available = (kind) => init.presets.filter((p) => channel(p) === kind);
    const output = h('div.connection-message.small', { role: 'status', 'aria-live': 'polite' });
    const message = (text, error = false) => {
      output.textContent = text;
      output.classList.toggle('failed', error);
    };
    const switchTo = async (next) => {
      if (!next || next.id === ai.preset) return;
      byChannel.set(mode, init.settings.ai.preset);
      if (!await save({ ai: { preset: next.id } })) return;
      catalog = null;
      redraw();
      PX.toast('已切换服务。启动检测、体检 AI 复核和读取文档权限已关闭');
    };
    const directory = () => {
      const row = (p) => btn([p.name, p.id === ai.preset ? PX.icon('check') : null], async () => {
        dialog.close();
        await switchTo(p);
      }, '.small', { 'aria-pressed': String(p.id === ai.preset) });
      const section = (id, title, help) => h('section.connection-catalog', h('b', title), h('p.small.muted', help),
        h('div.connection-picks', available(id).map(row)));
      const dialog = PX.modal({ title: '选择适合你的连接方式', body: h('div',
        section('api', '有 API Key', '按服务商的 API 规则计费。Claude 的月订阅不能直接在第三方应用登录。'),
        section('local', '电脑上已运行模型服务', '只连接本机地址。使用本地权重并关闭服务的云端转发，才可离线推理。'),
        section('chatgpt', '有 ChatGPT 账号', '通过 OpenAI 的授权页选择账号和工作区。是否可用和额度以账号授权为准。'),
        h('p.small.muted', '选择另一项会切换服务，并关闭启动检测、体检 AI 复核和读取文档权限。切换回来时可沿用上次的模型和地址。')),
      actions: [{ label: '返回' }, { label: '用网页手动咨询', onClick: () => { dialog.close(); manual(); } }] });
    };
    pane.querySelector('h2')?.appendChild(btn('查看全部服务', directory, '.small.quiet'));
    pane.appendChild(h('div.connection-choices', { role: 'group', 'aria-label': '切换模型连接方式' },
      channels.filter(([kind]) => available(kind).length).map(([kind, icon, title, sub]) =>
        h('button.connection-choice', { type: 'button', 'aria-pressed': String(kind === mode),
          'aria-label': title, onclick: () => switchTo(available(kind).find((p) => p.id === byChannel.get(kind)) || available(kind)[0]) },
        PX.icon(icon), h('span', h('b', title), h('small', sub)), kind === mode ? PX.icon('check') : null))));
    const hint = plan ? '由 OpenAI 提供云端推理，计入可用的 ChatGPT 套餐或点数。盘序不会读取聊天记录。'
      : local ? '只连接本机回环地址。请先启动服务并加载模型，如要离线使用，请确认模型未转发到云端。'
        : preset.id === 'anthropic' ? 'Claude API 需要单独的 API Key。仅有 Claude 月订阅时，可用下方的“手动咨询”。'
          : '使用服务商提供的 API Key。ChatGPT 和 Claude 网页订阅与 API 额度分开。';
    pane.appendChild(h('div.connection-intro', init.sandbox ? '演练使用模拟账号和回答。请勿输入真实密钥。' : hint));
    if (plan) {
      accountPicker({ pane, ai, init, save, redraw, field, message });
    } else {
      const services = available(mode);
      const provider = choose(services.map((p) => [p.id, p.name]), preset.id, '模型服务',
        (key) => switchTo(services.find((p) => p.id === key)));
      pane.appendChild(field('模型服务', h('div.inline', provider,
        preset.key_url ? btn('获取 API Key', () => PX.api.call('open_key_page', { preset: preset.id }).catch(PX.fail), '.small.quiet')
          : ['ollama', 'lmstudio'].includes(preset.id) ? btn('官方下载页', () => openPage(preset.id), '.small.quiet') : null)));
    }

    const url = h('input', { type: 'text', dataset: { aiField: 'base_url' }, value: ai.base_url, 'aria-label': '接口地址',
      placeholder: local ? 'http://127.0.0.1:端口/v1' : 'https://…', spellcheck: 'false' });
    const keyHint = () => init.sandbox ? '仅供演练，不要输入真实密钥' : init.has_key ? '已加密保存，输入新值可替换'
      : local ? '按需填写本机服务设置的密钥' : '粘贴 API Key';
    const key = h('input', { type: 'password', 'aria-label': local ? '本机服务密钥' : 'API Key', autocomplete: 'off',
      placeholder: keyHint() });
    const current = () => pane.isConnected && init.settings.ai.preset === ai.preset;
    const refreshKey = () => {
      key.placeholder = keyHint();
      keyBtn.textContent = key.value.trim() || !init.has_key ? '保存密钥' : '清除密钥';
    };
    let typedFor = '';
    const saveKey = async (value) => {
      const saved = await PX.api.call('save_model_key', { preset: ai.preset, key: value, base_url: init.settings.ai.base_url });
      if (!current()) return;
      Object.assign(init, saved);
      syncSwitches();
      message('更换密钥后，启动检测、体检 AI 复核和读取文档权限默认关闭。');
    };
    const persistKey = async () => {
      const value = key.value.trim();
      if (plan || !value) return true;
      if (!current() || !typedFor || typedFor !== url.value.trim()) throw new Error('地址有变化，请核对接口后重新填写密钥');
      await saveKey(value);
      key.value = '';
      refreshKey();
      await PX.aiStatus?.refresh();
      return true;
    };
    const keyBtn = btn(init.has_key ? '清除密钥' : '保存密钥', async () => {
      try {
        if (!await persistUrl()) return;
        if (key.value.trim()) {
          await persistKey();
          PX.toast(init.sandbox ? '演练输入仅在本次会话有效' : '已为此接口加密保存密钥');
        } else if (init.has_key && await PX.confirm({ title: '清除已保存的密钥', ok: '清除',
          body: h('div', '将从本机移除此地址的密钥，不会注销服务商账号。', h('p.mono-path', init.settings.ai.base_url)) })) {
          await saveKey('');
          await PX.aiStatus?.refresh();
          redraw();
        } else if (!init.has_key) key.focus();
      } catch (err) { PX.fail(err); }
    });
    key.oninput = () => { typedFor = url.value.trim(); refreshKey(); };
    let savingUrl;
    const persistUrl = async () => {
      if (savingUrl) return savingUrl;
      if (plan || url.value.trim() === init.settings.ai.base_url) return true;
      const value = url.value.trim();
      if (!value || !current()) { message('请先填写接口地址，再保存密钥或连接模型。', true); return false; }
      savingUrl = (async () => {
        if (!await save({ ai: { base_url: value } }) || !current() || value !== url.value.trim()) return false;
        catalog = null;
        url.value = init.settings.ai.base_url;
        if (typedFor === value) typedFor = url.value;
        refreshKey();
        if (modelList) {
          modelList.replaceChildren();
          pane.querySelector('.connection-picks')?.remove();
          const tip = pane.querySelector('.model-select-help');
          if (tip) tip.textContent = local ? '请重新读取本机模型。' : '请重新获取模型列表。';
        }
        message('已更新地址。密钥按地址单独保存，启动检测和体检 AI 复核已关闭。');
        syncSwitches();
        return true;
      })();
      try { return await savingUrl; } finally { savingUrl = null; }
    };
    let modelList;
    let advancedEndpoint;
    if (!plan) {
      const endpoint = field('接口地址', url, local ? '更改端口后请重新读取模型列表。通常需要保留 /v1。' : '请核对域名。密钥和分析摘要会发往此地址。');
      const secret = field(local ? '服务密钥' : 'API Key', h('div.inline', key, keyBtn), init.sandbox
        ? '演练中请用模拟密钥，关闭窗口后失效。' : '仅供当前接口使用，在本机用当前 Windows 账号加密保存。');
      if (local) {
        pane.appendChild(endpoint);
        pane.appendChild(h('details.connection-extra', { open: init.has_key }, h('summary', '服务要求密钥时填写'), secret));
      } else {
        if (ai.preset === 'custom' || ai.base_url !== preset.base_url) pane.appendChild(endpoint);
        else advancedEndpoint = endpoint;
        pane.appendChild(secret);
      }
      url.addEventListener('input', () => {
        if (key.value && typedFor !== url.value.trim()) {
          key.value = '';
          refreshKey();
          message('地址已变化，已清空尚未保存的密钥输入。');
        }
      });
      url.addEventListener('change', persistUrl);
    }

    const canUse = !plan || init.has_login;
    if (canUse) {
      const signature = () => [init.settings.ai.preset, init.settings.ai.base_url, init.settings.ai.chatgpt_account].join('\n');
      const rows = catalog?.signature === signature() ? catalog.rows : [];
      const candidates = [...new Set([...(preset.models || []), ...rows.map((r) => r.id)])];
      const list = h('datalist', { id: 'model-list' }, candidates.map((id) => h('option', { value: id })));
      modelList = list;
      let savingModel;
      const selectModel = async (value) => {
        if (savingModel && !await savingModel) return false;
        if (!current()) return false;
        if (value === init.settings.ai.model) return true;
        savingModel = save({ ai: { model: value } });
        try {
          if (!await savingModel || value !== init.settings.ai.model) return false;
          message(value ? '已保存模型，可以测试连接' : '请选择或填写模型名称');
          return true;
        } finally { savingModel = null; }
      };
      const options = rows.map((r) => [r.id, r.name]);
      if (ai.model && !options.some(([id]) => id === ai.model)) options.unshift([ai.model, ai.model + '（上次选择）']);
      options.unshift(['', rows.length ? '请选择模型' : '请先读取模型列表']);
      const model = plan ? choose(options, ai.model || '', '模型', selectModel) :
        h('input', { type: 'text', dataset: { aiField: 'model' }, value: ai.model, list: 'model-list', 'aria-label': '模型', spellcheck: 'false',
          placeholder: local ? '读取列表或输入本机模型名' : '填写模型名称', onchange: (e) => selectModel(e.target.value.trim()) });
      const fetch = btn(local ? '读取本机模型' : '获取模型列表', async () => {
        fetch.disabled = true;
        message('正在读取可用模型…');
        try {
          if (!await persistUrl()) { message('请先核对接口地址', true); return; }
          await persistKey();
          const snapshot = signature();
          const data = await PX.api.call('ai_models');
          if (snapshot !== signature() || !pane.isConnected) return;
          const found = data.map((x) => typeof x === 'string' ? { id: x, name: x } : x);
          if (!found.length) {
            catalog = null;
            message(local ? '服务已连接，还没有可用模型。请先在本机服务里加载模型。' : '服务没有返回可选模型，请检查账号权限。', true);
            return;
          }
          catalog = { signature: snapshot, rows: found };
          redraw();
          if (!document.querySelector('.modal')) document.querySelector('#ai-model-settings [aria-label="模型"]')?.focus({ preventScroll: true });
        } catch (err) {
          if (plan) refreshAccounts?.();
          message(local ? `${err.message}。请确认服务已开启，端口与服务设置一致。` : err.message, true);
        } finally { fetch.disabled = false; }
      }, !ai.model && !rows.length ? '.primary' : '');
      const modelTip = rows.length ? `读取到 ${rows.length} 个模型。` + (plan ? '请选择要使用的模型。' : '可从列表中选择或直接输入名称。') :
        init.sandbox ? '可读取演练模型列表，不会连接真实服务。'
          : local ? '只查询模型清单，无需先填写模型名。' : plan ? '从当前订阅可用的模型中选择，读取列表不会发送文件信息。' : '';
      pane.appendChild(field('模型', h('div.inline', model, fetch, list), h('span.model-select-help', modelTip)));
      if (plan && readAfterLogin && readAfterLogin === ai.chatgpt_account) {
        readAfterLogin = '';
        queueMicrotask(() => { if (fetch.isConnected && current()) fetch.click(); });
      }
      if (local && rows.length) {
        const picks = h('div.connection-picks', { role: 'group', 'aria-label': '快速选择本机模型' });
        const indicate = () => {
          for (const item of picks.querySelectorAll('button')) item.setAttribute('aria-pressed', String(item.title === model.value));
        };
        for (const row of rows.slice(0, 4)) picks.appendChild(btn(row.name, async () => {
          if (!picks.isConnected || !await selectModel(row.id)) return;
          model.value = row.id;
          indicate();
        }, '.small', { title: row.id }));
        model.addEventListener('input', indicate);
        pane.appendChild(picks);
        indicate();
      }
      if (!plan) {
        const json = h('input', { type: 'checkbox', checked: !!ai.json_mode,
          onchange: (e) => save({ ai: { json_mode: e.target.checked } }) });
        pane.appendChild(h('details.connection-extra', h('summary', '高级连接选项'),
          advancedEndpoint || null,
          field('JSON 模式', h('label.inline', json, '请求结构化回答，不支持时自动兼容'))));
        const extra = pane.lastElementChild;
        if (preset.thinking_toggle) extra.appendChild(field('深度思考',
          PX.seg([['off', '关闭'], ['low', '低'], ['high', '高']], ai.thinking || 'low',
            async (v) => { await save({ ai: { thinking: v } }); redraw(); }), '仅用于「问 AI」。思考越多，等待越久，消耗的额度也可能越多。'));
      }
      const runTest = async (example) => {
        try {
          if (!await persistUrl()) return;
          if (!model.value.trim()) { message('请先选择或填写模型名称', true); model.focus(); return; }
          if (!await selectModel(model.value.trim())) { message('模型名称未能保存，请检查设置。', true); return; }
          await persistKey();
          message('');
          if (example) await PX.tryReview();
          else await PX.aiStatus.check();
        } catch (err) { PX.fail(err); }
      };
      const limited = plan && subscription?.find((a) => a.id === ai.chatgpt_account)?.pause_code === 429;
      const test = btn('测试连接', () => runTest(false), limited ? '' : '.primary',
      { 'data-ai-health-check': '' });
      pane.appendChild(h('div.connection-test', PX.aiStatus?.panel(true), test,
        btn('用示例试复核', () => runTest(true), '', { disabled: !!limited,
          title: limited ? '请先管理用量并测试连接' : '只用虚构副本测试模型，发送前可预览' })));
    }
    pane.appendChild(output);
    pane.appendChild(h('div.connection-manual', PX.icon('copy'),
      h('div.grow', h('b', '在 Claude 或 ChatGPT 网页提问'), h('div.small.muted', '生成可编辑的数字摘要，手动复制，不自动发送。')),
      btn('手动咨询', manual, '.small')));
  }

  PX.connections = { render, manual, usage, openPage, syncPlan: () => refreshAccounts?.() };
})();
