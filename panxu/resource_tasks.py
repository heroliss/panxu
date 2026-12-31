"""Local desktop app explanations. Never use an inferred role as permission to act."""
from __future__ import annotations

import math

from .resource_policy import CLOSE_WAIT, MIB, REASONS

# The role describes a common use, not a publisher identity or a trust rating.
_GROUPS = (
    ('浏览器', '显示网页。多个标签页、扩展和视频常由独立进程处理。',
     '先保存表单和下载，关闭不用的标签页。关闭主窗口可能同时关掉多个页面。',
     'chrome.exe msedge.exe firefox.exe brave.exe opera.exe vivaldi.exe 示例浏览器.exe'),
    ('文档编辑', '编辑文档、表格或演示文稿，自动保存期间可能有短时写入。',
     '先保存所有文档并确认同步完成。强制结束可能丢失尚未保存的文字和表格。',
     'winword.exe excel.exe powerpnt.exe onenote.exe wps.exe et.exe wpp.exe soffice.bin notepad.exe'),
    ('创作与渲染', '处理图片、视频或三维工程。预览缓存、编译和渲染会占用较多内存或显存。',
     '先查看导出、渲染和保存队列。即使主窗口已最小化，任务也可能还在运行。',
     'unity.exe unrealEditor.exe blender.exe photoshop.exe premiere.exe afterfx.exe resolve.exe maya.exe 创作工作台.exe 渲染助手.exe'),
    ('开发工具', '编辑代码或构建工程。终端、调试器、编译器可能是独立进程。',
     '保存改动，先在工具内停止构建或调试。直接退出可能中断任务，也可能留下后台工作进程。',
     'code.exe cursor.exe devenv.exe idea64.exe rider64.exe pycharm64.exe studio64.exe codex.exe'),
    ('即时通信与会议', '处理聊天、会议、屏幕共享和文件传输，关掉窗口后也可能留在托盘。',
     '先结束通话，确认文件传输完成。强制结束可能中断通话，或让尚未发送的消息丢失。',
     'wechat.exe weixin.exe qq.exe teams.exe ms-teams.exe telegram.exe discord.exe slack.exe zoom.exe wemeetapp.exe'),
    ('同步与下载', '在本机和远端之间传输或同步文件，窗口不动时仍可能读写。',
     '先在应用里暂停任务并等待同步完成。中途强制结束可能留下不完整的文件。',
     'onedrive.exe dropbox.exe googledrivefs.exe baidunetdisk.exe qbittorrent.exe thunder.exe'),
    ('媒体与查看器', '读取并预览图片、音频、视频或其他素材。',
     '先确认播放列表、批注和编辑是否已保存。不再需要时可以正常关闭窗口。',
     'vlc.exe potplayermini64.exe mpv.exe acrobat.exe sumatrapdf.exe microsoft.photos.exe 素材查看器.exe'),
    ('桌面 AI 工具', '可能在本地运行模型，也可能连接在线服务。单看资源读数无法区分。',
     '先确认生成、上传和本地推理已结束。关闭窗口不一定会停止远端任务。',
     'chatgpt.exe claude.exe ollama.exe'),
)
ROLES = {name.casefold(): (role, description, effect)
         for role, description, effect, names in _GROUPS for name in names.split()}


def guidance(app):
    if app.protected == 'panxu':
        return ('盘序及界面', '提供盘序界面和本次工作状态。主进程工作集只反映其中一部分。',
                '请用「盘序占用」查看界面进程。收起到托盘后会自动节省资源，本次工作和整理授权会保留。')
    if app.protected:
        return ('受保护的进程', '系统组件、高权限程序或身份无法完整核实的进程需要保留。',
                '不建议中断。可先在对应程序中查看说明，或请管理员确认它的用途。')
    return ROLES.get(app.name.casefold(),
                     ('待核实的桌面应用', '本地知识库暂时没有匹配到常见用途。仅凭名称和占用无法判断安全性。',
                      '先核对程序路径和对应窗口。若不清楚它在做什么，请保留并向软件提供方确认。'))


def decision(row, now, window, blocked):
    """Return the *one* operation currently available. A close request never escalates itself."""
    if row.app.protected:
        return '', REASONS.get(row.app.protected, '受保护的应用'), 0
    if not window or blocked:
        return '', blocked or '暂时无法核实主窗口', 0
    if not row.closing(now):
        return 'close', '先保存工作。正常关闭会向这个窗口发出请求，应用可以提示保存或取消关闭。', 0
    if window != row.close_window:
        return '', '原窗口发生变化，不再操作。请返回应用核对。', 0
    wait = max(0, math.ceil(CLOSE_WAIT - (now - row.close_at)))
    if wait:
        return '', '已请求正常关闭。请先切回应用，检查有没有等待处理的保存提示。', wait
    return 'force', '正常关闭后原窗口仍在。可能正在保存、等待输入或已取消关闭，不能据此认定它卡死了。', 0


def describe(row, now, prefs, cores, reading, info):
    app = row.app
    role, description, effect = guidance(app)
    public = row.public(now, prefs, cores)
    history = list(row.recent)
    span = history[-1][0] - history[0][0] if len(history) > 1 else 0
    delta = app.working - history[0][1] if span else None
    signals = []
    reason = public['reason']
    if reason == 'busy':
        signals.append('刚才检测到 CPU、读写或图形活动，先核实后台任务。')
    elif reason == 'foreground':
        signals.append('最近一次采样时它在前台。请先回到应用确认工作已保存。')
    elif reason in ('recent', 'rebound', 'cooldown', 'closing'):
        signals.append(REASONS[reason] + '。')
    elif not app.protected:
        signals.append('主进程近期活动较少，子进程仍可能工作。' if not reason or reason == 'observing'
                       else '窗口状态和内存大小都不能证明应用已经停止工作。')
    if span >= 12 and delta >= max(128 * MIB, history[0][1] * 0.25):
        signals.append('短时间内驻留内存明显增加。先看是否正在加载文件，单次增长不能判定内存泄漏。')
    if info.get('children'):
        signals.append('下方另列能核实的直接子进程。共享页面可能重复出现，请勿把工作集直接相加。')
    if not app.protected and reading.get('available', 0) >= 0.2 * reading['total']:
        signals.append('整机可用内存充足，无需为了降低百分比而关闭应用。')
    action, note, wait = decision(row, now, info.get('window'), info.get('block'))
    # Fixed labels and instrument readings only. Metadata is untrusted local display text.
    about = {'本地推测类别': role, '工作集': f'{app.working / MIB:.0f} MiB',
             '专用提交': f'{app.private / MIB:.0f} MiB', '整机可用内存': f"{reading['available'] / MIB:.0f} MiB",
             '整机物理内存': f"{reading['total'] / MIB:.0f} MiB"}
    if public['cpu'] is not None:
        about['主进程 CPU'] = f"{public['cpu']:.1f}%"
    if row.io_rate is not None:
        about['主进程 I/O'] = f'{row.io_rate / MIB:.2f} MiB/s'
    if delta is not None and span >= 1:
        about['采样时长'] = f'{span:.0f} 秒'
        about['工作集变化'] = f'{delta / MIB:+.1f} MiB'
    if reading.get('cpu') is not None:
        about['整机 CPU'] = f"{reading['cpu']:.1f}%"
    if reading.get('limit') and reading.get('commit') is not None:
        about['整机提交比例'] = f"{100 * reading['commit'] / reading['limit']:.1f}%"
    data = {k: v for k, v in info.items() if k not in ('window', 'block')}
    return dict(data, name=app.name, pid=app.pid, path=app.image, role=role, description=description,
                effect=effect, signals=signals, status=public['status'], protected=public['protected'],
                allowed=row.allowed, working=app.working, private=app.private, cpu=public['cpu'],
                io_rate=row.io_rate, age=round(max(0, now - row.sampled)), span=round(span), delta=delta,
                minimized=app.minimized, action=action, note=note, wait=wait, about=about)
