# 开发说明

盘序是一个 Python 后端加原生 JS 界面的 Windows 桌面程序：pywebview 打开 WebView2 窗口，界面通过 `Bridge.call` 调用后端，没有本地 HTTP 服务。设计取舍见 [DESIGN.md](DESIGN.md)，工程约定见 [AGENTS.md](../AGENTS.md)。

## 从源码运行

```powershell
python -m pip install -r requirements.txt
python run.py              # --debug 打开 WebView 开发者工具
python run.py --sandbox    # 演练环境（默认在 %LOCALAPPDATA%\PanXu\sandbox，也可以指定文件夹）
```

项目根目录的 `启动盘序.cmd` 用 `pythonw` 从源码启动，不留控制台窗口；启动出错会弹窗说明，详细信息写在 `%LOCALAPPDATA%\PanXu\panxu.log`。

**演练环境**会生成一台「用了几年的电脑」：C 盘和 D 盘、各种缓存、下载的安装包、论文的好几个版本、代码工程、假的注册表、服务和正在运行的程序。所有删除、禁用、卸载都只发生在演练文件夹里；演练回收站可以还原，也可以重建整个环境。大文件是稀疏文件，几十 GB 的逻辑大小只占几 MB 磁盘（需要 NTFS）。桌面演练使用模拟模型和内存账号，不复制真实 Key 或登录状态，不打开授权页。新增访问系统状态的代码（路径、注册表、服务、进程、命令）必须能注入假实现，并在 `sandbox.py` 里提供模拟。 真实模式保留原单实例互斥量和提权交接，演练模式使用独立的单实例互斥量。先检查对应窗口，再打开配置或建立演练目录。首次建立只接受空目录。重建前同时核对标记、模拟盘、链接和状态数据。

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
  scanner.py      空间扫描
  knowledge.py    内置的位置知识（决定哪些不必问 AI）
  duplicates.py   重复文件：位置、工程引用检查、每份副本的风险
  references.py   工程文本遍历、嵌套位置共享、分轮预算和续查
  startup.py      开机启动项
  services.py     服务
  itemfacts.py    交给 AI 之前程序自己查的事实（属于哪个应用、是否正在运行）
  ai_client.py    HTTPS API 服务及本机回环模型接口
  chatgpt_auth.py 浏览器授权、PKCE、回调校验和身份令牌验证
  chatgpt_accounts.py  Windows 加密账号存储、并发刷新和撤销
  chatgpt_client.py    可见模型列表与文本 Responses 请求
  ai_health.py    独立后台连接检测、配置失效与提醒冷却，不占用文件任务
  analyst.py      AI 分析流程、文件和重复文件复核、问 AI、缓存
  checkup.py      一键体检、清理方案、评分、执行
  windowing.py    本程序窗口的统一顶栏控制与 Windows 边框兼容
  insights.py     我的文件
  apps.py         已安装的应用、卸载、残留
  icons.py        程序图标
  sandbox.py      演练环境
  oplog.py        操作记录（开始、进度、结果三步写入，被打断也有记录）
  settings.py     设置与密钥
web/              界面（原生 JS，无构建步骤；启动时内联成一个页面）
  guide.js        工具与帮助检索、键盘导航和设置入口
  ui.js           共享选择、容量估计、对话框和列表控件
  page-dups.js    查重范围、待比对清单、暂停和分组复核
  dup-references.js  单个工程位置的本地补查与结果核对
  app.css         主题、窗口和各工具布局
  results.css     体检、查重概览、读取原因和引用补查
  dup-references.js   引用工作区、跨页面进度和暂停
  model-connections.js / connections.css   模型设置和手动咨询
  checkup.css     首页体检、检查覆盖、确认清单
web/dev/mock.js   浏览器预览用的假后端，不会打包
tools/            开发工具（见下；make_icon.py 重新生成 assets/panxu.ico，需要 Pillow）
assets/panxu.ico  程序图标（打包时嵌进 exe）
tests/            单元测试（只用临时目录里的夹具）
```

## 测试和检查

```powershell
python -W error::ResourceWarning -m unittest discover -s tests -q   # 后端
node tests/test_ui.cjs                                              # 界面的纯函数；改过的 JS 再跑 node --check
python tools/build_preview.py preview.html --page home              # 用假数据生成某个页面的预览（加 #sandbox 显示演练提示条）
python tools/ui_harness.py                                          # 浏览器里把真实界面接到演练环境的真实后端：http://127.0.0.1:8766/
python tools/ui_harness.py --dup-budget-mb 4 --stage-delay 0.5       # 缩小演练盘首轮预算，复现待比对、暂停与续查
python tools/ui_harness.py --ref-budget-mb 0                         # 首轮不查工程引用，模拟用户选择一个位置补查
python tools/ui_harness.py --native --stage-delay 2                  # 同一演练后端的原生窗口；阶段延时便于验证跨页进度
python tools/ui_harness.py --resume-demo                             # 模拟普通体检后提权交接与补查，不请求真实 UAC
python tools/ui_harness.py --ai-status-demo missing                  # 缺配置提示；error/ready 模拟失败/成功，不联网
python tools/sandbox_e2e.py                                         # 模拟模型，默认无网络
python tools/sandbox_e2e.py --live                                  # 仅在获准时，用实际 API 或本机模型处理演练数据
python tools/real_check.py --continue-duplicates                     # 可选，在同一进程继续比对剩余候选，可能大量读盘
python tools/real_check.py --continue-duplicates --continue-references --reference-passes 160  # 可选，进一步按批补查工程引用
python tools/real_check.py --continue-duplicates --continue-references --large-references --reference-passes 200  # 可选，共用轮次上限
python tools/real_check.py                                          # 在真实电脑上只读地跑一遍体检，列出方案和可疑之处，不删除也不修改任何东西
```

改了规则、检测或自动勾选后，跑一次 `real_check.py`，报告里不能有「严重」。报告含有你自己的路径，以 `real-check-` 开头的文件不会被提交。

Windows 专有的行为（回收站、UAC、注册表、WebView2）只能在 Windows 上确认；打包成功、演练环境通过都不等于 Windows 验收通过，验收按 [ACCEPTANCE.md](ACCEPTANCE.md) 走。

### 体检界面回归要点

使用上面的预览或演练工具。操作性测试只使用演练数据。

- 在 1040 × 700 和 1320 × 860 下切换浅色与深色。按 `Ctrl+K` 搜索「排除目录」，回车后进入对应分类，按 `Ctrl+F` 搜索有列表搜索框的页面。
- 用 `--ai-status-demo missing` 检查「先用本地功能」。用 `--ai-status-demo ready` 验证「仅本地检查」不会改写保存的 AI 复核开关，结果应注明本地检查。
- 从首页勾选、工具页取消，再反向操作。筛掉的勾选应有数量提示，确认框能核对完整清单，初始焦点在取消。移入演练回收站后检查记录，确认没有把移入量算作已释放。
- 演练盘新增符合条件的旧临时文件后重扫，核对首页和垃圾页同步撤回该规则的旧勾选。重新手选后无变化地重扫，检查选择保留。中途停止体检后，旧方案不得套用新扫描边界。
- 手选一份副本，改变优先保留方式，再按规则补选。已有选择、工程素材和隐藏组不应被改动。空间分析中搜索后切换关键词，确认底栏只统计当前结果，父子目录不重复计量。
- 演练体检到达查重上限后，在「重复文件」手选一个副本，暂停再继续，回首页看进度。核对侧栏、首页与查重页的剩余数量、每轮与累计新增、手动勾选及原方案。单独重查时首页应保留旧范围和指向新结果的入口。
- 用 `--ref-budget-mb 0` 运行演练后端，先暂停一批，再改查另一个位置。检查上一批未完成的位置可从「待补查」重查。重新比对或更改排除时清除旧进度，同一轮结果应在首页、工具页与手动咨询中一致。
- 真实机器只读验证默认停在首轮。显式加 `--continue-duplicates` 会继续完成已列出且能读取的同大小候选，校验候选守恒和原方案未变。目录扫描遗漏、文件变化和工程引用上限单独统计。私有的路径、待查队列、报告与截图不能入库。
- `--continue-references` 只核对有机会继续的工程，默认总上限 40 轮。可显式传 `--reference-passes 1..240`，每轮不超过 2 万个支持的文件、200 MiB、约 45 秒。没有新进展会停。分别核对完成、仍有跳过、不可访问和剩余数量。嵌套位置的文件计数不能相加。
- `--large-references` 需要 `--continue-references`，普通文本完成后在剩余轮次内继续核对 2 MiB 以上、16 MiB 以内的受支持文本。只使用同次查重中可补查的位置。两个阶段的记录可能重叠，累计查完位置只加第二阶段新增完成的部分。每轮仍受相同限制。
- `real_check.py --ai` 会向配置的模型发送实机摘要。只读验收无需这个开关。它和 `sandbox_e2e.py --live` 都不读取 ChatGPT 订阅凭证，不向本机服务转交云端环境密钥。没有真实授权时用离线演练和单元测试。

## 打包和发布

```powershell
python -m pip install -r requirements.txt pyinstaller
.\build.ps1
```

先跑单元测试，再生成 `dist\PanXu\PanXu.exe`（文件夹版，带 `_internal`）和 `dist\PanXu-<版本>-win-x64.zip`。打包后运行 `python tools\package_smoke.py dist\PanXu-<版本>-win-x64.zip`：它把压缩包解压到临时目录、给每个文件加上「来自互联网」标记（浏览器下载的压缩包解压后就是这样），在临时演练环境里启动并确认窗口打开——从构建目录直接运行发现不了这类问题（2.2.0 因此带着无法启动的问题发布）。已有的 `dist\PanXu` 会被改名保留，不会被覆盖（0.x 曾把用户数据放在 exe 旁边）。版本号在 `panxu/__init__.py`；发布时更新 [CHANGELOG](../CHANGELOG.md)，在 `main` 上打 `v<版本>` 标签，把 zip 附到 GitHub Release。

## 维护规则

加清理规则、修正误报按 [RULES.md](RULES.md) 的步骤做（Claude Code 里是 `maintain-rules` 技能）。新规则的目标必须是公认可以重建的缓存或临时数据；不确定的位置放进 `knowledge.py` 作为说明，而不是规则。
