; Unicode NSIS 3.13. This package never requests elevation, downloads code, or
; touches the separate profile, even during repair, failed updates or uninstall.
Unicode True
RequestExecutionLevel user
ManifestDPIAware true
SetCompressor /SOLID zlib
CRCCheck force
SetDatablockOptimize on
!include "MUI2.nsh"
!include "LogicLib.nsh"
!include "x64.nsh"
!include "WinVer.nsh"
!include "WordFunc.nsh"
!include "FileFunc.nsh"
!include "StrFunc.nsh"
${StrStr}
!include "Win\COM.nsh"
!include "${PX_INVENTORY}"

!ifdef PX_TEST
  ; The smoke test compiles its own isolated installer with a fresh nonce.
  !define KEY "Software\PanXu-Installer-QA-${PX_TEST}"
  !define MUTEX "PanXu-Installer-QA-${PX_TEST}"
  !define DEST "$TEMP\PanXu-Installer-QA-${PX_TEST}"
  !define TITLE "盘序安装演练"
!else
  !define KEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\PanXu"
  !define MUTEX "PanXu"
  !define DEST "$LOCALAPPDATA\Programs\PanXu"
  !define TITLE "盘序"
!endif
Name "${TITLE} ${PX_VERSION}"
OutFile "${PX_OUT}"
!ifdef PX_SIGN_TOOL
  ; Sign the generated uninstaller before it becomes part of the setup EXE.
  !ifdef PX_TEST
    !error "The isolated installer smoke test must never request a production signature."
  !endif
  !uninstfinalize '"${PX_SIGN_TOOL}" sign /s My /sha1 ${PX_SIGN_CERT} /fd SHA256 /tr "${PX_TSA}" /td SHA256 "%1" && "${PX_SIGN_TOOL}" verify /pa /all /tw "%1"' = 0
!endif
InstallDir "${DEST}"
BrandingText "盘序  ·  PanXu"
SetFont "Microsoft YaHei UI" 9
VIProductVersion "${PX_VERSION}.0"
VIAddVersionKey /LANG=2052 "ProductName" "${TITLE}"
VIAddVersionKey /LANG=2052 "CompanyName" "Liss"
VIAddVersionKey /LANG=2052 "FileDescription" "${TITLE} Windows x64 安装程序"
VIAddVersionKey /LANG=2052 "LegalCopyright" "Copyright (c) 2026 Liss"
VIAddVersionKey /LANG=2052 "FileVersion" "${PX_VERSION}"
VIAddVersionKey /LANG=2052 "ProductVersion" "${PX_VERSION}"
!define MUI_ICON "${PX_ICON}"
!define MUI_UNICON "${PX_ICON}"
Var MenuNotice
!define MUI_ABORTWARNING
!define MUI_TEXTCOLOR "18243A"
!define MUI_WELCOMEFINISHPAGE_BITMAP "${PX_BANNER}"
!define MUI_UNWELCOMEFINISHPAGE_BITMAP "${PX_BANNER}"
!define MUI_WELCOMEPAGE_TITLE "欢迎使用盘序 ${PX_VERSION}"
!define MUI_WELCOMEPAGE_TEXT "查看磁盘空间、核对重复文件，自己决定清理哪些内容。$\r$\n$\r$\n仅为当前用户安装。可从开始菜单启动，也可在选择组件时添加桌面快捷方式。$\r$\n$\r$\n升级保留设置、登录和操作记录。安装版默认后台准备更新，可在设置中关闭。$\r$\n安装期间不会扫描或清理磁盘。"
!insertmacro MUI_PAGE_WELCOME
!ifdef PX_TEST
  !define MUI_LICENSEPAGE_BUTTON "模拟继续(&N)"
  !define MUI_LICENSEPAGE_TEXT_BOTTOM "仅测试安装流程，不会登记为正式应用或提交许可确认。"
!endif
!insertmacro MUI_PAGE_LICENSE "${PX_PAYLOAD}\LICENSE"
!define MUI_COMPONENTSPAGE_TEXT_TOP "安装位置为 $INSTDIR\app。可选择是否额外创建桌面快捷方式。"
!insertmacro MUI_PAGE_COMPONENTS
!insertmacro MUI_PAGE_INSTFILES
!define MUI_FINISHPAGE_TITLE "${TITLE} ${PX_VERSION} 已安装"
!define MUI_FINISHPAGE_RUN
!define MUI_FINISHPAGE_RUN_FUNCTION StartApp
!define MUI_FINISHPAGE_RUN_TEXT "打开盘序（可能出现 Windows 管理员权限提示）"
!define MUI_FINISHPAGE_RUN_NOTCHECKED
!define MUI_FINISHPAGE_SHOWREADME "$INSTDIR\app\QuickStart.html"
!define MUI_FINISHPAGE_SHOWREADME_NOTCHECKED
!define MUI_FINISHPAGE_SHOWREADME_TEXT "阅读离线使用指南"
!define MUI_FINISHPAGE_TEXT "$MenuNotice$\r$\n$\r$\n体检只做检查。清理前，请核对已选项目和处理方式。$\r$\n$\r$\n若缺少 WebView2 运行时，请参阅离线指南。"
!insertmacro MUI_PAGE_FINISH
!define MUI_UNCONFIRMPAGE_TEXT_TOP "将移除盘序程序和本次安装的快捷方式。$\r$\n$\r$\n个人设置、登录、密钥、更新包与操作记录保留在 $LOCALAPPDATA\PanXu。需要退出账号时，请先取消卸载并在盘序设置中退出。"
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!define MUI_FINISHPAGE_TITLE "${TITLE} 已卸载"
!define MUI_FINISHPAGE_TEXT "你的设置、登录和操作记录仍在这台电脑上。$\r$\n$\r$\n重新安装盘序后可以继续使用这些数据。"
!insertmacro MUI_UNPAGE_FINISH
!insertmacro MUI_LANGUAGE "SimpChinese"

Var Stage
Var Backup
Var Work
Var MenuLink
Var DeskLink
Var MenuAlt
Var DeskAlt
Var MainLock
Var DemoLock
Var HadApp
Var ActiveVersion
Var ActiveDir
Var UpdateFrom
Var UpdateId
Var ExpectedCount
Var OpenAfter
Var PortableRoot
Var OldSize
Var CanReopen
Var OwnStage

!macro PXFail CODE MESSAGE
  SetErrorLevel ${CODE}
  MessageBox MB_ICONSTOP|MB_OK "${MESSAGE}" /SD IDOK
  Abort
!macroend

; No wildcards or recursive removal. Reject redirected folders, including
; reparse points under an otherwise ordinary installation directory.
!macro PXCheckDir PATH
  System::Call 'kernel32::GetFileAttributesW(w "${PATH}") i.r8 ?e'
  Pop $9
  ${If} $8 == -1
    ${If} $9 != 2
    ${AndIf} $9 != 3
      !insertmacro PXFail 12 "无法核对安装目录，请检查访问权限。"
    ${EndIf}
  ${Else}
    IntOp $8 $8 & 0x410
    ${If} $8 != 16
      !insertmacro PXFail 12 "安装位置包含链接或同名文件，已停止。请检查安装目录。"
    ${EndIf}
  ${EndIf}
!macroend

!macro PXGuardFile PATH
  System::Call 'kernel32::GetFileAttributesW(w "${PATH}") i.r8'
  ${If} $8 != -1
    IntOp $8 $8 & 0x410
    ${If} $8 != 0
      !insertmacro PXFail 12 "安装文件位置存在目录或链接，已停止。"
    ${EndIf}
  ${EndIf}
!macroend

!macro PXCheckLength PATH EXPECTED
  ClearErrors
  FileOpen $3 "${PATH}" r
  IfErrors fail
  FileSeek $3 0 END $4
  FileClose $3
  IfErrors fail
  ${If} $4 != ${EXPECTED}
    Goto fail
  ${EndIf}
!macroend

!macro PXLock NAME HANDLE
  System::Call 'kernel32::CreateMutexW(p 0, i 0, w "Local\${MUTEX}-${NAME}") p.r0 ?e'
  Pop $1
  ${If} $0 P= 0
  ${OrIf} $1 = 183
    !insertmacro PXFail 10 "请先退出盘序、演练窗口与其他安装程序。若已收起到系统托盘，请右键盘序图标选择“退出盘序”，然后重试。"
  ${EndIf}
  StrCpy ${HANDLE} $0
!macroend


; R5 counts known files, R6 all observed directory entries, R7 known subdirectories.
; Refuse an unattended swap if a new file appeared after the application's preflight.
!macro PXCountFolder PATH
  ${If} ${FileExists} "${PATH}\."
    IntOp $R7 $R7 + 1
    ClearErrors
    FindFirst $R8 $R9 "${PATH}\*"
    ${DoWhile} $R9 != ""
      ${If} $R9 != "."
      ${AndIf} $R9 != ".."
        IntOp $R6 $R6 + 1
      ${EndIf}
      FindNext $R8 $R9
    ${Loop}
    FindClose $R8
  ${EndIf}
!macroend

!macro PXOwnedFile PATH
  ${If} ${FileExists} "${PATH}"
    ; Check delete access and sharing without modifying the file. Never take ownership or force closes.
    System::Call 'kernel32::GetFileAttributesW(w "${PATH}") i.r8'
    IntOp $8 $8 & 0x4C1411
    ${If} $8 != 0
      !insertmacro PXFail 18 "程序文件受保护或位置异常，已保留当前版本。"
    ${EndIf}
    System::Call 'kernel32::CreateFileW(w "${PATH}", i 0x10000, i 7, p 0, i 3, i 0x00300000, p 0) p.r8'
    ${If} $8 P= -1
      !insertmacro PXFail 18 "程序文件仍在使用或无法替换，已保留当前版本。"
    ${EndIf}
    System::Call 'kernel32::CloseHandle(p r8)'
    IntOp $R5 $R5 + 1
  ${EndIf}
!macroend

Function ReadRefresh
  ${GetParameters} $R0
  ClearErrors
  ${GetOptions} "$R0" "/PXUPDATE=" $UpdateFrom
  ${If} ${Errors}
    StrCpy $UpdateFrom ""
    Return
  ${EndIf}
  IfSilent +2
  Goto bad
  ${If} $UpdateFrom == ""
    Goto bad
  ${EndIf}
  !ifndef PX_TEST
    UserInfo::GetAccountType
    Pop $0
    ${If} $0 != "User"
      Goto bad
    ${EndIf}
  !endif
  ${VersionCompare} "$UpdateFrom" "${PX_VERSION}" $0
  ${If} $0 != 2
    Goto bad
  ${EndIf}
  ${GetOptions} "$R0" "/PXCOUNT=" $ExpectedCount
  ${GetOptions} "$R0" "/PXOPEN=" $OpenAfter
  ${GetOptions} "$R0" "/PXPID=" $R1
  ${If} $R1 <= 0
  ${OrIf} $ExpectedCount <= 0
    Goto bad
  ${EndIf}
  ClearErrors
  ${GetOptions} "$R0" "/PXPORTABLE=" $PortableRoot
  ${If} ${Errors}
    StrCpy $PortableRoot ""
  ${ElseIf} $PortableRoot == ""
    Goto bad
  ${EndIf}
  ${GetOptions} "$R0" "/PXKIND=" $R2
  ${If} $PortableRoot == ""
    StrCmp $R2 "setup" +2
    Goto bad
  ${Else}
    StrCmp $R2 "portable" +2
    Goto bad
  ${EndIf}
  ${GetOptions} "$R0" "/PXID=" $UpdateId
  StrLen $0 $UpdateId
  ${If} $0 != 32
    Goto bad
  ${EndIf}
  StrCpy $0 0
  ${DoWhile} $0 < 32
    StrCpy $1 $UpdateId 1 $0
    ${StrStr} $2 "0123456789abcdef" "$1"
    ${If} $2 == ""
      Goto bad
    ${EndIf}
    IntOp $0 $0 + 1
  ${Loop}
  ; Wait for the *specific* original process to release both its executable and its mutex.
  System::Call 'kernel32::OpenProcess(i 0x100000, i 0, i R1) p.r0 ?e'
  Pop $1
  ${If} $0 P<> 0
    System::Call 'kernel32::WaitForSingleObject(p r0, i 15000) i.r1'
    System::Call 'kernel32::CloseHandle(p r0)'
    ${If} $1 != 0
      Goto bad
    ${EndIf}
  ${ElseIf} $1 != 87 ; ERROR_INVALID_PARAMETER if already exited
    Goto bad
  ${EndIf}
  Return
bad:
  !insertmacro PXFail 18 "无法核对本次更新请求，已保留当前版本。"
FunctionEnd

Function CheckRefresh
  ${If} $HadApp != 1
  ${OrIf} $UpdateFrom != $ActiveVersion
  ${OrIfNot} ${FileExists} "$ActiveDir\PanXu.files.json"
    Goto bad
  ${EndIf}
  ${GetFileVersion} "$ActiveDir\PanXu.exe" $0
  ${If} $0 != "$UpdateFrom.0"
    Goto bad
  ${EndIf}
  StrCpy $CanReopen 1
  StrCpy $Work "$ActiveDir"
  !insertmacro PXCountKnown
  ${If} $R5 != $ExpectedCount
    Goto bad
  ${EndIf}
  ${If} $PortableRoot == ""
    !insertmacro PXOwnedFile "$Work\PanXu.install"
    !insertmacro PXOwnedFile "$Work\Uninstall.exe"
    ReadRegStr $0 HKCU "${KEY}" "InstallLocation"
    ReadRegStr $1 HKCU "${KEY}" "DisplayVersion"
    ClearErrors
    ReadRegDWORD $OldSize HKCU "${KEY}" "EstimatedSize"
    ${If} ${Errors}
    ${OrIf} $0 != $ActiveDir
    ${OrIf} $1 != $UpdateFrom
    ${OrIfNot} ${FileExists} "$Work\Uninstall.exe"
      Goto bad
    ${EndIf}
  ${EndIf}
  IntOp $R7 $R7 + $R5
  ${If} $R7 != $R6
    Goto bad
  ${EndIf}
  Return
bad:
  !insertmacro PXFail 18 "原程序文件或安装记录有变化，已停止自动更新。"
FunctionEnd

!macro PXInitialize
  SetShellVarContext current
  SetRegView 64
  ${IfNot} ${RunningX64}
    !insertmacro PXFail 11 "盘序需要 64 位 Windows 10 或 Windows 11。"
  ${EndIf}
  ${IfNot} ${AtLeastWin10}
    !insertmacro PXFail 11 "请使用 Windows 10 或 Windows 11。"
  ${EndIf}
  ; Ignore /D and any uninstall-time directory inherited from another process.
  StrCpy $INSTDIR "${DEST}"
  !ifdef PX_TEST
    !insertmacro PXCheckDir "$TEMP"
    StrCpy $MenuLink "$INSTDIR\menu.lnk"
    StrCpy $DeskLink "$INSTDIR\desktop.lnk"
    StrCpy $MenuAlt "$INSTDIR\menu-alt.lnk"
    StrCpy $DeskAlt "$INSTDIR\desktop-alt.lnk"
  !else
    !insertmacro PXCheckDir "$LOCALAPPDATA"
    !insertmacro PXCheckDir "$LOCALAPPDATA\Programs"
    StrCpy $MenuLink "$SMPROGRAMS\盘序.lnk"
    StrCpy $DeskLink "$DESKTOP\盘序.lnk"
    StrCpy $MenuAlt "$SMPROGRAMS\盘序（安装版）.lnk"
    StrCpy $DeskAlt "$DESKTOP\盘序（安装版）.lnk"
  !endif
  StrCpy $ActiveDir "$INSTDIR\app"
  ${If} $PortableRoot != ""
    !ifdef PX_TEST
      ${If} $PortableRoot != "${DEST}\Portable test\PanXu"
        !insertmacro PXFail 18 "演练目录不匹配。"
      ${EndIf}
    !endif
    GetFullPathName $0 "$PortableRoot"
    ${GetFileName} "$PortableRoot" $1
    ${GetRoot} "$PortableRoot" $2
    StrCpy $3 "$2" 1 1
    ${If} $0 != $PortableRoot
    ${OrIf} $1 != "PanXu"
    ${OrIf} $3 != ":"
    ${OrIf} $PortableRoot == "$LOCALAPPDATA\PanXu"
    ${OrIf} $PortableRoot == "${DEST}"
      !insertmacro PXFail 18 "免安装版目录不匹配。"
    ${EndIf}
    System::Call 'kernel32::GetDriveTypeW(w "$2\") i.r3'
    ${If} $3 != 3
      !insertmacro PXFail 18 "仅支持本机固定磁盘。"
    ${EndIf}
    StrCpy $ActiveDir "$PortableRoot"
    ${GetParent} "$ActiveDir" $INSTDIR
    ${If} $INSTDIR == $2
      !insertmacro PXFail 18 "请将免安装版放在独立子目录中。"
    ${EndIf}
  ${EndIf}
  StrCpy $4 "$ActiveDir"
  ${DoWhile} $4 != ""
    StrCpy $5 $4 1 2
    ${If} $5 == ""
      ${ExitDo}
    ${EndIf}
    !insertmacro PXCheckDir "$4"
    ${GetParent} "$4" $4
  ${Loop}
  !insertmacro PXGuardFile "$ActiveDir\PanXu.install"
  !insertmacro PXGuardFile "$ActiveDir\PanXu.exe"
  !insertmacro PXGuardFile "$ActiveDir\Uninstall.exe"
  !insertmacro PXLock "SingleInstance" $MainLock
  !insertmacro PXLock "SandboxInstance" $DemoLock
  ${If} $PortableRoot == ""
    ReadRegStr $0 HKCU "${KEY}" "InstallLocation"
    ${If} $0 != ""
    ${AndIf} $0 != "$ActiveDir"
      !insertmacro PXFail 13 "存在使用其他目录的安装记录。请先在 Windows 已安装应用中核对。"
    ${EndIf}
  ${EndIf}
  System::Call 'kernel32::GetCurrentProcessId() i.r0'
  System::Call 'kernel32::GetTickCount() i.r1'
  StrCpy $Stage "$INSTDIR\incoming-$0-$1"
  StrCpy $Backup "$INSTDIR\previous-$0-$1"
  ${If} $UpdateFrom != ""
    StrCpy $Stage "$INSTDIR\PanXu-incoming-$UpdateId"
    StrCpy $Backup "$INSTDIR\PanXu-previous-$UpdateId"
    ${If} ${FileExists} "$Backup\."
    ${OrIf} ${FileExists} "$Stage\."
      !insertmacro PXFail 18 "临时目录已被占用，已保留当前版本。"
    ${EndIf}
  ${EndIf}
  StrCpy $HadApp 0
  ${If} ${FileExists} "$ActiveDir\."
    ${If} $PortableRoot == ""
      ReadINIStr $0 "$ActiveDir\PanXu.install" "PanXu" "Product"
      ReadINIStr $ActiveVersion "$ActiveDir\PanXu.install" "PanXu" "Version"
      ${If} $0 != "heroliss.panxu.1"
      ${OrIf} $ActiveVersion == ""
        !insertmacro PXFail 13 "安装位置已被其他内容占用。请先核对 $ActiveDir 中的文件。"
      ${EndIf}
    ${Else}
      ${If} ${FileExists} "$ActiveDir\PanXu.install"
      ${OrIf} ${FileExists} "$ActiveDir\Uninstall.exe"
        !insertmacro PXFail 18 "此目录不是免安装版。"
      ${EndIf}
      StrCpy $ActiveVersion $UpdateFrom
    ${EndIf}
    StrCpy $HadApp 1
    StrCpy $Work "$ActiveDir"
    !insertmacro PXVerify
  ${EndIf}
!macroend

Function .onInit
  Call ReadRefresh
  !insertmacro PXInitialize

  ${If} $HadApp == 1
    ${VersionCompare} "$ActiveVersion" "${PX_VERSION}" $0
    ${If} $0 = 1
      !insertmacro PXFail 14 "电脑上已有较新的盘序。为保留现有版本，本次安装已停止。"
    ${EndIf}
  ${EndIf}
FunctionEnd

Function un.onInit
  !insertmacro PXInitialize
  ${If} $HadApp != 1
  ${OrIf} $ActiveVersion != "${PX_VERSION}"
    !insertmacro PXFail 13 "安装信息已变化，请通过 Windows 的已安装应用重新卸载。"
  ${EndIf}
FunctionEnd

Function StartApp
  !ifndef PX_TEST
    System::Call 'kernel32::CloseHandle(p $MainLock)'
    System::Call 'kernel32::CloseHandle(p $DemoLock)'
    SetOutPath "$INSTDIR\app"
    Exec '"$INSTDIR\app\PanXu.exe"'
  !endif
FunctionEnd

!macro PXCleanup PREFIX
Function ${PREFIX}RemoveFiles
  !insertmacro PXCheckDir "$Work"
  !insertmacro PXVerify
  !insertmacro PXRemove
  ${If} $PortableRoot == ""
    !insertmacro PXGuardFile "$Work\PanXu.install"
    !insertmacro PXGuardFile "$Work\Uninstall.exe"
    Delete "$Work\PanXu.install"
    Delete "$Work\Uninstall.exe"
  ${EndIf}
  RMDir "$Work"
  ${If} ${FileExists} "$Work\."
    DetailPrint "保留清单外或仍在使用的文件于 $Work"
  ${EndIf}
FunctionEnd
!macroend
!insertmacro PXCleanup ""
!insertmacro PXCleanup "un."

Function .onInstFailed
  ${If} $OwnStage == 1
    SetOutPath "$INSTDIR"
    StrCpy $Work "$Stage"
    Call RemoveFiles
  ${EndIf}
  !ifndef PX_TEST
    ; A cancelled startup swap should still open the original program once. Its receipt prevents a loop.
    ${If} $CanReopen == 1
    ${AndIf} $OpenAfter == 1
      ${GetFileVersion} "$ActiveDir\PanXu.exe" $0
      ${If} $0 == "$UpdateFrom.0"
        System::Call 'kernel32::CloseHandle(p $MainLock)'
        System::Call 'kernel32::CloseHandle(p $DemoLock)'
        SetOutPath "$ActiveDir"
        Exec '"$ActiveDir\PanXu.exe"'
      ${EndIf}
    ${EndIf}
  !endif
FunctionEnd

!macro PXShortcut PATH ALT FLAG
  ; Keep the name chosen during first install and never adopt a pre-existing link.
  ClearErrors
  ReadRegDWORD $6 HKCU "${KEY}" "${FLAG}"
  ${If} $6 == 2
    StrCpy ${PATH} "${ALT}"
  ${ElseIf} $6 != 1
    StrCpy $6 1
    System::Call 'kernel32::GetFileAttributesW(w "${PATH}") i.r8'
    ${If} $8 != -1
      StrCpy ${PATH} "${ALT}"
      StrCpy $6 2
    ${EndIf}
  ${EndIf}
  System::Call 'kernel32::GetFileAttributesW(w "${PATH}") i.r8 ?e'
  Pop $9
  ${If} $8 == -1
  ${AndIf} $9 == 2
    ClearErrors
    CreateShortcut "${PATH}" "$INSTDIR\app\PanXu.exe" "" "$INSTDIR\app\PanXu.exe" 0 SW_SHOWNORMAL "" "盘序 · 磁盘清理助手"
    ${IfNot} ${Errors}
      WriteRegDWORD HKCU "${KEY}" "${FLAG}" $6
    ${EndIf}
  ${EndIf}
!macroend

Function un.RemoveLink
  ; Only remove an ordinary, argument-free shortcut still pointing to our app.
  System::Call 'kernel32::GetFileAttributesW(w "$Work") i.r8'
  IntOp $8 $8 & 0x410
  ${If} $8 != 0
    Return
  ${EndIf}
  !insertmacro ComHlpr_CreateInProcInstance ${CLSID_ShellLink} ${IID_IShellLink} r0 ""
  ${If} $0 P<> 0
    StrCpy $1 0
    ${IUnknown::QueryInterface} $0 '("${IID_IPersistFile}",.r1)'
    ${If} $1 P<> 0
      ${IPersistFile::Load} $1 '("$Work",0).r2'
      ${If} $2 == 0
        ${IShellLink::GetPath} $0 '(.r3,${NSIS_MAX_STRLEN},0,4).r2'
        ${If} $2 == 0
        ${AndIf} $3 == "$INSTDIR\app\PanXu.exe"
          ${IShellLink::GetArguments} $0 '(.r4,${NSIS_MAX_STRLEN}).r2'
          ${If} $2 == 0
          ${AndIf} $4 == ""
            Delete "$Work"
          ${EndIf}
        ${EndIf}
      ${EndIf}
      ${IUnknown::Release} $1 ""
    ${EndIf}
    ${IUnknown::Release} $0 ""
  ${EndIf}
FunctionEnd

Section "盘序主程序与开始菜单入口" Main
  SectionIn RO
  ${If} $UpdateFrom != ""
    Call CheckRefresh
  ${EndIf}
  ; Stage and rollback trees have longer names than the live app. Do not
  ; extract a partial tree, even when we were called by an older client.
  StrLen $0 "$Stage"
  StrLen $1 "$Backup"
  ${If} $0 > ${PX_SWAP_LIMIT}
  ${OrIf} $1 > ${PX_SWAP_LIMIT}
    !insertmacro PXFail 19 "程序路径过长，无法准备安装和回退文件。已保留原文件，请将免安装版完整解压到较浅的本机目录。"
  ${EndIf}
  SetOutPath "$INSTDIR"
  !insertmacro PXCheckDir "$INSTDIR"
  System::Call 'kernel32::CreateDirectoryW(w "$Stage", p 0) i.r0'
  ${If} $0 = 0
    !insertmacro PXFail 15 "无法创建临时安装目录。请检查磁盘空间和访问权限。"
  ${EndIf}
  StrCpy $OwnStage 1
  ClearErrors
  !insertmacro PXExtract
  ${If} $PortableRoot == ""
    WriteUninstaller "$Stage\Uninstall.exe"
    WriteINIStr "$Stage\PanXu.install" "PanXu" "Product" "heroliss.panxu.1"
    WriteINIStr "$Stage\PanXu.install" "PanXu" "Version" "${PX_VERSION}"
    IfFileExists "$Stage\Uninstall.exe" +2
    Goto fail
  ${EndIf}
  SetOutPath "$INSTDIR"
  IfErrors fail
  IfFileExists "$Stage\PanXu.exe" +2
  Goto fail
  !insertmacro PXCheckStage
  ${If} $HadApp == 1
    ClearErrors
    Rename "$ActiveDir" "$Backup"
    IfErrors fail
  ${EndIf}
  !ifdef PX_TEST
    IfFileExists "$INSTDIR\simulate-swap-failure" restore
  !endif
  ClearErrors
  Rename "$Stage" "$ActiveDir"
  IfErrors restore
  StrCpy $OwnStage 0
  ${If} $UpdateFrom != ""
    ; Update existing metadata only. Do not repair shortcuts or register a portable copy.
    ${If} $PortableRoot == ""
      ClearErrors
      WriteRegDWORD HKCU "${KEY}" "EstimatedSize" ${PX_SIZE}
      WriteRegStr HKCU "${KEY}" "DisplayVersion" "${PX_VERSION}"
      ${If} ${Errors}
        WriteRegDWORD HKCU "${KEY}" "EstimatedSize" $OldSize
        WriteRegStr HKCU "${KEY}" "DisplayVersion" "$ActiveVersion"
        Rename "$ActiveDir" "$Stage"
        Goto restore
      ${EndIf}
    ${EndIf}
    Goto retired
  ${EndIf}
  WriteRegStr HKCU "${KEY}" "DisplayName" "${TITLE}"
  WriteRegStr HKCU "${KEY}" "DisplayVersion" "${PX_VERSION}"
  WriteRegStr HKCU "${KEY}" "Publisher" "Liss"
  WriteRegStr HKCU "${KEY}" "InstallLocation" "$ActiveDir"
  WriteRegStr HKCU "${KEY}" "DisplayIcon" "$ActiveDir\PanXu.exe,0"
  WriteRegStr HKCU "${KEY}" "UninstallString" '"$ActiveDir\Uninstall.exe"'
  WriteRegStr HKCU "${KEY}" "QuietUninstallString" '"$ActiveDir\Uninstall.exe" /S'
  WriteRegStr HKCU "${KEY}" "URLInfoAbout" "https://github.com/heroliss/panxu"
  WriteRegDWORD HKCU "${KEY}" "EstimatedSize" ${PX_SIZE}
  WriteRegDWORD HKCU "${KEY}" "NoModify" 1
  WriteRegDWORD HKCU "${KEY}" "NoRepair" 1
  ${If} ${Errors}
    Rename "$ActiveDir" "$Stage"
    Goto restore
  ${EndIf}
  SetOutPath "$ActiveDir"
  !insertmacro PXShortcut "$MenuLink" "$MenuAlt" "MenuShortcut"
  ReadRegDWORD $5 HKCU "${KEY}" "MenuShortcut"
  StrCpy $MenuNotice "开始菜单入口未添加。请在安装目录打开 PanXu.exe。"
  ${If} $5 == 1
    StrCpy $MenuNotice "以后可从开始菜单打开盘序。"
  ${ElseIf} $5 == 2
    StrCpy $MenuNotice "已保留同名入口，请从开始菜单打开「盘序（安装版）」。"
  ${EndIf}
retired:
  ${If} $HadApp == 1
    StrCpy $Work "$Backup"
    Call RemoveFiles
    ${If} $UpdateFrom != ""
    ${AndIf} ${FileExists} "$Backup\."
      Sleep 250
      Call RemoveFiles
    ${EndIf}
  ${EndIf}
  Goto complete
restore:
  ${If} $HadApp == 1
    Rename "$Backup" "$ActiveDir"
  ${EndIf}
fail:
  StrCpy $OwnStage 0
  StrCpy $Work "$Stage"
  Call RemoveFiles
  !insertmacro PXFail 16 "未完成安装。请退出盘序后重试，原有设置和记录不受影响。"
complete:
  !ifndef PX_TEST
    ${If} $UpdateFrom != ""
      System::Call 'kernel32::CloseHandle(p $MainLock)'
      System::Call 'kernel32::CloseHandle(p $DemoLock)'
      SetOutPath "$ActiveDir"
      ${If} $OpenAfter == 1
        Exec '"$ActiveDir\PanXu.exe"'
      ${Else}
        Exec '"$ActiveDir\PanXu.exe" --finish-update'
      ${EndIf}
    ${EndIf}
  !endif
SectionEnd

Section /o "桌面快捷方式" Desk
  ${If} $UpdateFrom == ""
    !insertmacro PXShortcut "$DeskLink" "$DeskAlt" "DesktopShortcut"
  ${EndIf}
SectionEnd
!insertmacro MUI_FUNCTION_DESCRIPTION_BEGIN
  !insertmacro MUI_DESCRIPTION_TEXT ${Main} "仅安装到当前用户。已安装该版本时将修复程序文件。"
  !insertmacro MUI_DESCRIPTION_TEXT ${Desk} "在桌面添加盘序入口，不替换已有同名文件。"
!insertmacro MUI_FUNCTION_DESCRIPTION_END

Section "Uninstall"
  SetOutPath "$TEMP"
  ClearErrors
  Rename "$INSTDIR\app" "$Backup"
  ${If} ${Errors}
    !insertmacro PXFail 17 "程序仍被占用，请关闭相关窗口后重试。"
  ${EndIf}
  ReadRegDWORD $5 HKCU "${KEY}" "MenuShortcut"
  ${If} $5 = 1
    StrCpy $Work "$MenuLink"
    Call un.RemoveLink
  ${ElseIf} $5 = 2
    StrCpy $Work "$MenuAlt"
    Call un.RemoveLink
  ${EndIf}
  ReadRegDWORD $5 HKCU "${KEY}" "DesktopShortcut"
  ${If} $5 = 1
    StrCpy $Work "$DeskLink"
    Call un.RemoveLink
  ${ElseIf} $5 = 2
    StrCpy $Work "$DeskAlt"
    Call un.RemoveLink
  ${EndIf}
  StrCpy $Work "$Backup"
  Call un.RemoveFiles
  ReadRegStr $0 HKCU "${KEY}" "InstallLocation"
  ${If} $0 == "$INSTDIR\app"
    DeleteRegKey HKCU "${KEY}"
  ${EndIf}
  RMDir "$INSTDIR"
SectionEnd
