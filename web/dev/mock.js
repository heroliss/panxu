/* Development-only fake backend so the UI can be previewed in a plain browser.
   Never bundled into the app (see tools/build_preview.py). */
(function () {
  'use strict';
  const GB = 1024 ** 3, MB = 1024 ** 2;
  const now = Date.now() / 1000;
  const day = 86400;

  const rules = [
    ['user_temp', '用户临时文件', 'system', '程序运行和安装时留下的临时文件。只删除 24 小时前的文件，正在使用的文件会自动跳过。', true, false, 2.31 * GB],
    ['windows_temp', 'Windows 临时文件', 'system', '系统服务和安装程序留下的临时文件。只删除 24 小时前的文件。', true, true, 0],
    ['cbs_logs', '系统组件旧日志', 'system', '仅处理超过 7 天的组件归档日志。排查更新失败时请保留。', false, true, 0],
    ['wer', '已归档的 Windows 错误报告', 'system', '仅处理超过 7 天的归档 .wer 报告。排查崩溃时请保留。', false, false, 182 * MB],
    ['crash_dumps', '崩溃转储文件', 'system', '崩溃快照可能是排查故障的唯一记录，请按需保留。', false, false, 640 * MB],
    ['inetcache', 'Windows 网页缓存', 'system', '系统网络组件（Office、部分旧程序）使用的网页缓存。', true, false, 96 * MB],
    ['thumbcache', '缩略图缓存', 'system', '资源管理器的图片缩略图缓存，删除后会重新生成。', false, false, 310 * MB],
    ['recycle_bin', '回收站', 'system', '清空所有磁盘的回收站。清空后无法再从回收站恢复。', false, false, 1.2 * GB],
    ['chrome', 'Google Chrome', 'browser', 'Google Chrome 的网页缓存和图形缓存。不影响书签、密码、历史记录和登录状态。', true, false, 1.46 * GB],
    ['edge', 'Microsoft Edge', 'browser', 'Microsoft Edge 的网页缓存和图形缓存。不影响书签、密码、历史记录和登录状态。', true, false, 720 * MB],
    ['vscode', 'Visual Studio Code', 'app', 'VS Code 的界面缓存、扩展安装包缓存和旧日志。不影响设置和扩展。', true, false, 410 * MB],
    ['app_web_cache', '应用界面缓存（Electron / 内嵌浏览器）', 'app', '哔哩哔哩、Cursor、Unity Hub、Steam 等用 Chromium 内核做界面的程序的网页、代码和图形缓存，下次启动会重新生成。只取缓存本身，登录状态和设置不动；正在运行的程序整个跳过。', true, false, 2.4 * GB],
    ['shader_cache', '显卡着色器缓存', 'app', 'DirectX 和显卡驱动编译的着色器缓存。删除后游戏首次运行会重新编译，可能短暂卡顿。', false, false, 2.1 * GB],
    ['npm', 'npm 缓存', 'dev', 'Node.js 包下载缓存。删除后再次安装依赖时会重新下载。', false, false, 3.4 * GB],
    ['pip', 'pip 缓存', 'dev', 'Python 包下载缓存。', false, false, 880 * MB],
    ['gradle', 'Gradle 缓存', 'dev', 'Gradle 构建与依赖缓存。删除后下次构建会重新下载，耗时较长。', false, false, 0],
    ['windows_old', '旧版 Windows 安装', 'advanced', '大版本升级后保留的旧系统（Windows.old），用于回退。', false, true, 0],
    ['component_store', '组件存储清理（WinSxS）', 'advanced', '用系统自带的 DISM 删除已被新版本取代的系统组件。', false, true, null],
  ];
  const catalogue = rules.map(([id, name, group, description, def, admin]) => ({ id, name, group, description, default: def, admin,
    mode: id === 'recycle_bin' ? 'recycle_bin' : id === 'component_store' ? 'command' : 'files',
    note: id === 'recycle_bin' ? '清空后无法从回收站恢复文件' : id === 'windows_old' ? '删除后无法回退到之前的 Windows 版本' : '',
    slow: id === 'component_store' || id === 'windows_old', processes: id === 'edge' ? ['msedge.exe'] : [] }));

  // ---- fake folder tree
  const T = (name, size, kind, label, children, extra) => ({ name, size, kind, label, children: children || [], ...extra });
  const tree = T('C:\\', 389 * GB, null, null, [
    T('Users', 214 * GB, null, null, [
      T('demo', 211 * GB, null, null, [
        T('AppData', 96 * GB, 'container', null, [
          T('Local', 81 * GB, null, null, [
            T('Docker', 28.4 * GB, 'vdisk', 'Docker Desktop 数据'),
            T('JetBrains', 9.6 * GB, null, null, [T('IntelliJIdea2025.3', 7.1 * GB), T('Toolbox', 2.5 * GB)]),
            T('Temp', 2.4 * GB, 'cache', '可清理：用户临时文件', [
              T('sparse-demo.bin', 128 * 1024, 'file', null, [], { logical_size: 62.5 * GB }),
            ], { logical_size: 510 * GB }),
            T('Google', 3.9 * GB, 'appdata', 'Chrome 用户数据'),
            T('npm-cache', 3.4 * GB, 'cache', '可清理：npm 缓存'),
            T('Unity', 6.2 * GB),
            T('Packages', 11.8 * GB),
            T('ms-playwright', 2.6 * GB),
            T('Programs', 7.4 * GB, 'program', '仅为你安装的程序'),
          ]),
          T('Roaming', 14 * GB, null, null, [T('Tencent', 6.3 * GB), T('Code', 1.9 * GB), T('Adobe', 2.2 * GB)]),
          T('LocalLow', 1 * GB),
        ]),
        T('Documents', 52 * GB, 'personal', '文档', [T('WeChat Files', 31 * GB, 'personal', '微信聊天文件')]),
        T('Downloads', 38 * GB, 'personal', '下载'),
        T('Pictures', 12 * GB, 'personal', '图片'),
        T('Videos', 8 * GB, 'personal', '视频'),
        T('.gradle', 3.1 * GB, 'dev', '命令行工具缓存'),
      ]),
      T('Public', 3 * GB),
    ]),
    T('Windows', 38 * GB, 'system', 'Windows 系统目录', [T('WinSxS', 11 * GB, 'system', '组件存储（WinSxS）'), T('System32', 9 * GB, 'system', 'Windows 系统目录'), T('Installer', 4.8 * GB, 'system', '安装程序缓存')]),
    T('Program Files', 52 * GB, 'program', '已安装的程序'),
    T('Program Files (x86)', 31 * GB, 'program', '已安装的程序（32 位）'),
    T('ProgramData', 18 * GB, null, null, [T('Package Cache', 6.1 * GB, 'program', '安装包缓存'), T('NVIDIA Corporation', 2.9 * GB), T('Microsoft', 5.3 * GB, 'system', 'Windows 与微软组件数据')]),
    T('hiberfil.sys', 12.7 * GB, 'file'),
    T('pagefile.sys', 16 * GB, 'file'),
  ]);
  if (location.hash.includes('widespace')) {
    const extra = Array.from({ length: 1241 }, (_, i) => T('测试子目录 ' + (i + 1), (1241 - i) * MB));
    tree.children.push(T('很多目录', extra.reduce((sum, c) => sum + c.size, 0), null, null, extra));
    tree.size += tree.children.at(-1).size;
  }
  (function logicalSizes(n) {
    for (const child of n.children) logicalSizes(child);
    if (n.logical_size === undefined) n.logical_size = n.size + n.children.reduce((sum, child) => sum + child.logical_size - child.size, 0);
  })(tree);
  const nodes = [];
  (function index(n, parent, path) {
    n.id = nodes.length; n.parent = parent; n.path = path; nodes.push(n);
    if (n.kind === 'file') return;
    for (const c of n.children) index(c, n, path.replace(/\\$/, '') + '\\' + c.name);
  })(tree, null, 'C:\\');
  const dirs = nodes.filter((n) => n.kind !== 'file');
  // a long explanation, as the knowledge base has for system folders (the detail card must not scroll for it)
  const ADVICE = { Windows: 'Windows 系统目录，包含系统组件、驱动和更新留下的备份。不要手动删除里面的任何东西：更新缓存、临时文件和组件存储'
    + '可以在「垃圾清理」里用对应的规则安全清理，旧的系统组件用「组件存储清理（WinSxS）」交给 Windows 自己处理。' };
  const note = (n) => n.label ? { kind: n.kind, label: n.label, advice: ADVICE[n.name] || '', rule: '', inherited: false } : null;
  let aiResults = {};
  // #multi: the check-up's scan of several disks, under a 「本机磁盘」 node that has no path of its own
  const multi = location.hash.includes('multi');
  const row = (n) => ({ id: n.id, name: n.parent ? n.name : multi ? '本机磁盘' : n.path, path: !n.parent && multi ? '' : n.path,
    virtual: !n.parent && multi, type: 'dir', size: n.size, logical_size: n.logical_size, files: Math.round(n.size / (3 * MB)) + 7,
    dirs: n.children.length, mtime: now - (n.id % 9) * 40 * day, has_children: n.children.length > 0, denied: n.name === 'Windows', links: false, cloud: false,
    note: note(n), ai: aiResults[n.id], blocked: n.parent && !n.parent.parent ? '这是 Windows 系统文件或目录' : null });

  // ---- jobs
  const jobs = {};
  function job(steps, result, progressFn) {
    const id = 'j' + Math.random().toString(36).slice(2, 8);
    jobs[id] = { i: 0, steps: location.hash.includes('slowscan') ? steps * 5 : steps, result, progressFn };
    return id;
  }
  // Local browser fixtures exercise the same bounded, read-only shape as LiveScan.
  function sampleProgress(j) {
    const p = j.progressFn ? j.progressFn(j.i / j.steps) : {};
    const items = {
      junk: [['浏览器缓存', 924], ['系统临时文件', 571], ['图形着色器缓存', 107], ['过期日志', 34]],
      space: [['城市夜景原片.mov', 4820], ['存档备份.zip', 2310], ['设计资料.psd', 1040], ['演示视频.mp4', 970]],
      mine: [['视频', 14731, 31], ['图片', 5400, 2412], ['文档', 430, 274], ['压缩包', 280, 3]],
      dups: [['项目资料-final.zip', 1434, 2], ['IMG_2041.MOV', 640, 3], ['WeChatSetup.exe', 46, 2]],
      apps: [['剪辑工具', 1470], ['办公套件', 600], ['照片查看器', 91]],
    };
    const current = { junk_scan: 'junk', space_scan: 'space', insights_scan: 'mine', apps_measure: 'apps',
      app_residues_scan: 'space', dup_scan: 'dups', dup_continue: 'dups' }[j.kind];
    const ids = j.kind === 'checkup' ? p.stages.slice(0, p.step).map(x => x.id === 'insights' ? 'mine' : x.id)
      : ['listing', 'quick'].includes(p.phase) ? [] : [current];
    const sections = ids.filter(key => items[key]).map(kind => {
      const rows = items[kind].slice(0, kind === ids.at(-1) ? 1 + Math.floor(j.i / 3) : 5)
        .map(([name, size, count = 1]) => ({ name, count, size: Math.round(size * MB) }));
      return { kind, rows, size: rows.reduce((n, r) => n + r.size, 0),
        count: kind === 'mine' ? rows.reduce((n, r) => n + r.count, 0) : rows.length };
    });
    if (sections.length) p.preview = { seq: j.i, sections };
    return p;
  }
  function status(id) {
    const j = jobs[id];
    if (!j) return { status: 'missing' };
    if (j.snapshot && j.snapshot.status !== 'running') return j.snapshot;
    j.i += 1;
    if (j.cancel && j.kind === 'dup_references') {
      return j.snapshot = { id, kind: j.kind, status: 'done', result: j.result((j.i - 1) / j.steps) };
    }
    if (j.cancel && (j.kind === 'plan_execute' || j.kind === 'junk_clean')) {
      const result = j.kind === 'junk_clean' ? { rules: [], freed: 0 } : {
        deleted: { count: 0, bytes: 0 }, recycled: { count: 0, bytes: 0 }, disabled: [], services: [], items: {},
      };
      return j.snapshot = { id, kind: j.kind, status: 'done', result: { ...result, cancelled: true } };
    }
    if (j.cancel) return j.snapshot = { id, kind: j.kind, status: 'cancelled' };
    if (j.i < j.steps) return j.snapshot = { id, kind: j.kind, status: 'running', progress: sampleProgress(j) };
    return j.snapshot = { id, kind: j.kind, status: 'done', result: typeof j.result === 'function' ? j.result() : j.result };
  }

  const settings = { theme: 'system', update_mode: 'default', portable_update_mode: 'default', ai: { preset: 'deepseek', base_url: 'https://api.deepseek.com', model: 'deepseek-flash', protocol: 'openai',
    json_mode: true, thinking: 'low', anonymize_paths: true, send_file_content: false, max_requests: 8, min_dir_mb: 0, timeout: 120 },
  close_to_tray: true, minimize_to_tray: false,
  monitor: { widget: true, start_light: false, style: 'strip', palette: 'harbor', scale: 100, tray_count: 1,
    metrics: ['ram', 'cpu', 'gpu'], side: 'bottom', locked: false, fullscreen: true, interval: 2, idle: 60, adapt: true, x: 1000, y: 1000, screen: -1 },
  checkup: { space_scan: true, selected_drives: null, duplicates: true, cross_drive_duplicates: true, split_managed_duplicates: true, fast_references: false, apps_services: true, other_accounts: false,
    use_ai: true, ai_scopes: { space: true, files: true, duplicates: true, startup: true, apps: true, services: true }, auto_threshold: 7 },
  insights: { stale_days: 365, large_mb: 100, download_days: 180, other_accounts: false },
  duplicates: { min_size_mb: 1, preview_mode: 'images', remember_progress: false }, large_files: { min_size_mb: 100 }, excluded_paths: [], extra_personal_paths: ['D:\\资料'] };
  const previewKeys = new Set(['deepseek\nhttps://api.deepseek.com']);
  const currentKey = () => [settings.ai.preset, settings.ai.base_url].join('\n');
  const hasKey = () => previewKeys.has(currentKey());
  const previewAccounts = [];
  const hasLogin = () => settings.ai.preset === 'chatgpt' && previewAccounts.some((a) => a.id === settings.ai.chatgpt_account && a.enabled);
  const readyAI = () => settings.ai.model && (settings.ai.preset === 'chatgpt' ? hasLogin()
    : ['ollama', 'lmstudio', 'local'].includes(settings.ai.preset) || hasKey());
  settings.ai_check_on_start = !location.hash.includes('ai-manual');
  let mockAIState = 'untested';
  const profiles = new Map();
  let cacheSize = 32856;
  const sampleFiles = () => [
    ['下载的副本', 10, '%USERPROFILE%\\Documents\\示例教程.pdf', '%USERPROFILE%\\Downloads\\示例教程 (1).pdf'],
    ['工程素材', 3, 'X:\\SampleProject\\src\\logo.png', 'X:\\SampleProject\\out\\logo.png'],
    ['程序组件', 5, 'X:\\SampleApp\\helper.dll', 'X:\\Temp\\helper.dll'],
  ].map(([name, mb, a, b], i) => ({ name, size: mb * MB, files: [
    { path: a, place: i === 2 ? 'program' : '', refs: i === 1 ? { complete: true, count: 4 } : null },
    { path: b, refs: i === 1 ? { complete: false, count: 0 } : null }] }));

  const startup = [
    ['hkcu_run:OneDrive', 'Microsoft OneDrive', 'Microsoft Corporation', '注册表（当前用户）', '"C:\\Program Files\\Microsoft OneDrive\\OneDrive.exe" /background', true],
    ['hkcu_run:WeChat', '微信', 'Tencent', '注册表（当前用户）', '"C:\\Program Files\\Tencent\\WeChat\\WeChat.exe" -autorun', true],
    ['hklm_run:SecurityHealth', 'Windows Security notification icon', 'Microsoft Corporation', '注册表（所有用户）', '%windir%\\system32\\SecurityHealthSystray.exe', true],
    ['hkcu_run:Steam', 'Steam', 'Valve Corporation', '注册表（当前用户）', '"C:\\Program Files (x86)\\Steam\\steam.exe" -silent', true],
    ['hklm_run:AdobeAAMUpdater', 'Adobe Updater Startup Utility', 'Adobe Inc.', '注册表（所有用户）', '"C:\\Program Files (x86)\\Common Files\\Adobe\\OOBE\\UpdaterStartupUtility.exe"', false],
    ['user_folder:Snipaste.lnk', 'Snipaste', 'Le Liu', '启动文件夹（当前用户）', '"C:\\Tools\\Snipaste\\Snipaste.exe"', true],
  ].map(([id, display_name, publisher, source_label, command, enabled]) => ({ id, display_name, name: id.split(':')[1], publisher, source_label, command,
    exe: command.replace(/^"([^"]+)".*$/, '$1'), exists: true, enabled, needs_admin: id.startsWith('hklm'), location: '' }));
  const services = [
    ['AdobeARMservice', 'Adobe Acrobat Update Service', 'Adobe 产品自动更新', 'running', 'auto', 'Adobe Inc.', 'third_party'],
    ['GoogleUpdaterService', 'Google Updater Service', '保持 Google 软件为最新版本', 'stopped', 'auto', 'Google LLC', 'third_party'],
    ['NVDisplay.ContainerLocalSystem', 'NVIDIA Display Container LS', '显示驱动的容器服务', 'running', 'auto', 'NVIDIA Corporation', 'third_party'],
    ['TeamViewer', 'TeamViewer', '远程控制', 'running', 'auto', 'TeamViewer Germany GmbH', 'third_party'],
    ['wuauserv', 'Windows Update', '启用检测、下载和安装 Windows 更新', 'running', 'manual', 'Microsoft Corporation', 'windows'],
    ['Spooler', 'Print Spooler', '打印后台处理', 'running', 'auto', 'Microsoft Corporation', 'windows'],
  ].map(([name, display_name, description, st, start, publisher, kind]) => ({ name, display_name, description, status: st,
    status_label: st === 'running' ? '正在运行' : '已停止', start_type: start, start_label: { auto: '自动', manual: '手动', disabled: '禁用', delayed: '自动（延迟启动）' }[start],
    binpath: 'C:\\Program Files\\' + name + '\\service.exe', exe: 'C:\\Program Files\\' + name + '\\service.exe', publisher, kind, editable: kind === 'third_party', needs_admin: true }));
  function measured(delta, estimate) {
    const missing = location.hash.includes('partialreading');
    const extra = delta ? 84 * MB : 0;
    const c = Math.round(delta) + extra;
    return { estimate: estimate == null ? null : Math.round(estimate), delta: missing ? null : c - extra, drives: [
      { drive: 'C:', before: 48 * GB, after: 48 * GB + c, delta: c },
      { drive: 'D:', before: 72 * GB, after: missing ? null : 72 * GB - extra, delta: missing ? null : -extra },
    ] };
  }
  const history = [
    // PanXu was closed (or killed) half way through this one
    { id: 'h0', time: now - 600, kind: 'delete', title: '永久删除 2400 项', freed: 1.6 * GB, items: ['C:\\Users\\demo\\Downloads\\旧素材\\clip_0001.mp4',
      'C:\\Users\\demo\\Downloads\\旧素材\\clip_0002.mp4'], item_count: 2400, failures: [], failure_count: 0, details: { pending: true },
    state: 'interrupted', done_count: 1370 },
    { id: 'h1', time: now - 3600, kind: 'junk', title: '垃圾清理', freed: 3.2 * GB, details: { space_change: measured(3.1 * GB, 3.5 * GB) }, items: [{ name: '用户临时文件', freed: 2.1 * GB, files: 4211, failed: 37, skipped: '' }, { name: 'Google Chrome', freed: 1.1 * GB, files: 9120, failed: 0, skipped: '' }], item_count: 2, failures: [], failure_count: 37 },
    { id: 'h2', time: now - 7200, kind: 'startup', title: '禁用开机启动：Adobe Updater Startup Utility', freed: 0, items: [{ name: 'Adobe Updater', command: 'UpdaterStartupUtility.exe' }], item_count: 1, failures: [], failure_count: 0, revert: { action: 'startup', enabled: true } },
    { id: 'h3', time: now - 86400, kind: 'recycle', title: '移到回收站 3 项', freed: 9.4 * GB, items: ['C:\\Users\\demo\\Downloads\\ubuntu-24.04-desktop-amd64.iso', 'C:\\Users\\demo\\Downloads\\VSCodeUserSetup-x64.exe'], item_count: 3, failures: [], failure_count: 0 },
    { id: 'h4', time: now - 90000, kind: 'ai', title: 'AI 分析 14 个目录', freed: 0, items: [], item_count: 0, failures: [], failure_count: 0, details: { usage: { requests: 2, input_tokens: 5120, output_tokens: 1430 } } },
  ];
  const largeFiles = [
    ['C:\\Users\\demo\\Downloads\\ubuntu-24.04-desktop-amd64.iso', 5.9 * GB, 400, 'disk', '磁盘镜像'],
    ['C:\\Users\\demo\\Videos\\2025 年会录像.mp4', 4.2 * GB, 300, 'video', '视频'],
    ['C:\\pagefile.sys', 16 * GB, 1, 'other', '其他', '这是 Windows 系统文件或目录'],
    ['C:\\hiberfil.sys', 12.7 * GB, 1, 'other', '其他', '这是 Windows 系统文件或目录'],
    ['C:\\Users\\demo\\AppData\\Local\\Docker\\wsl\\disk\\docker_data.vhdx', 27.9 * GB, 2, 'disk', '磁盘镜像'],
    ['C:\\Users\\demo\\Downloads\\Win11_24H2_Chinese_Simplified_x64.iso', 5.4 * GB, 620, 'disk', '磁盘镜像'],
    ['C:\\Users\\demo\\Documents\\backup-2023.zip', 3.1 * GB, 800, 'archive', '压缩包'],
    ['C:\\Users\\demo\\Downloads\\VisualStudioSetup.exe', 1.2 * GB, 260, 'installer', '安装包'],
    ['C:\\Users\\demo\\Downloads\\PS2024.rar', 2.6 * GB, 500, 'archive', '压缩包'],
  ].map(([path, size, age, category, category_label, blocked]) => ({ path, name: path.split('\\').pop(), size, mtime: now - age * day, category, category_label, blocked: blocked || null, note: null }))
    .sort((a, b) => b.size - a.size);
  largeFiles.find((f) => f.path.endsWith('docker_data.vhdx')).logical_size = 128 * GB;
  largeFiles.find((f) => f.path.endsWith('docker_data.vhdx')).manual_reason = '可能是系统备份或虚拟磁盘。请先核实恢复用途、关联分卷和快照，避免单独删除。';

  const suggestions = () => [
    { node_id: 12, path: 'C:\\Users\\demo\\AppData\\Local\\Unity', size: 6.2 * GB, files: 18000, verdict: 'clean', verdict_label: '可清理', app: 'Unity 编辑器', reason: 'Unity 的资源导入与着色器缓存，打开项目时会自动重建', effect: '下次打开项目时重新导入，耗时较长', confidence: 0.86, source: 'ai', expanded: false, mtime: now - 200 * day,
      score: 86, selected: true, basis: ['AI：可清理（把握 86%）', '自动勾选：AI 判断可清理（把握 86%），不属于仍在使用的程序，最近也没有改动，9 分达到勾选门槛（7 分）'] },
    { node_id: 999, path: 'C:\\Users\\demo\\AppData\\Local\\Adobe', size: 3.4 * GB, files: 7400, verdict: 'clean', verdict_label: '可清理', app: 'Adobe Photoshop', reason: '大部分是媒体缓存和字体缓存', effect: '下次打开时重新生成缓存', confidence: 0.9, source: 'ai', expanded: false, mtime: now - 3 * day,
      score: 70, selected: false, basis: ['AI：可清理（把握 90%）', '属于仍在使用的程序「Adobe Photoshop 2025」：里面可能还有设置或许可证', '没有自动勾选：属于仍在使用的程序「Adobe Photoshop 2025」'] },
    { node_id: 14, path: 'C:\\Users\\demo\\AppData\\Local\\ms-playwright', size: 2.6 * GB, files: 3100, verdict: 'clean', verdict_label: '可清理', app: 'Playwright', reason: '自动化测试下载的浏览器内核，需要时可重新安装', effect: '运行测试前需执行 playwright install', confidence: 0.8, source: 'ai', expanded: false, mtime: now - 420 * day,
      score: 80, selected: true, basis: ['AI：可清理（把握 80%）', '自动勾选：AI 判断可清理（把握 80%），不属于仍在使用的程序，最近也没有改动，8 分达到勾选门槛（7 分）'] },
    { node_id: 10, path: 'C:\\Users\\demo\\AppData\\Local\\JetBrains\\IntelliJIdea2025.3', size: 7.1 * GB, files: 51000, verdict: 'review', verdict_label: '需要你确认', app: 'IntelliJ IDEA', reason: '含索引缓存和本地历史；若已不用这个版本可整体删除', effect: '重新打开会重建索引', confidence: 0.62, source: 'ai', expanded: false, caution: null, mtime: now - 90 * day,
      score: 50, selected: false, basis: ['AI：需要你确认（把握 62%）', '没有自动勾选：AI 也拿不准'] },
    { node_id: 17, path: 'C:\\Users\\demo\\AppData\\Roaming\\Tencent', size: 6.3 * GB, files: 9200, verdict: 'keep', verdict_label: '建议保留', app: 'QQ / 微信', reason: '聊天记录数据库与账号配置', effect: '', confidence: 0.9, source: 'cache', expanded: false, caution: '位于应用配置目录，可能包含应用设置或账号数据',
      score: null, selected: false, basis: ['AI：建议保留（把握 90%）'] },
    { node_id: 998, path: 'D:\\Temp', size: 2.4 * GB, files: 46073, verdict: 'clean', verdict_label: '可以清理', app: '临时文件夹',
      reason: '名字叫 Temp 的文件夹按惯例只放临时文件，程序或你自己用完就不再需要。看一眼里面没有要留的，就可以删除；正在被程序使用的文件会删不掉，跳过即可。',
      effect: '', confidence: null, source: 'knowledge', expanded: false,
      score: 60, selected: false, basis: ['盘序认得：临时文件夹，没有问 AI', '没有自动勾选：里面也可能有别人临时放的东西，请你看一眼再决定'] },
  ];

  // ---- 1.1: check-up plan, 我的文件, installed programs, sandbox
  const U = 'C:\\Users\\demo';
  const P = (o) => Object.assign({ group: 'review', count: 0, what: '', why: '', effect: '', action: 'recycle', source: 'heuristic',
    confidence: null, selected: false, paths: [], blocked: null, caution: null, status: 'pending', ai: null }, o);
  const planItems = [
    P({ id: 'rule:user_temp', group: 'safe', category: '垃圾文件', title: '用户临时文件', size: 2.31 * GB, logical_size: 510 * GB, count: 9120, action: 'delete', source: 'rule', selected: true,
      why: rules[0][3], locations: [U + '\\AppData\\Local\\Temp'] }),
    P({ id: 'rule:chrome', group: 'safe', category: '垃圾文件', title: 'Google Chrome', size: 1.46 * GB, action: 'delete', source: 'rule', selected: true, why: rules[8][3] }),
    P({ id: 'rule:crash_dumps', group: 'review', category: '垃圾文件', title: '崩溃转储文件', size: 640 * MB, action: 'delete', source: 'rule', selected: false, why: '程序崩溃时保存的内存快照，只在排查故障时有用。' }),
    P({ id: 'dir:unity', group: 'safe', category: '应用数据', title: 'Unity 编辑器', size: 6.2 * GB, source: 'ai', confidence: 0.86, selected: true,
      why: 'Unity 的资源导入与着色器缓存，打开项目时会自动重建', effect: '下次打开项目时重新导入，耗时较长', paths: [U + '\\AppData\\Local\\Unity'] }),
    P({ id: 'rule:edge', category: '垃圾文件', title: 'Microsoft Edge', size: 720 * MB, action: 'delete', source: 'rule', blocked: '请先关闭 msedge.exe', why: '盘序内置的清理规则。' }),
    P({ id: 'rule:npm', category: '垃圾文件', title: 'npm 缓存', size: 3.4 * GB, action: 'delete', source: 'rule', why: 'Node.js 包下载缓存。删除后再次安装依赖时会重新下载。' }),
    P({ id: 'dir:idea21', category: '应用数据', title: 'IntelliJIdea2021.1', size: 1.6 * GB, confidence: 0.6,
      why: '可能是旧版本留下的：3 年没有修改过。', effect: '如果还在用旧版本，它的设置和缓存会丢失。', paths: [U + '\\AppData\\Local\\JetBrains\\IntelliJIdea2021.1'] }),
    P({ id: 'dir:oldgame', category: '应用数据', title: 'OldGameStudio', size: 1.1 * GB, confidence: 0.5,
      why: '在「已安装的应用」里没有找到对应的程序，而且 2 年没有修改过。', effect: '如果程序其实还在（例如绿色版），它的设置、存档或缓存会丢失。',
      paths: [U + '\\AppData\\Local\\OldGameStudio'], caution: '位于本地应用数据目录，可能是程序正在使用的数据' }),
    P({ id: 'file:iso', category: '很久没动过的大文件', title: 'Ubuntu-24.04.1-desktop-amd64.iso', size: 5.9 * GB, count: 1, source: 'insight', confidence: 0.4, personal: true,
      advice: '这些大文件很久没有修改过。不需要的可以删除；珍贵的照片视频建议移到移动硬盘或网盘。', why: '1.9 年没有修改过，系统镜像可以随时重新下载', paths: [U + '\\Downloads\\Ubuntu-24.04.1-desktop-amd64.iso'],
      ai: { verdict: 'delete', verdict_label: '可以删除', what: 'Ubuntu 安装镜像', reason: '可以从官网重新下载' } }),
    P({ id: 'file:wechat', category: '已安装程序的安装包', title: 'WeChatSetup_3.9.12.17.exe', size: 186 * MB, count: 1, source: 'insight', confidence: 0.85, personal: true,
      why: '已安装：微信', paths: [U + '\\Downloads\\WeChatSetup_3.9.12.17.exe'] }),
    P({ id: 'file:vscode', category: '已安装程序的安装包', title: 'VSCodeUserSetup-x64-1.95.3.exe', size: 98 * MB, count: 1, source: 'insight', confidence: 0.85, personal: true,
      why: '已安装：Microsoft Visual Studio Code (User)', paths: [U + '\\Downloads\\VSCodeUserSetup-x64-1.95.3.exe'] }),
    P({ id: 'file:crdl', category: '没有下载完的文件', title: '电影.mkv.crdownload', size: 702 * MB, count: 1, source: 'insight', confidence: 0.9, personal: true,
      why: '30 天前中断', paths: [U + '\\Downloads\\电影.mkv.crdownload'] }),
    P({ id: 'file:other', category: '没有下载完的文件', title: '动画片合集.mp4.crdownload', size: 880 * MB, count: 1, source: 'insight', confidence: 0.9, personal: true,
      account: '家人', why: '75 天前中断', paths: ['C:\\Users\\家人\\Downloads\\动画片合集.mp4.crdownload'] }),
    P({ id: 'file:thesis', category: '同一文件的多个版本', title: '毕业论文_最终版 - 副本.docx', size: 1.7 * MB, count: 1, source: 'insight', confidence: 0.85, personal: true,
      why: '和「毕业论文_最终版.docx」内容完全相同', paths: [U + '\\Documents\\毕业论文_最终版 - 副本.docx'] }),
    P({ id: 'dup:1', category: '重复文件', title: '截图 2026-03-01 101530.png 等 3 份', size: 3 * MB, count: 1, source: 'dup', confidence: 0.9, personal: true,
      why: '保留「Desktop」里的那份，其余 1 份移到回收站', keep: U + '\\Desktop\\截图 2026-03-01 101530.png',
      paths: [U + '\\Pictures\\截图 2026-03-01 101530.png'], dup_size: 3 * MB, content_id: 'b3c2da736bb6d79c3660e38c413af8587082b036',
      dup_files: [{ path: U + '\\Desktop\\截图 2026-03-01 101530.png', mtime: now - 40 * day }, { path: U + '\\Pictures\\截图 2026-03-01 101530.png', mtime: now - 30 * day },
        { path: U + '\\Downloads\\截图 2026-03-01 101530 (1).png', mtime: now - 20 * day }] }),
    P({ id: 'startup:qv', category: '开机启动', title: '快看图大师 资讯助手', action: 'disable', source: 'ai', confidence: 0.7, what: '看图软件附带的资讯弹窗程序',
      why: 'AI 建议禁用：开机弹出广告和资讯，禁用不影响看图' }),
    P({ id: 'app:a4', kind: 'app', app_id: 'a4', category: '可以卸载的程序', title: '快看图大师', size: 780 * MB, action: 'uninstall', source: 'ai',
      what: '看图软件，附带资讯弹窗', why: 'AI 建议卸载：常驻弹出广告资讯，可换用系统自带的照片应用', location: 'C:\\Program Files\\快看图大师',
      effect: '它的设置、存档或登录信息可能随卸载一起删除，或留在应用数据里。' }),
    P({ id: 'app:a5', kind: 'app', app_id: 'a5', category: '可以卸载的程序', title: 'Hollow Knight', size: 9.1 * GB, action: 'uninstall', source: 'heuristic',
      why: '1 年没有运行过，占用 9.1 GB', location: 'C:\\Program Files\\Hollow Knight' }),
    P({ id: 'service:AdobeARMservice', kind: 'service', service_name: 'AdobeARMservice', category: '服务', title: 'Adobe Acrobat Update Service',
      action: 'service', source: 'ai', what: 'Adobe 自动更新服务', why: 'AI 建议开机时不再自动运行：设为手动后仍可在应用内更新',
      effect: '这次不会停止正在运行的服务，下次开机起不再自动启动。', location: 'C:\\Program Files\\AdobeARMservice\\service.exe' }),
    P({ id: 'info:hiber', group: 'info', category: '说明', title: '休眠文件', size: 12.7 * GB, action: 'none', source: 'knowledge', location: 'C:\\hiberfil.sys',
      advice: '用于休眠和快速启动。不需要这两项时，可用管理员命令 powercfg /h off 关闭，文件会自动消失。', why: '体积较大，但不能直接删除。',
      actions: [{ kind: 'hibernate', label: '关闭休眠，删除这个文件' }] }),
    P({ id: 'info:docker', group: 'info', category: '说明', title: 'Docker Desktop 数据', size: 28.4 * GB, action: 'none', source: 'knowledge', location: U + '\\AppData\\Local\\Docker',
      advice: '镜像和容器存放在虚拟磁盘里。先用 docker system prune 清理，再在 Docker 设置中压缩磁盘。', why: '体积较大，但不能直接删除。',
      actions: [{ kind: 'copy', arg: 'docker system prune', label: '复制清理命令' }, { kind: 'reveal', label: '打开文件夹' }] }),
  ];
  const SCORES = { 'rule:user_temp': 95, 'rule:chrome': 75, 'rule:crash_dumps': 45, 'dir:unity': 70, 'rule:edge': 75, 'rule:npm': 70,
    'dir:idea21': 60, 'dir:oldgame': 30, 'file:iso': 30, 'file:wechat': 85, 'file:vscode': 85, 'file:crdl': 90, 'file:other': 90, 'file:thesis': 85,
    'dup:1': 85, 'startup:qv': 60, 'app:a4': 60, 'app:a5': 40, 'service:AdobeARMservice': 60 };
  const HOLD = { 'rule:crash_dumps': '崩溃快照可能是排查故障的唯一记录', 'dir:oldgame': '找不到对应的程序，但不确定是不是绿色版', 'startup:qv': '开机启动项由你决定',
    'app:a4': '卸载要运行它自己的卸载程序，请你逐个确认', 'app:a5': '卸载要运行它自己的卸载程序，请你逐个确认',
    'service:AdobeARMservice': '服务由你决定：改为手动会改变程序的行为' };
  for (const it of planItems) {
    if (it.action === 'none') { it.score = null; it.basis = []; continue; }
    it.score = SCORES[it.id] || 50;
    it.kind = it.kind || (it.id.startsWith('rule:') ? 'rule' : it.id.startsWith('dup:') ? 'dup' : it.id.startsWith('startup:') ? 'startup' : 'paths');
    if (it.kind === 'rule') it.rule = it.id.slice(5);
    it.eligible = !it.personal && !HOLD[it.id];
    it.hold_reason = it.personal ? '你的个人文件只由你决定' : HOLD[it.id] || null;
    it.auto_reason = it.source === 'rule' ? (it.score >= 90 ? '默认开启的内置规则' : '可以重建的缓存') : it.source === 'ai' ? 'AI 判断可以清理' : '盘序的判断';
  }
  // the same rule as checkup.PlanBuilder: eligible, not blocked, and at least the threshold
  const decide = (items, t) => {
    for (const it of items) {
      if (it.action === 'none') continue;
      const pts = PX.points(it.score);
      it.selected = it.eligible && !it.blocked && pts >= t;
      it.group = it.selected ? 'safe' : 'review';
      const note = it.blocked ? '没有勾选：' + it.blocked
        : it.selected ? `自动勾选：${it.auto_reason}，${pts} 分达到勾选门槛（${t} 分）`
        : it.hold_reason ? '没有自动勾选：' + it.hold_reason : `没有自动勾选：${pts} 分，低于勾选门槛（${t} 分）`;
      it.basis = [it.source === 'ai' ? `AI：可清理（把握 ${Math.round((it.confidence || 0) * 100)}%）` : it.why, note];
    }
    return items;
  };
  const planGroups = [{ id: 'safe', name: '放心清理' }, { id: 'review', name: '建议你看看' }, { id: 'info', name: '仅供了解' }];
  let plan = null;
  let duplicateResult = null;
  const lastScan = location.hash.includes('saved-scan');
  const dupCache = { entries: lastScan ? 192 : 0, bytes: lastScan ? 21048 : 0, remember: lastScan,
    resume: lastScan ? { id: 'demo-resume', roots: ['C:\\', 'D:\\', 'E:\\'], min_size: MB, pending: 1238, cross_drives: true, saved: now - day } : null };
  let scanSerial = 0;
  const sampleSize = (path) => {
    const group = duplicateResult?.groups.find((g) => g.files.some((f) => f.path === path));
    if (group) return PX.copySize(group.files.find((f) => f.path === path), group.size);
    return nodes.find((n) => n.path === path)?.size ?? largeFiles.find((f) => f.path === path)?.size ?? 1.5 * GB;
  };
  const sampleTotal = (paths) => paths.reduce((sum, path) => sum + sampleSize(path), 0);
  const basicDuplicates = () => ({ groups: [
      { id: 0, content_id: 'sample-0', size: 1.4 * GB, wasted: 1.4 * GB, files: [{ path: 'C:\\Users\\demo\\Downloads\\项目资料-final.zip', mtime: now - 200 * day }, { path: 'C:\\Users\\demo\\Documents\\归档\\项目资料-final (1).zip', mtime: now - 20 * day }] },
      { id: 1, content_id: 'sample-1', size: 320 * MB, wasted: 640 * MB, files: [{ path: 'C:\\Users\\demo\\Videos\\旅行\\IMG_2041.MOV', mtime: now - 400 * day }, { path: 'C:\\Users\\demo\\Pictures\\手机备份\\IMG_2041.MOV', mtime: now - 300 * day }, { path: 'C:\\Users\\demo\\Desktop\\IMG_2041.MOV', mtime: now - 3 * day }] },
      { id: 2, content_id: 'sample-2', size: 46 * MB, wasted: 46 * MB, files: [{ path: 'C:\\Users\\demo\\Downloads\\WeChatSetup.exe', mtime: now - 90 * day }, { path: 'C:\\Users\\demo\\Downloads\\WeChatSetup (2).exe', mtime: now - 30 * day }] },
      // the same font in two projects (each loads its own) and a sound kept in a project plus a loose copy
      { id: 3, content_id: 'sample-3', size: 9 * MB, wasted: 9 * MB, files: [
        { path: 'E:\\工程\\萍萍瑜伽故事\\代码工程\\lib\\fonts\\NotoSerifJP-600.woff', mtime: now - 60 * day, place: 'project', place_root: 'E:\\工程\\萍萍瑜伽故事\\代码工程',
          refs: { found: ['src\\styles\\fonts.css'], count: 1, searched: 214, complete: true } },
        { path: 'E:\\工程\\动画短片\\代码工程\\lib\\fonts\\NotoSerifJP-600.woff', mtime: now - 40 * day, place: 'project', place_root: 'E:\\工程\\动画短片\\代码工程',
          ref_key: 'demo-ref', refs: { found: [], count: 0, searched: 96, complete: false, issues: ['timeout'] } }] },
      { id: 4, content_id: 'sample-4', size: 8 * MB, wasted: 8 * MB, files: [
        { path: 'E:\\工程\\动画短片\\代码工程\\public\\long_score.wav', mtime: now - 50 * day, place: 'project', place_root: 'E:\\工程\\动画短片\\代码工程',
          ref_key: 'demo-ref', refs: { found: [], count: 0, searched: 96, complete: false, issues: ['timeout'] } },
        { path: 'C:\\Users\\demo\\Downloads\\long_score.wav', mtime: now - 70 * day }] },
      { id: 5, content_id: 'sample-5', size: 16 * MB, wasted: 16 * MB, files: [
        { path: 'D:\\工作资料\\笔记\\library.sqlite', mtime: now - day,
          manual_reason: '可能是数据库或配套文件。请保留整套数据，先在所属应用中确认用途和备份。' },
        { path: 'D:\\工作资料\\笔记\\library.sqlite.backup', mtime: now - 4 * day,
          manual_reason: '可能是恢复用的备份。即使与当前文件相同，也请先确认是否还需要回退。' }] },
    ], read_examples: [
      { stage: 'directory', reason: 'denied', path: 'C:\\示例软件\\受保护目录' },
      { stage: 'identity', reason: 'mtime', path: 'D:\\演示资料\\编辑中的文件.db' },
      { stage: 'sample', reason: 'missing', path: 'E:\\临时导出\\预览.tmp' },
    ], stats: { files: 18233, groups: 6, wasted: Math.round(1.4 * GB + 719 * MB), seconds: 18, roots: ['C:\\', 'D:\\', 'E:\\'], min_size: MB,
      managed_build_counts: { unity: 2, cargo: 3, external_cargo: 1, venv: 4, node: 13 },
      scan_id: String(++scanSerial), hash_limit: 16 * GB, deferred_files: 1238, truncated: true, continuation_id: 'demo',
      candidates: 1879, checked_files: 640, read_upper_bytes: 34 * GB,
      deferred_managed_files: 734, deferred_managed_bytes: 28 * GB, split_managed: true, candidate_errors: 1, read_errors: 3,
      read_issue_counts: { 'directory:denied': 1, 'identity:mtime': 1, 'sample:missing': 1 },
      deferred_scopes: [{ roots: ['D:\\相册\\旅行', 'E:\\照片备份\\旅行'], files: 368 },
        { roots: ['D:\\资料\\课程'], files: 102 }, { roots: ['E:\\工程\\产品演示'], files: 34 }],
      references_complete: false, reference_completed: 1, reference_locations: 2 } });

  function updateDupCache(stats) {
    const count = stats.checked_files * 2;
    Object.assign(dupCache, {
      entries: count,
      bytes: dupCache.remember ? 420 + count * 53 : 0,
      resume: dupCache.remember && stats.deferred_files ? { id: 'demo-' + stats.scan_id,
        roots: stats.roots, min_size: stats.min_size, pending: stats.deferred_files,
        cross_drives: stats.cross_drives !== false, split_managed: stats.split_managed, saved: now } : null,
    });
  }

  function exampleDuplicates() {
    const result = basicDuplicates();
    const pairs = location.hash.includes('manyrefs') ? 90 : location.hash.includes('refgaps') ? 4 : 0;
    for (let n = 0; n < pairs; n++) {
      const files = [2 * n, 2 * n + 1].map((index) => {
        const root = `D:\\示例工程\\工作区-${index + 1}`;
        const issues = [['excluded', 'large'], ['link'], ['excluded'], ['large'], ['oversized'], ['project_config'], ['too_large'], ['encoding']][index] || ['budget'];
        return { path: root + '\\assets\\' + (index === 3 ? '同图异名.png' : 'cover.png'), place: 'project', place_root: root, mtime: now - day * 60,
          ref_key: 'demo-workspace-' + index,
          ref_boundary: index === 8 ? 'outside_scope' : index === 9 ? 'other_account' : undefined,
          refs: { found: index === 2 ? ['Scenes\\Main.unity', 'src\\' + 'very-long-file-name-'.repeat(4) + '.css'] : [],
            count: index === 2 ? 2 : 0, kinds: index === 2 ? ['unity', 'path'] : [], searched: 12, complete: false, issues, inventory: 'sample',
            exclusions: index === 0 ? ['excluded_path'] : index === 2 ? ['dot_path', 'managed_path'] : [] } };
      });
      result.groups.push({ id: 100 + n, content_id: 'demo-art-' + n, size: 2 * MB, wasted: 2 * MB, files });
    }
    if (location.hash.includes('batch')) {
      const copies = [
        { path: 'D:\\相册\\原件\\晨光.png', mtime: now - day * 8, ai: { verdict: 'keep', reason: '可能是原件' } },
        { path: 'D:\\资料\\副本\\晨光.png', mtime: now - day, ai: { verdict: 'delete', reason: '另一份在原件目录' } },
        { path: 'D:\\工程\\展览素材\\assets\\晨光.png', place: 'project', mtime: now - day * 2 },
      ];
      const repeated = Array.from({ length: 9 }, (_, i) => ({
        path: `D:\\资料\\历次导出\\第${i + 1}次\\月报.pdf`, mtime: now - 4 * day,
      }));
      for (const files of [copies, repeated]) {
        const size = 22 * MB, wasted = size * (files.length - 1);
        result.groups.push({ id: result.groups.length + 300, size, wasted, files });
        result.stats.groups++;
        result.stats.wasted += wasted;
        for (const key of ['files', 'checked_files', 'candidates']) result.stats[key] += files.length;
      }
    }
    // Optional stress fixture exercises paging, repeated extensions and lazy decodes.
    const photos = location.hash.includes('manyphotos') ? 6000 : 2;
    for (let i = 0; i < photos + 2; i++) {
      const name = i === 1 ? '展览清单.md' : i === 2 ? '图册原稿.zip' : '海边旅行-' + String(i + 1).padStart(4, '0') + '.png';
      const size = Math.round((i % 11 === 0 ? 12.8 : 2.3 + (i % 5) / 8) * MB);
      result.groups.push({ id: i + 1000, content_id: 'gallery-' + i, size, wasted: size,
        files: [{ path: 'D:\\相册\\旅行\\' + name, mtime: now - 82 * day },
          { path: 'D:\\资料\\整理\\' + name, mtime: now - 3 * day }] });
      result.stats.groups++;
      result.stats.wasted += size;
    }
    result.stats.groups += pairs;
    result.stats.wasted += 2 * MB * pairs;
    result.stats.reference_locations += 2 * pairs;
    result.stats.reference_finished_with_gaps = Math.min(8, 2 * pairs);
    result.stats.reference_cut_short = 1 + 2 * pairs - result.stats.reference_finished_with_gaps;
    result.stats.reference_shared = pairs * 5;
    if (pairs) result.stats.reference_protected = 1;
    const extraFiles = 2 * (photos + 2 + pairs);
    result.stats.files += extraFiles;
    result.stats.checked_files += extraFiles;
    result.stats.candidates += extraFiles;
    if (photos > 100) {
      // Show an incremental pass so the many-photo fixture also fits the first-pass read limit.
      result.stats.reused_digests = photos * 4;
      result.stats.saved_reads = result.groups.slice(-photos - 2).reduce((bytes, g) => bytes + 2 * g.size, 0);
    }
    for (const group of result.groups) {
      group.size = Math.round(group.size);
      group.content_id = ('e2b0f940b88603c4605733c25ced26590' + group.id.toString(16).padStart(7, '0')).slice(-40);
    }
    updateDupCache(result.stats);
    return result;
  }

  let startupAI = {};
  const summarize = () => Object.fromEntries(planGroups.map(({ id }) => {
    const rows = plan.items.filter((i) => i.group === id);
    const sel = rows.filter((i) => i.selected && i.status === 'pending');
    return [id, { count: rows.length, size: rows.reduce((s, i) => s + (i.size || 0), 0), selected: sel.length, selected_size: sel.reduce((s, i) => s + (i.size || 0), 0) }];
  }));
  const stages = [['junk', '扫描垃圾文件'], ['space', '分析本机磁盘空间'], ['insights', '整理我的文件'], ['dups', '查找重复文件'], ['apps', '检查应用与服务'], ['ai', 'AI 复核'], ['plan', '生成清理方案']]
    .map(([id, label]) => ({ id, label }));

  const F = (path, size, age, note, remove, extra) => Object.assign({ path, name: path.split('\\').pop(), size, mtime: now - age * day, note, remove,
    category: 'other', ai: null, blocked: null }, extra || {});
  const findings = [
    { id: 'incomplete', kind: 'incomplete_download', kind_label: '没有下载完的文件', advice: '浏览器或下载工具中断后留下的半成品，无法直接打开。确认不再继续下载后可以删除。',
      title: '2 个没有下载完的文件', reason: '扩展名表明下载没有完成，而且已经超过 3 天没有继续。', confidence: 0.9,
      files: [F(U + '\\Downloads\\电影.mkv.crdownload', 702 * MB, 30, '30 天前中断', true, { logical_size: 20 * GB }), F(U + '\\Downloads\\年度报告.pdf.part', 12 * MB, 45, '45 天前中断', true),
        F('C:\\Users\\家人\\Downloads\\动画片合集.mp4.crdownload', 880 * MB, 75, '75 天前中断', true, { account: '家人' })] },
    { id: 'installers', kind: 'installer_installed', kind_label: '已安装程序的安装包', advice: '程序已经装好，安装包一般用不到了。需要重装时可以去官网下载最新版。',
      title: '3 个已安装程序的安装包', reason: '安装包对应的程序在「已安装的应用」中能找到。', confidence: 0.85,
      files: [F(U + '\\Downloads\\WeChatSetup_3.9.12.17.exe', 186 * MB, 200, '已安装：微信', true, { ai: { verdict: 'delete', verdict_label: '可以删除', what: '微信安装包', reason: '微信已安装，安装包不再需要' } }),
        F(U + '\\Downloads\\FooSoft_Setup_2.3.0.msi', 141 * MB, 180, '已安装：FooSoft 设计工具 2.3', true),
        F(U + '\\Downloads\\QuickView_Setup_v5.2.exe', 61 * MB, 410, '已安装：快看图大师', true)] },
    { id: 'ver-thesis', kind: 'name_versions', kind_label: '同一文件的多个版本', advice: '名字相近、像是同一份文件的不同版本或副本。通常只需要保留最新、最完整的一份。',
      title: '「毕业论文_最终版 - 副本」等 5 个版本', reason: '5 个文件名字相近，像是「毕业论文」的不同版本，其中 2 个与另一份内容完全相同。', confidence: 0.85,
      files: [F(U + '\\Documents\\毕业论文_最终版 - 副本.docx', 1.7 * MB, 860, '最新的一份（修改时间最晚）', false, { ai: { verdict: 'keep', verdict_label: '建议保留', what: '论文定稿', reason: '最终版，建议保留并备份' } }),
        F(U + '\\Documents\\毕业论文_最终版.docx', 1.7 * MB, 860, '与其他副本内容相同，保留这一份', false),
        F(U + '\\Documents\\毕业论文_修改版.docx', 1.5 * MB, 870, '较旧的版本', false),
        F(U + '\\Documents\\毕业论文(1).docx', 1.4 * MB, 899, '和「毕业论文.docx」内容完全相同', true),
        F(U + '\\Documents\\毕业论文.docx', 1.4 * MB, 900, '较旧的版本', false)] },
    { id: 'stale', kind: 'stale_large', kind_label: '很久没动过的大文件', advice: '这些大文件很久没有修改过。不需要的可以删除；珍贵的照片视频建议移到移动硬盘或网盘。',
      title: '2 个很久没动过的大文件', reason: '大于 100 MB，且超过 365 天没有修改。', confidence: 0.4,
      files: [F(U + '\\Downloads\\Ubuntu-24.04.1-desktop-amd64.iso', 5.9 * GB, 700, '1.9 年没有修改过，系统镜像可以随时重新下载', false),
        F(U + '\\Videos\\2019 家庭聚会.mp4', 2.4 * GB, 2400, '6.6 年没有修改过，如果是珍贵的视频可以移到移动硬盘', false, { category: 'video' })] },
    { id: 'ver-resume', kind: 'name_versions', kind_label: '同一文件的多个版本', advice: '名字相近、像是同一份文件的不同版本或副本。通常只需要保留最新、最完整的一份。',
      title: '「简历_2025」等 2 个版本', reason: '2 个文件名字只差日期：可能是「简历」的不同版本，也可能是不同时期各自的文件，看过内容再决定。', confidence: 0.45,
      files: [F(U + '\\Documents\\简历_2025.docx', 0.3 * MB, 330, '最新的一份（名字里的日期最晚）', false), F(U + '\\Documents\\简历_2024.docx', 0.3 * MB, 700, '日期较早的一份', false)] },
    { id: 'downloads', kind: 'old_downloads', kind_label: '下载文件夹里的旧文件', advice: '下载文件夹常被当作临时中转站，这些文件放了很久。看看哪些还需要，需要的移到合适的文件夹。',
      title: '下载文件夹里 9 个放了很久的文件', reason: '在下载文件夹里超过 180 天。', confidence: 0.3,
      files: ['会议录像 2024-03.mp4', '培训材料.zip', '产品手册 v2.pdf', '样片素材.mov', '报价单 2023.xlsx', '字体包.7z', '壁纸合集.rar', '驱动备份.zip', '读书笔记.epub']
        .map((name, i) => F(U + '\\Downloads\\' + name, (900 - i * 95) * MB, 200 + i * 37, `${200 + i * 37} 天前下载`, false)) },
    { id: 'empty', kind: 'empty_folders', kind_label: '空文件夹', advice: '这些文件夹里什么都没有，删除不会丢失任何内容。', title: '2 个空文件夹',
      reason: '里面没有任何文件（包括子文件夹）。', confidence: 0.95,
      files: [F(U + '\\Desktop\\新建文件夹', 0, 0, '空文件夹', true, { mtime: 0, category: 'folder' }), F(U + '\\Desktop\\新建文件夹 (2)', 0, 0, '空文件夹', true, { mtime: 0, category: 'folder' })] },
  ].map((f) => Object.assign(f, { count: f.files.length, size: f.files.reduce((s, x) => s + x.size, 0),
    logical_size: f.files.reduce((s, x) => s + (x.logical_size === undefined ? x.size : x.logical_size), 0) }));
  const KIND_SCORE = { incomplete_download: 90, installer_installed: 85, name_versions: 35, stale_large: 30, old_downloads: 25, empty_folders: 30 };
  for (const f of findings) {
    for (const x of f.files) {
      x.score = f.kind === 'name_versions' ? (x.note.startsWith('最新') || x.note.startsWith('与其他') ? 5 : x.remove ? 85 : 35) : KIND_SCORE[f.kind];
      // like insights.with_ai: an older version that differs is raised only by a model that saw its content
      const nameOnly = ['name_versions', 'stale_large', 'old_downloads', 'archive_extracted'].includes(f.kind) && !x.remove && !(x.ai && x.ai.with_content);
      if (x.ai && x.ai.verdict === 'delete' && !nameOnly) x.score = Math.max(x.score, Math.min(75, x.score + (x.ai.with_content ? 20 : 10)));
      if (x.ai && x.ai.verdict === 'keep') x.score = Math.min(x.score, 15);
    }
  }
  let insights = null;
  const personalRoots = [U + '\\Desktop', U + '\\Documents', U + '\\Downloads', U + '\\Pictures', U + '\\Videos', U + '\\Music',
    'D:\\资料', U, 'C:\\Users\\Public', 'C:\\资料', 'D:\\', 'E:\\'];
  function personalResult(roots, cloudSkipped = 0, withAccounts = settings.insights.other_accounts) {
    const chosen = Array.isArray(roots) ? roots : withAccounts ? [...personalRoots.slice(0, 9), 'C:\\Users\\家人', ...personalRoots.slice(9)] : personalRoots;
    const inScope = (path) => chosen.some((folder) => path.toLowerCase() === folder.toLowerCase()
      || path.toLowerCase().startsWith(folder.replace(/\\$/, '').toLowerCase() + '\\'));
    const rows = Array.isArray(roots) ? findings.map((finding) => {
      const files = finding.files.filter((file) => inScope(file.path));
      return { ...finding, files, count: files.length, size: files.reduce((sum, file) => sum + file.size, 0),
        logical_size: files.reduce((sum, file) => sum + (file.logical_size === undefined ? file.size : file.logical_size), 0) };
    }).filter((finding) => finding.files.length) : findings.map((finding) => {
      // other accounts' files only when asked for
      const files = finding.files.filter((file) => withAccounts || !file.account);
      return { ...finding, files, count: files.length, size: files.reduce((sum, file) => sum + file.size, 0) };
    });
    return { findings: rows, stats: { accounts: withAccounts && !Array.isArray(roots) ? ['家人'] : [], accounts_denied: [], files: Array.isArray(roots) ? 120 : 18233, dirs: Array.isArray(roots) ? 18 : 3061,
      bytes: rows.reduce((sum, finding) => sum + finding.size, 0), cloud_skipped: cloudSkipped,
      seconds: 3, roots: chosen, truncated: false, limit: 400000 }, roots: chosen, time: now };
  }
  let freedNow = 0;  // what the mock cleanup deleted: the system drive's free space grows by it

  const A = (id, name, publisher, version, kind, size, installed, used, extra) => Object.assign({ id, name, publisher, version, kind,
    kind_label: { app: '应用', runtime: '运行库', driver: '驱动', game: '游戏' }[kind], size, size_source: size ? 'estimated' : '', installed: now - installed * day,
    last_used: used === null ? null : now - used * day, usage_known: true, location: 'C:\\Program Files\\' + name, location_exists: true, can_uninstall: true,
    msi: false, needs_admin: true, scope: '所有用户', registry_key: id }, extra || {});
  let apps = [
    A('a1', 'Google Chrome', 'Google LLC', '130.0.6723.92', 'app', 640 * MB, 300, 0.2),
    A('a2', '微信', '腾讯科技(深圳)有限公司', '3.9.12.17', 'app', 520 * MB, 240, 1),
    A('a3', 'FooSoft 设计工具 2.3', 'FooSoft Inc.', '2.3.0', 'app', null, 180, 5),
    A('a4', '快看图大师', 'Fastview Network Technology Co., Ltd.', '5.2.0.1180', 'app', 140 * MB, 410, 400),
    A('a5', 'Hollow Knight', 'Team Cherry', '', 'game', 9.1 * GB, 420, 420),
    A('a6', 'Microsoft Visual C++ 2015-2022 Redistributable (x64)', 'Microsoft Corporation', '14.40.33810.0', 'runtime', 25 * MB, 300, null, { location_exists: false, location: '' }),
    A('a7', 'NVIDIA 图形驱动程序 566.36', 'NVIDIA Corporation', '566.36', 'driver', 1.2 * GB, 50, null),
  ];
  const A0 = apps.slice();
  const uninstalledAt = {};
  const KB = 1024;
  const sandbox = location.hash.includes('sandbox')
    ? { root: 'C:\\Users\\demo\\AppData\\Local\\PanXu\\sandbox', recycle_count: 2, recycle_size: 1.4 * GB } : null;
  const recycled = [
    { id: 'A1B2', original: U + '\\Downloads\\WeChatSetup.exe', name: 'WeChatSetup.exe', size: 182 * MB, time: now - 600 },
    { id: 'C3D4', original: U + '\\AppData\\Local\\OldGameStudio', name: 'OldGameStudio', size: 1.1 * GB, time: now - 300 },
  ];

  const shortcuts = new Set(location.hash.includes('links') ? ['desktop', 'start_menu', 'start_menu-alt'] : []);
  let mockUpdate = location.hash.includes('update')
    ? { state: 'available', current_version: '2.15.0', latest_version: '2.16.0', has_update: true, ignored: false,
      checked_at: now, release_url: 'https://github.com/heroliss/panxu/releases/tag/v2.16.0',
      published_at: '2026-12-31',
      packages: [{ kind: 'setup', name: 'PanXu-2.16.0-setup-x64.exe', size_label: '19.1 MB', size: 20000000, sha256: '1'.repeat(64) },
        { kind: 'portable', name: 'PanXu-2.16.0-win-x64.zip', size_label: '15.5 MB', size: 16254835, sha256: '2'.repeat(64) }],
      notes: ['贴边条和任务栏数字可自由切换', '关闭窗口默认收起到托盘', 'AI 解读跟随当前图表'], message: '发现新版本 v2.16.0' }
    : { state: 'up_to_date', current_version: '2.16.0', latest_version: '2.16.0', has_update: false, ignored: false,
      checked_at: now, release_url: 'https://github.com/heroliss/panxu/releases/latest',
      packages: [], published_at: '', notes: [],
      message: '当前已是最新版本 v2.16.0' };

  const portableUpdate = !location.hash.includes('setup');
  let preparingAt = 0, failRestart = location.hash.includes('setup-admin-retry');
  let cached = location.hash.includes('recent-check');
  function demoUpdate() {
    const pref = settings[portableUpdate ? 'portable_update_mode' : 'update_mode'];
    const mode = pref === 'default' ? (portableUpdate ? 'notify' : 'auto') : pref;
    const elapsed = (Date.now() - preparingAt) / 1000;
    const phase = preparingAt ? elapsed < 6 ? 'preparing' : 'ready'
      : !mockUpdate.has_update || mockUpdate.ignored || mode !== 'auto' ? 'idle'
      : ['preparing', 'metered', 'blocked'].find(x => location.hash.includes(x)) || 'ready';
    const message = ({ preparing: '正在下载新版', metered: '当前网络按流量计费，已暂停下载',
      blocked: '程序目录中有新增、缺少或改动过的文件，已保留原目录。请核对后手动更新',
      ready: location.hash.includes('admin') ? '更新已校验。下次普通启动时切换版本' : '更新已校验。完全退出盘序后更新，下次打开即生效' })[phase] || '';
    return { ...mockUpdate, source: 'cloud', check_id: cached ? 0 : 1, automatic: { mode, supported: !sandbox, portable: portableUpdate, phase, message,
      once: !!preparingAt, admin: location.hash.includes('admin'),
      version: mockUpdate.latest_version, next_check: mode === 'manual' ? null : now + (cached ? 300 : 43200),
      received: preparingAt ? Math.min(20000000, Math.round(elapsed * 20000000 / 6)) : 11754620, total: 20000000 } };
  }
  // No live paths in the preview. Use real folder node IDs for navigation.
  let compareCount = location.hash.includes('first-space') ? 1 : 7, keepSpace = false;
  function sampleSeries() {
    return Array.from({ length: compareCount }, (_, i) => {
      const behind = compareCount - i - 1;
      const diff = [0, 3.5, 5.25, 3, 10, 9.5, 15][behind] ?? 15;
      return { id: 'scope-' + i, at: now - (behind ? behind * day + 9200 : 0),
        size: tree.size - diff * GB, files: 1203344 - behind * 130, free: (75 + diff * .8) * GB, gaps: 3, limited: true };
    });
  }
  function sampleHistory() {
    const all = sampleSeries(), current = all.at(-1);
    return { allow_disk: true, remember: keepSpace, frames: all.length, stored: keepSpace ? all.length : 0,
      bytes: keepSpace ? 190200 : 0, days: 30, per_scope: 12, total: 48, max_bytes: 6 * MB, max_nodes: 3072, skipped: 0,
      scopes: current ? [{ ...current, root: tree.path, fixed: true, saved: keepSpace, prior: all.length - 1,
        delta: all.length > 1 ? current.size - all.at(-2).size : null }] : [] };
  }
  // Browser-only performance fixtures. The real, isolated desktop demo lives in sandbox.py.
  const desktop = [[1104, '创作工作台.exe', 2360, 10, 'foreground'], [2096, '示例浏览器.exe', 1480, 0, ''],
    [3312, '渲染助手.exe', 910, 15, 'busy'], [4008, '素材查看器.exe', 442, 0, ''],
    [5712, 'PanXu.exe', 196, 0.2, 'panxu'], [6232, '系统桌面.exe', 138, 0, 'system']]
    .map(([pid, name, mb, cpu, reason]) => ({ token: 'demo' + pid, name, pid, working: mb * MB, private: (mb + 312) * MB,
      role: ({ 1104: '创作与渲染', 2096: '浏览器', 3312: '创作与渲染', 4008: '媒体与查看器',
        5712: '盘序及界面', 6232: '受保护的进程' })[pid],
      cpu, protected: ['panxu', 'system'].includes(reason), allowed: false, grant: '', reason, idle: 220, status: '' }));
  let trimResult = null, resourceRevision = 0;
  let inspecting = null, ticketSeq = 0;
  const closing = new Map();
  function taskDetail({ token }) {
    const row = desktop.find(r => r.token === token);
    if (!row) throw Error('演练应用已退出');
    const browser = row.pid === 2096;
    const protectedApp = ['system', 'panxu', 'foreground'].includes(row.reason);
    const elapsed = closing.has(token) ? Date.now() - closing.get(token) : -1;
    const wait = elapsed < 0 ? 0 : Math.max(0, Math.ceil((8000 - elapsed) / 1000));
    const action = protectedApp || wait ? '' : elapsed < 0 || elapsed >= 120000 ? 'close' : 'force';
    const role = protectedApp ? '受保护的应用' : browser ? '浏览器' : row.pid === 3312 ? '创作与渲染' : '媒体与查看器';
    const detail = { ...row, ticket: String(++ticketSeq), action, wait, role, age: 1, path: 'C:\\Demo\\' + row.name,
      description: browser ? '显示网页。多个标签页、扩展和视频常由独立进程处理。' : '这是演练中的虚构示例，所有操作仅在预览中模拟。',
      effect: protectedApp ? '请先在应用中确认工作状态。' : browser ? '先保存表单和下载，关闭不用的标签页。关闭主窗口可能同时关掉多个页面。' : '先检查是否正在导出、播放或保存文件。',
      note: protectedApp ? '演练中的前台或受保护应用，请保留。' : wait ? '已请求正常关闭。请先检查应用内的提示。'
        : action === 'force' ? '原窗口仍在，不能据此认定它卡死了。' : '先保存工作。演练不会关闭真实应用。',
      signals: [row.reason === 'busy' ? '仍有后台活动，请先检查任务队列。' : '不要仅凭内存读数决定是否关闭。'],
      started: now - 3900, windows: 1, threads: 17, handles: 222, company: 'Liss · 虚构示例', product: '盘序演练应用',
      minimized: !protectedApp, status: protectedApp ? '请保留' : elapsed >= 0 ? '已请求关闭，暂停整理'
        : row.status || (row.reason === 'busy' ? '仍有后台活动' : '符合空闲条件'),
      span: 60, delta: MB * 3, io_rate: row.reason === 'busy' ? 520 * KB : 0,
      children: browser ? [{ name: '网页渲染.exe', pid: 9712, working: 251 * MB }] : [], omitted: 0,
      about: { '本地推测类别': role, '主进程 CPU': row.cpu + '%', '工作集': Math.round(row.working / MB) + ' MiB' } };
    inspecting = detail;
    return detail;
  }
  function checkTask({ token, ticket }) {
    if (!inspecting || inspecting.token !== token || inspecting.ticket !== ticket) throw Error('请刷新演练读数');
    return inspecting;
  }
  function resources({ previous }) {
    for (const [token, at] of closing) {
      if (Date.now() - at >= 120000) { closing.delete(token); resourceRevision++; }
    }
    const interval = settings.monitor.interval;
    const t = Math.floor((Date.now() / 1000 - now) / interval) * interval;
    const revision = resourceRevision + '-' + t;
    if (previous === revision) return { same: true };
    const low = location.hash.includes('ramlow'), noGpu = location.hash.includes('nogpu');
    const history = Array.from({ length: 300 / interval + 1 }, (_, i) => {
      const age = 300 - i * interval, wave = n => (1 + Math.sin((t - age) / n)) / 2;
      return [age, (low ? 94 : 66) + (low ? 1 : 10) * wave(7) + (low ? 2 : 6) * wave(2),
        9 + 28 * wave(4) + 8 * wave(0.65), noGpu ? null : 12 + 20 * wave(8),
        (3 + wave(1.5) * 16) * MB, wave(2) * 4 * MB, wave(2.6) * 6 * MB, wave(3) * 240 * KB];
    });
    const [, ram, cpu, gpu, read, write, receive, send] = history.at(-1);
    return { revision, prefs: settings.monitor, history, apps: desktop.map(r => closing.has(r.token)
      ? { ...r, protected: true, reason: 'closing', status: '已请求关闭，暂停整理' } : { ...r }), apps_seq: resourceRevision + 1,
      sample: { ram, cpu, gpu, read, write, receive, send, cpu_temp: 59, gpu_temp: noGpu ? null : 63, battery: 84,
        available: 16 * GB * (1 - ram / 100), total: 16 * GB,
        cache: 3 * GB, commit: 19 * GB, limit: 32 * GB, processes: 217, threads: 3280,
        dedicated: noGpu ? null : 2640 * MB, shared: noGpu ? null : 248 * MB },
      advice: low ? ['low', '可用内存持续偏低', '先保存工作，关闭确实不用的窗口。也可以整理已允许的空闲应用，重新切回时可能稍慢。']
        : ['normal', '内存余量充足', 'Windows 会按需复用待机缓存。现在无需整理，保留缓存能让应用更快恢复。'],
      outcome: trimResult };
  }
  const handlers = {
    activity: () => ({ jobs: Object.entries(jobs).filter(([, j]) => j.kind !== 'ai_ask' && (!j.snapshot || j.snapshot.status === 'running'))
      .map(([id, j]) => j.snapshot || { id, kind: j.kind, status: 'running', progress: {} }), window: { available: false },
      meter: { available: false, prefs: settings.monitor }, ai_health: handlers.ai_health(), update: demoUpdate() }),
    resource_status: resources,
    resource_icons: () => ({}),
    resource_layout: ({ style, metrics, side, tray_count }) => {
      const samples = /* build:meter-samples */ {};
      if (style === 'tray' && samples.tray) {
        return { icons: metrics.slice(0, tray_count).map((key, i) => samples.tray[key][i]) };
      }
      const kind = style === 'edge' && ['left', 'right'].includes(side) ? 'vertical' : style;
      return samples[kind + ':' + metrics.join(',')] || null;
    },
    resource_own_memory: () => ({ host: 70 * MB, views: 125 * MB, count: 6, partial: false }),
    resource_leave: () => { inspecting = null; closing.clear(); return true; },
    resource_detail: taskDetail,
    resource_detail_preview: params => ({ token: 'demo-task', about: checkTask(params).about }),
    resource_control: params => {
      const { token, action } = checkTask(params);
      const row = desktop.find(r => r.token === token);
      if (!row || !action || params.confirm !== true || action !== params.operation ||
        params.accept_loss !== (action === 'force')) throw Error('请另行确认演练操作');
      inspecting = null;
      row.allowed = false; row.grant = '';
      const exited = row.pid !== 2096 || action === 'force';
      if (exited) desktop.splice(desktop.indexOf(row), 1);
      else closing.set(token, Date.now());
      resourceRevision++;
      return { exited, operation: action };
    },
    resource_settings: ({ changes }) => { resourceRevision++; return Object.assign(settings.monitor, changes); },
    resource_allow: ({ token, allowed }) => {
      const row = desktop.find(r => r.token === token);
      if (!row || row.protected || (allowed && closing.has(token))) throw Error('该项目受保护');
      row.allowed = allowed;
      row.grant = allowed && !row.reason ? token + 'grant' : '';
      resourceRevision++;
      return true;
    },
    resource_revoke: () => {
      desktop.filter(r => r.allowed).forEach(r => handlers.resource_allow({ token: r.token, allowed: false }));
      return true;
    },
    resource_tidy: ({ grants }) => {
      const items = desktop.filter(r => r.allowed && r.grant && grants.includes(r.grant)).map(r => {
        const before = r.working;
        r.working = 128 * MB; r.grant = ''; r.reason = 'cooldown'; r.status = '刚整理过，5 分钟内不会重复整理';
        return { name: r.name, before, after: r.working, reason: 'ok' };
      });
      resourceRevision++;
      trimResult = { time: Math.floor(Date.now() / 1000), done: items.length, items, before: 3680 * MB, after: 3920 * MB };
      return job(2, trimResult);
    },
    resource_preview: ({ metric = 'ram', seconds = 60 } = {}) => {
      const { sample: s, history } = resources({});
      const minute = history.filter(row => row[0] <= seconds);
      const focus = { ram: '内存', cpu: 'CPU', gpu: 'GPU', disk: '磁盘读写', net: '网络收发' }[metric];
      const size = n => Math.round(n / MB) + ' MiB', percent = n => n.toFixed(1) + '%';
      const peak = key => Math.max(...minute.map(row => row[key]));
      const about = { '本次关注': focus, '图表范围': '近 ' + seconds / 60 + ' 分钟', '内存使用率': percent(s.ram), 'CPU 使用率': percent(s.cpu), '物理内存': size(s.total),
        '可用内存': size(s.available), '已提交': size(s.commit), '提交上限': size(s.limit),
        '磁盘读写合计': ((s.read + s.write) / MB).toFixed(2) + ' MiB/s',
        '网络传输合计': ((s.send + s.receive) / MB).toFixed(2) + ' MiB/s', '最近观测时长': seconds + ' 秒',
        '期间最低可用内存': size(s.total * (1 - peak(1) / 100)), '期间 CPU 峰值': percent(peak(2)) };
      if (s.gpu != null) Object.assign(about, { '最忙 GPU 引擎': percent(s.gpu),
        '专用显存占用': size(s.dedicated), '期间 GPU 峰值': percent(peak(3)) });
      if (['cpu', 'gpu'].includes(metric) && settings.monitor.metrics.includes(metric + '_temp') && s[metric + '_temp'] != null) {
        about[metric === 'cpu' ? 'CPU 封装温度' : '可读 GPU 最高主温度'] = s[metric + '_temp'] + ' °C';
      }
      return { token: 'demo-' + metric + '-' + (++ticketSeq), about };
    },
    update_status: demoUpdate,
    update_files: () => [],
    update_download: ({ kind }) => {
      const file = mockUpdate.packages.find((p) => p.kind === kind);
      return job(8, { ...file, simulated: true }, (p) => ({ stage: 'transfer', received: file.size * p, total: file.size }));
    },
    update_check: () => { cached = false; return demoUpdate(); },
    update_prepare: () => { preparingAt ||= Date.now(); return demoUpdate(); },
    update_restart: () => {
      if (failRestart) {
        failRestart = false;
        throw new Error('暂时无法通过 Windows 资源管理器启动更新。请稍后重试，或选择手动下载。');
      }
      preparingAt = 0;
      mockUpdate = { ...mockUpdate, current_version: mockUpdate.latest_version, has_update: false, state: 'up_to_date',
        message: '当前已是最新版本 v' + mockUpdate.latest_version };
      return { simulated: true };
    },
    update_retry: demoUpdate,
    update_resume: () => { mockUpdate = { ...mockUpdate, ignored: false }; return demoUpdate(); },
    update_ignore: ({ version }) => { preparingAt = 0; mockUpdate = { ...mockUpdate, ignored: version === mockUpdate.latest_version }; return demoUpdate(); },
    open_update_url: ({ kind }) => ({ url: kind === 'release' ? mockUpdate.release_url : 'https://github.com/heroliss/panxu/releases/latest', simulated: true }),
    create_shortcut: ({ where, alternate }) => {
      const key = where + (alternate ? '-alt' : '');
      const alt = sandbox ? '盘序（演练版）.lnk' : location.hash.includes('setup') ? '盘序（安装版）.lnk' : '盘序（免安装版）.lnk';
      const base = where === 'desktop' ? U + '\\Desktop\\' : U + '\\AppData\\Roaming\\Microsoft\\Windows\\Start Menu\\Programs\\';
      const exists = shortcuts.has(key);
      shortcuts.add(key);
      return { path: base + (alternate ? alt : '盘序.lnk'), where, exists, alternate: alternate ? '' : alt };
    },
    ai_health: () => ({ state: readyAI() ? mockAIState : 'unconfigured', signature: 'mock', model: settings.ai.model,
      message: !settings.ai.model ? '请选择模型' : !readyAI() ? '请先配置连接' : mockAIState === 'ready' ? '模型连接正常' : '已配置模型，本次尚未检测',
      help: readyAI() ? '当前为模拟连接，不会请求真实模型。' : '配置模型后可选 AI 复核。',
      notice_due: false }),
    ai_health_check: () => { mockAIState = 'ready'; return handlers.ai_health(); },
    ai_health_ack: () => handlers.ai_health(),
    checkup: ({ options } = {}) => {
      const opts = { ...settings.checkup, ...options };
      const roots = PX.checkupDriveRoots(handlers.drives(), opts);
      const activeStages = stages.filter((s) => (s.id !== 'space' || opts.space_scan !== false)
        && (s.id !== 'dups' || opts.duplicates !== false) && (s.id !== 'apps' || opts.apps_services !== false)
        && (s.id !== 'ai' || (PX.checkupAIEnabled(opts) && readyAI())));
      return job(40, () => {
      const t = settings.checkup.auto_threshold ?? 7;
      const scopeOf = (it) => ({ startup: 'startup', app: 'apps', service: 'services' }[it.kind] || 'space');
      const chosen = planItems.filter((it) => (opts.duplicates !== false || it.kind !== 'dup') && (!it.account || opts.other_accounts)
        && (opts.apps_services !== false || (it.kind !== 'app' && it.kind !== 'service'))
        && (it.source !== 'ai' || (readyAI() && PX.checkupAIEnabled(opts) && opts.ai_scopes?.[scopeOf(it)] !== false))
        && !(it.paths || []).some((p) => !it.account && !p.startsWith(U) && !roots.some((r) => p.startsWith(r))));
      plan = { id: 'p' + Date.now(), created: now, threshold: t, options: opts, items: decide(JSON.parse(JSON.stringify(chosen)), t),
        groups: planGroups, ai: { used: !!readyAI() && PX.checkupAIEnabled(opts), enabled: PX.checkupAIEnabled(opts), errors: [], usage: { requests: 3 } } };
      plan.ai.scopes = readyAI() && PX.checkupAIEnabled(opts) ? PX.checkupAIScopes.filter(([key]) => opts.ai_scopes?.[key] !== false
        && (key !== 'space' || opts.space_scan !== false) && (key !== 'duplicates' || opts.duplicates !== false)).map(([key]) => key === 'duplicates' ? 'dups' : key) : [];
      plan.ai.limit = settings.ai.max_requests;
      plan.ai.attempts = Math.min(plan.ai.limit, plan.ai.scopes.length);
      plan.ai.model = settings.ai.model;
      plan.ai.preset = settings.ai.preset;
      plan.ai.breakdown = plan.ai.scopes.map((scope, i) => ({ scope, requests: i < plan.ai.attempts ? 1 : 0,
        answered: i < plan.ai.attempts ? 6 : 0, cached: 2, remaining: i < plan.ai.attempts ? 0 : 6 }));
      startupAI = plan.ai.scopes.includes('startup') ? Object.fromEntries(startup.filter((item) => item.enabled).map((item) => [item.id,
        { what: item.display_name, suggestion: 'keep', reason: '需要时可以在这里单独复核' }])) : {};
      plan.summary = summarize();
      insights = personalResult(null, 12, !!opts.other_accounts);
      plan.personal_scan = { truncated: insights.stats.truncated, limit: insights.stats.limit, files: insights.stats.files,
        accounts: insights.stats.accounts, accounts_denied: [] };
      if (opts.duplicates !== false) {
        duplicateResult = exampleDuplicates();
        duplicateResult.stats.cross_drives = opts.cross_drive_duplicates !== false;
        duplicateResult.stats.split_requested = duplicateResult.stats.split_managed = opts.split_managed_duplicates !== false;
        duplicateResult.stats.fast_references = !!opts.fast_references;
        updateDupCache(duplicateResult.stats);
      }
      plan.coverage = { whole_drives: roots,
        junk: { rules: rules.length, unavailable: 1 }, startup: { count: startup.length, error: '', ai_count: Object.keys(startupAI).length },
        apps: { residues: opts.space_scan !== false, folders: plan.items.filter((i) => ['软件残留', '旧版本数据'].includes(i.category)).length, registry: 0, truncated: false,
          listed: opts.apps_services !== false ? apps.length : null, ai_count: plan.ai.scopes.includes('apps') ? 4 : 0,
          suggested: plan.items.filter((i) => i.kind === 'app').length },
        services: opts.apps_services !== false ? { count: services.filter((x) => x.kind === 'third_party').length, all: services.length, error: '',
          ai_count: plan.ai.scopes.includes('services') ? 4 : 0, suggested: plan.items.filter((i) => i.kind === 'service').length } : null,
        space: opts.space_scan !== false ? { roots: roots.includes('C:\\') ? roots : [U, ...roots], files: 1500000, incomplete: true, denied: 6, protected: 3 } : null,
        space_scanned_at: opts.space_scan !== false ? 1 : null,
        duplicates: opts.duplicates !== false ? duplicateResult.stats : null,
        omitted_drives: handlers.drives().map((d) => d.root).filter((r) => !roots.includes(r)) };
      return plan;
    }, (f) => {
      // like checkup.run: each stage says how far it is (part), except 整理我的文件, which has no total
      const step = Math.min(activeStages.length, 1 + Math.floor(f * activeStages.length));
      const part = f * activeStages.length - (step - 1);
      const stage = activeStages[step - 1];
      const index = stages.findIndex((s) => s.id === stage.id);
      const completed = activeStages.slice(0, step - 1).flatMap((s) => s.id === 'space' ? ['space', 'large'] : s.id === 'insights' ? ['mine'] : [s.id]);
      return { stage: stage.id, stage_label: stage.label, step, steps: activeStages.length, stages: activeStages, completed,
        part: stage.id === 'insights' ? null : part,
        count: [`${Math.round(part * 44)} / 44 条规则`, `已统计 ${Math.round(part * 412000).toLocaleString()} 个文件`,
          `已看过 ${Math.round(part * 18233).toLocaleString()} 个文件`, '已找到 3,120 个文件',
          `已读取 ${apps.length} 个程序`, `已问 ${Math.round(part * 6)} 次`, ''][index] || '',
        detail: [U + '\\AppData\\Local\\Temp', roots.join('、'), U + '\\Documents', '正在核对完整内容指纹',
          '开机启动项与第三方服务', '空间分析', ''][index] || '' };
    });
    },
    admin_refresh: () => job(2, () => plan),
    window_action: () => ({ available: false, custom: false, maximized: false }),
    other_accounts: () => ({ admin: !!sandbox || location.hash.includes('admin'), accounts: ['家人'] }),
    plan: () => { if (plan) plan.summary = summarize(); return plan; },
    // like Backend.m_nav_summary: only what has results
    nav_summary: () => {
      const out = {};
      const pending = plan ? plan.items.filter((i) => i.status === 'pending') : [];
      if (plan) {
        const junk = pending.filter((i) => i.kind === 'rule');
        out.junk = { size: junk.filter((i) => i.selected).reduce((s, i) => s + (i.size || 0), 0), found: junk.reduce((s, i) => s + (i.size || 0), 0) };
        if (plan.coverage.space) { out.space = { size: 389 * GB }; out.large = {}; }
        out.apps = { count: pending.filter((i) => i.kind === 'app').length, size: 0 };
        out.startup = { count: pending.filter((i) => i.kind === 'startup' || i.kind === 'service').length };
      }
      if (duplicateResult) out.dups = { size: duplicateResult.stats.wasted, count: duplicateResult.groups.length,
        pending: duplicateResult.stats.deferred_files, internal: duplicateResult.stats.deferred_managed_files,
        split_managed: duplicateResult.stats.split_managed, can_continue: !!duplicateResult.stats.continuation_id,
        incomplete: !!duplicateResult.stats.read_errors };
      if (insights) {
        const files = insights.findings.flatMap((f) => f.files);
        out.mine = { size: files.reduce((s, x) => s + x.size, 0), count: files.length };
      }
      return out;
    },
    hibernate_set: ({ enabled }) => ({ enabled, freed: enabled ? 0 : 12.7 * GB }),
    // the first re-check finds Edge closed
    running_check: () => {
      const changed = [];
      const edge = plan && plan.items.find((i) => i.id === 'rule:edge');
      if (edge && edge.blocked) {
        edge.blocked = null;
        decide([edge], plan.threshold);
        edge.selected = false;
        changed.push(edge.id);
      }
      return { running: { edge: [], chrome: [] }, plan_changed: changed };
    },
    plan_dup_choose: ({ item_id, remove }) => {
      const it = plan.items.find((i) => i.id === item_id);
      const keep = it.dup_files.filter((f) => !remove.includes(f.path));
      Object.assign(it, { paths: remove, keep: keep.length ? keep[0].path : null, count: remove.length,
        size: it.dup_files.filter((f) => remove.includes(f.path)).reduce((sum, f) => sum + PX.copySize(f, it.dup_size), 0),
        logical_size: it.dup_size * remove.length,
        score: keep.length ? 85 : 15,
        why: keep.length ? `保留「${keep[0].path.split('\\').slice(-2, -1)[0]}」里的那份，其余 ${remove.length} 份移到回收站`
          : `这 ${remove.length} 份全部移到回收站` });
      return it;
    },
    plan_preview: ({ item_ids }) => {
      const out = { delete: { count: 0, size: 0, titles: [] }, recycle: { count: 0, size: 0, titles: [] }, disable: { count: 0, titles: [] },
        service: { count: 0, titles: [] }, skipped: [], all_copies: [] };
      for (const it of plan.items) {
        if (!item_ids.includes(it.id)) continue;
        if (it.action === 'uninstall') { out.skipped.push({ title: it.title, reason: '要单独运行它自己的卸载程序' }); continue; }
        if (it.kind === 'dup' && !it.keep) out.all_copies.push(it.title);
        const slot = out[it.action]; slot.count += 1; slot.titles.push(it.title); if ('size' in slot) slot.size += it.size || 0;
      }
      return out;
    },
    plan_execute: ({ item_ids }) => job(6, () => {
      // like checkup.execute: freed sizes as numbers; one item, if chosen, is skipped to show a problem
      let del = 0, rec = 0, recN = 0; const dis = [], svc = [], failures = [], items = {};
      for (const it of plan.items) {
        if (!item_ids.includes(it.id) || it.action === 'uninstall') continue;
        if (it.id === 'dir:idea21') {
          it.status = 'skipped'; it.result = '文件在体检后被修改过，请重新体检';
          failures.push({ title: it.title, reason: '文件在体检后被修改过' });
        } else {
          it.status = 'done'; it.freed = it.size;
          it.result = it.action === 'delete' ? '已清理' : it.action === 'recycle' ? '已移到回收站' : it.action === 'service' ? '已改为手动启动' : '已禁用开机启动';
          if (it.action === 'delete') del += it.size; else if (it.action === 'recycle') { rec += it.size; recN += 1; }
          else if (it.action === 'service') svc.push(it.title); else dis.push(it.title);
        }
        items[it.id] = { status: it.status, note: it.result, freed: it.freed };
      }
      plan.summary = summarize();
      freedNow += del;  // only what was deleted: the Recycle Bin still holds the rest
      // like checkup.execute: what a program has open is skipped, and said apart from what went wrong
      const skipped = [];
      if (items['rule:user_temp']) skipped.push({ title: '用户临时文件', left: 78, reason: '78 个文件正在使用，已跳过' });
      const unity = plan.items.find((i) => i.id === 'dir:unity');
      if (unity && items['dir:unity']) {
        // a running program uses it: untouched, still pending and ticked
        rec -= unity.size; recN -= 1;
        Object.assign(unity, { status: 'pending', result: '', freed: undefined, in_use: '「Unity Hub」正在使用' });
        items['dir:unity'] = { status: 'held', note: unity.in_use, freed: null };
        skipped.push({ path: unity.paths[0], title: unity.title, left: 1, by: ['Unity Hub'], reason: '「Unity Hub」正在使用，已整个跳过' });
      }
      return { space_change: del ? measured(del * .98, del) : null, outside_review: del ? 3 : 0,
        recycle_space: recN ? measured(0) : null,
        deleted: { count: 9000, bytes: del }, recycled: { count: recN, bytes: rec }, disabled: dis, services: svc, failures, skipped, items, summary: plan.summary };
    }, (f) => ({ stage: 'junk', detail: '用户临时文件', freed: f * 4 * GB })),
    insights_roots: () => personalRoots,
    insights_scan: ({ roots }) => job(6, () => { insights = personalResult(roots); return insights; },
      (f) => ({ files: Math.round(f * (roots ? 120 : 18233)), dirs: Math.round(f * (roots ? 18 : 3061)), current: roots ? roots[0] : U + '\\Documents' })),
    insights_result: () => insights,
    insights_delete: ({ paths_to_delete }) => job(2, { done: paths_to_delete, freed: 1 * GB, failed: 0, failures: [], mode: 'recycle' }),
    ai_review_preview: ({ file_paths }) => {
      const files = findings.filter((f) => f.kind !== 'empty_folders').flatMap((f) => f.files)
        .filter((f) => !f.account && !f.blocked && file_paths.includes(f.path));
      return { files, content_files: files.filter((f) => /\.(docx|txt|md)$/i.test(f.name)),
        content_allowed: !!settings.ai.send_file_content, anonymize: true };
    },
    ai_review_files: () => job(5, { files: {}, usage: { requests: 1 }, errors: [] }),
    large_ai_review: ({ files }) => job(5, () => { for (const f of largeFiles) if (files.includes(f.path)) f.ai = { verdict: 'archive', verdict_label: '建议归档', what: '很久以前的录像或备份', reason: '一年多没改过，体积大，适合移到移动硬盘' };
      return { files: {}, usage: { requests: 1 }, errors: [], sent: files.length }; }),
    app_residues_result: () => plan ? { items: plan.items.filter((i) => ['软件残留', '旧版本数据'].includes(i.category)),
      registry: [{ id: 'reg:ghost', title: '旧版录屏助手', why: '安装目录和卸载程序都已不存在，可能是以前直接删除了程序文件夹。',
        advice: '如果在「设置 > 应用 > 已安装的应用」里点卸载提示找不到文件，可以让系统移除这条失效记录。',
        registry_path: 'HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\GhostRec',
        location: 'C:\\Program Files\\GhostRec', uninstaller: 'C:\\Program Files\\GhostRec\\uninstall.exe',
        ask: { type: 'global' } }],
      stats: { roots: [U + '\\AppData\\Local'], checked: 12, truncated: false }, scanned_at: now } : null,
    app_residues_scan: () => job(3, { items: [P({ id: 'residue:oldeditor', category: '软件残留', title: '旧编辑器数据',
      paths: [U + '\\AppData\\Local\\OldEditor'], size: 18 * MB, score: 40, eligible: false, selected: false,
      action: 'recycle', why: '未匹配到安装登记，半年没有新增或修改；可能属于绿色软件。',
      basis: ['未匹配到安装登记不等于已经卸载', '需要你决定是否保留'], effect: '可能包含以前的设置' })],
      registry: [{ id: 'reg:ghost', title: '旧版录屏助手', why: '安装目录和卸载程序都已不存在，可能是以前直接删除了程序文件夹。',
        advice: '如果在「设置 > 应用 > 已安装的应用」里点卸载提示找不到文件，可以让系统移除这条失效记录。',
        registry_path: 'HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\GhostRec',
        location: 'C:\\Program Files\\GhostRec', uninstaller: 'C:\\Program Files\\GhostRec\\uninstall.exe',
        ask: { type: 'global' } }],
      stats: { roots: [U + '\\AppData\\Local'], checked: 12, truncated: false }, scanned_at: now }),
    apps_list: () => ({ apps, admin: true, usage_known: true, ai: plan && plan.ai.scopes.includes('apps')
      ? { a4: { what: '看图软件，附带资讯弹窗', suggestion: 'uninstall', reason: '常驻弹出广告资讯' } } : {} }),
    file_icons: () => ({}),
    // stand-ins for the shell's type icons: a yellow folder, a page with the extension on it
    type_icons: ({ kinds }) => Object.fromEntries(kinds.map((k) => [k, 'data:image/svg+xml,' + encodeURIComponent(k === 'folder'
      ? '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><path d="M2 7h11l3 3h14v17H2z" fill="#F2C14E"/><path d="M2 12h28v15H2z" fill="#F7D774"/></svg>'
      : `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><path d="M6 2h14l6 6v22H6z" fill="#fff" stroke="#9AA3AF"/><text x="16" y="24" font-size="8" text-anchor="middle" font-family="sans-serif" fill="${{ '.mp4': '#C2410C', '.docx': '#2B579A', '.iso': '#6B7280', '.zip': '#B45309', '.png': '#0E7490', '.jpg': '#0E7490', '.pdf': '#B91C1C' }[k] || '#4B5563'}">${k === '.' ? 'FILE' : k.slice(1, 5).toUpperCase()}</text></svg>`)])),
    app_icons: ({ ids }) => Object.fromEntries(ids.filter((id) => id === 'a1' || id === 'a2').map((id) => [id,
      'data:image/svg+xml;base64,' + btoa('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><rect width="24" height="24" rx="5" fill="' + (id === 'a1' ? '#4285f4' : '#07c160') + '"/></svg>')])),
    app_measure: ({ app_id }) => ({ id: app_id, size: 2.3 * GB, files: 812 }),
    apps_measure_all: () => job(4, () => {
      const out = {};
      for (const a of apps) if (!a.size && a.location_exists) { a.size = 2.3 * GB; a.size_source = 'measured'; out[a.id] = a.size; }
      return out;
    }, (f) => ({ done: Math.floor(f * 2), total: 2 })),
    // the "uninstaller" finishes 6 seconds after it was opened
    app_uninstall: ({ app_id }) => {
      uninstalledAt[app_id] = Date.now();
      if (sandbox) apps = apps.filter((a) => a.id !== app_id); else setTimeout(() => { apps = apps.filter((a) => a.id !== app_id); }, 6000);
      return { started: true, simulated: !!sandbox };
    },
    app_installed: ({ app_ids }) => Object.fromEntries(app_ids.map((id) => [id, apps.some((a) => a.id === id)])),
    app_leftovers: ({ app_id }) => job(4, () => {
      const name = (A0.find((a) => a.id === app_id) || {}).name || 'QuickView';
      const folder = { a4: 'QuickView', a3: 'FooSoft' }[app_id] || name;
      return [
        { path: `${U}\\AppData\\Local\\${folder}`, where: '本地应用数据', size: 183 * MB, files: 412, mtime: now - 2 * day, caution: null, blocked: null },
        { path: `${U}\\AppData\\Roaming\\${folder}`, where: '漫游应用数据', size: 64 * KB, files: 3, mtime: now - 30 * day,
          caution: '通常是设置和账号数据：确认以后不会再装它', blocked: null },
        { path: `C:\\ProgramData\\${folder}`, where: '所有用户的应用数据', size: 662 * MB, files: 2, mtime: now - day, caution: null, blocked: null },
      ];
    }),
    ai_ask: ({ target, messages }) => {
      if (target?.type === 'process') return job(2, { answer: '（预览模拟回答）资源占用不代表异常。请先检查编辑、下载和保存状态，再决定是否正常退出。', cached: false });
      if (target?.type === 'performance') {
        const focus = target.token?.split('-')[1];
        const answer = { cpu: '请对比 CPU 峰值与近期平均，在应用列表按 CPU 排序核对任务。',
          gpu: '最忙引擎和温度可能来自不同显卡。单次读数无法判断散热，请观察渲染任务前后的变化。',
          net: '收发量包含局域网流量，不能用它判断延迟。', disk: '读写速度并不反映排队时间，请一起核对活动时间。' }[focus];
        return job(2, { answer: '（预览模拟回答）' + (answer || '请先结合可用内存和提交量判断压力。'), cached: false });
      }
      const rule = target?.type === 'rule' && catalogue.find(r => r.id === target.id);
      const answer = rule ? [rule.name, rule.description, rule.note].filter(Boolean).join('\n')
        : messages.length > 1 ? '可根据前面的说明继续核对用途和影响，拿不准时先保留。' : '请先确认用途，重要文件应保留备份。';
      return job(4, { answer: '（预览模拟回答）' + answer, cached: false, usage: { requests: 1 }, model: settings.ai.model });
    },
    sandbox_recycle_list: () => recycled,
    sandbox_restore: ({ item_id }) => { const i = recycled.findIndex((r) => r.id === item_id); const [r] = recycled.splice(i, 1); sandbox.recycle_count -= 1; return r.original; },
    sandbox_reset: () => sandbox,
    drives: () => handlers.init().drives,
    init: () => ({ version: mockUpdate.current_version, admin: !!sandbox || location.hash.includes('admin'), other_accounts: ['家人'], windows: true, settings, has_key: hasKey(), has_login: hasLogin(), sandbox,
      plan_groups: planGroups, checkup_stages: stages,
      package: sandbox ? null : { kind: location.hash.includes('setup') ? 'setup' : 'portable',
        guide: 'C:\\PanXu\\QuickStart.html' },
      presets: /* build_preview:presets */ [],
      drives: [{ root: 'C:\\', label: '', fstype: 'NTFS', total: 476 * GB, used: 389 * GB - freedNow, free: 87 * GB + freedNow, system: true, removable: false, fixed: true },
        { root: 'D:\\', label: '数据', fstype: 'NTFS', total: 931 * GB, used: 512 * GB, free: 419 * GB, system: false, removable: false, fixed: true },
        { root: 'E:\\', label: '工作', fstype: 'NTFS', total: 954 * GB, used: 702 * GB, free: 252 * GB, system: false, removable: false, fixed: true }],
      rules: catalogue, groups: [{ id: 'system', name: '系统垃圾' }, { id: 'browser', name: '浏览器缓存' }, { id: 'app', name: '应用缓存' }, { id: 'dev', name: '开发工具缓存' }, { id: 'advanced', name: '系统深度清理' }],
      start_types: { auto: '自动', delayed: '自动（延迟启动）', manual: '手动', disabled: '禁用' }, home: 'C:\\Users\\demo', system_drive: 'C:\\', data_dir: 'C:\\Users\\demo\\AppData\\Local\\PanXu' }),
    job: ({ job_id }) => status(job_id),
    job_received: ({ job_id }) => { delete jobs[job_id]; return true; },
    cancel_job: ({ job_id }) => { if (jobs[job_id]) jobs[job_id].cancel = true; return true; },
    junk_result: () => plan || Object.values(jobs).some(j => j.kind === 'checkup' && j.snapshot?.status === 'running'
      && j.snapshot.progress.completed.includes('junk')) ? handlers.junk_rows() : null,
    junk_rows: () => rules.map(([id, , , , , admin, size]) => ({ id, size: admin ? 0 : size,
      score: SCORES['rule:' + id] || 70, eligible: !['wer', 'cbs_logs', 'gradle', 'crash_dumps', 'recycle_bin', 'windows_old', 'component_store'].includes(id),
      selected: !admin && !['edge', 'wer', 'cbs_logs', 'gradle', 'crash_dumps', 'recycle_bin', 'windows_old', 'component_store'].includes(id)
        && PX.points(SCORES['rule:' + id] || 70) >= settings.checkup.auto_threshold,
      basis: ['按缓存重建成本和最近活动评分'],
      logical_size: id === 'user_temp' ? 510 * GB : admin ? 0 : size, count: size ? Math.round(size / (200 * 1024)) : 0,
      apps: id === 'app_web_cache' ? [['bilibili', 414], ['Yodao\\DeskDict', 329], ['Claude-Data', 324], ['Steam', 200], ['XiaomiCloud', 191],
        ['ZCode', 165], ['UnityHub', 66], ['Cursor', 21], ['UGit', 13]].map(([name, mb]) => ({ name, size: mb * MB, count: mb * 3 })) : [],
      size_note: id === 'recycle_bin' ? 'Windows 提供的估算大小可能包含稀疏或压缩文件的标称大小。清空后按可用空间变化计算。'
        : id === 'app_web_cache' ? '2 个程序正在运行或无法确认占用，未计入预计释放。关闭后可重新扫描。' : '',
      locations: ['C:\\Users\\demo\\AppData\\Local\\Temp'], needs_admin: admin, running: id === 'edge' ? ['msedge.exe'] : [], error: '', available: size === null || size > 0 })),
    junk_scan: () => job(4, handlers.junk_rows(),
      (f) => ({ index: Math.round(f * rules.length), total: rules.length, current: rules[Math.min(rules.length - 1, Math.round(f * rules.length))][1] })),
    junk_clean: ({ rule_ids }) => {
      let estimate = 0, unknown = 0, freed = 0;
      const rows = rule_ids.map((id, i) => {
        const rule = rules.find(r => r[0] === id);
        const size = rule?.[6];
        if (size == null) unknown++; else estimate += size;
        const bytes = Math.round((size || 0) * .97);
        freed += bytes;
        return { id, name: rule?.[1] || id, freed: bytes, files: 1200,
          outside_review: id === 'user_temp' ? 3 : 0, failed: i === 1 ? 12 : 0, in_use: i === 1 ? 12 : 0, skipped: '', failures: [],
          recycle: id === 'recycle_bin' ? { estimate: size, items: 18, remaining: [0, 0], free_delta: { C: bytes }, measured: true } : null,
          held: id === 'app_web_cache' ? [{ app: 'bilibili', by: ['哔哩哔哩'] }, { app: 'UnityHub', by: ['The Official Unity Hub'] }] : [] };
      });
      const space_change = { ...measured(freed - Math.min(64 * MB, freed / 20), estimate), unknown };
      return job(6, { freed, space_change, rules: rows }, (f) => {
        const index = Math.min(rows.length - 1, Math.floor(f * rows.length));
        return { index, total: rows.length, current: rows[index]?.name, freed: f * freed };
      });
    },
    space_history: sampleHistory,
    space_history_configure: ({ remember }) => {
      keepSpace = remember;
      if (!remember) compareCount = 0;
      return sampleHistory();
    },
    space_history_clear: () => { compareCount = 0; return sampleHistory(); },
    space_history_detail: ({ token, baseline, direction, offset }) => {
      const trend = sampleSeries();
      const previous = trend.find(row => row.id === baseline) || trend.at(-2);
      const delta = trend.at(-1).size - previous.size;
      const byName = name => nodes.find(row => row.name === name);
      const results = [['Downloads', delta + 2 * GB, 'own'], ['Temp', -2 * GB, 'own'], ['.gradle', .75 * GB, 'rest'],
        ['Videos', -.625 * GB, 'absent'], ['Docker', -.125 * GB, 'own']]
        .map(([name, delta, kind]) => {
          const node = byName(name), after = kind === 'absent' ? 0 : node.size;
          return { path: node.path + (kind === 'absent' ? '\\旧项目' : ''), node_id: node.id, delta, kind, before: after - delta, after };
        }).sort((a, b) => Math.abs(b.delta) - Math.abs(a.delta));
      const up = results.filter(row => row.delta > 0), down = results.filter(row => row.delta < 0);
      const items = { all: results, up, down }[direction];
      return { id: token, trend, previous, delta, increase: up.reduce((s, r) => s + r.delta, 0),
        decrease: -down.reduce((s, r) => s + r.delta, 0), items, free_delta: trend.at(-1).free - previous.free,
        largest: Math.abs(items[0].delta), offset, limit: 50, counts: { all: results.length, up: up.length, down: down.length },
        unknown: { areas: 4, before: 10, after: 10 } };
    },
    space_result: () => ({ history: sampleHistory(), root: row(tree), stats: { dirs: 186204, files: 1203344, bytes: tree.size, denied: 6, protected: 3, read_issues: { denied: 4, missing: 1, busy: 1 }, seconds: 74.2 }, scanned_at: 1 }),
    space_scan: ({ root }) => job(6, () => ({ history: (compareCount = Math.min(12, compareCount + 1), sampleHistory()), root: row(tree), scanned_at: 1, stats: { dirs: 186204, files: 1203344, bytes: tree.size, cloud_files: 0, cloud_bytes: 0, denied: 6, protected: 3, read_issues: { denied: 4, missing: 1, busy: 1 }, seconds: 74.2 } }),
      (f) => ({ dirs: Math.round(f * 186204), files: Math.round(f * 1203344), bytes: f * tree.size, elapsed: f * 74 })),
    space_issues: () => ({ counts: { denied: 4, missing: 1, busy: 1 }, admin: handlers.init().admin,
      protected: [{ path: 'C:\\System Volume Information', title: '卷系统信息', note: '可能包含还原点、卷影副本等卷数据。请在“系统保护”中管理还原点。' },
        { path: 'C:\\ProgramData\\Microsoft\\Windows Defender Advanced Threat Protection', title: 'Defender 高级威胁防护', note: '防护服务管理的配置或运行数据。请在 Windows 安全中心查看防护状态。' },
        { path: 'C:\\Windows\\CSC', title: 'Windows 脱机文件', note: '可能有尚未同步的工作文件。请在同步中心管理。' }],
      items: [{ reason: 'denied', path: 'C:\\ProgramData\\Services\\ServiceData', area: 'programdata', operation: 'list', winerror: 5 },
        { reason: 'denied', path: 'C:\\ProgramData\\Services\\Logs', area: 'programdata', operation: 'list', winerror: 5 },
        { reason: 'denied', path: 'C:\\Windows\\SystemTemp\\PresentMonServiceEtl', area: 'windows', operation: 'list', winerror: 5,
          note: '这个位置在系统临时目录内，可能有服务正在使用的跟踪日志。临时目录中的内容也需要逐项判断。' },
        { reason: 'denied', path: 'C:\\Windows\\Protected', area: 'windows', operation: 'attributes', winerror: 5 },
        { reason: 'missing', path: 'C:\\Temp\\job.tmp', entry: true, operation: 'entry', winerror: 2 },
        { reason: 'busy', path: 'C:\\Temp\\cache.db', entry: true, operation: 'entry', winerror: 32 }] }),
    space_node: ({ node_id }) => {
      const n = nodes[node_id];
      const children = n.children.filter((c) => c.kind !== 'file').map(row);
      const files = n.children.filter((c) => c.kind === 'file').map((c) => ({ name: c.name, path: c.path, size: c.size, logical_size: c.logical_size,
        mtime: now - day, cloud: false, type: 'file', category: 'other', blocked: c.path.endsWith('.sys') ? '这是 Windows 系统文件或目录' : null }));
      const crumbs = []; for (let x = n; x; x = x.parent) crumbs.unshift({ id: x.id, name: x.parent ? x.name : x.path });
      const extra = Math.max(0, n.size - n.children.reduce((sum, c) => sum + c.size, 0));
      return { node: row(n), crumbs, children: children.sort((a, b) => b.size - a.size), files, more_files: extra ? 23 : 0, more_bytes: extra,
        read_issue: location.hash.includes('partialdir') ? 'busy' : '' };
    },
    space_treemap: ({ node_id }) => {
      const build = (n, level) => {
        const kind = aiResults[n.id] && aiResults[n.id].verdict === 'clean' ? 'cache' : n.kind && n.kind !== 'container' && n.kind !== 'file' ? n.kind : 'unknown';
        const item = { id: n.id, name: n.parent ? n.name : n.path, size: n.size, kind, has_children: n.children.length > 0 };
        if (level < 2) {
          item.children = n.children.filter((c) => c.kind !== 'file').map((c) => build(c, level + 1));
          const rest = n.size - item.children.reduce((s, c) => s + c.size, 0);
          const known = n.children.filter((c) => c.kind === 'file');
          if (rest > 0) item.children.push({ id: null, name: '本层文件', size: rest, kind: 'direct',
            count: known.length + (rest > known.reduce((sum, c) => sum + c.size, 0) ? 23 : 0) });
          item.children.sort((a, b) => b.size - a.size);
        }
        return item;
      };
      return build(nodes[node_id], 0);
    },
    space_types: () => [
      { category: 'other', label: '其他', count: 820000, bytes: 160 * GB, top_exts: ['.dll', '.sys', '.dat', '.bin'] },
      { category: 'disk', label: '磁盘镜像', count: 14, bytes: 52 * GB, top_exts: ['.vhdx', '.iso'] },
      { category: 'video', label: '视频', count: 410, bytes: 41 * GB, top_exts: ['.mp4', '.mkv'] },
      { category: 'image', label: '图片', count: 52000, bytes: 24 * GB, top_exts: ['.jpg', '.png', '.heic'] },
      { category: 'archive', label: '压缩包', count: 900, bytes: 18 * GB, top_exts: ['.zip', '.rar', '.7z'] },
      { category: 'installer', label: '安装包', count: 1600, bytes: 9 * GB, top_exts: ['.exe', '.msi'] },
    ],
    space_find: ({ path }) => { const n = nodes.find((x) => x.path.toLowerCase() === path.toLowerCase()); return n ? n.id : null; },
    space_search: ({ query, limit = 60 }) => {
      const q = String(query || '').trim().toLowerCase();
      const hits = nodes.filter((n) => n.parent && n.kind !== 'file' && (q.includes('\\') ? n.path.toLowerCase().includes(q) : n.name.toLowerCase().includes(q)))
        .sort((a, b) => b.size - a.size);
      return { items: hits.slice(0, limit).map((n) => ({ ...row(n), parent_id: n.parent ? n.parent.id : n.id })), total: hits.length };
    },
    large_files: ({ min_mb, category, older_days }) => ({ files: largeFiles.filter((f) => f.size >= min_mb * MB
      && (!category || f.category === category) && (!older_days || f.mtime <= now - older_days * day)), scanned_root: 'C:\\', scanned_at: now }),
    check_paths: ({ items }) => items.map((p) => ({ path: p, exists: true, version: 'sample', size: sampleSize(p),
      directory: nodes.some(n => n.path === p && n.kind !== 'file'), files: 10, blocked: null, caution: p.includes('Roaming') ? '位于应用配置目录，可能包含应用设置或账号数据' : null, note: null })),
    review_folders: ({ items, source }) => job(3, () => items.map(path => ({
      path, directory: true, version: 'sample-confirmed', permanent: source === 'space' && !path.includes('Roaming'),
      size: sampleSize(path), files: 118, dirs: 8, newest: now - day, risk: '', blocked: null,
    })), f => ({ current: items[0], files: Math.round(118 * f), dirs: 8, total: items.length, size: f * sampleSize(items[0]) })),
    // a folder named Temp is too large for the Recycle Bin here, and the user says yes to Windows' prompt
    delete_paths: ({ items, mode }) => job(12, () => {
      const permanent = mode === 'recycle' ? items.filter((p) => /\\Temp$/i.test(p)) : [];
      return { space_change: measured(sampleTotal(mode === 'recycle' ? permanent : items)),
        done: items, freed: sampleTotal(items), failed: 0, failures: [], mode, permanent, permanent_bytes: sampleTotal(permanent) };
    }, (f) => ({ total: items.length, done: Math.floor(f * items.length), current: items[Math.min(items.length - 1, Math.floor(f * items.length))], freed: f * items.length * GB })),
    ai_results: () => Object.values(aiResults),
    ai_preview: () => ({ candidates: suggestions().map((s) => ({ id: s.node_id, path: s.path, size: s.size, shown_as: s.path.replace('C:\\Users\\demo\\AppData\\Local', '%LOCALAPPDATA%').replace('C:\\Users\\demo\\AppData\\Roaming', '%APPDATA%'), cached: s.source === 'cache' })), fresh: 4, requests_estimate: 1, remaining: { count: 23, size: 1.6 * GB } }),
    ai_analyze: () => job(8, () => { const s = suggestions(); aiResults = {}; s.forEach((x) => { aiResults[x.node_id] = x; }); return { suggestions: s, usage: { requests: 2, input_tokens: 6230, output_tokens: 1520 }, errors: [], requests: 2, budget: 8, remaining: { count: 23, size: 1.6 * GB } }; },
      (f) => ({ stage: f < 0.4 ? 'summarize' : 'ask', requests: f < 0.6 ? 1 : 2, budget: 8, done: Math.round(f * 5), current: 'C:\\Users\\demo\\AppData\\Local\\Unity' })),
    dup_default_roots: () => ['C:\\', 'D:\\', 'E:\\'],
    dup_result: () => duplicateResult,
    dup_cache_info: () => ({ ...dupCache }),
    dup_cache_clear: () => Object.assign(dupCache, { resume: null, entries: 0, bytes: 0 }),
    dup_cache_configure: ({ remember }) => {
      dupCache.remember = remember;
      if (!remember) Object.assign(dupCache, { resume: null, entries: 0, bytes: 0 });
      else if (duplicateResult) updateDupCache(duplicateResult.stats);
      return { ...dupCache };
    },
    dup_recover: ({ fast_references }) => job(12, () => {
      const split = !!dupCache.resume?.split_managed;
      duplicateResult = exampleDuplicates();
      Object.assign(duplicateResult.stats, { split_requested: split,
        split_managed: split, fast_references: !!fast_references, reused_digests: 192, saved_reads: 3.5 * GB, recovered_scope: true });
      updateDupCache(duplicateResult.stats);
      return duplicateResult;
    }, f => ({ phase: 'listing', files: Math.round(f * 7800) })),
    dup_preview_clear: () => ({}),
    dup_preview: ({ scan_id, group_id, content_id, index, detail, warm }) => {
      const group = duplicateResult?.groups.find(g => g.id === group_id && g.content_id === content_id);
      const path = group?.files[index]?.path;
      if (!path || scan_id !== duplicateResult.stats.scan_id) throw Error('请重新打开本组。');
      if (warm) return { prepared: true };
      if (/\.mov$/i.test(path)) return { kind: 'media', label: 'MOV 影片信息', title: '2:16', text: '3840 × 2160' };
      if (path.endsWith('.wav')) return { kind: 'wave', seconds: 41, channels: 2, rate: 44100, bits: 16,
        peaks: Array.from({ length: 96 }, (_, i) => Math.round(15 + 76 * Math.abs(Math.sin(0.19 * i) * Math.cos(i * 0.64)))) };
      if (path.endsWith('.md')) return { kind: 'text', truncated: true,
        text: '冬季展览 · 拍摄清单\n\n01  岸边的日出\n02  远处的灯塔\n03  潮汐观测站\n\n补充记录\n原图与导出版分开保存。' };
      if (path.endsWith('.zip')) return { kind: 'zip', count: 3,
        entries: ['封面.png', '版式/目录.pdf', '说明.txt'].map((name, i) => ({ name, size: 384000 / (i + 1) })) };
      if (!path.endsWith('.png')) throw Error('没有可用的图片预览。');
      const c = document.createElement('canvas'), a = c.getContext('2d');
      c.width = detail ? 960 : 144;
      c.height = detail ? 600 : 90;
      a.scale(c.width / 960, c.height / 600);
      const tone = [['#83c3ea', '#fff2cd', '#43969c', '#195672'], ['#a0aadf', '#ffccc0', '#927596', '#35386e'],
        ['#f6ad82', '#fff3bf', '#d37355', '#653844'], ['#c1dbf8', '#faf3fc', '#748dbd', '#365075']][group_id % 4];
      const sky = a.createLinearGradient(0, 0, 0, 380);
      sky.addColorStop(0, tone[0]); sky.addColorStop(1, tone[1]); a.fillStyle = sky; a.fillRect(0, 0, 960, 405);
      a.fillStyle = '#fff5ce'; a.beginPath(); a.arc(240 + group_id % 6 * 95, 196, 73, 0, Math.PI * 2); a.fill();
      a.fillStyle = tone[2]; a.beginPath(); a.moveTo(0, 280); a.lineTo(255, 365); a.lineTo(625, 231);
      a.lineTo(960, 310); a.lineTo(960, 600); a.lineTo(0, 600); a.fill();
      a.fillStyle = tone[3]; a.beginPath(); a.moveTo(0, 373); a.lineTo(290, 305); a.lineTo(732, 440);
      a.lineTo(960, 334); a.lineTo(960, 600); a.lineTo(0, 600); a.fill();
      return { kind: 'image', width: 3840, height: 2400, data: c.toDataURL('image/png') };
    },
    dup_references: (p) => {
      const rows = duplicateResult.groups.flatMap(g => g.files);
      const keys = p.ref_keys, total = keys.length, perRoot = p.large_only ? 1 : 312;
      const previous = Number(p.resume_id) || 0;
      const target = !p.large_only && !p.resume_id && p.mode === 'once' ? 210 * total : perRoot * total;
      const volume = n => Math.round(n * 4 * MB / perRoot);
      const current = f => previous + Math.floor(f * (target - previous));
      return job(location.hash.includes('slowrefs') ? 120 : 8, (fraction = 1) => {
        const progress = current(fraction), reports = {};
        const remaining = total - Math.floor(progress / perRoot);
        const stop = fraction < 1 ? 'paused' : remaining ? 'round_limit' : 'finished';
        for (const file of rows) {
          const index = keys.indexOf(file.ref_key);
          if (index < 0) continue;
          const searched = Math.min(perRoot, Math.max(0, progress - index * perRoot));
          const finished = searched === perRoot;
          const issues = !finished ? [stop === 'paused' ? 'stopped' : 'budget']
            : /-[0-9]*[02468]$/.test(file.ref_key) ? (p.large_only ? ['excluded'] : ['excluded', 'large']) : [];
          const complete = !issues.length;
          const found = p.large_only && finished ? ['src\\style.css', 'levels\\large.json'] : ['src\\style.css'];
          reports[file.ref_key] = { root: file.place_root, searched, bytes: volume(searched), complete, finished,
            large_only: !!p.large_only, extended_size: !!p.extended_size, copies: { ...reports[file.ref_key]?.copies,
              [file.path]: { found, kinds: ['path', 'name'], count: found.length,
              searched: p.large_only ? 312 + searched : searched, complete, issues,
              exclusions: issues.includes('excluded') ? ['dot_path'] : [] } } };
        }
        return { reports, complete: Object.values(reports).every(row => row.complete), skipped: [],
          remaining, stop_reason: stop, slices: 1, added_bytes: volume(progress) - volume(previous),
          added_files: progress - previous, resume_id: remaining ? String(progress) : '' };
      }, f => {
        const done = Math.floor(current(f) / perRoot), files = current(f) - previous;
        const folder = rows.find(file => file.ref_key === keys[done])?.place_root;
        return { phase: 'refs', current: folder, searched: files, steps: files + 36,
          mentions: f > .1 ? (p.large_only ? ['large.json'] : ['style.css']) : [],
          large_only: !!p.large_only, bytes: volume(files), total, done,
          batch: 1, batches: { extended: 160, continuous: 12, once: 1 }[p.mode] };
      });
    },
    dup_continue: ({ outside_only }) => {
      const { groups, stats } = duplicateResult;
      const left = outside_only ? stats.deferred_managed_files : 0;
      const total = stats.deferred_files - left;
      const withPhoto = stats.deferred_files > stats.deferred_managed_files;
      return job(12, () => {
        if (withPhoto) groups.push({ id: 6, content_id: '9782fa62c4e9bb4158130996edbe8466065a9afb', continued: true, size: 24 * MB, wasted: 24 * MB, files: [
          { path: 'D:\\相册\\旅行\\海边.png', mtime: now - 42 * day },
          { path: 'E:\\照片备份\\旅行\\海边.png', mtime: now - 16 * day }] });
        if (!left) groups.push({ id: 7, content_id: 'f382fa62c4e9bb4158130996edbe8466065a9abc', continued: true, size: 4 * MB, wasted: 4 * MB,
          files: ['工具箱', '图片管理'].map(name => ({ path: `D:\\工具\\${name}\\render.dll`,
            place: 'program', place_root: `D:\\工具\\${name}`, mtime: now - 18 * day })) });
        stats.scan_id = String(++scanSerial);
        const added = Number(withPhoto) + Number(!left);
        Object.assign(stats, { checked_files: stats.candidates - stats.candidate_errors - left,
          split_managed: !!left, deferred_managed_files: left, deferred_files: left, truncated: !!left,
          deferred_managed_bytes: left ? 28 * GB : 0, read_upper_bytes: left ? 28 * GB : 0, deferred_scopes: [],
          added_groups: added, supplemental_groups: (stats.supplemental_groups || 0) + added, groups: groups.length,
          wasted: groups.reduce((sum, g) => sum + g.wasted, 0) });
        if (left) stats.continuation_id = 'demo-' + stats.scan_id;
        else delete stats.continuation_id;
        updateDupCache(stats);
        return duplicateResult;
      }, (f) => ({ phase: 'full', completed_files: Math.round(total * f), total_files: total,
        confirmed: Math.floor(f * 2), bytes_done: f * (left ? 4 : 11) * GB }));
    },
    dup_scan: ({ roots, min_size_mb, split_managed, fast_references }) => job(12, () => {
      if (plan?.coverage.duplicates) {
        delete plan.coverage.duplicates.continuation_id;
        plan.coverage.duplicates.superseded = true;
      }
      duplicateResult = exampleDuplicates();
      Object.assign(duplicateResult.stats, { roots, min_size: Math.floor(min_size_mb * MB), split_managed: split_managed !== false,
        split_requested: split_managed !== false, fast_references: !!fast_references });
      if (!roots.some(root => /^[a-z]:\\?$/i.test(root))) {
        const s = duplicateResult.stats;
        Object.assign(s, { checked_files: s.candidates - s.candidate_errors, split_managed: false, deferred_scopes: [],
          deferred_files: 0, deferred_managed_files: 0, deferred_managed_bytes: 0, read_upper_bytes: 0, truncated: false });
        delete s.continuation_id;
      }
      updateDupCache(duplicateResult.stats);
      return duplicateResult;
    }, (f) => f > 0.7
      ? { phase: 'refs', searched: Math.round(f * 310), done: 1, total: 2 }
      : { phase: f < 0.3 ? 'listing' : f < 0.55 ? 'quick' : 'full', files: Math.round(f * 18233),
        done: Math.round(f * 300), total: 300, bytes_done: f * 4 * GB, bytes_total: 4 * GB }),
    dup_ai_review: () => job(4, { copies: {
      'E:\\工程\\萍萍瑜伽故事\\代码工程\\lib\\fonts\\NotoSerifJP-600.woff': { verdict: 'keep', verdict_label: '建议保留', reason: '工程的样式表引用了它' },
      'E:\\工程\\动画短片\\代码工程\\lib\\fonts\\NotoSerifJP-600.woff': { verdict: 'careful', verdict_label: '请确认', reason: '引用未查完，请先确认工程是否需要这份字体' },
      'E:\\工程\\动画短片\\代码工程\\public\\long_score.wav': { verdict: 'keep', verdict_label: '建议保留', reason: '放在 public 里，页面可能直接加载' },
      'C:\\Users\\demo\\Downloads\\long_score.wav': { verdict: 'delete', verdict_label: '更推荐删除', reason: '下载文件夹里的零散副本' },
    }, usage: { requests: 1 }, errors: [] }),
    dup_delete: ({ paths_to_delete }) => job(3, () => {
      const gone = new Set(paths_to_delete), freed = sampleTotal(paths_to_delete);
      const { stats } = duplicateResult;
      duplicateResult.groups = duplicateResult.groups.map(g => ({ ...g, files: g.files.filter(f => !gone.has(f.path)) }))
        .filter(g => g.files.length > 1);
      const locations = new Map();
      for (const group of duplicateResult.groups) {
        group.wasted = group.size * (group.files.length - 1);
        for (const f of group.files) if (f.place_root && f.refs) {
          if (!locations.has(f.place_root)) locations.set(f.place_root, new Set());
          for (const issue of f.refs.issues || []) locations.get(f.place_root).add(issue);
        }
      }
      const issues = [...locations.values()].filter(v => v.size);
      const stopped = issues.filter(v => v.has('budget') || v.has('timeout')).length;
      const coverage = { reference_locations: locations.size, reference_completed: locations.size - issues.length,
        reference_finished_with_gaps: issues.length - stopped, reference_cut_short: stopped,
        reference_protected: issues.filter(v => v.size === 1 && v.has('excluded')).length, references_complete: !issues.length };
      Object.assign(stats, coverage, { groups: duplicateResult.groups.length,
        wasted: duplicateResult.groups.reduce((sum, g) => sum + g.wasted, 0) });
      return { done: paths_to_delete, freed, failed: 0, failures: [], mode: 'recycle', dup_coverage: coverage };
    }),
    startup_list: () => startup.map((item) => ({ ...item, ai: startupAI[item.id] || null })),
    startup_set: ({ item_id, enabled }) => { const it = startup.find((x) => x.id === item_id); it.enabled = enabled; return it; },
    services_list: () => services.map((x) => ({ ...x, ai: plan && plan.ai.scopes.includes('services') && x.name === 'AdobeARMservice'
      ? { what: 'Adobe 自动更新服务', suggestion: 'disable', reason: '设为手动后仍可在应用内更新' } : null })),
    service_set: ({ name, start_type }) => ({ name, start_type, stopped: false }),
    ai_explain: ({ kind }) => job(4, () => { const result = { items: kind === 'apps' ? {
      a4: { what: '看图软件，附带资讯弹窗', suggestion: 'uninstall', reason: '常驻弹出广告资讯，可换用系统自带的照片应用' },
      a5: { what: '独立游戏', suggestion: 'optional', reason: '一年多没有运行，不玩了可以卸载，存档在云端' },
      a6: { what: 'VC++ 运行库', suggestion: 'keep', reason: '很多程序依赖它，卸载后这些程序无法启动' },
      a1: { what: '浏览器', suggestion: 'keep', reason: '常用程序' },
    } : kind === 'startup' ? {
      'hkcu_run:WeChat': { what: '微信开机自启', suggestion: 'optional', reason: '禁用后需手动打开微信，不影响收消息' },
      'hkcu_run:Steam': { what: 'Steam 游戏平台', suggestion: 'optional', reason: '禁用后需要时手动打开，开机更快' },
      'hklm_run:AdobeAAMUpdater': { what: 'Adobe 更新检查程序', suggestion: 'disable', reason: '只用于检查更新，可在 Adobe 应用内手动更新' },
      'hkcu_run:OneDrive': { what: 'OneDrive 同步', suggestion: 'keep', reason: '禁用后文件不会自动同步' },
      'hklm_run:SecurityHealth': { what: 'Windows 安全中心托盘图标', suggestion: 'keep', reason: '系统安全提醒入口' },
    } : { AdobeARMservice: { what: 'Adobe 自动更新服务', suggestion: 'disable', reason: '设为手动后仍可在应用内更新' } }, usage: {}, errors: [] }; if (kind === 'startup') startupAI = result.items; return result; }),
    history: () => !location.hash.includes('receipts') ? history : [{
      id: 'demo-receipt', time: now, kind: 'recycle', title: '移到回收站 1 项，1 项还原状态待核实',
      items: ['D:\\Example\\draft.zip', 'D:\\Example\\template.zip'], item_count: 2, freed: 80 * MB,
      details: { unconfirmed: ['D:\\Example\\template.zip'], unconfirmed_count: 1, unconfirmed_bytes: 60 * MB },
    }, ...history],
    recovery: ({ entry_id }) => {
      const existing = history.find((e) => e.id === entry_id);
      const items = (existing?.items || ['D:\\Example\\draft.zip', 'D:\\Example\\template.zip']).map((path, i) =>
        ({ path, status: i ? 'missing' : 'found', uncertain: !existing && !!i, deleted_at: i ? null : existing?.time || now }));
      return { id: entry_id, items, checked_at: Date.now() / 1000, total: existing?.item_count || items.length, time: existing?.time || now };
    },
    revert: ({ entry_id }) => {
      const row = history.find((e) => e.id === entry_id);
      if (row) row.followup = { reverted: true, reverted_at: now };
      return true;
    },
    settings_save: ({ changes }) => {
      if (changes.ai?.preset && changes.ai.preset !== settings.ai.preset) {
        const { preset, base_url, protocol, model, json_mode } = settings.ai;
        profiles.set(preset, { base_url, protocol, model, json_mode });
        const next = handlers.init().presets.find((p) => p.id === changes.ai.preset);
        changes.ai = { base_url: next.base_url, model: next.models[0] || '', json_mode: next.json_mode, protocol: next.protocol,
          ...profiles.get(next.id), ...changes.ai };
      }
      const changed = changes.ai && ['preset', 'base_url', 'chatgpt_account'].some((k) => k in changes.ai && changes.ai[k] !== settings.ai[k]);
      if (changed) {
        settings.ai_check_on_start = false;
        settings.checkup.use_ai = false;
        settings.ai.send_file_content = false;
      }
      if (changes.ai && ['preset', 'model', 'base_url', 'protocol', 'json_mode'].some((k) => k in changes.ai)) mockAIState = 'untested';
      for (const [k, v] of Object.entries(changes)) settings[k] = v && typeof v === 'object' && !Array.isArray(v) ? Object.assign(settings[k] || {}, v) : v;
      return { settings, has_key: hasKey(), has_login: hasLogin() };
    },
    exclude_path: ({ path }) => {
      settings.excluded_paths = [...new Set([...(settings.excluded_paths || []), path])];
      if (plan) for (const it of plan.items) if ((it.paths || []).includes(path)) { it.blocked = '位于你设置的排除目录中'; it.selected = false; }
      return { settings, path };
    },
    unexclude_path: ({ path }) => {
      settings.excluded_paths = (settings.excluded_paths || []).filter((p) => p !== path);
      if (plan) for (const it of plan.items) if ((it.paths || []).includes(path)) it.blocked = null;
      return { settings, path };
    },
    set_api_key: ({ key }) => {
      if (key) previewKeys.add(currentKey());
      else previewKeys.delete(currentKey());
      mockAIState = 'untested';
      return hasKey();
    },
    has_api_key: hasKey,
    save_model_key: ({ key }) => {
      settings.ai_check_on_start = settings.checkup.use_ai = settings.ai.send_file_content = false;
      return { settings, has_key: handlers.set_api_key({ key }), has_login: false };
    },
    open_ai_page: () => ({ simulated: true }),
    chatgpt_status: () => ({ accounts: previewAccounts }),
    chatgpt_login: ({ account }) => job(2, () => {
      const selected = account || `demo-${previewAccounts.length + 1}`;
      if (!account) previewAccounts.push({ id: selected, label: '演练账号 ' + (previewAccounts.length + 1) });
      Object.assign(previewAccounts.find((a) => a.id === selected), { enabled: true, signed_in: true });
      return { accounts: previewAccounts, selected, welcome: !account && previewAccounts.length === 1 };
    }),
    chatgpt_logout: ({ account }) => job(2, () => {
      Object.assign(previewAccounts.find((a) => a.id === account), { enabled: false, signed_in: false });
      if (settings.ai.preset === 'chatgpt' && settings.ai.chatgpt_account === account) {
        settings.ai_check_on_start = settings.checkup.use_ai = settings.ai.send_file_content = false;
      }
      return { accounts: previewAccounts, revoked: true };
    }),
    ai_models: () => settings.ai.preset === 'chatgpt' ? [{ id: 'demo-1', name: '示例文字模型' }, { id: 'demo-2', name: '示例快速模型' }]
      : ['ollama', 'lmstudio'].includes(settings.ai.preset) ? ['demo-local', 'demo-small'] : ['deepseek-flash', 'deepseek-v4-pro'],
    ai_test: () => ({ reply: { ok: true }, model: settings.ai.model }),
    ai_cache_info: () => ({ entries: cacheSize ? 56 : 0, bytes: cacheSize, days: 30, limit: 8 * MB }),
    ai_clear_cache: () => { cacheSize = 0; return true; },
    ai_sample_preview: () => ({ signature: 'mock', model: settings.ai.model, simulated: true, groups: sampleFiles() }),
    ai_sample_review: () => job(4, () => {
      mockAIState = 'ready';
      const groups = sampleFiles();
      for (const g of groups) {
        g.files[0].advice = { verdict: 'keep', verdict_label: '建议保留', reason: '请保留原位置的副本' };
        g.files[1].advice = g.files[1].refs ? { verdict: 'careful', verdict_label: '删前确认', reason: '引用未查完，先确认用途' }
          : { verdict: 'delete', verdict_label: '更推荐删除', reason: '另一处已有相同副本' };
      }
      return { groups, answered: 6, total: 6, errors: [], model: settings.ai.model, requests: 1 };
    }),
    pick_folder: () => 'D:\\Projects',
    resolve_folder: ({ path }) => ({ path: String(path || '').trim().replace(/^%APPDATA%/i, 'C:\\Users\\demo\\AppData\\Roaming').replace(/^%LOCALAPPDATA%/i, 'C:\\Users\\demo\\AppData\\Local') }),
    reveal: ({ path }) => ({ shown: path, missing: false }),
    open_path: ({ path }) => ({ opened: path }),
    flash_window: () => false,
    open_system_page: () => true,
    open_key_page: () => true,
    restart_as_admin: () => { throw new Error('预览模式不能重启'); },
  };

  let failedStart = location.hash.includes('retry-init');
  window.pywebview = { api: { call: async (method, params) => {
    await new Promise((r) => setTimeout(r, 40));
    if (method === 'init' && failedStart) {
      failedStart = false;
      return { ok: false, error: '演练中模拟首次连接失败。请点「重新连接」。' };
    }
    const fn = handlers[method];
    if (!fn) return { ok: false, error: '未知操作：' + method };
    try {
      const data = fn(params || {});
      if (typeof data === 'string' && jobs[data]) {
        const KIND_MAP = { ai_review_files: 'ai_review', large_ai_review: 'ai_review', apps_measure_all: 'apps_measure',
          delete_paths: 'delete', dup_delete: 'delete', insights_delete: 'delete' };
        jobs[data].kind = KIND_MAP[method] || method;
        jobs[data].synchronized = method !== 'ai_ask';
      }
      return { ok: true, data };
    } catch (e) { return { ok: false, error: e.message }; }
  } } };
})();
