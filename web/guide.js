/* Search the local help text only. A result opens a tool, never a scan or a cleanup. */
(function () {
  'use strict';
  const { h } = PX;
  const topics = [
    ['resources', 'pulse', '性能监控', '电脑变慢了，先看哪里',
      '看可用内存和提交上限，再对照 CPU、GPU、磁盘和网络的变化。待机缓存已算在可用内存里。点「AI 解读」可以先核对整机数字，再决定是否提问。', '内存不足 物理内存 RAM 性能 瓶颈 卡顿 显存 占用 实时 CPU GPU'],
    ['resources', 'meter', '性能监控', '更改悬浮窗、贴边条或任务栏读数',
      '单击悬浮窗看详情，拖动换位置，右键可直接换成贴边条或任务栏数字。在「监控选项」选配色、顺序和大小，关闭窗口后自动降低占用。', '悬浮球 浮窗 桌面小组件 贴边条 常驻 任务栏 皮肤 图标 颜色 小窗'],
    ['resources', 'sliders', '性能监控', '自选指标和温度',
      '在「监控选项 → 指标与顺序」单选或组合读数。GPU 温度来自显卡驱动，CPU 封装温度需要已有的兼容监控工具提供。横线表示没有有效读数。', '电池 电量 网络速度 上传 下载 显卡温度 传感器 处理器 读数 顺序'],
    ['resources', 'memory', '性能监控', '哪些内存可以整理',
      '只整理本次允许且持续空闲的已最小化应用主进程。不会结束进程，盘序和系统进程受保护。可随时撤回，应用重新启动需重新允许。', '一键内存清理 释放内存 允许列表 空闲 缩减工作集'],
    ['resources', 'apps', '性能监控', '这个进程在做什么，可以关闭吗',
      '按名称或 PID 搜索，点应用查看读数、来源、用途推测和保存建议。先保存再请求正常关闭。原窗口仍在且复查通过，才可另行确认强制结束，未保存的内容可能丢失。AI 只解释快照。', '任务管理器 进程详情 关闭应用 结束任务 强制退出 卡死 无响应 线程 句柄 工作集 占用 内存 子进程'],
    ['home', 'home', '首页', '第一次体检怎么做',
      '保留默认范围，先体检。结果里只看已选项，确认每一项的处理方式。关掉 AI 也能完成本地检查。', '开始 新手 入门 只读 安全 离线'],
    ['home', 'info', '首页', '扫描过程中能看到什么',
      '扫描时会先列出部分已发现的项目。可以暂停预览刷新，检查仍会继续。预览只供查看，等结果确认后再勾选。', '中间结果 进度 实时 预览 部分结果 等待 扫描中'],
    ['space', 'map', '空间分析', '哪个文件夹占了空间',
      '选中磁盘后，单击图块定位，双击进入文件夹。切换到「大小排行」可比较占比。「本层文件」只统计直接放在当前文件夹里的文件。', 'c盘满了 硬盘不足 空间不够 文件夹大小 占用图 大小排行 本层文件 磁盘容量'],
    ['space', 'history', '空间分析', '占用变化：最近哪些目录变大了',
      '在「占用变化」里重扫相同位置，按增加或减少查看明细。默认只记本次运行，需要跨天比较可在「管理」开启本机加密保存。', '磁盘空间变化 空间追踪 增长 趋势 记录 比较 变小 对比 可用空间', 'changes'],
    ['space', 'folder', '空间分析', '整目录删除前会检查什么',
      '选中文件夹后先核对目录树，确认范围和文件数。深层内容变化或读取不全时会跳过这个目录，请重新扫描后再判断。优先移入回收站。', '文件夹删除 安全检查 新增文件 目录变化 复核'],
    ['space', 'folder', '空间分析', '为什么有些位置没有读完',
      '点「查看跳过原因」或「查看未读位置」核对原因和系统错误码。管理员也可能无法列出服务专用目录，无需更改权限。文件移走或正在使用也会让统计不全。', '查看未读位置 没有权限 拒绝访问 文件变化 扫描不全 管理员 访问受限 错误 5'],
    ['space', 'shield', '空间分析', '哪些系统位置会自动跳过',
      '选择「查看跳过原因 → 自动保护」查看实际遇到的保护位置和用途。按已知路径识别卷信息、登录数据和部分服务目录，普通隐藏文件仍会统计。跳过的部分不会算作已释放。', '自动保护 查看跳过原因 系统隐藏文件 受保护文件夹 System Volume Information Defender Windows Hello'],
    ['junk', 'broom', '垃圾清理', '只清理临时文件和缓存',
      '展开一项查看位置和保留期限。程序运行时先保存工作并退出，再刷新占用状态。此处的清理会直接删除。', '清理垃圾 缓存太大 浏览器 无法删除 文件被占用 关不掉 temp'],
    ['dups', 'copy', '重复文件', '找到相同的照片或视频',
      '先选具体文件夹查重。盘序会核对文件内容。保留需要的原件和工程引用的副本，勾选前再核对路径。', '查重 相同照片 重复照片 相同文件 照片去重 副本 跨盘'],
    ['dups', 'shield', '重复文件', '为什么判定这些文件重复',
      '点开预览查看重复依据。先比较大小，再核对整份文件的 BLAKE2b 指纹。可以复制完整值。相同内容放在不同位置可能各有用途，请先核对路径。', '重复依据 文件大小 字节 内容指纹 哈希 摘要 hash md5 blake2b'],
    ['dups', 'photo', '重复文件', '查看图片和文件内容',
      '筛选图片会进入画廊。选“图片和其他内容”还可看 PDF 首页、文档摘录、压缩包目录、音视频信息和封面。点图片放大，拖动查看，方向键跨页翻组。选“仅手动”会清空预览缓存。', '预览图片 图片缩略图 画廊 看大图 放大 适应窗口 PDF 首页 文本摘录 Word Excel PPT ZIP 目录 WAV 波形 MP3 FLAC MP4 封面 本机预览 预览内容'],
    ['dups', 'folder', '重复文件', '整盘查重没有比对完',
      '在当前窗口点“继续比对”，可随时暂停。完成后看“续查新增”。退出、提权重启、更改排除项或重新查找会结束当前清单。也可缩小范围再查。', '候选文件 读取上限 比对未完成 暂缓 没查完 复查范围 16GB 继续查重 继续比对 暂停比对 续查新增'],
    ['dups', 'copy', '重复文件', '为什么可以深入比对',
      '整盘查重遇到大量程序或工程文件时，先核对目录外的文件和与它们同大小的文件。剩余候选只在程序或工程里，点“深入比对”可查看预计读取量，确认后再查。只查文件夹时不分步。', '分步比对 大批候选 优先批次 程序内部 继续比对 深入比对 查找范围'],
    ['dups', 'shield', '重复文件', '关掉程序后接着查重',
      '在“查找范围”开启“记住查重进度”。重启后点“核对范围并继续”，确认后重新列出文件、复用未变文件的摘要。中断的工程补查会标出仍匹配的位置，请再次确认。保存默认关闭，可随时清除。图片预览只在内存中缓存。', '重启 查重进度 查重缓存 清除缓存 继续比对 恢复进度 加密 摘要'],
    ['dups', 'copy', '重复文件', '同样的文件该保留哪份',
      '先看“普通文件”，勾选“显示完整路径”核对所在位置。跨盘文件可能是备份，程序和工程可能各自依赖一份。没找到引用也不能确定文件没用。', '工程引用 备份 跨盘副本 核对位置 完整路径 批量选择 构建输出'],
    ['dups', 'copy', '重复文件', '怎样预览和撤回批选',
      '展开「本页辅助选择」预览规则勾选。可跳过整组或改留另一份。应用后仍需确认才会移走文件，离开重复文件页前可撤回最近一次批选。改过的组会保留手选。', '批选 改留 撤回批选 预览规则勾选 本页辅助选择 优先保留'],
    ['dups', 'folder', '重复文件', '怎样补查项目引用',
      '在“工程引用”查看可补查的位置和跳过原因。想先看涉及普通文件的工程，可筛选“含普通位置”。可选“连续补查”或“尽量查完”，随时暂停。只在本机查阅代码、文本和配置。较大文本可另查到 16 MiB，或确认扩大到 128 MiB。文件名、相对路径和 Unity 资源标识都是线索。未发现也可能有动态加载。', '工程引用补查 引用记录 跳过原因 单独补查 连续补查 尽量查完 收起进度 补查较大文本 2 MiB 16 MiB 128 MiB Unity GUID 路径 源码 名称 依赖 判断用途'],
    ['dups', 'folder', '重复文件', '怎样加快查重时的引用检查',
      '先看同组有普通文件的工程。磁盘空闲时，可在查找范围开启“加快工程引用检查”，同一目录最多同时读两份小文本，读取上限保持不变。遇到按规则跳过的目录，无需反复补查。', '加快工程引用检查 查重速度 含普通位置 并行 目录 限制'],
    ['dups', 'shield', '重复文件', '查重跳过的位置怎么办',
      '点“查重跳过”查看阶段、原因和位置。受限目录请保持原有权限。盘符根目录的性能日志、OneDrive 同步暂存和已识别的安全软件目录默认受保护。文件被替换时，等编译、下载或同步结束再重新查找。已识别的 Unity 缓存、Rust 构建目录、Python 虚拟环境和 Node.js 依赖另行保护。', '读取异常 读取失败 拒绝访问 修改时间 不一致 变化 位置 跳过'],
    ['home', 'shield', '首页', '项目依赖和构建文件占用很大',
      '体检后在“仅供了解”中查看较大的开发工具目录。先核对工程、版本锁和本地包能否恢复。Rust 可复制预览命令，Python 和 Node.js 请先在独立目录验证环境能重建。', '开发工具 编程 开发缓存 Rust Cargo target debug Unity Library Python venv Node.js node_modules npm 依赖 虚拟环境'],
    ['dups', 'copy', '重复文件', '数据库和备份内容相同，可以删一份吗',
      '先在“特别留意”里核对用途。数据库可能依赖同目录下的日志，备份则用于回退。建议保留整套文件，通过所属应用管理备份。', '备份 恢复 回退 数据库 sqlite db vscdb bak backup 日志 模型 OBJ 特别留意'],
    ['large', 'big', '大文件', '整理体积最大的文件',
      '按大小或类型筛选，打开所在位置确认用途。虚拟硬盘、备份分卷和工程素材可能互相依赖，请整套核对。', '视频 安装包 压缩包 备份 虚拟机 镜像 vhd gho'],
    ['mine', 'file', '我的文件', '整理下载、旧版本和个人资料',
      '先看下载未完成、旧版本和空文件夹。打开路径看清上下文，按需移入回收站。其他账户的资料需单独确认。', '桌面 下载 文档 旧文件 过期 整理文件 个人文件'],
    ['apps', 'apps', '应用', '卸载不用的应用，核对残留',
      '先查看应用占用和最近使用情况。通过应用自己的卸载程序移除，卸载后再检查残留，保留可能要用的配置。', '软件 程序 删除应用 卸载 残留 安装包'],
    ['startup', 'power', '开机与服务', '减少开机自动运行的程序',
      '先从认识的第三方启动项入手，一次只改少量项目。看不懂的服务保持原状，遇到问题可查操作记录。', '开机慢 卡顿 自启动 后台 服务 启动速度'],
    ['history', 'history', '操作记录', '撤销设置或找回误删的文件',
      '在「找回文件」按名称搜索，点「找回这批文件」核对原位置和时间，再到回收站还原。永久删除无法从回收站还原。撤销设置前会核对当前状态。', '恢复 还原 误删 找回文件 撤销 后悔 日志 历史'],
    ['junk', 'trash', '垃圾清理', '为什么移到回收站后可用空间没变',
      '移入回收站仍会占用空间。先在 Windows 回收站检查是否有要还原的内容。清空会影响各盘已有的回收站项目，且无法撤销。', '回收站 释放空间 清空 空间没变 没有释放'],
    ['junk', 'folder', '垃圾清理', '开发工具缓存可以清吗',
      '先退出构建和测试进程，确认能重新下载依赖。Gradle、Cargo 等本地缓存可能是离线构建的必需文件。工程产物优先用构建工具管理。', '开发缓存 rust cargo gradle npm pip nuget java debug 编译 构建 target'],
    ['space', 'drive', '空间分析', '如何看待 Windows 更新和系统占用',
      '不要手动清空驱动程序库、安装缓存或更新下载。先完成更新和必要的重启，再到 Windows 设置的“存储”中查看临时文件。', 'windows更新 系统文件 驱动 winsxs 安装程序缓存 系统盘'],
    ['home', 'shield', '首页', '哪些位置没查到',
      '在体检结果里查看检查范围。占位文件不会主动下载。普通权限看不到部分系统目录时，可以保留结果并以管理员身份重启。', '管理员 提权 uac 未检查 未完成 没有权限 拒绝访问 云端'],
    ['settings', 'shield', '排除目录', '保护重要目录',
      '将要保留的位置加入排除目录，避免误选上级文件夹。添加后建议重新扫描。', '排除 白名单 忽略 不要删除 保护', 'exclude'],
    ['settings', 'scan', '体检与文件', '调整自动勾选门槛',
      '分数只影响允许自动选择的项目。个人资料和需单独选择的项目会继续保留，处理仍需确认。', '评分 门槛 自动勾选 旧文件 个人位置', 'scope'],
    ['settings', 'gear', '常规与外观', '切换主题或调整启动权限',
      '可以选择浅色、深色或跟随系统。还可以调整启动时是否请求管理员权限。', '主题 深色 浅色 外观 快捷方式 权限', 'general'],
    ['settings', 'gear', '常规与外观', '收起到托盘后怎样返回',
      '默认点 × 收起，任务继续。点击任务栏右侧的盘序图标或再次打开即可返回。右键图标可以退出，也能在「常规与外观」更改关闭行为。', '系统托盘 图标 找不到窗口 最小化 后台运行 关闭 停止并退出', 'general'],
    ['settings', 'info', '关于与更新', '查看版本与本地数据位置',
      '点左上角版本号可查看上次成功检查时间和下次计划。自动更新和仅提醒会在启动后检查，5 分钟内再次打开会先沿用结果。这里也能查看本地数据位置。', '版本 升级 更新 本地数据 许可 自动检查 启动 频率', 'about'],
    ['settings', 'info', '关于与更新', '自动更新或下载新版盘序',
      '在新版弹窗里就能看下载进度，选择立即更新并重启盘序，也可以稍后处理。重启前先完成当前任务。重启失败时可以重试或仅下载并校验。Windows 可能提示未知发布者，有疑问可取消。', '安装程序 自动更新 立即更新 重启 未知发布者 后台 检查更新 升级包 便携版 下载更新 文件校验 sha256 更新包', 'about'],
    ['settings', 'lock', '设置', '本地检查和 AI 复核有什么区别',
      '首页可单次跳过 AI 复核。启用后可逐项控制要分析的摘要。启动连接检测是独立选项，只发固定测试消息，可在设置中关闭。', '隐私 数据 上传 联网 模型 离线 本地 ai 配置 额度 密钥', 'ai'],
    ['settings', 'spark', 'AI 与隐私', '重启后为什么显示 AI 已配置',
      '“AI 已配置”表示这次启动后还没有连接结果。关闭启动检测后，盘序会等到你实际使用 AI 才更新状态。点顶栏可立即检测，也能开启下次启动检测。检测可能消耗少量额度。', '自动检测 已连通 未检测 待验证 重启 未连通 更新 登录 连接状态 测试', 'ai'],
    ['settings', 'drive', 'AI 与隐私', '如何连接本机模型',
      '启动本机推理服务并加载模型。选“本机模型”，核对地址后点“读取本机模型”，再选模型、测试连接。离线使用前请确认没有云端转发。', 'Ollama LM Studio 本地模型 llama.cpp 端口 推理服务', 'ai'],
    ['settings', 'spark', 'AI 与隐私', '如何使用 ChatGPT 或 Claude 订阅',
      'ChatGPT 通过系统浏览器授权，是否可用以你的账号和工作区为准。Claude 网页订阅可用“手动咨询”生成数字摘要，检查后再复制到网页。', 'ChatGPT Pro Plus Claude 授权 登录 订阅 管理用量 手动咨询', 'ai'],
    ['settings', 'spark', 'AI 与隐私', '用示例试复核',
      '选好模型后，预览三组虚构副本再发送。最多请求一次，不读取你的文件，不改动勾选。可在此调整体检请求上限或清空 AI 缓存。', '试用 AI 模型测试 请求上限 复核明细 试复核 额度 缓存', 'ai'],
    ['history', 'info', '操作记录', '还原状态待核实是什么意思',
      'Windows 暂时没有提供可确认的回收站记录。先不要清空回收站，在操作记录中核对原路径、处理时间和大小，再到回收站按原位置查看。', '还原待核实 回收站记录 恢复文件 确认状态'],
  ].map(([page, icon, tool, title, tip, keywords, section]) => ({ page, icon, tool, title, tip, keywords, section }));

  const normal = (value) => String(value || '').normalize('NFKC').toLowerCase().replace(/[\s:：?？、]+/g, '');
  function find(query, page) {
    const tokens = String(query || '').trim().split(/\s+/).map(normal).filter(Boolean);
    const matches = [];
    for (const entry of topics) {
      let rank = entry.page === page && !tokens.length ? 1 : 0;
      for (const token of tokens) {
        if (normal(entry.tool).includes(token)) rank += 6;
        else if (normal(entry.title).includes(token)) rank += 4;
        else if (normal(entry.keywords).includes(token)) rank += 3;
        else if (normal(entry.tip).includes(token)) rank += 1;
        else { rank = -1; break; }
      }
      if (rank >= 0) matches.push({ entry, rank });
    }
    return matches.sort((a, b) => b.rank - a.rank).map((m) => m.entry);
  }

  function open(query = '') {
    if (document.querySelector('.backdrop') || document.body.classList.contains('drawer-open')) return;
    const input = h('input', { type: 'text', 'aria-label': '搜索工具与帮助', autocomplete: 'off',
      placeholder: '试试“C 盘满了”“误删”“开发缓存”', role: 'combobox', 'aria-expanded': 'true',
      'aria-autocomplete': 'list', 'aria-controls': 'tool-suggestions' });
    input.value = query;
    const list = h('div.tool-suggestions', { role: 'listbox', id: 'tool-suggestions', 'aria-label': '本地帮助结果' });
    const status = h('span.small.muted', { role: 'status' });
    const body = h('div.guide', h('div.guide-field', PX.icon('search'), input),
      h('div.guide-note', status, h('span.small.muted', '本地搜索，不调用 AI')), list);
    const dlg = PX.modal({ title: '工具与帮助', body, wide: true, initialFocus: input, actions: [
      { spacer: true, node: h('span.small.muted', '↑ ↓ 选择　Enter 打开工具　Esc 关闭') }, { label: '关闭' }] });
    dlg.box.classList.add('tool-guide');
    let entries, active;
    const visit = (entry) => {
      if (!entry) return;
      dlg.close(false);
      if (entry.section === 'changes') PX.space.changes();
      else PX.go(entry.page, { top: true, section: entry.section });
      document.getElementById('main')?.focus({ preventScroll: true });
    };
    const select = (index, scroll) => {
      list.children[active]?.setAttribute('aria-selected', 'false');
      active = index;
      const option = list.children[active];
      if (!option) { input.removeAttribute('aria-activedescendant'); return; }
      option.setAttribute('aria-selected', 'true');
      input.setAttribute('aria-activedescendant', option.id);
      if (scroll) option.scrollIntoView({ block: 'nearest' });
    };
    const draw = () => {
      entries = find(input.value, PX.currentPage());
      PX.clear(list);
      status.textContent = entries.length ? `${entries.length} 条建议 · 选择后只打开页面` : '没有匹配的工具，试试其他关键词';
      entries.forEach((entry, i) => {
        list.appendChild(h('div.tool-suggestion', { role: 'option', id: 'guide-opt-' + i, 'aria-selected': 'false',
          onclick: () => visit(entry), onmousedown: (e) => e.preventDefault() }, PX.icon(entry.icon),
        h('div', h('b', entry.title), h('div.small.muted', entry.tip)), h('span', entry.tool, PX.icon('chev'))));
      });
      if (!entries.length) list.appendChild(h('p.muted', '可搜索“清理”“相同照片”“找回文件”或“隐私”。'));
      list.scrollTop = 0;
      select(entries.length ? 0 : -1, false);
    };
    input.addEventListener('input', draw);
    input.addEventListener('keydown', (e) => {
      if (e.isComposing || e.keyCode === 229 || !entries.length) return;
      if (e.key === 'Enter') { e.preventDefault(); visit(entries[active]); }
      else if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
        e.preventDefault();
        select((active + (e.key === 'ArrowUp' ? -1 : 1) + entries.length) % entries.length, true);
      }
    });
    draw();
    input.select();
  }
  PX.guide = { find, open };
  if (typeof document !== 'undefined') document.addEventListener('keydown', (e) => {
    if ((e.ctrlKey || e.metaKey) && !e.shiftKey && !e.altKey && !e.isComposing && e.key.toLowerCase() === 'k') {
      e.preventDefault();
      if (!e.repeat) open();
    }
  });
})();
