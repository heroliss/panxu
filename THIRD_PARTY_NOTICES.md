# Third-party notices / 第三方许可说明

本次核对的是 **盘序 2.16.0 Windows x64** 安装版和免安装版的共用程序文件，核对日期为 **2026-12-31**。运行库、构建工具与仅供参考的许可材料在下文分开说明。

盘序（PanXu）的原创代码许可与下列第三方软件的许可分别适用。项目的 PolyForm Noncommercial 1.0.0 及 Liss 署名不改变第三方软件的版权、许可、商标或其接收者已有权利；本文也不把第三方成果归为盘序原创。第三方作者没有因此为盘序背书。

[机器可读清单](licenses/third-party/manifest.json)记录了许可原文的来源、版本、大小、SHA-256、程序包内的原生库和 Python 模块。许可原文按收到的字节保存。清单里的源码文本用于保留上游材料。正式发布时用 `build.ps1 -VerifyRelease` 检查程序包和清单是否相符，下载文件的校验值单列在发布页。

## 实际收集的 Python 软件

| 软件 | 核对版本 | 原文/说明 |
|---|---|---|
| CPython / Python 标准库 | 3.14.0，Windows x64 | [安装发行版完整 LICENSE](licenses/third-party/python/LICENSE.txt)，包含 PSF、历史条款及 Windows binary build 附加条款；另保留[发行版所附 incorporated-software 许可文档](licenses/third-party/python/incorporated-software-license.rst.txt)。 |
| pywebview | 6.2.1 | [BSD-3-Clause](licenses/third-party/pywebview/LICENSE)。其供应的 JS、互操作库和 SDK 不因此一概取得同一许可，另见下表。 |
| psutil | 7.2.2 | [BSD-3-Clause](licenses/third-party/psutil/LICENSE)。 |
| PyJWT | 2.15.1 | 用于校验 ChatGPT 的身份令牌。[MIT](licenses/third-party/pyjwt/LICENSE) 和 [作者名单](licenses/third-party/pyjwt/AUTHORS.rst)。 |
| cryptography | 50.0.2 | PyJWT 的签名校验依赖。[许可说明](licenses/third-party/cryptography/LICENSE)、[Apache-2.0](licenses/third-party/cryptography/LICENSE.APACHE)、[BSD-3-Clause](licenses/third-party/cryptography/LICENSE.BSD)。本次 Windows 构建所用 wheel 内含 OpenSSL 4.0.3，适用 [Apache-2.0](licenses/third-party/openssl/LICENSE.txt)。 |
| pythonnet | 3.1.0 | [MIT 原文](licenses/third-party/pythonnet/LICENSE)与[作者名单](licenses/third-party/pythonnet/AUTHORS.md)。本次不附带其目录下的 Microsoft facade DLL。 |
| clr_loader | 0.3.1 | [MIT 原文](licenses/third-party/clr_loader/LICENSE)。 |
| cffi | 2.0.0 | [MIT 原文](licenses/third-party/cffi/LICENSE)与[作者名单](licenses/third-party/cffi/AUTHORS)。 |
| pycparser | 3.0 | [BSD-3-Clause](licenses/third-party/pycparser/LICENSE)。 |
| proxy_tools | 0.1.0 | [上游完整 BSD 条款](licenses/third-party/proxy_tools/LICENSE.txt)与[实际随包源码版权头](licenses/third-party/proxy_tools/BUNDLED-COPYRIGHT.txt)。已安装元数据写 MIT，但源码头和上游 LICENSE 写 BSD 并注明 Armin Ronacher、Jonathan Tushman；这里保留原文，不仅采信元数据标签。 |
| bottle | 0.13.4 | [MIT 原文](licenses/third-party/bottle/LICENSE)。 |
| typing_extensions | 4.16.0 | [PSF-2.0 及所附条款](licenses/third-party/typing_extensions/LICENSE)。 |
| Jinja2 | 3.1.6 | [BSD-3-Clause](licenses/third-party/jinja2/LICENSE.txt)。 |
| MarkupSafe | 3.0.3 | [BSD-3-Clause](licenses/third-party/markupsafe/LICENSE.txt)。 |
| packaging | 26.2 | [许可说明](licenses/third-party/packaging/LICENSE)、[Apache-2.0](licenses/third-party/packaging/LICENSE.APACHE)、[BSD 原文](licenses/third-party/packaging/LICENSE.BSD)均保留。 |
| setuptools | 81.0.0 | [本体 MIT 原文](licenses/third-party/setuptools/LICENSE)；vendored 子组件及验证代码有各自许可，不能用这一行代替。 |

实际归档中出现的 setuptools vendored 软件包括：backports.tarfile 1.2.0、importlib_metadata 8.7.1、jaraco.text 4.0.0、jaraco.context 6.1.0、jaraco.functools 4.4.0、more_itertools 10.8.0、packaging 26.0、tomli 2.4.0、wheel 0.46.3、zipp 3.23.0。其原始许可保留在 `licenses/third-party/setuptools-vendor/`，逐文件来源与 hash 见 manifest。仅在已安装 setuptools 中存在、未进入实际 PYZ 或物理包的 autocommand、platformdirs 等没有被误报为已分发软件。

setuptools 的 `config/_validate_pyproject` 中还包括 validate-pyproject 的 MPL-2.0 代码和 fastjsonschema 的 BSD 代码。[对应完整 NOTICE](licenses/third-party/setuptools/config/_validate_pyproject/NOTICE/NOTICE.txt)与[配置 NOTICE](licenses/third-party/setuptools/config/NOTICE/NOTICE.txt)均保留。实际被收集的 6 份验证模块以原始字节保存在 `licenses/third-party/setuptools/covered-source/*.py.txt`，附相应来源/hash；这些文件的第三方许可不被盘序的原创代码许可取代。

## JS、SDK 与原生库

| 组件 | 核对版本 / 来源 | 保留材料与范围 |
|---|---|---|
| domJSON | pywebview 内 JS 标为 0.1.2 | [上游 MIT](licenses/third-party/domjson/LICENSE.md)及[随包的 Alex Zaslavsky 版权头](licenses/third-party/domjson/BUNDLED-COPYRIGHT.txt)。上游与随包头的年份差异原样保留。 |
| Microsoft WebView2 SDK | 1.0.3856.49 | 来自[该版本官方 NuGet](https://www.nuget.org/packages/Microsoft.Web.WebView2/1.0.3856.49)的 [LICENSE](licenses/third-party/webview2-sdk/LICENSE.txt)与 [NOTICE](licenses/third-party/webview2-sdk/NOTICE.txt)。已对两份 .NET DLL 与三种架构的 Loader 共 5 个实际文件逐一比对官方包 SHA-256，匹配路径记录在 manifest。 |
| OpenSSL | 3.0.18 | [该版本 Apache-2.0 原文](licenses/third-party/openssl/LICENSE.txt)；另见 Python 所附许可资料。 |
| zlib-ng | CPython 3.14.0 外部依赖固定为 2.2.4；运行时报告兼容版本 `1.3.1.zlib-ng` | [该版本原文](licenses/third-party/zlib-ng/LICENSE.md)。 |
| XZ / liblzma | CPython 外部依赖固定为 5.2.5 | [原始 COPYING](licenses/third-party/xz/COPYING)区分 liblzma 的 public-domain 范围和其他工具的不同许可；本便携包没有据此宣称分发 XZ 命令行工具。 |
| bzip2、libffi、Zstandard、Expat、libmpdec 等 Python 所附组件 | 依本次 Python 发行版；运行时/源码固定版本记录于 manifest | 保留 Python 安装发行版附带的完整原文和 incorporated-software 许可材料，而非只附一个 PSF 标签。未把文档中提及的每个可选库都声称为实际已打包组件。 |

WebView2 **SDK** 的 wrapper/loader 与用户机器上另行提供的 WebView2 **Runtime** 是不同分发对象。本包未收集 Evergreen Runtime 安装器或整个浏览器运行时；用户机器上的 Windows、.NET Framework 与浏览器运行时仍适用各自原有条款。[Microsoft 官方分发说明](https://learn.microsoft.com/en-us/microsoft-edge/webview2/concepts/distribution)。盘序保留 pywebview 引用的 WebBrowserInterop.x64、polyfill 和三种架构的 WebView2 Loader 路径。未分发 Android JAR、32 位 WebBrowserInterop 和 32 位 ClrLoader。

## Windows 运行材料

- `VCRUNTIME140.dll` 和 `VCRUNTIME140_1.dll` 均为 14.42.34438.0，与 Windows CPython 3.14.0 x64 安装发行版中的原件逐字节一致。请遵守 [Python 发行版所附的 Windows 附加条款](licenses/third-party/python/LICENSE.txt) 和 [Microsoft 的分发条件](https://learn.microsoft.com/en-us/cpp/windows/redistributing-visual-cpp-files)。请保留版权、商标和专利通知，不得暗示 Microsoft 为产品背书，不得将这些代码分发到非 Microsoft 平台或用于恶意、欺骗或违法程序。后续分发者和用户也须遵守适用的条款。
- 目标系统提供 [Universal CRT](https://learn.microsoft.com/en-us/cpp/windows/universal-crt-deployment) 与 [.NET Framework 4.7.2 或更新版本](https://learn.microsoft.com/en-us/dotnet/standard/net-standard)。本包不附带 `ucrtbase.dll`、`api-ms-win-*.dll` 或 pythonnet 附带的 Microsoft/.NET facade 副本。
- 保留的 NETStandard.Library 2.0.3 参考材料与 [SQLite 声明](licenses/third-party/sqlite/COPYRIGHT.html.txt) 用于记录历史核对来源。本程序包中未发现 SQLite 模块或 SQLite DLL。

## 构建工具与嵌入的运行材料

PyInstaller **6.21.0** 的[原始 COPYING](licenses/third-party/pyinstaller/COPYING.txt)包含 GPL 条款、bootloader exception 和 runtime-hook 的 Apache 条款。官方说明区分打包工具与生成的组合应用；不能简单地把应用标为 GPL，也不能忽略应用自身依赖的许可。[官方说明](https://pyinstaller.org/en/stable/license.html)。本项目没有修改 PyInstaller，未将其整个开发环境作为应用运行时分发；原文在此作为保守保留和构建来源记录。

另保留本机构建使用的 pyinstaller-hooks-contrib **2026.6**、altgraph **0.17.5**、pefile **2024.8.26**、pywin32-ctypes **0.2.3** 原文。它们在 manifest 中标为 build-only，不能因保留许可证就误认作应用已包含其全部代码。实际嵌入的 bootstrap/runtime-hook 名称也单独记录。

Windows 安装器采用 [NSIS 3.13 Unicode](https://nsis.sourceforge.io/License)，使用 zlib 压缩。安装程序和卸载程序包含 NSIS 的引导程序与插件，保留上游的 [完整 COPYING](licenses/third-party/nsis/COPYING.txt)。安装包不含 NSIS 编译器。使用其他编译器、插件、压缩模块或更新任何依赖时，请重新核对实际文件和对应许可。
