/* 设置: model service, AI limits and privacy, protected folders, appearance. */
(function () {
  'use strict';
  const { h } = PX;
  let root = null;
  let models = [];
  let selected = 'general';
  const groups = [
    ['general', 'gear', '常规与外观', '管理启动权限、快捷方式和显示主题。'],
    ['scope', 'scan', '体检与文件', '设置自动勾选门槛和个人文件的检查范围。'],
    ['exclude', 'shield', '排除目录', '保护不希望检查或处理的位置，添加后建议重新体检。'],
    ['ai', 'spark', 'AI 与隐私', '本地检查无需配置模型。使用 AI 前可调整连接检测、请求次数和隐私选项。'],
    ['about', 'info', '关于与更新', '查看版本、更新设置和本地数据位置。'],
  ];
  function announce(text, failed = false) {
    const status = document.getElementById('settings-status');
    if (!status) return;
    status.textContent = text;
    status.classList.toggle('failed', failed);
  }

  async function save(changes) {
    announce('正在保存…');
    try {
      const r = await PX.api.call('settings_save', { changes });
      PX.state.init.settings = r.settings;
      PX.state.init.has_key = r.has_key;
      announce('更改已保存');
      await PX.aiStatus?.refresh();
      return true;
    } catch (e) {
      announce('未能保存，请重试', true);
      PX.fail(e);
      return false;
    }
  }

  function field(label, control, help) {
    return h('div.field', h('label', label), control, help ? h('div.help', help) : null);
  }

  function folderAdder(list, saveKey, forExclude) {
    const same = (a, b) => String(a || '').replace(/[\\/]+$/, '').toLowerCase() === String(b || '').replace(/[\\/]+$/, '').toLowerCase();
    const addResolved = async (rawPath) => {
      const r = await PX.api.call('resolve_folder', { path: rawPath, for_exclude: !!forExclude });
      const norm = r.path;
      if (list.some((x) => same(x, norm))) { PX.toast('这个文件夹已经在列表里了'); return false; }
      if (!await save({ [saveKey]: [...list, norm] })) return false;
      if (forExclude && PX.home) PX.home.reload();
      PX.toast('已添加：' + PX.displayPath(norm));
      draw();
      return true;
    };
    const input = h('input', { type: 'text', placeholder: '或粘贴文件夹路径（支持 %APPDATA% 等）', 'aria-label': '文件夹路径', spellcheck: 'false' });
    const submit = async () => {
      const v = input.value.trim();
      if (!v) { PX.toast('请先输入或粘贴文件夹路径'); input.focus(); return; }
      try { if (await addResolved(v)) input.value = ''; } catch (e) { PX.fail(e); }
    };
    input.addEventListener('keydown', (e) => {
      if (e.key === 'Enter' && !e.isComposing) { e.preventDefault(); submit(); }
    });
    return h('div.folder-add',
      h('button.btn', { type: 'button', onclick: async () => {
        try {
          const f = await PX.api.call('pick_folder');
          if (f) await addResolved(f);
        } catch (e) { PX.fail(e); }
      } }, PX.icon('plus'), '选择文件夹…'),
      input,
      h('button.btn', { type: 'button', onclick: submit }, '添加'));
  }

  function draw() {
    if (!root || !PX.isCurrent('settings')) return;
    const init = PX.state.init;
    const s = init.settings;
    const ai = s.ai;
    const preset = init.presets.find((p) => p.id === ai.preset) || init.presets[0];
    const lastStatus = root.querySelector('#settings-status')?.textContent;
    const c = PX.clear(root);
    const description = h('div.sub');
    const status = h('span.small', { role: 'status', id: 'settings-status' });
    c.appendChild(h('div.page-head', h('div.grow', h('h1', '设置'), description), status));
    const nav = c.appendChild(h('div.settings-nav', { role: 'group', 'aria-label': '设置分类' }));
    const form = c.appendChild(h('div.form.settings-form'));

    const launch = form.appendChild(h('section', h('h2', '启动与权限')));
    const adminStart = h('input', { type: 'checkbox', checked: s.admin_on_start !== false,
      'aria-label': '启动时请求管理员权限', onchange: async () => {
        if (!await save({ admin_on_start: adminStart.checked })) adminStart.checked = !adminStart.checked;
      } });
    launch.appendChild(field('管理员模式', h('label.check', adminStart, '启动时请求管理员权限'),
      '下次启动时由 Windows 询问是否允许；取消后仍可普通运行。演练环境不请求提权。'));
    const mkShortcutBtn = (where, label) => h('button.btn', { type: 'button', onclick: async (e) => {
      const btn = e.currentTarget;
      btn.disabled = true;
      try {
        const r = await PX.api.call('create_shortcut', { where });
        PX.toast(`已生成快捷方式：${PX.displayPath(r.path)}`);
      } catch (err) { PX.fail(err); }
      btn.disabled = false;
    } }, label);
    launch.appendChild(field('快捷方式', h('div.inline',
      mkShortcutBtn('desktop', '发送到桌面快捷方式'),
      mkShortcutBtn('start_menu', '添加到开始菜单')),
    '绿色免安装版默认不写系统快捷方式；按需生成后可直接从桌面或开始菜单启动，移动程序文件夹后再点一次即可更新指向。'));

    // ---- model
    const sec1 = form.appendChild(h('section', { id: 'ai-model-settings' }, h('h2', 'AI 模型')));
    if (PX.aiStatus) sec1.appendChild(PX.aiStatus.panel());
    sec1.appendChild(field('启动检测', h('label.inline', PX.switchEl(s.ai_check_on_start !== false,
      (e) => save({ ai_check_on_start: e.target.checked }), false, '启动时检测模型连接并提示问题'), h('span', '启动时检测模型连接并提示问题')),
    '仅发送固定测试消息，不包含文件名或文件内容，可能消耗少量模型额度。'));
    const presetSel = h('select', { 'aria-label': '模型服务' }, init.presets.map((p) => h('option', { value: p.id }, p.name)));
    presetSel.value = ai.preset;
    presetSel.addEventListener('change', async () => {
      const p = init.presets.find((x) => x.id === presetSel.value);
      models = [];
      await save({ ai: { preset: p.id, base_url: p.base_url, protocol: p.protocol, json_mode: p.json_mode, model: (p.models || [])[0] || '' } });
      try { init.has_key = await PX.api.call('has_api_key', { preset: p.id }); } catch (e) { /* ignore */ }
      draw();
    });
    sec1.appendChild(field('服务', presetSel, preset.key_url ? h('span', '在服务商的控制台创建 API Key：', h('button.btn.quiet.small', { type: 'button',
      onclick: () => PX.api.call('open_key_page', { preset: preset.id }).catch(PX.fail) }, '打开网页')) : null));
    const url = h('input', { type: 'text', value: ai.base_url, 'aria-label': '接口地址', placeholder: 'https://…', spellcheck: 'false' });
    url.addEventListener('change', async () => { if (await save({ ai: { base_url: url.value.trim() } })) PX.toast('接口地址已保存'); });
    sec1.appendChild(field('接口地址', url));
    const model = h('input', { type: 'text', value: ai.model, list: 'model-list', 'aria-label': '模型', spellcheck: 'false' });
    model.addEventListener('change', async () => { if (await save({ ai: { model: model.value.trim() } })) PX.toast('模型名称已保存'); });
    const listEl = h('datalist', { id: 'model-list' }, [...new Set([...(preset.models || []), ...models])].map((m) => h('option', { value: m })));
    const fetchBtn = h('button.btn', { type: 'button', onclick: async () => {
      fetchBtn.disabled = true;
      try { models = await PX.api.call('ai_models'); PX.toast(`获取到 ${models.length} 个模型`); draw(); } catch (e) { PX.fail(e); }
      fetchBtn.disabled = false;
    } }, '获取模型列表');
    sec1.appendChild(field('模型', h('div.inline', model, fetchBtn, listEl), models.length ? '可用：' + models.slice(0, 12).join('、') + (models.length > 12 ? ' 等' : '') : null));
    const key = h('input', { type: 'password', 'aria-label': 'API Key', autocomplete: 'off',
      placeholder: init.has_key ? '已保存（不显示）。输入新的 Key 可替换' : preset.needs_key === false ? '本地服务通常不需要' : '粘贴 API Key',
      oninput: () => {
        const hasInput = !!key.value.trim();
        keyBtn.textContent = hasInput ? '保存' : init.has_key ? '清除已保存的 Key' : '保存';
        keyBtn.classList.toggle('primary', hasInput);
      } });
    const keyBtn = h('button.btn', { type: 'button', onclick: async () => {
      const val = key.value.trim();
      if (!val && !init.has_key) { PX.toast('请先粘贴 API Key'); return; }
      if (!val && init.has_key) {
        const ok = await PX.confirm({ title: '清除 API Key', body: h('div', '确定要清除已保存的 API Key 吗？'), ok: '清除' });
        if (!ok) return;
      }
      try {
        init.has_key = await PX.api.call('set_api_key', { preset: ai.preset, key: val });
        await PX.aiStatus?.refresh();
        PX.toast(init.has_key ? 'API Key 已保存' : 'API Key 已清除');
        draw();
      } catch (e) { PX.fail(e); }
    } }, init.has_key ? '清除已保存的 Key' : '保存');
    sec1.appendChild(field('API Key', h('div.inline', key, keyBtn), '只保存在这台电脑上，用 Windows 账户加密。'));
    const json = h('input', { type: 'checkbox', checked: !!ai.json_mode, onchange: (e) => save({ ai: { json_mode: e.target.checked } }) });
    sec1.appendChild(field('JSON 模式', h('label.inline', json, h('span.small.muted', '让模型只输出 JSON。服务不支持时会自动关闭'))));
    if (preset.thinking_toggle) {
      sec1.appendChild(field('深度思考', PX.seg([['off', '关闭'], ['low', '低'], ['high', '高']], ai.thinking || 'low',
        async (v) => { await save({ ai: { thinking: v } }); draw(); }),
      '用于「问 AI」：「低」想得更周全，只慢一两秒；「高」更慢也更费额度。判断文件夹和文件时总是不思考：那是简短的结构化判断，思考会让一次体检慢很多，还可能被截断。'));
    }
    sec1.appendChild(field('读取文档内容', h('label.inline', PX.switchEl(ai.send_file_content, (e) => save({ ai: { send_file_content: e.target.checked } }), false, '读取文档内容'),
      h('span.small.muted', '允许把文档开头约 800 字发给模型，帮你判断文件是什么')),
    '打开后每次发送前仍会单独询问，并列出会读取的文档。一键体检从不发送文件内容。'));
    const testBtn = h('button.btn', { type: 'button', 'data-ai-health-check': '',
      onclick: async () => {
        if (!await save({ ai: { base_url: url.value.trim(), model: model.value.trim() } })) return;
        if (key.value.trim()) {
          try {
            init.has_key = await PX.api.call('set_api_key', { preset: ai.preset, key: key.value.trim() });
            key.value = '';
            key.placeholder = '已保存（不显示）。输入新的 Key 可替换';
            keyBtn.textContent = '清除已保存的 Key';
            keyBtn.classList.remove('primary');
          } catch (e) { PX.fail(e); return; }
        }
        await PX.aiStatus.check();
      } }, '测试连接');
    sec1.appendChild(field('', testBtn));

    // ---- analysis
    const sec2 = form.appendChild(h('section', h('h2', 'AI 分析')));
    const floors = [[0, '不限'], [50, '50 MB'], [200, '200 MB'], [1024, '1 GB']];
    // an earlier choice that is no longer offered (500 MB, 2 GB) stays visible and selected
    if (!floors.some(([v]) => v === ai.min_dir_mb)) floors.push([ai.min_dir_mb, ai.min_dir_mb >= 1024 ? ai.min_dir_mb / 1024 + ' GB' : ai.min_dir_mb + ' MB']);
    sec2.appendChild(field('最小文件夹', PX.seg(floors, ai.min_dir_mb,
      async (v) => { await save({ ai: { min_dir_mb: v } }); draw(); }), '空间分析发给 AI 的文件夹，从大到小一批批看。「不限」时小文件夹也看；设一个大小可以只看大的。'));
    sec2.appendChild(field('请求上限', PX.seg([[4, '4 次'], [8, '8 次'], [16, '16 次']], ai.max_requests,
      async (v) => { await save({ ai: { max_requests: v } }); draw(); }), '体检按类别分别计算次数。每次请求最多复核 12 个文件夹、30 个文件或 12 组副本。体检时重复文件最多请求 3 次。'));
    sec2.appendChild(field('隐藏用户名', h('label.inline', PX.switchEl(ai.anonymize_paths, (e) => save({ ai: { anonymize_paths: e.target.checked } })),
      h('span.small.muted', '把 C:\\Users\\你的名字 替换成 %USERPROFILE% 后再发送'))));
    sec2.appendChild(field('分析缓存', h('button.btn', { type: 'button', onclick: async () => {
      try { await PX.api.call('ai_clear_cache'); PX.toast('已清除 AI 分析缓存'); } catch (e) { PX.fail(e); }
    } }, '清除缓存'), '30 天内分析过且大小变化不大的文件夹会直接复用结果，不再消耗额度。'));

    // ---- one-click check-up
    const ck = s.checkup || {};
    const secCk = form.appendChild(h('section', h('h2', '一键体检')));
    secCk.appendChild(h('p.small.muted', '首页可以更改检查的磁盘、查重方式和发送给 AI 的摘要类别。 ',
      h('button.btn.quiet.small', { type: 'button', onclick: () => {
        PX.home.state.optionsOpen.add('next');
        PX.go('home', { top: true });
      } }, '去首页选择')));
    for (const [key, label, help] of [['space_scan', '分析磁盘空间', '统计体检范围内的磁盘占用，文件越多耗时越长；可随时停止'],
      ['duplicates', '查找重复文件', '比较所选位置中的文件内容，整盘扫描设有读取上限'], ['use_ai', '使用 AI 复核', '配置模型后，按首页选定的类别复核摘要，不发送文件内容']]) {
      secCk.appendChild(field(label, h('label.inline', PX.switchEl(ck[key] !== false, (e) => save({ checkup: { [key]: e.target.checked } })),
        h('span.small.muted', help))));
    }
    const t = ck.auto_threshold === undefined ? 7 : ck.auto_threshold;
    secCk.appendChild(field('勾选门槛', PX.seg([[8, '稳妥 ≥ 8 分'], [7, '适中 ≥ 7 分'], [5, '积极 ≥ 5 分']], t,
      async (v) => { await save({ checkup: { auto_threshold: v } }); draw(); }),
    '只会勾选符合保护规则、且评分达到门槛的项目。' + (t >= 8 ? '适合第一次使用。'
      : t >= 7 ? '包含部分可以重建的开发和应用缓存。' : '可能包含更多旧版本与应用残留，请仔细核对。') +
    '个人文件和需单独选择的项目不会自动勾选。勾选后仍需确认，垃圾清理会永久删除文件。'));

    // ---- 我的文件
    const ins = s.insights || {};
    const secMine = form.appendChild(h('section', h('h2', '我的文件')));
    secMine.appendChild(h('div.small.muted', { style: { marginBottom: '10px' } },
      '默认会查看桌面等常用位置、你的用户目录、公共文件夹，以及 C/D/E 等本地固定磁盘上的其他文件；系统、程序和缓存会跳过，其他账户默认不看（管理员模式下可以在首页或「我的文件」里勾选一并查看）。只看不删，文件由你勾选。'));
    secMine.appendChild(h('div.small.muted', { style: { marginBottom: '10px' } },
      '这里可以补充其他位置，例如可移动磁盘或网络文件夹。可移动磁盘和网络位置不默认整盘查看；已重定向到这些位置的桌面、文档等常用文件夹仍会查看。'));
    const extra = s.extra_personal_paths || [];
    const exList = secMine.appendChild(h('div.folder-list'));
    for (const p of extra) {
      exList.appendChild(h('div.row', PX.fileIcon(p, true), h('div.name', PX.pathText(p)),
        h('div.row-actions', PX.copyPathButton(p), PX.revealButton(p),
          h('button.btn.quiet.small', { type: 'button',
            onclick: async () => { await save({ extra_personal_paths: extra.filter((x) => x !== p) }); draw(); } }, '移除'))));
    }
    if (!extra.length) exList.appendChild(h('div.row.muted.small', { style: { gridTemplateColumns: '1fr' } }, '没有额外的文件夹'));
    secMine.appendChild(h('div', { style: { marginBottom: '16px' } }, folderAdder(extra, 'extra_personal_paths', false)));
    secMine.appendChild(field('很久没动过', PX.seg([[180, '半年'], [365, '1 年'], [730, '2 年']], ins.stale_days || 365,
      async (v) => { await save({ insights: { stale_days: v } }); draw(); }), '超过这么久没有修改的大文件会列出来。'));
    secMine.appendChild(field('大文件', PX.seg([[50, '50 MB'], [100, '100 MB'], [500, '500 MB']], ins.large_mb || 100,
      async (v) => { await save({ insights: { large_mb: v } }); draw(); })));

    // ---- protected folders
    const sec3 = form.appendChild(h('section', h('h2', '排除的文件夹')));
    sec3.appendChild(h('div.small.muted', { style: { marginBottom: '10px' } }, '这些位置会从扫描和清理中排除，也不能通过选择上级目录来处理。可直接粘贴隐藏目录（如 %APPDATA%\\某软件）添加。'));
    const ex = sec3.appendChild(h('div.folder-list'));
    for (const p of s.excluded_paths) {
      ex.appendChild(h('div.row', PX.fileIcon(p, true), h('div.name', PX.pathText(p)),
        h('div.row-actions', PX.copyPathButton(p), PX.revealButton(p),
          h('button.btn.quiet.small', { type: 'button',
            onclick: async () => {
              await save({ excluded_paths: s.excluded_paths.filter((x) => x !== p) });
              if (PX.home) PX.home.reload();
              draw();
            } }, '移除'))));
    }
    if (!s.excluded_paths.length) ex.appendChild(h('div.row.muted.small', { style: { gridTemplateColumns: '1fr' } }, '没有排除的文件夹'));
    sec3.appendChild(folderAdder(s.excluded_paths, 'excluded_paths', true));

    // ---- appearance
    const sec4 = form.appendChild(h('section', h('h2', '外观')));
    sec4.appendChild(field('主题', PX.seg([['system', '跟随系统'], ['light', '浅色'], ['dark', '深色']], s.theme, async (v) => {
      if (await save({ theme: v })) { PX.applyTheme(v); draw(); }
    })));

    // ---- about
    const sec5 = form.appendChild(h('section', h('h2', '关于盘序')));
    sec5.appendChild(field('版本', PX.updater ? PX.updater.panel() : h('span', '盘序 ' + init.version)));
    sec5.appendChild(field('版本更新', h('label.inline',
      PX.switchEl(s.update_check_on_start !== false, (e) => save({ update_check_on_start: e.target.checked }), false, '启动时自动检查新版本'),
      h('span', '启动时自动检查新版本')),
    '仅连接 GitHub 查询公开正式版信息（每 12 小时最多一次），不发送本机任何信息。'));
    sec5.appendChild(field('数据文件夹', h('div.inline', h('span.mono-path.small', init.data_dir),
      PX.revealButton(init.data_dir, '打开')),
    '设置、操作记录和 AI 缓存保存在这里。'));
    sec5.appendChild(field('许可', h('span.small', 'PolyForm Noncommercial 1.0.0，© 2026 Liss')));
    const sections = { general: [launch, sec4], scope: [secCk, secMine], exclude: [sec3], ai: [sec1, sec2], about: [sec5] };
    function pick(key) {
      selected = key;
      description.textContent = groups.find(([id]) => id === key)[3];
      for (const button of nav.children) button.setAttribute('aria-pressed', String(button.dataset.section === key));
      for (const [id, nodes] of Object.entries(sections)) {
        for (const node of nodes) node.hidden = id !== key;
      }
    }
    for (const [id, icon, label] of groups) nav.appendChild(h('button', { type: 'button', dataset: { section: id },
      onclick: () => {
        pick(id);
        document.getElementById('main').scrollTop = 0;
      } }, PX.icon(icon), label));
    pick(selected);
    if (lastStatus) announce(lastStatus, lastStatus.startsWith('未能'));
  }

  PX.pages.settings = { render(container, opts = {}) {
    root = container;
    if (groups.some(([id]) => id === opts.section)) selected = opts.section;
    draw();
  } };
})();
