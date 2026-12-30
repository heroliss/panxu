# 清理规则与保护边界

本页给维护者说明如何选择规则类型、避免误报，以及如何验证处理范围。先核对文件归属、正在使用的程序和保留需求，再决定提供清理、仅给说明或自动保护。

## 什么时候需要改

- 体检或垃圾清理**漏掉**了明显的缓存（某个软件的 Cache 占了几 GB，却没人处理）。
- 体检**误报**：把不该删的东西列出来、勾上，或者某一类突然出现几百项。
- 系统大版本更新、换电脑之后，用 `tools/real_check.py` 检查发现异常。

报告问题时最好给出：路径、大概多大、你知道它是什么（或贴上那一行「问 AI」的回答），以及你觉得应该怎么处理。

## 改哪里

| 想做的事 | 位置 | 测试 |
|---|---|---|
| 新增一类可以清理的缓存 | `panxu/junk.py` 的 `RULES` | `tests/test_cleanup.py`（目录检查自动覆盖新规则） |
| 只给某个位置加说明（不确定能不能删） | `panxu/knowledge.py` 的 `ENTRIES` | 视情况在 `tests/test_core.py` 加断言 |
| 空间分析跳过系统保护位置 | `panxu/space_protection.py`、`checkup.space_skip` | `tests/test_space_protection.py`、`tests/test_space_history.py` |
| 「我的文件」漏报或误报 | `panxu/insights.py`（版本标记、`managed_dir`、各类发现） | `tests/test_insights.py` |
| 自动勾选太松或太紧 | `panxu/checkup.py`（各来源的分数和 `eligible`、`_folder_guards`、`NEVER_AUTO_RULES`） | `tests/test_checkup.py` |
| 某个程序文件夹被误认成卸载残留 | `panxu/apps.py`（`match_folder`、`_GENERIC`）或 `insights.ALIASES` | `tests/test_apps.py` |

## 何时只加说明

只有**公认可以重建**的东西才能做成清理规则：缓存、临时文件、日志、下载后的安装包残留。删掉以后程序会自己重新生成或重新下载，用户不会丢任何东西。

以下情况**不要**做成规则，放进 `knowledge.py` 写说明（告诉用户是什么、在哪里处理）：

- 里面可能有用户数据：聊天记录、存档、配置、模板、许可证、虚拟机或数据库。
- 需要程序自己的功能来清理：微信「存储空间」、Docker `prune`、WSL 压缩磁盘。
- 不确定的位置。宁可只说明，也不要猜。

## 步骤

1. **确认事实。** 看清目录里是什么：文件类型、大小、修改时间，程序开着时能不能删，删了以后会怎样。能查到官方说明最好；不确定就按「只加说明」处理。
2. **写规则或说明。**
   ```python
   Rule('foo_cache', 'Foo 缓存', 'app',                       # id、显示名、分组（system/browser/app/dev/advanced）
        'Foo 的图片和网页缓存，删除后会重新生成。不影响设置和登录状态。',   # 说明：是什么、删了会怎样
        (Target('%LOCALAPPDATA%\\Foo\\Cache'),                 # 只能用 %VAR% 开头的路径，不能是基础目录本身
         Target('%APPDATA%\\Foo\\logs', pattern='*.log', min_age_hours=7 * 24)),
        processes=('foo.exe',),                                # 程序开着时整项跳过
        default=False,                                         # 有代价（重新下载、变慢）就默认不勾
        note='')                                               # 不可撤销或有明显影响时写在这里
   ```
   - 目标尽量具体，用 `pattern`、`min_age_hours`、`skip_dirs` 收窄范围；需要管理员权限的目标加 `admin=True`。
   - `checkup.rule_assessment` 按用途、重建成本和近期活动评分，不直接用 `default` 决定勾选；`eligible` 且达到门槛才自动勾。可能含用户自己的东西、移除恢复机会或不能合理预估影响时，加进 `checkup.NEVER_AUTO_RULES`（任何门槛下都不自动勾）。
3. **在演练电脑里放样例。** 在 `panxu/sandbox.py` 的 `_layout()` 里加几个对应的假文件：要清理的，以及必须保留的（比如旁边的配置文件），让以后的测试和演示都能覆盖到。
4. **补测试并跑全部检查。**
   ```powershell
   python -W error::ResourceWarning -m unittest discover -s tests -q
   node tests/test_ui.cjs
   python tools/sandbox_e2e.py
   ```
   `test_cleanup.CatalogueTest` 会自动检查新规则的目标没有越界。修误报时，**先写一个能重现误报的测试**（用临时目录里的夹具，不要读真实数据），再改代码。
5. **在真实电脑上只读检查。**
   ```powershell
   python tools/real_check.py --compare real-check-base.json   # 第一次用 --save real-check-base.json
   ```
   确认新规则只找到了该找的东西，「值得注意」里没有新问题，「和上次相比」的变化都能解释。这一步只读，不会删除任何东西。
6. **提交并开 PR。** 在功能分支上提交（例如 `claude/rule-foo-cache`），PR 里写清：加了或改了什么、依据是什么（来源、观察到的目录内容）、测过什么（第 4、5 步的结果）。由维护者合并。

## 修误报

流程和上面一样，第 2 步换成收紧判断：

- 识别条件太宽（比如把编号文件当成版本），就收紧模式，并加反例测试。
- 进了不该进的文件夹，就扩充 `insights.managed_dir` 的名单。
- 自动勾选太松，就在 `checkup._folder_guards` 里加守卫，或者调低那一类的分数（守卫和门槛都会写进评分依据，用户能看到为什么没勾）。不要靠提高默认门槛来修一类误报。

原则：让它**漏掉**，也不要让它**删错**。

## 真实电脑检查（`tools/real_check.py`）

在真实电脑上把一键体检完整跑一遍，**只看不删**：不删除、不移动、不修改任何设置，也不碰盘序自己的设置和记录。输出三组方案的摘要，加一段「值得注意」：

- **严重**（违反了盘序的承诺，退出码 2）：个人文件被自动勾选；自动勾选了应用数据以外的文件夹；方案里出现其他账户的文件（用户勾选了「其他账户的个人文件」、并且这些文件标明了账户且没有被勾选时除外）；程序管理的文件夹里的文件被当成个人文件。
- **提醒**（退出码 1）：某一类超过 100 项、「多个版本」超过 30 组、单项超过 20 GB、方案里出现受保护的位置、规则扫描出错、AI 出错。

常用参数：`--ai`（同时让设置里的模型复核，会发送匿名化后的文件夹和文件名），`--threshold 8`（换一个勾选门槛看看，默认 7），`--save real-check-base.json` / `--compare real-check-base.json`（和上次比较），`--out real-check-report.txt`，`--full-paths`（不替换用户名）。报告和基线里有你的文件路径；以 `real-check-` 开头的文件已在 .gitignore 里，不会被提交。

建议在 Windows 大版本更新后、换电脑后、装了一批新软件后各跑一次。

## 缓存目标与评分

只在明确的产品目录和经过结构验证的缓存位置定义目标。目录名中出现 Cache 不足以证明它可以清理。

| 规则 | 位置与依据 | 保留内容 |
|---|---|---|
| Chrome Beta / Dev / Canary | [Chromium 用户目录文档](https://chromium.googlesource.com/chromium/src/+/HEAD/docs/user_data_dir.md)列出了 Windows 的 `Chrome Beta`、`Chrome Dev`、`Chrome SxS` 用户目录；复用现有 Chrome 的缓存子目录白名单 | 书签、Cookies、密码、历史、IndexedDB、Local Storage、Service Worker |
| VS Code Insiders | 独立的 `Code - Insiders` 用户目录（[微软仓库记录](https://github.com/microsoft/vscode/issues/112846)），只取 Cache / Code Cache / GPUCache | User、History、工作区资料、设置和扩展 |
| Obsidian 界面缓存 | [Obsidian 数据存放说明](https://obsidian.md/help/Files%2Band%2Bfolders/How%2BObsidian%2Bstores%2Bdata)确认 `%APPDATA%\Obsidian`；只取 Electron/Chromium 的三个渲染缓存子目录 | 笔记库、配置、IndexedDB 和元数据索引 |

渲染缓存名称依据 [Electron 的 app.getPath 文档](https://www.electronjs.org/docs/latest/api/app#appgetpathname)。这些规则要求先关闭对应程序；重新运行会重建缓存。沙箱包含对应缓存和必须保留的相邻资料。

`checkup.rule_assessment` 统一给出原始分和自动勾选资格。常规临时数据、默认浏览器缓存、按结构识别的界面缓存、一般可重建下载和重建成本较高的着色器缓存分别以 95、85、80、70 和 60 分为常见起点。特殊规则单独赋值。对于允许预选的浏览器、应用和开发缓存，至少一半占用来自最近 7 天时减 10，至少八成超过 90 天未变时加 5。是否能自动勾选还要看 `NEVER_AUTO_RULES`、读取状态、保留条件和用户门槛。体积只用于排序和容量估计。

首页和单项工具共用 `eligible + 分数门槛` 的单一自动勾选规则。扫描和清理都遵守用户排除目录；整目录建议不能再覆盖已由规则计入的位置。老版本目录含规则日志时只继续建议未覆盖的子目录，不删除父目录来绕过日志保留期限。

## 盘符根目录中由应用管理的位置

- 盘序保护每个本机盘符根目录下的 `PerfLogs`、`OneDriveTemp`、`$MfeDeepRem` 及其内容。仅匹配完整的首级目录名，工程中同名的子目录和带后缀的备份目录仍按原规则检查。`OneDriveTemp` 视为可能仍在同步的内容，不提供清理规则。
- [微软的性能监视器说明](https://learn.microsoft.com/en-us/troubleshoot/windows-server/support-tools/troubleshoot-issues-performance-monitor/)使用 `PerfLogs` 保存诊断日志。[Trellix 产品指南](https://help.uis.cam.ac.uk/files/trellix_endpoint_security_ens_10_7_x_product_guide_-_windows_2025-08-28-11-19-29.pdf#page=113)说明 `$MfeDeepRem` 可存放恢复备份。空间分析可显示可读部分的占用和本机说明，保持原有权限。
- 维护 `paths.MANAGED_DRIVE_FOLDERS` 时，同时核对个人扫描、重复文件、空间分析、AI 复核范围与删除前保护。目录名对识别上级工程仍然有用，遍历器进入目录前要重新判断范围。普通目录的拒绝访问仍计为读取异常。见 `tests/test_personal_scope.py` 与 `tests/test_space.py`。

## 空间分析的自动保护

- 只匹配真实系统基准目录下的完整路径段或本机卷根位置。不得凭隐藏属性、通用目录名、文件大小或一次拒绝访问把整个类别排除。为每个内置位置写明名称、管理方式和保护原因。作用范围限定在空间扫描，不能借此增加清理目标。
- 盘符根目录下的 [System Volume Information](https://learn.microsoft.com/en-us/windows-hardware/drivers/ddi/fltkernel/nf-fltkernel-fltcreatesystemvolumeinformationfolder)、系统脱机文件、登录数据和部分防护服务目录无需逐层列举。分页、休眠和交换相关的大文件仍应显示占用信息。用户排除和其他账户路径不进入内置说明。
- 扫描时先检查边界，再读取属性。命中时只计一次保护位置，向上标记范围不全。给同名普通文件夹、扩展路径、前缀相近的目录、不同系统盘和直接指定子目录分别写回归测试。连续比较时，受影响的范围应重新建立基线。
- 未识别的服务目录仍遵守 Windows 的访问检查。可以在实际读取失败时补充位置提示，不能用“自动保护”掩盖错误。无需接管目录、放宽权限或反复重试。详见[微软访问检查说明](https://learn.microsoft.com/en-us/windows/win32/secauthz/how-dacls-control-access-to-an-object)。

## 管理员检查中的系统文件

- **更新下载只解释占用。** 超过 24 小时不能说明一个包已经装完。仅当本次空间分析确实读到了目录时显示大小，引导用户先完成更新，再查看 Windows 存储设置。不把[更新故障排查中的重置步骤](https://support.microsoft.com/en-us/windows/deployment/updates-lifecycle/troubleshoot-problems-updating-windows)当作日常清理。
- **诊断记录由用户决定。** 按 [Windows 错误报告存储类型](https://learn.microsoft.com/en-us/windows/win32/api/werapi/ne-werapi-report_store_types)分开待处理与归档记录，仅匹配 `ReportArchive` 中超过 7 天的 `.wer` 文件。保留 `ReportQueue`、临时目录和其他附件。按 [Windows 更新日志说明](https://learn.microsoft.com/en-us/windows/deployment/update/windows-update-logs)保留当前 CBS 日志，只列出超过 7 天、文件名为 `CbsPersist_` 加 14 位数字的 `.log` 或 `.cab`。组件维护进程运行时跳过。
- **系统工具均不自动勾选。** [传递优化清理命令](https://learn.microsoft.com/en-us/powershell/module/deliveryoptimization/delete-deliveryoptimizationcache?view=windowsserver2025-ps)按系统范围运行，不提供逐文件选择。默认缓存目录为空、无法完整估算、与排除目录重叠或未经本轮检查时禁止运行。清理前再核对路径、大小、时间和文件标识，发生变化需重扫。估算无法反映重定向、固定项目等所有系统行为。安装日志、Gradle 离线依赖和自动化测试浏览器也需手动选择。
- **大目录说明用途。** [驱动程序库](https://learn.microsoft.com/en-us/windows-hardware/drivers/install/driver-store)、[Windows Installer 缓存](https://learn.microsoft.com/en-us/troubleshoot/windows-client/application-management/missing-windows-installer-cache)、[安装包缓存](https://learn.microsoft.com/en-us/visualstudio/install/disable-or-move-the-package-cache)和[恢复环境](https://learn.microsoft.com/en-us/windows-hardware/manufacture/desktop/windows-recovery-environment--windows-re--technical-reference?view=windows-11)只展示实测占用，不计入预计释放。

## 软件残留与系统缓存

- 新版 Teams：微软的[缓存维护说明](https://learn.microsoft.com/en-us/troubleshoot/microsoftteams/teams-administration/clear-teams-cache)确认新版独立包的 LocalCache 路径。本规则进一步仅取 EBWebView/Default 下 Cache、Code Cache、GPUCache，保留 Cookies、Local Storage 和其他应用资料；进程 ms-teams.exe 存在时不执行。目录子项白名单依据 WebView/Chromium 的缓存用途，不能扩大为整个 LocalCache 或应用重置。
- NVIDIA：[官方着色器缓存说明](https://nvidia.custhelp.com/app/answers/detail/a_id/5735)列出 Local/NVIDIA Corporation/NV_Cache，补入现有着色器缓存规则。重新编译可能使首次游戏运行变慢，继续按较高重建成本评分。
- DISM：[官方日志说明](https://learn.microsoft.com/en-us/windows-hardware/manufacture/desktop/deployment-image-servicing-and-management--dism--best-practices)区分当前 dism.log 与轮换的 .bak。仅匹配 dism.log.bak、保留 7 天并检查维护进程；诊断历史不可重建，列为手动确认且永不自动勾选。不会清理当前日志、其他备份或系统事件日志。
- 失效登记仅供核实，不把全注册表里陌生、空或过时的键批量当成垃圾。软件的修复、卸载元数据仍受保护；Windows 维护组件、Installer、DriverStore 等继续通过系统工具或说明入口处理。

## 按结构识别应用界面缓存

许多桌面程序使用 Chromium 内核，安装路径和程序名各不相同。这里用目录结构和缓存格式共同判断，限制扫描深度并保留登录数据、配置和离线资料。

`app_web_cache` 通过 `Rule.finder` 调用 `junk.find_chromium_caches`。必须同时满足以下两个条件。

1. **上一级是 Chromium 的用户资料目录**：里面有 `Local State` 或 `Preferences`，或者同时有 `Network`、`Local Storage`、`Session Storage` 中的两个。
2. **文件夹本身是缓存的固定格式**：
   - `Cache\Cache_Data`（网络缓存，里面是 block-file 的 `index` + `data_N`，或 simple cache 的 `index` / `index-dir`）；旧布局的 `Cache` 只取 `index`、`data_?`、`f_??????`。
   - `Code Cache\js`、`wasm`、`webui_js`（各有 `index` 或 `index-dir`）。
   - `GPUCache`、`DawnCache`、`DawnGraphiteCache`、`DawnWebGPUCache`、`GrShaderCache`、`ShaderCache`、`GraphiteDawnCache`：有 `index` + `data_0` + `data_1`，只取 `index`、`data_?`、`f_??????`，不递归。

依据：[Electron 的 app.getPath 文档](https://www.electronjs.org/docs/latest/api/app#appgetpathname)（sessionData 下的缓存目录）和 Chromium `net/disk_cache` 的两种磁盘格式。同一目录下的 Cookies、Local Storage、IndexedDB、Service Worker、扩展和程序自己的文件都不在目标里；名字叫 Cache 但不满足上面两条的文件夹（例如某个程序把工程数据放在 `Cache` 里）不会被发现。

范围：只在当前用户的 `%APPDATA%`、`%LOCALAPPDATA%` 里找，最深 4 层，不进入 `Packages`、`Programs`、`Temp`、`Microsoft\Windows` 等受保护或另有规则的位置；找到的位置必须在应用数据里至少两层深、通过和固定规则相同的运行时检查，并且不与任何固定路径规则重叠（浏览器、VS Code 等仍由各自的规则处理，不会重复计数）。

**运行中跳过整个程序。** `JunkEngine.running_apps` 按应用检查缓存索引（如 `index`、`data_0`）是否正在使用，同时核对进程名和程序文件夹名。任一信号命中就保留该程序的缓存。优先检查索引有助于控制大目录的检查成本。

评分 80（界面缓存，可重建），与其他规则一样再按近期活动调整；达到门槛会自动勾选。演练环境里有两个 Electron 程序、一个 WebView2 程序和一个只是名字叫 Cache 的反例。

开发缓存包括 `pnpm` 元数据（不含 store）、`browser_downloads` 测试浏览器和 `cpptools_ipch` 预编译头。测试浏览器可能是构建依赖，要求单独确认。其余项目使用统一的建议分和预选门槛。

保留未确认可重建的工具运行时、下载成本高的模型、用途不明的日志、浏览器离线数据、编辑器扩展和卸载修复需要的 `%ProgramData%\Package Cache`。

## 多磁盘开发环境和临时目录

### 扫描到的占用与可以清理的内容

同一个临时目录里可以同时出现安装包碎片、编译目录、浏览器会话、截图和测试数据库。静态目录名、文件大小或很久没有修改，都不足以决定是否清理。用下列顺序判断。

1. 先检查环境变量、根目录、重定向、排除项、目录链接和云端属性。通配符只能来自内置模板。对用户指定的开发缓存位置只接收本机固定磁盘上的绝对路径，按层检查父级，遇到无法核对的位置就跳过。
2. 区分可清理文件与由工具维护的目录。文件规则保存扫描过的根目录。清理前重新解析并取交集，禁止把扫描后新出现的配置目录、迁移后的缓存或提权前没有检查过的位置悄悄加入。用户主动补查后可按新结果选择。
3. 扫描和清理共用 `Target.accepts`、`Target.accepts_path` 和临时目录保护逻辑。临时文件至少保留 24 小时，`.log` 与 `.etl` 至少保留 7 天。工程标记、虚拟环境标记、浏览器资料、盘序演练标记和子目录内的数据库等会使当前子树整体保留。常见文档、密钥、图片、源文件、备份、程序组件和模型等也有单文件保护。目录标记即使被排除，也仍能保护同级文件。
4. 临时文件会用 [CreateFileW](https://learn.microsoft.com/en-us/windows/win32/api/fileapi/nf-fileapi-createfilew) 尝试短暂独占打开，不读取内容。共享冲突和无法确认时保留。按结构发现的 Chromium 缓存结合进程名、索引、会话锁和 [Restart Manager](https://learn.microsoft.com/en-us/windows/win32/rstmgr/restart-manager-portal) 查询结果，按程序跳过并从本次预计释放中扣除。不会关闭程序。探测与清理之间仍可能发生变化。
5. 不确定的诊断资料留给用户。崩溃转储仅匹配指定路径与转储扩展名，和 Cargo 软件包下载缓存一样，门槛调到 0 也不会自动勾选。磁盘镜像、快照与备份分卷给出恢复风险提示。识别仍有边界，重要的自定义资料应使用排除目录。

### 工具和证据

| 位置 | 处理范围和核对依据 |
|---|---|
| [npm](https://docs.npmjs.com/cli/v11/commands/npm-cache/) | 默认位置和 `NPM_CONFIG_CACHE` 下的 `_cacache`。只接受符合长度与分层格式的 `content-v2/sha512` 和 `index-v5` 文件。保留 `_npx`、配置和日志。 |
| [pip](https://pip.pypa.io/en/stable/topics/caching/) | 默认位置和 `PIP_CACHE_DIR` 下的 `http-v2`、`http`。摘要必须与前五级目录相符。保留本地构建的 wheel、虚拟环境和任意同名目录内的其他文件。 |
| [NuGet](https://learn.microsoft.com/en-us/nuget/consume-packages/managing-the-global-packages-and-cache-folders) | 默认 v3 缓存和 `NUGET_HTTP_CACHE_PATH` 下的特定源目录、已知前缀及 `.dat` 文件。保留插件、配置和全局包。全局包位置通过包版本下的 `.nupkg.metadata` 辅助判断。 |
| [VS Code 的下载目录](https://github.com/microsoft/vscode/blob/main/src/vs/platform/environment/common/environmentService.ts)与[下载实现](https://github.com/microsoft/vscode/blob/main/src/vs/platform/extensionManagement/node/extensionDownloader.ts) | VS Code、Cursor、Windsurf、Trae 仅在 `CachedExtensionVSIXs` 顶层匹配版本化文件名和点号开头的 UUID 临时文件，保留 7 天。扩展名为 `.vsix` 的手存包、子目录及未知格式保留。兼容编辑器只按相同布局匹配。 |
| [uv](https://docs.astral.sh/uv/concepts/cache/) | 共享缓存只给说明和 `uv cache dir` 查询命令。用户自行执行 `uv cache prune` 前需了解它还会移除集中式项目环境，后续可能重建。盘序不直接清空。 |
| [Cargo 构建缓存](https://doc.rust-lang.org/cargo/reference/build-cache.html)与[清理命令](https://doc.rust-lang.org/cargo/commands/cargo-clean.html) | 识别编译元数据、锁和产物子目录。项目根、`target` 与缓存标记齐全时只提供 `cargo clean --profile dev --target-dir target --dry-run --offline -v` 的复制按钮。独立目标目录或缺失标记时仅说明。由 Cargo 校验标记的有效性，拒绝时保留。 |
| [Unity](https://docs.unity3d.com/cn/2022.3/Manual/upm-config-cache.html) | `UPM_CACHE_ROOT` 结合缓存子目录识别。工程内同时要求 Assets、版本文件与 Library/Artifacts。仅解释用途，不生成删除项。 |

前三类下载缓存都至少保留 24 小时。规则中的具体文件名格式是盘序根据兼容性样本收窄的匹配条件，工具升级后可能变化。不要根据环境变量直接递归清理整棵目录，也不要运行项目中的启动脚本查询配置。只读开发工具卡片复用已完成的空间扫描，达到 100 MiB 才展示，较小的已识别目录仍受保护。

### 操作结果和回归验证

- 用户目录下的 `NTUSER.DAT` 及事务日志即使大小和内容一致也不属于可整理的副本。个人文件扫描在比较内容前就跳过这些文件，删除入口仍由 `ProtectionPolicy` 独立拦截。回归用例见 `tests/test_personal_scope.py`。
- 查重分开记录两件事。内容校验能确认文件相同，工程引用检查则提供保留副本的依据。整盘检查限制读取量和时间，多工程轮流检查。超出限制、无法读取或遇到排除项时不能说“工程未引用”。即使在检查范围内没有发现文件名，也可能在运行时动态加载。用 `tests/test_checkup_scope_scoring.py` 验证大工程与小工程共享预算、执行中断和未完整覆盖时的评分。
- 移入回收站时只计入处理量。清空前重新核对总大小与数量，变化或查询失败则保留。清空后单独显示估算、相同磁盘的净变化和复核结果。查询失败、未清空或只有部分磁盘可测都不能当作精确释放量。总量不变无法排除同大小替换，后台写入也会影响净变化。
- 依据 [Windows 硬链接说明](https://learn.microsoft.com/en-us/windows/win32/fileio/hard-links-and-junctions)，删除前重新查询链接数。移除共享文件的一个名称不累计释放量，不修改其他链接可见的只读属性。目录扫描阶段的估算仍可能包含共享字节与文件系统分配差异。
- 对照 `tests/test_field_cleanup.py`、`tests/test_cleanup.py`、`tests/test_allocated_size.py` 和 `tools/sandbox_e2e.py`。正例和反例都要验证磁盘最终状态。演练中使用合成工程、测试资料、迁移后的缓存和稀疏文件。真实扫描报告保留在本机，禁止把真实账号、路径或测试资料写入规则、提交记录或 PR。
