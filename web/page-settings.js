/* 设置: model service, AI limits and privacy, protected folders, appearance. */
(function () {
  'use strict';
  const { h } = PX;
  let root = null;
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
      PX.state.init.has_login = !!r.has_login;
      if (changes.excluded_paths) PX.dupReferences?.clear();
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
    const input = h('input.pending-path', { type: 'text', placeholder: '或粘贴文件夹路径（支持 %APPDATA% 等）', 'aria-label': '文件夹路径', spellcheck: 'false' });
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
    launch.appendChild(field('管理员模式', h('div.inline', h('label.check', adminStart, '启动时请求管理员权限'),
      PX.tag(init.sandbox ? '当前为演练环境' : init.admin ? '当前为管理员' : '当前为普通权限', 'info')),
      init.sandbox ? '演练环境不会向系统请求管理员权限。' :
        '此开关在下次启动时生效。是否弹窗由 Windows 设置决定。取消授权后仍可普通运行。'));
    function trayChoice(key, id, label) {
      const input = h('input', { type: 'checkbox', id, checked: !!s[key], disabled: !PX.trayAvailable?.(),
        onchange: async () => {
          input.disabled = true;
          if (!await save({ [key]: input.checked })) input.checked = !input.checked;
          input.disabled = !PX.trayAvailable?.();
        } });
      return h('label.check', input, label);
    }
    launch.appendChild(field('系统托盘', h('div.tray-choices',
      trayChoice('close_to_tray', 'close-to-tray', '点 × 时收起到托盘'),
      trayChoice('minimize_to_tray', 'minimize-to-tray', '最小化时也收起'),
      init.windows && PX.quitApp && h('button.btn.small', { type: 'button', onclick: PX.quitApp }, '退出盘序')),
      '收起后任务继续。空闲时自动释放界面，有本次工作时保留现场。单击托盘图标返回，右键可彻底退出。'));
    launch.appendChild(field('性能监控', h('button.btn.small', { type: 'button',
      onclick: () => PX.go('resources', { top: true, section: 'options' }) }, PX.icon('meter'), '自定义桌面监控'),
    '选择指标、位置、大小和配色。也可设置下次仅在托盘启动。'));
    async function shortcut(where, alternate = false) {
      const r = await PX.api.call('create_shortcut', { where, alternate });
      if (!r.exists) { PX.toast(`已生成快捷方式：${PX.displayPath(r.path)}`); return; }
      const actions = [{ label: '关闭' }];
      if (r.alternate) actions.push({ label: '另存为「' + r.alternate.replace(/\.lnk$/, '') + '」', kind: 'primary',
        onClick: () => shortcut(where, true) });
      PX.modal({ title: '已保留同名文件', body: h('div',
        h('p', '这个位置已有同名文件。请先核对它指向的程序。'),
        h('div.inline', h('span.small.mono-path', PX.displayPath(r.path)), PX.revealButton(r.path, '查看位置')),
        h('p.small.muted', r.alternate ? '可以另外创建一个指向当前程序的快捷方式。' :
          '两个名称都已被使用。需要新入口时，请先在文件夹里给原有文件改名。')), actions });
    }
    const mkShortcutBtn = (where, label) => h('button.btn', { type: 'button', onclick: async (e) => {
      const btn = e.currentTarget;
      btn.disabled = true;
      try { await shortcut(where); }
      catch (err) { PX.fail(err); }
      finally { btn.disabled = false; }
    } }, label);
    launch.appendChild(field('快捷方式', h('div.inline',
      mkShortcutBtn('desktop', '发送到桌面快捷方式'),
      mkShortcutBtn('start_menu', '添加到开始菜单')),
    '创建指向当前程序的入口。已有同名文件时会保留原文件，可选择其他名称。'));

    // ---- model
    const sec1 = form.appendChild(h('section', { id: 'ai-model-settings' }, h('h2', '模型连接')));
    const autoProbe = PX.aiStatus.startupToggle();
    let autoReview;
    const contentPermission = PX.switchEl(ai.send_file_content, (e) => save({ ai: { send_file_content: e.target.checked } }),
      false, '读取文档内容');
    PX.connections.render(sec1, save, draw, field, () => {
      const updated = PX.state.init.settings;
      autoProbe.querySelector('input').checked = updated.ai_check_on_start === true;
      contentPermission.querySelector('input').checked = !!updated.ai.send_file_content;
      if (autoReview) autoReview.checked = updated.checkup.use_ai !== false;
    });
    const privacy = form.appendChild(h('section', h('h2', '连接检测与文档权限')));
    privacy.appendChild(field('启动检测', h('div.inline', autoProbe, h('span', '启动时自动检测模型连接')),
    init.sandbox ? '下次启动生效。演练不会发送真实请求。'
      : '下次启动生效。仅发送固定测试消息，可能消耗少量额度。更换服务、地址、密钥或订阅账号后会关闭。关闭后仍可使用 AI 复核。'));
    privacy.appendChild(field('读取文档内容', h('label.inline', contentPermission,
      h('span.small.muted', '允许把文档开头约 800 字发给模型，帮你判断文件是什么')),
    '每次读取前会单独询问。更换服务、地址或订阅账号后默认关闭。一键体检从不发送文件内容。'));

    // ---- analysis
    const sec2 = form.appendChild(h('section', h('h2', 'AI 分析')));
    const floors = [[0, '不限'], [50, '50 MB'], [200, '200 MB'], [1024, '1 GB']];
    // an earlier choice that is no longer offered (500 MB, 2 GB) stays visible and selected
    if (!floors.some(([v]) => v === ai.min_dir_mb)) floors.push([ai.min_dir_mb, ai.min_dir_mb >= 1024 ? ai.min_dir_mb / 1024 + ' GB' : ai.min_dir_mb + ' MB']);
    sec2.appendChild(field('最小文件夹', PX.seg(floors, ai.min_dir_mb,
      async (v) => { await save({ ai: { min_dir_mb: v } }); draw(); }), '空间分析发给 AI 的文件夹，从大到小一批批看。「不限」时小文件夹也看；设一个大小可以只看大的。'));
    sec2.appendChild(field('请求上限', PX.seg([[1, '1 次'], [4, '4 次'], [8, '8 次'], [16, '16 次']], ai.max_requests,
      async (v) => { await save({ ai: { max_requests: v } }); draw(); }),
    '一次体检的所有类别共用，包含兼容重试。查重最多占 3 次。各工具单独发起的复核重新计数，连接检测和问答另计。'));
    sec2.appendChild(field('隐藏用户名', h('label.inline', PX.switchEl(ai.anonymize_paths, (e) => save({ ai: { anonymize_paths: e.target.checked } })),
      h('span.small.muted', '把 C:\\Users\\你的名字 替换成 %USERPROFILE% 后再发送'))));
    const cacheInfo = h('span.small', { role: 'status' }, '正在读取用量…');
    const updateCache = async () => {
      try {
        const info = await PX.api.call('ai_cache_info');
        cacheInfo.textContent = `${info.entries} 条记录 · ${fmtBytes(info.bytes)} / ${fmtBytes(info.limit)}`;
        clearCache.disabled = !info.entries && info.bytes <= 2;
      } catch { cacheInfo.textContent = '暂时无法读取用量'; }
    };
    const fmtBytes = (n) => PX.fmt.bytes(n);
    const clearCache = h('button.btn.small', { type: 'button', onclick: async () => {
      if (!await PX.confirm({ title: '清除分析缓存？', ok: '清除分析缓存',
        body: h('p', init.sandbox ? '只清除演练缓存。' : '将清除所有模型缓存的判断和问答。已打开的结果、操作记录、登录和密钥会保留。下次复核可能重新消耗额度。') })) return;
      try {
        await PX.api.call('ai_clear_cache');
        await updateCache();
        PX.toast('已清除 AI 分析缓存');
      } catch (e) { PX.fail(e); }
    } }, '清除缓存');
    sec2.appendChild(field('分析缓存', h('div.inline', cacheInfo, clearCache),
      '按服务和模型分别复用，最长 30 天。文件夹统计发生变化会重新评估。所有模型合计最多 6,000 条，按时间保留较新的结果。'));
    updateCache();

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
      const toggle = PX.switchEl(ck[key] !== false, (e) => save({ checkup: { [key]: e.target.checked } }), false, label);
      if (key === 'use_ai') autoReview = toggle.querySelector('input');
      secCk.appendChild(field(label, h('label.inline', toggle, h('span.small.muted', help))));
    }
    const t = ck.auto_threshold === undefined ? 7 : ck.auto_threshold;
    secCk.appendChild(field('勾选门槛', PX.seg([[8, '稳妥 ≥ 8 分'], [7, '适中 ≥ 7 分'], [5, '积极 ≥ 5 分']], t,
      async (v) => { await save({ checkup: { auto_threshold: v } }); draw(); }),
    '只会勾选符合保护规则、且评分达到门槛的项目。' + (t >= 8 ? '适合第一次使用。'
      : t >= 7 ? '包含部分可以重建的开发和应用缓存。' : '可能包含更多旧版本与应用残留，请仔细核对。') +
    '个人文件和需单独选择的项目不会自动勾选。勾选后仍需确认，垃圾清理会永久删除文件。'));

    secCk.appendChild(field('空间变化记录', PX.spaceHistory.settings(),
      '在「空间分析 → 占用变化」比较同一位置的多次扫描。默认退出后不保留。'));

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
    const sec5 = form.appendChild(h('section',
      h('div.about-product', PX.icon('mark'), h('div', h('h2', '盘序'),
        h('div.about-byline', h('strong', 'Liss'), ' 出品 · Windows 磁盘空间管理工具')))));
    sec5.appendChild(field('版本', PX.updater ? PX.updater.panel() : h('span', '盘序 ' + init.version)));
    if (init.package) sec5.appendChild(field('当前程序', h('div.inline',
      h('span', init.package.kind === 'setup' ? '安装版' : '免安装版'),
      PX.revealButton(init.package.guide, '定位离线指南')),
    '在文件夹中打开 QuickStart.html，查看安装、体检、还原和 AI 连接说明。'));
    if (PX.updater?.modes) sec5.appendChild(field('更新方式', PX.updater.modes(save)));
    if (PX.updater?.files) sec5.appendChild(field('手动下载的更新', PX.updater.files(),
      '这里仅列出你手动下载的文件。自动更新会自行清理临时文件，设置、登录和记录会保留。'));
    sec5.appendChild(field('数据文件夹', h('div.inline', h('span.mono-path.small', init.data_dir),
      PX.revealButton(init.data_dir, '打开')),
    '设置、操作记录、AI 缓存和你选择保存的空间记录都在这里。'));
    sec5.appendChild(field('许可', h('span.small', 'PolyForm Noncommercial 1.0.0，© 2026 Liss')));
    const sections = { general: [launch, sec4], scope: [secCk, secMine], exclude: [sec3], ai: [sec1, privacy, sec2], about: [sec5] };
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

  function disposable() {
    // Other tabs are hidden, not destroyed. A key or folder can still be waiting for Save.
    const status = document.getElementById('settings-status');
    if (selected !== 'general' || !root?.isConnected || !status || status.textContent === '正在保存…') return false;
    for (const input of root.querySelectorAll('input.pending-path, input[type=password], input[data-ai-field]')) {
      const key = input.dataset.aiField;
      if (key ? input.value.trim() !== (PX.state.init.settings.ai[key] || '') : input.value) return false;
    }
    return true;
  }

  PX.pages.settings = { disposable, render(container, opts = {}) {
    root = container;
    if (groups.some(([id]) => id === opts.section)) selected = opts.section;
    draw();
  } };
})();
