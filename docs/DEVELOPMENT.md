# 开发说明

盘序是一个 Python 后端加原生 JS 界面的 Windows 桌面程序：pywebview 打开 WebView2 窗口，界面通过 `Bridge.call` 调用后端，没有本地 HTTP 服务。设计取舍见 [DESIGN.md](DESIGN.md)，工程约定见 [AGENTS.md](../AGENTS.md)。

## 从源码运行

```powershell
python -m pip install -r requirements.txt
python run.py              # --debug 打开 WebView 开发者工具
python run.py --sandbox    # 演练环境（默认在 %LOCALAPPDATA%\PanXu\sandbox，也可以指定文件夹）
python run.py --sandbox --monitor    # 从模拟的原生性能悬浮窗开始
```

双击项目根目录的 `启动盘序.cmd` 会优先查找 `.venv`，再检查 PATH 上的 Python。依赖齐全时用同一环境的 `pythonw` 启动源码，没有 `pythonw` 时保留控制台。源码环境不可用时，只尝试文件清单与源码版本一致的 `dist\PanXu`，否则提示安装依赖。窗口启动错误会提示并写入 `%LOCALAPPDATA%\PanXu\panxu.log`。

**桌面演练**只在专用演练目录内生成小型数据文件。C、D 盘样例总计不超过 48 MiB，应用和服务由模拟登记提供。只有开发测试需要程序占位文件或超大稀疏文件时才显式使用 `tools.sandbox_fixtures.FullSandbox`。运行 `tools/sandbox_e2e.py` 默认使用该压力数据，退出后自动移除，使用 `--keep` 时请预留独立的 NTFS 临时目录。

桌面演练使用模拟模型和内存账号，不复制真实 Key 或登录状态，不打开授权页。新增访问系统状态的代码（路径、注册表、服务、进程、命令）必须能注入假实现，并在 `sandbox.py` 里提供模拟。 真实模式保留原单实例互斥量和提权交接，演练模式使用独立的单实例互斥量。先检查对应窗口，再打开配置或建立演练目录。首次建立只接受空目录。重建前同时核对标记、模拟盘、链接和状态数据。

## 项目结构

```text
panxu/
  app.py          启动：真实与演练各自单实例、管理员重启交接、pywebview 窗口、关闭前确认
  api.py          界面调用的全部操作（唯一入口 Bridge.call）
  jobs.py         后台任务、进度、取消
  winapi.py       Win32 调用（回收站及其 $I 记录、DPAPI、已知文件夹、版本信息……）
  paths.py        路径策略：环境变量、匿名化、受保护位置
  fsops.py        遍历和删除（不穿越链接），移到回收站并核对是否真的进了回收站
  junk.py         垃圾清理规则与执行
  devcache.py     工具缓存位置、文件格式、构建目录识别和只读建议
  scanner.py      空间扫描、目录覆盖标记、按原因限量保留本机读取示例
  space_protection.py  仅按可信基准目录匹配的自动跳过范围和本机说明
  knowledge.py    内置的位置知识（决定哪些不必问 AI）
  duplicates.py   重复文件：位置、工程引用检查、每份副本的风险
  preview.py      当前查重分组的本机预览、内容复验和 Windows 图像解码
  references.py   工程文本遍历、嵌套位置共享、分轮预算和续查
  reference_match.py  文件名、相对路径和 Unity 资源引用的匹配与去重
  duplicate_index.py  已核对文件的摘要、工程文本未命中记录和加密的中断范围
  live_scan.py    只读阶段预览，限制条数和发送频率
  file_review.py  文件规则的私有版本索引与用户确认的目标标记
  folder_review.py  整目录扫描标记、确认凭证、执行复查和拆分处理
  space_change.py 清理前后按本机卷核对可用空间
  space_history.py  已完成空间扫描的有界目录比较与可选的本机加密记录
  update_restart.py   普通权限进程接收本次更新，等待旧窗口退出
  startup.py      开机启动项
  services.py     服务
  itemfacts.py    交给 AI 之前程序自己查的事实（属于哪个应用、是否正在运行）
  ai_client.py    HTTPS API 服务及本机回环模型接口
  chatgpt_auth.py 浏览器授权、PKCE、回调校验和身份令牌验证
  chatgpt_callback.py  浏览器回调状态页，固定文案，不回显参数
  chatgpt_accounts.py  Windows 加密账号存储、并发刷新和撤销
  chatgpt_client.py    可见模型列表与文本 Responses 请求
  ai_health.py    后台连接检测、启动授权复核、订阅暂停和异步结果顺序
  analyst.py      AI 分析流程、文件和重复文件复核、问 AI、缓存
  review_budget.py  复核任务请求计数与失败停止条件
  review_sample.py  固定虚构副本与一次结构化复核
  updater.py / downloads.py  正式版查询、校验、移除已核实的本地下载包
  auto_update.py / refresh.py  运行期间的检查计时、下载记录和切换交接
  installation.py / update_recovery.py  当前目录核验、恢复可证实的本次更新残余
  checkup.py      一键体检、清理方案、评分、执行
  windowing.py    本程序窗口的统一顶栏控制与 Windows 边框兼容
  window_exit.py  窗口关闭确认和安全停止
  resource_monitor.py  共用采样线程、短期趋势、快照和整理请求
  resource_metrics.py  Windows 内存、CPU、GPU、磁盘、网络和本程序的独占内存
  resource_apps.py     桌面进程身份、窗口、活动和同一句柄上的执行前复查
  resource_policy.py   实例授权、空闲观察、冷却与建议
  resource_tasks.py    进程用途、读数解释与分步关闭条件
  resource_meter.py    Win32 小窗、菜单、显示器和桌面常驻
  meter_styles.py      共享图形指令、数据格式和布局
  native_tray.py       Windows 通知区图标、回调与资源生命周期
  resident.py          窗口与原生监控的短时数值交接
  resource_thermal.py  可选的本地 CPU 和 GPU 温度来源
  meter_drawing.py     悬浮窗的双缓冲绘制
  view_cache.py   隔离的 WebView2 临时目录
  handoff.py      提权交接的临时结果与过期清理
  insights.py     我的文件
  apps.py         已安装的应用、卸载、残留
  icons.py        程序图标
  sandbox.py      演练环境
  oplog.py        操作记录（开始、进度、结果三步写入，被打断也有记录）
  settings.py     设置与密钥
web/              界面（原生 JS，无构建步骤；启动时内联成一个页面）
  guide.js        工具与帮助检索、键盘导航和设置入口
  ui.js           共享选择、容量估计、对话框和列表控件
  live-scan.js    各页共用的阶段预览、暂停刷新和阶段切换
  ai-status.js    本次连接状态、立即检测和独立的启动检测设置
  update-status.js    更新状态、模式、手动下载与本机文件管理
  update-dialog.js    弹窗内的进度与一次性重启选择
  space-chart.js / space-history.js  占用图、保护位置与读取详情、同范围比较
  page-dups.js    查重范围、待比对清单、暂停和分组复核
  page-resources.js   监控选项、授权和单次整理明细
  resource-chart.js   按实际采样间隔绘制的性能趋势图
  dup-preview.js  列表与画廊共用的预览队列、单组预览和跨页键盘导航
  review-ui.js    AI 复核数据预览与结果说明
  app.css         主题、窗口和各工具布局
  results.css     体检、查重概览、读取原因和引用补查
  dup-references.js   引用工作区、跨页面进度和暂停
  model-connections.js / connections.css   模型设置和手动咨询
  checkup.css     首页体检、检查覆盖、确认清单
web/dev/mock.js   浏览器预览用的假后端，不会打包
installer/PanXu.nsi    当前用户安装、升级和卸载
docs/QuickStart.html   无脚本的离线使用指南
tools/            开发、检查和打包工具
web/mark.svg      应用栏和启动页内联的主图标，也是 Windows 大图标的原稿
assets/panxu-small.svg  16、20、24 像素专用小图标
assets/panxu.ico  十档 Windows 图标，程序、托盘、安装器、卸载器和安装侧栏共用
tests/            单元测试（只用临时目录里的夹具）
```

改动图标原稿时，在开发环境安装 `resvg-py==0.6.0`，运行 `python tools/make_icon.py` 并提交更新后的 ICO 和离线指南。`python tools/make_icon.py --check` 会核对十档输出和离线指南中的内嵌图标。普通打包和程序运行都不需要渲染工具。安装侧栏直接读取 ICO 的 256 像素图层。

## 测试和检查

大目录回归可以分别运行 `python -B -m tools.benchmark_workspace folder` 和 `python -B -m tools.benchmark_workspace inventory`。默认各生成 100 万条虚构元数据，支持 `--items 10000` 快速验证。前者核对前 200 名、同大小顺序和剩余容量，后者核对索引体积、界面序列化量及替换检测。分别启动新进程，避免前一次运行的内存高峰影响读数。耗时仅含合成数据处理，真实扫描还受磁盘和系统调用影响。

```powershell
python -W error::ResourceWarning -m unittest discover -s tests -q   # 后端
node tests/test_ui.cjs                                              # 界面逻辑与交互，另用 node --check 检查脚本语法
python tools/build_preview.py preview.html --page home              # 用假数据生成某个页面的预览（加 #sandbox 显示演练提示条）
python tools/ui_harness.py                                          # 浏览器里把真实界面接到演练环境的真实后端：http://127.0.0.1:8766/
python tools/ui_harness.py --dup-budget-mb 4 --stage-delay 0.5       # 缩小演练盘首轮预算，复现待比对、暂停与续查
python tools/ui_harness.py --ref-budget-mb 0                         # 首轮不查工程引用，模拟用户选择一个位置补查
python tools/ui_harness.py --native --stage-delay 2                  # 同一演练后端的原生窗口；阶段延时便于验证跨页进度
python tools/ui_harness.py --resume-demo                             # 模拟普通体检后提权交接与补查，不请求真实 UAC
python tools/ui_harness.py --ai-status-demo missing                  # 缺配置提示；error/ready 模拟失败/成功，不联网
python tools/sandbox_e2e.py                                         # 模拟模型，默认无网络
python tools/sandbox_e2e.py --live                                  # 仅在获准时，用实际 API 或本机模型处理演练数据
python tools/real_check.py --no-dups --compare-space                # 各根目录复扫一次，核对两次变动合计、导航和默认无落盘
python tools/real_check.py --all-duplicates                          # 关闭自动分步，首轮仍遵守同一读盘上限
python tools/real_check.py --fast-references                          # 可选，自动核对引用时允许同目录两份小文本并读
python tools/real_check.py --continue-duplicates                     # 可选，在同一进程继续比对剩余候选，可能大量读盘
python tools/real_check.py --continue-duplicates --continue-references --reference-passes 160  # 可选，进一步按批补查工程引用
python tools/real_check.py --continue-duplicates --continue-references --large-references --reference-passes 200  # 可选，共用轮次上限
python tools/real_check.py                                          # 在真实电脑上只读地跑一遍体检，列出方案和可疑之处，不删除也不修改任何东西
```

改了规则、检测或自动勾选后，跑一次 `real_check.py`，报告里不能有「严重」。报告含有你自己的路径，以 `real-check-` 开头的文件不会被提交。

Windows 专有的行为（回收站、UAC、注册表、WebView2）只能在 Windows 上确认；打包成功、演练环境通过都不等于 Windows 验收通过，验收按 [ACCEPTANCE.md](ACCEPTANCE.md) 走。

整目录与变化追踪可优先运行 `python -B -m unittest discover -s tests -p "test_folder_review.py"` 和 `python -B -m unittest discover -s tests -p "test_space_history.py"`。在桌面演练中选择一个文件夹，确认框出现后向其中加入模拟文件，核对保留原因，再重扫看差额。同一位置也应能在多盘体检和单独扫描间比较。只在演练环境或临时夹具中更改文件。实机 `--compare-space` 使用临时数据目录，额外复扫每个可用范围，对比统计只输出合计，体检主报告仍可能有个人路径。

### 性能监控回归要点

- `python -B -W error::ResourceWarning -m unittest discover -s tests -p "test_resource*.py" -q` 覆盖测量差值、计数器缺失、进程身份、撤回、休眠、整理、关闭复查和 AI 摘要。用同一命令将文件模式改为 `test_resident.py` 验证原生常驻、图标释放、温度来源、指标顺序和交接竞争。`node tests/test_ui.cjs` 同时验证曲线、搜索、授权、两次确认、重复点击和页面离开。
- `python tools/build_preview.py preview.html --page resources --theme dark` 生成离线样例。地址末尾加 `#ramlow-nogpu` 模拟内存紧张和显卡缺少读数。浏览器演示不启用 Windows 悬浮窗。用 `python run.py --sandbox` 验证实际窗口和原生菜单。
- 实机基准记录处理器数、刷新间隔、窗口状态、是否为演练数据和测量时段。主进程和它启动的 WebView2 子进程按 USS 分开测量，不相加共享工作集，不把虚拟提交量当常驻内存。核对空闲收起后无界面子进程，再打开主窗口，应保留最近整机趋势并重新观察应用。检查有勾选、任务、设置页未保存的输入、过期快照的提问草稿或临时允许时保留工作。另测四边停靠与任务栏多图标切换、放大预览和返回设置。
- 自动测试只使用假进程。Windows 整理验证另建专用的可丢弃窗口程序，限制为该次创建的实例，检查工作集、进程存活和已知内容完整性。禁止拿使用中的真实应用试整理。核对记录只保留测试数字，无须提交进程表或截图。
- 演练中「素材查看器」接受正常关闭，「示例浏览器」保留主窗口以便验证二次确认。实机只用专门创建、会自行退出且无用户数据的窗口测试关闭。核对正常退出、保存对话框拦截、取消确认和原窗口仍在时的独立强制结束。

### 体检界面回归要点

- 用 `build_preview.py` 生成首页，加 `#ai-manual`。确认“AI 已配置”没有警告，顶栏只改启动检测时不会触发请求，手动检测后能看到结果。模拟重启时分别覆盖授权暂停、授权更换、自动检测关闭、真实复核先返回和重复初始化。确认设置页与顶栏同步。
- 在空间页加 `#admin`，从「查看跳过原因」检查「自动保护」、错误码、位置筛选。旧体检不能套用后来扫描的路径，提权交接必须说明样例来自提权前。`SpaceScan` 的计数与本机明细分开返回。`real_check.py` 只审核数量和覆盖标记，报告不写入这些位置的样例。
- 检查「设置 → 关于与更新」的盘序标志、Liss 署名、版本和离线指南。窄窗口下要能访问更新和体检范围操作。

使用上面的预览或演练工具。操作性测试只使用演练数据。

- 在 1040 × 700 和 1320 × 860 下切换浅色与深色。按 `Ctrl+K` 搜索「排除目录」，回车后进入对应分类，按 `Ctrl+F` 搜索有列表搜索框的页面。
- 用 `--ai-status-demo missing` 检查「先用本地功能」。用 `--ai-status-demo ready` 验证「仅本地检查」不会改写保存的 AI 复核开关，结果应注明本地检查。
- 从首页勾选、工具页取消，再反向操作。筛掉的勾选应有数量提示，确认框能核对完整清单，初始焦点在取消。移入演练回收站后检查记录，确认没有把移入量算作已释放。
- 演练盘新增符合条件的旧临时文件后重扫，核对首页和垃圾页同步撤回该规则的旧勾选。重新手选后无变化地重扫，检查选择保留。中途停止体检后，旧方案不得套用新扫描边界。
- 手选一份副本，改变优先保留方式，再按规则补选。已有选择、工程素材和隐藏组不应被改动。空间分析中搜索后切换关键词，确认底栏只统计当前结果，父子目录不重复计量。
- 演练体检到达查重上限后，在「重复文件」手选一个副本，暂停再继续，回首页看进度。核对侧栏、首页与查重页的剩余数量、每轮与累计新增、手动勾选及原方案。单独重查时首页应保留旧范围和指向新结果的入口。
- 用 `--ref-budget-mb 0` 运行演练后端，先暂停一批，再改查另一个位置。检查上一批未完成的位置可从「待补查」重查。重新比对或更改排除时清除旧进度，同一轮结果应在首页、工具页与手动咨询中一致。
- 在重复文件预览页加 `#manyrefs`。先看 504 个优先候选和 734 个内部候选，确认只比对第一类后仍能深入比对第二类。关闭分步后确认框默认选全部。用 `#refgaps` 核对「含普通位置」选择的工程、按钮数量和单个确认范围。暂停读盘时保留未完成的整批，移走最后一对中的一份后更新工程位置数。
- 真实机器只读验证默认停在首轮。显式加 `--continue-duplicates` 会继续完成已列出且能读取的同大小候选，校验已核对、候选内异常和待比对三者之和等于候选总数，并确认原方案未变。目录扫描遗漏、文件变化和工程引用上限单独统计。私有的路径、待查队列、报告与截图不能入库。
- `--continue-references` 只核对有机会继续的工程，默认总上限 40 轮。可显式传 `--reference-passes 1..240`，每轮不超过 2 万个支持的文件、200 MiB、约 45 秒。没有新进展会停。分别核对完成、仍有跳过、不可访问和剩余数量。嵌套位置的文件计数不能相加。
- `--large-references` 需要 `--continue-references`，普通文本完成后在剩余轮次内继续核对 2 MiB 以上、16 MiB 以内的受支持文本。只使用同次查重中可补查的位置。两个阶段的记录可能重叠，累计查完位置只加第二阶段新增完成的部分。每轮仍受相同限制。
- 只有再加 `--extended-references` 才会把单份文本上限扩大到 128 MiB。核对 `final_states` 各状态总和加首轮完成数等于位置总数。各原因可以重叠。日志和真实报告仅留在本机。

- `real_check.py --ai` 会向配置的模型发送实机摘要。只读验收无需这个开关。它和 `sandbox_e2e.py --live` 都不读取 ChatGPT 订阅凭证，不向本机服务转交云端环境密钥。没有真实授权时用离线演练和单元测试。
- 桌面演练从「设置 → AI 与隐私」依次检查 API、本机模型、ChatGPT，通过虚构副本核对 AI 单次请求、未答项和保护原因。验证退出同一账号再登录时关闭三项外发许可。真实账号只由用户在浏览器确认授权，登录提示页、授权回调和模型请求分别记录验证范围。
- 在重复文件的浏览器演示页加 `#manyphotos` 可模拟 6,000 组图片。每页 40 组，列表和画廊共用预览队列，后台最多同时读取两份文件。PDF 缩略图和首页共用一个渲染名额，等待 PDF 时可用另一名额显示新进入视口的照片。普通缩略图逐个读取，打开详情后暂停派发列表任务。视口上下各预留 96 像素，快速滚动时等待停稳。详情可跨页，切换防抖 65 毫秒，停留后最多预取前进方向的一组（限 12 MiB，不预取 PDF）。手动模式关闭自动预览和预取。
- 本机预览只接受本次查重的批次、组号、内容摘要和副本序号。首次读取须核对文件身份、时间、大小、保护规则和内容摘要。按 Windows [FILE_BASIC_INFO](https://learn.microsoft.com/en-us/windows/win32/api/winbase/ns-winbase-file_basic_info) 的 ChangeTime 及身份、版本信息重新检查缓存命中，缺少可靠标记时重读。缓存至多 64 条，估算结果负载不超过 12 MiB，条目满 180 秒后不再复用。切换扫描、排除项或预览设置、离开页面时失效。只缓存处理过的结果，不把预览内容发给 AI 或写入日志、操作记录。
- `duplicate_index.DuplicateIndex` 仅用于减少重复读取。缓存键包含文件系统身份、大小、修改时间及采样/全文阶段。打开句柄后，命中与新读取均复查身份和变更时间。缺少可靠标记、硬链接、非固定盘和不支持的文件系统都走原始读取，过期或失效的摘要不能绕过读取预算。处理前 `verify_group` 不能用缓存。
- 跨次进度默认关闭。独立接口 `dup_cache_configure` 开启后，`duplicate-index-v1.bin` 以当前用户 DPAPI 加密，最多 10 万条、6 MiB，摘要有效期 14 天。比对阶段约每 30 秒在批次边界检查是否保存，取消和比对结束时也保存。只记未完成范围的参数、目录身份和待查数，前端看不到目录身份，也不能指定恢复路径。`dup_recover` 在确认后检查当前磁盘、目录身份，再重新枚举和核对。不同用户提权时仅使用内存。清除或更改排除项使旧写入失效。
- `preview.client_policy()` 同时供本机读取和 `ui_bundle` 使用。预览来源上限通常为 64 MiB，GIF 与 PDF 为 32 MiB，SVG 源码为 8 MiB。WIC 串行解码。JPEG 最多 1 亿像素，其他格式最多 3,600 万并按位深核算解码预算，任一边最多 32,768。GIF 在调用 WIC 前裁成一帧，ICO 选最大有效图像。图标内嵌的 PNG 先核对尺寸再直接解码，DIB 保留单帧目录与掩码。缩略图和大图长边最多 192 与 1,440 像素，桥接前分别限制到 128 KiB 和 2 MiB。原始输入缓冲区仅复用至 16 MiB，用后清零，离开页面释放。以上数字不代表进程总内存。
- PDF 仅在 Windows 运行，使用 [Windows.Data.Pdf](https://learn.microsoft.com/en-us/uwp/api/windows.data.pdf.pdfpagerenderoptions) 将第一页转为两种大小的 PNG，共用一次缓存验证。独立进程只接收管道中的文件字节，无路径、密码或本地服务器。设置 512 MiB 进程提交量限制与 8 秒超时，不提供编辑或交互式文档功能。它不构成权限隔离。
- 普通文本最多展示 3,000 个字符，SVG 只展示纯文本代码。ZIP 系列最多列 12 项，目录上限 512 KiB、4,096 项。DOCX、PPTX 的正文或 XLSX 可见表名只处理指定 XML 部件，解压预算 1 MiB，不跟随链接。PCM WAV 只采样至多 96 列。MP3、FLAC 仅读取开头最多 2 MiB 的标签和封面，封面只接受经二次编码的 JPEG/PNG。MP4 系列最多走查 128 个容器头，跳过媒体数据。
- 受支持磁盘上，只有在完整摘要、文件系统身份、变更时间、大小、修改时间与有效期均吻合时，文本、ZIP 目录和媒体信息才允许短读取。保留读取前后及解码后复验。没有可靠记录时，64 MiB 以内重新核对完整内容，超出则只展示文件信息。删除前始终重新比对。
- 浏览器预览可用 `#retry-init` 模拟第一次连接失败，用 `#update` 和 `#update-setup` 核对免安装版和安装版更新选择，追加 `-preparing`、`-metered` 或 `-blocked` 查看准备、计费网络和暂停状态，用 `#recent-check` 和 `#update-setup-admin-retry` 核对启动时复用缓存和管理员首次重启失败，用 `#receipts` 查看无法核实还原状态的操作记录。切换片段后重新加载页面。预览中的账号、更新和下载都是模拟的。

## 打包和发布

请使用独立环境。开发构建可以单独执行 `.\build.ps1`。正式发布时使用与 [第三方清单](../licenses/third-party/manifest.json) 一致的运行环境，先在干净源码目录执行下列命令。把 `$nsis` 替换为实际的 NSIS Unicode 3.13 编译器路径。

```powershell
python -m pip install -r requirements.txt pyinstaller
$nsis = 'C:\Program Files (x86)\NSIS\makensis.exe'
.\build.ps1 -VerifyRelease -MakeNSIS $nsis
$version = python -c "import panxu; print(panxu.__version__)"
python tools\package_smoke.py "dist\PanXu-$version-win-x64.zip"
.\tools\installer_smoke.ps1 -MakeNSIS $nsis -Package .\dist\PanXu
Get-FileHash -Algorithm SHA256 "dist\PanXu-$version-win-x64.zip", "dist\PanXu-$version-setup-x64.exe"
```

- `build.ps1` 默认跑后端测试，再构建文件夹版、ZIP 和校验清单。传入 `-MakeNSIS` 才构建安装程序。旧 `dist\PanXu` 会被改名保留，已有的同名发行包会让本次输出改到新的 `rebuild-*` 目录，验收时使用脚本最后打印的实际路径。保留旧版本的 `userdata`。
- `tools/release_files.py` 从同一份清单生成打包、安装和卸载操作。拒绝链接、用户数据和危险文件名。`-VerifyRelease` 对照清单核对原生库、Python 归档、许可和构建工具，升级依赖后要先核实来源与再分发条件，更新 [第三方说明](../THIRD_PARTY_NOTICES.md)。
- `package_smoke.py` 给临时解压文件逐个添加 Internet 来源标记，再用独立演练目录打开窗口。对话框不算通过，启动后还会核对文件内容。发布前检查 Windows 安全中心是否有与该程序有关的拦截。如有，停发该构建，保存摘要和事件供调查，不还原隔离项或关闭防护。`installer_smoke.ps1` 使用相同逻辑编译隔离安装程序，在临时目录、临时快捷方式和独立 HKCU 项中核对锁、降级防护、修复、文件摘要和卸载。还要按 [验收清单](ACCEPTANCE.md) 核对交互，记录实际运行和未验证的环境。
- 版本号在 `panxu/__init__.py`。同步 [更新记录](../CHANGELOG.md)、README、预览数据、第三方说明和清单中的核对范围。用 `tests/test_documentation.py` 检查版本、链接、离线指南和界面入口，发行包内的真实依赖仍由 `-VerifyRelease` 复查。确认 `main` 与验收版本内容一致后创建 `v<版本>`，先将 ZIP、安装程序及 `PanXu-<版本>-SHA256SUMS.txt` 上传到草稿。重新下载比对两个包和清单，确认安全扫描结果，再发布正式版。发布后通过匿名最新版本接口检查资产摘要，并从公开地址复核。

### 发布前核对跨版更新

先用上一版签名清单验证旧 ZIP，在独立临时目录解压。构建时给 `build.ps1` 增加 `-UpgradeFrom '旧版解压目录\PanXu'`，指向该免安装文件夹。新安装器只认识本次发行清单中的精确路径，旧文件少一条也可能被识别为额外内容并中止自动更新。这个参数只做差集检查，不会把旧目录提供的路径添加到可删除范围。

自 2.15.0 起，发布环境用独立构建目录显式安装 `cryptography==50.0.2` 和 `MarkupSafe==3.0.3`，同时安装项目依赖及构建工具。仅由其他包间接安装时，pip 可能省去 `.dist-info/REQUESTED`。即使版本相同也要检查上一版实际文件布局。日后升级依赖或移除旧文件时，应先审查差异和迁移方式。不要用空文件占位、通配删除或关闭未知文件检查来通过测试。

随后把上一版和本版的正式载荷分别编译为同一随机 `PX_TEST` 标识的隔离安装器，按 `installer_smoke.ps1` 的方式在专用临时目录验证安装版与免安装版升级。核对全部文件、卸载注册、快捷方式和残留。此项补充常规的故障与回退测试。

### 离线核对发行包

如果想独立核对下载，可以使用已信任的盘序源码及安装了 `cryptography` 的 Python。先保存[下载站的签名清单](https://panxu-dl.lumaliss.com/stable.json)或[作品站备份](https://heroliss.github.io/liss-works/updates/panxu/stable.json)，并从发布记录确认预期版本。用实际版本号和原始文件名替换示例中的值。在源码目录执行，最后可仅列一个下载文件。

```powershell
$version = python -c "import panxu; print(panxu.__version__)"
python tools\verify_download.py --manifest .\stable.json --version $version "dist\PanXu-$version-setup-x64.exe" "dist\PanXu-$version-win-x64.zip"
```

这个命令只读本地文件，用 `panxu/updater.py` 固定的公钥验签。签名、指定版本、名称、长度和 SHA-256 全部匹配才会成功。它不需要发布私钥，不下载、不执行、不解压文件。签名能证明与该密钥签发的版本一致，无法判断是不是最新版、发布者的真实身份或文件是否安全。新版发布后，旧版需要当时保存的签名清单。

### Windows 代码签名检查

`build.ps1 -VerifyRelease` 在生成最终摘要前，还会核对 ZIP 中的主程序与待安装主程序是否一致，并检查实际的 Windows Authenticode 签名。两个程序都未签名时会警告。签名无效、缺少时间戳或两者签名身份不一致时会停止。在 Windows 上可以单独复核。

```powershell
$packages = @{
    PortableZip = "dist\PanXu-$version-win-x64.zip"
    Installer = "dist\PanXu-$version-setup-x64.exe"
}
.\tools\verify_authenticode.ps1 @packages
# 声明正式包已做 Windows 签名时，必须严格检查
.\tools\verify_authenticode.ps1 @packages -RequireSigned
```

如需限定已核实的签名证书，可用 `-ExpectedSigner` 指定 40 位证书指纹，此时不接受未签名文件。指纹用于选择证书，文件校验仍用 SHA-256。脚本将 ZIP 里唯一的主程序写入随机命名的临时文件供 Windows 检查，结束后移除。不执行该程序，不更改信任库。系统可能联网检查证书链。Windows 的验证结果取决于检查机的信任配置。还应在没有导入自签证书的独立环境检查、用 [SignTool](https://learn.microsoft.com/windows/win32/seccrypto/signtool) 复核，并实际验证安装后的主程序与卸载程序。不要向用户分发根证书或要求关闭系统防护。

### 可选的 Windows 签名

默认构建无需证书，不调用签名服务。只有发布者已持有受公众信任的 Windows 代码签名证书，且证书及对应私钥可由 `CurrentUser\My` 使用时，才使用以下选项。`$sdkTool` 为微软签名的 Windows SDK x64 `signtool.exe` 完整路径。`$certId` 为已核验的证书指纹，`$tsa` 为提供方支持的 HTTPS RFC 3161 时间戳网址。不要把私钥、PFX 或口令写进仓库或命令行。

```powershell
.\build.ps1 -VerifyRelease -MakeNSIS $nsis -SignTool $sdkTool -SigningThumbprint $certId -TimestampUrl $tsa
```

三个参数必须一起提供。启用后强制运行发布检查，签名或时间戳失败时中止，不自动选用其他证书或降为无签名发布。签名本身及时间戳服务是否收费取决于提供方。该入口面向 Windows 证书库，不会注册任何服务或自动适配仅提供远程接口的平台。

可以独立运行 `python -m tools.signing_smoke --compiler $nsis`。测试使用临时假载荷和模拟命令，核对 NSIS 对路径空格、签名失败、验签失败和演练安装程序的处理。不调用签名服务，也不运行生成的安装程序。通过此测试仍需使用正式证书进行实际签名验收。

签名顺序如下。先为 `PanXu.exe` 签名并添加时间戳，再生成安装清单和 ZIP。NSIS 生成的卸载程序要在嵌入前处理，安装程序最后签名。所有文件固定后，再生成 SHA-256、发布到正式渠道和签发 `stable.json`。签名会改变文件字节，已发布版本不可原地补签。

### 直接升级的发布约定

- 在 48 小时内可使用随包保存的已签名清单。超过 48 小时，普通启动在提权前最多等待 2 秒，只向两个固定清单来源重新确认。签名、版本、文件描述和安装清单摘要必须与待处理记录一致。超时后不回写结果，也不延迟启动更新程序。后台拿到同版签名清单后，可在普通退出时复用。重启后内存中若缺少下载所需签名，空闲且网络允许时补查一次，尊重冷却。常规自动检查在启动后 3 到 8 秒进行。5 分钟内复用成功结果，持续运行按 12 小时加最多 5 分钟的随机延时复查。手动检查复用 1 分钟。失败时遵守退避，设置写入失败时在内存中安排重试。
- 免安装目录移动时，仅以卷和目录编号、原文件快照及正式包校验结果识别同一副本。重新建交接记录时保留最初准备时间。不从缓存读入执行路径。每次启动最多核对 64 个副本目录，超过 30 天的其他未切换自动缓存仅按签名记录回收；不能认领另一个副本的切换中目录。

- 点击「立即更新并重启」只对当前版本和这次弹窗有效。转到后台、关闭、切换版本、超时或遇到任务时撤销本次重启。自动模式的正常退出更新规则不变。通知和手动模式下的临时包在普通退出时清除。
- 已校验的程序副本通过 `--apply-update` 接收随机请求标识和本次凭据标识。管理员进程经当前桌面启动普通进程。仅在 `FindWindowSW` 返回暂时未就绪时，间隔 150、350、750 毫秒重新查找。`ShellExecute` 每次操作只调用一次。启动失败或确认超时后保留窗口。先确认普通进程能读取本次就绪凭据，再关闭窗口并通知普通进程。原进程持有单实例锁直到退出，接收方重新核验范围、程序文件、包摘要、下载标记和签名后才能启动安装程序。保留 Windows 安全提示。不得从前端接收路径或安装参数。
- 以当前用户运行，选择重启更新、完全退出或下次普通启动时交给同一份正式安装程序的专用更新模式。安装版核验固定位置、注册表和程序标记。免安装版只支持固定磁盘、独立的 `PanXu` 文件夹，不写卸载信息。两种模式都不会重建快捷方式。演练、源码、调试、自定义数据目录和不同账户提权不自动替换。
- `PanXu.files.json` 在程序签名后生成，记录所有发行文件的名称、长度和 SHA-256。NSIS 使用独立生成的编译期允许列表。变更依赖或移除旧文件名时，应验证旧版清单能被新版完整接管。不能安全接管时保留手动升级路径，不能扩大到按通配符删除目录。
- 更新目录名保留完整的 32 位十六进制随机标识。按 Windows UTF-16 长度计算，临时和回退目录各最多 173 个单元，当前命名下父目录上限为 125。打包检查最长文件路径不超过 259、最长目录路径不超过 247，均包含分隔符。客户端在下载和切换前复核，安装器在解包前独立核对。路径过长时不修改系统长路径策略。
- 自动更新独立存放在 `%LOCALAPPDATA%\PanXu\refresh\<副本标识>`，包含带签名的版本清单、该副本原有文件信息和本次随机标识。下载前写入 `preparing.json`，校验成功后改名 `ready.json`，在调用 Windows 前改为 `applying.json`。版本切换失败不循环启动。过期、取消、跳过、成功或失败时按清单回收，保留改动和不明文件。手动下载的 `updates` 单独管理。
- 提供自动更新的正式版必须通过 `tools/installer_smoke.ps1` 的安装版、免安装版、文件占用、截断、回退、快捷方式与卸载测试。发布说明前 4096 字符内独占一行写入下面命令输出的兼容标记。它与发布信息一同签名，签发时再次比对 ZIP 内的清单。没有此标记时只允许手动更新。不能为缺少专用更新模式的安装程序添加标记。

```powershell
$digest = (Get-FileHash -LiteralPath .\dist\PanXu\PanXu.files.json -Algorithm SHA256).Hash.ToLowerInvariant()
"<!-- panxu-refresh-v1 sha256=$digest -->"
```

### 发布到盘序下载站

1. 先完成上述正式版流程。再将同一批带版本号的 ZIP、安装程序、SHA256SUMS 上传到独立的 `panxu-releases` 标准存储桶根目录。不要覆盖历史包，不要把开发目录或用户数据上传。通过 `https://panxu-dl.lumaliss.com/` 逐份重新下载并核对大小、摘要。
2. 用当前正式版的 GitHub API 原始 JSON 和已核对的两个包生成 `stable.json`。在新的临时目录中运行以下命令，`$repo` 指向工程根目录，`$packages` 指向本地发行文件目录。

```powershell
gh api repos/heroliss/panxu/releases/latest | Set-Content -Encoding utf8 release.json
& $python $repo\tools\sign_stable.py --release release.json --packages $packages --out stable.json
```

3. 确认签名工具显示的版本，再将生成的 `stable.json` 作为最后一项上传到桶根目录。客户端下载时只信任内置公钥和固定来源。签名只保护版本清单，不代表 Windows Authenticode 签名。保留旧清单供核对。需要撤回时应按正式流程发布修正版，严禁把同一个文件名换成不同内容。
4. 运行作品站现有的 Pages 部署流程。站点自动核对 GitHub 最新正式版和下载站签名，发布 `updates/panxu/stable.json` 备份。核对两个入口、发布记录、签名和下载摘要。网络错误可以回落到官方发布源。重定向不可信、包内容错误、磁盘错误或取消下载时不再尝试其他来源。

发布私钥由当前用户的 Windows DPAPI 保护，位于工程外 `%LOCALAPPDATA%\PanXuRelease\stable-ed25519.dpapi`。应保管好此 Windows 用户环境。常规发布只运行签名命令。`--init` 只用于首次建立独立的发布身份，不能覆盖现有密钥。新身份必须同步替换客户端和站点构建脚本中的公钥，并通过原有可信渠道完成过渡。

## 维护规则

加清理规则、修正误报按 [RULES.md](RULES.md) 的步骤做（Claude Code 里是 `maintain-rules` 技能）。新规则的目标必须是公认可以重建的缓存或临时数据；不确定的位置放进 `knowledge.py` 作为说明，而不是规则。
