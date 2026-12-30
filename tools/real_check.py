"""Read-only check-up of this PC: what 一键体检 would offer, and what looks wrong.

    python tools/real_check.py                    # no AI, report on screen
    python tools/real_check.py --continue-duplicates  # explicit deep read, can take considerable time
    python tools/real_check.py --continue-duplicates --continue-references
    python tools/real_check.py --ai               # also ask the configured model (sends anonymised names)
    python tools/real_check.py --compare-space    # read the same space scopes twice, no saved history
    python tools/real_check.py --save base.json   # keep a summary to compare with later
    python tools/real_check.py --compare base.json
    python tools/real_check.py --out report.txt --full-paths
    python tools/real_check.py --threshold 8      # report with a stricter 勾选门槛 (default: 7)

Runs the whole check-up on the real system but executes nothing: no file is deleted or moved, no
setting is changed, and PanXu's own settings and history are not touched (a throw-away data folder
is used). Run it after a big Windows update, on a new PC or after installing many programs, and
look at 「值得注意」: categories that suddenly have hundreds of items, items that are absurdly big,
anything pre-ticked that should never be. See docs/RULES.md for what to do with a finding.

Exit code: 0 nothing noticed, 1 something worth a look, 2 a rule PanXu must never break was broken.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
import time
from collections import Counter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from panxu import paths  # noqa: E402
from panxu.checkup import DEFAULT_THRESHOLD, NEVER_AUTO_RULES, points  # noqa: E402
from panxu.insights import DISK_IMAGES, managed_dir  # noqa: E402
from panxu.scanner import ISSUE_SAMPLES  # noqa: E402

GB = 1024 ** 3
HUGE_ITEM = 20 * GB          # one item bigger than this is suspicious (130 GB of "temp files" was a bug)
MANY_IN_CATEGORY = 100       # a review category this long is probably catching the wrong things
MANY_VERSION_GROUPS = 30


def check_space(tree: dict, stats: dict, issues: dict) -> list[dict]:
    """Audit the same bounded map as the UI. Never copy local samples to the report."""
    problems = []
    ids = set()

    def valid(node):
        if node.get('id') is not None:
            if node['id'] in ids:
                return False
            ids.add(node['id'])
        elif node.get('kind') not in ('direct', 'folded') or node.get('count', 0) <= 0:
            return False
        children = node.get('children') or []
        return (not children or (sum(child['size'] for child in children) == node['size']
                                 and all(child['size'] > 0 and valid(child) for child in children)))

    if tree['size'] != stats['bytes'] or not valid(tree):
        problems.append({'level': 'severe', 'text': '空间图与扫描占用不一致，或目录重复统计'})
    breakdown = stats['read_issues']
    samples = Counter(row['reason'] for row in issues['items'])
    expected = {reason: min(ISSUE_SAMPLES, n) for reason, n in breakdown.items()}
    if (sum(breakdown.values()) != stats['denied'] or issues['counts'] != breakdown
            or dict(samples) != expected or len({r['folder'] for r in issues['items']}) != len(issues['items'])):
        problems.append({'level': 'severe', 'text': '未读位置的原因、受影响目录数与抽样数量不一致'})
    protected = issues.get('protected', ())
    if (len(protected) != stats.get('protected', 0)
            or len({r['path'] for r in protected}) != len(protected)
            or any(not r['title'] or not r['note'] for r in protected)
            or (protected and not stats.get('incomplete'))):
        problems.append({'level': 'severe', 'text': '主动跳过的保护位置、说明与覆盖范围不一致'})
    return problems


def check_folders(plan, scan):
    """Only complete, still identifiable folders can be actionable in the plan."""
    for item in plan['items']:
        if item.get('kind') != 'paths' or item.get('blocked') or item.get('status') != 'pending':
            continue
        if item.get('finding_kind') == 'empty_folders':
            if any(not item.get('folder_marks', {}).get(path) for path in item['paths']):
                return [{'level': 'severe', 'text': '可执行的空目录缺少初次检查记录'}]
        elif item.get('source') in ('ai', 'knowledge', 'heuristic'):
            if (len(item['paths']) != 1 or not item.get('folder_mark')
                    or item['folder_mark'] != scan.folder_mark(scan.find(item['paths'][0]))):
                return [{'level': 'severe', 'text': '可执行的整目录与空间扫描范围不一致'}]
    return []


def check_comparison(backend, expected):
    """Read the same scopes once more. Return counts only, never directory labels."""
    findings, records = [], []
    first = backend.m_space_history()
    if first['remember'] or first['stored']:
        return [{'level': 'severe', 'text': '只读验收意外启用了空间记录保存'}], []
    if not first['scopes'] or len(first['scopes']) != expected:
        findings.append({'level': 'warn', 'text': '有扫描范围无法用于比较，请核对位置状态'})
    for index, scope in enumerate(first['scopes'], 1):
        print(f'…复扫空间范围 {index}/{len(first["scopes"])}', file=sys.stderr, flush=True)
        ticket = backend.m_space_scan(scope['root'])
        while (job := backend.m_job(ticket))['status'] == 'running':
            time.sleep(.3)
        if job['status'] != 'done':
            findings.append({'level': 'severe', 'text': '空间复扫未能完成'})
            continue
        result = job['result']
        row = next((s for s in result['history']['scopes'] if s['root'] == scope['root']), None)
        if not row or not row['prior']:
            findings.append({'level': 'warn', 'text': '原位置不再可比较，已保留为独立记录'})
            continue
        detail = backend.m_space_history_detail(row['id'], scope['id'])
        unknown = detail['unknown']
        parts = detail['increase'] - detail['decrease'] + unknown['after'] - unknown['before']
        if (row['size'] != result['stats']['bytes'] or row['size'] - scope['size'] != detail['delta']
                or parts != detail['delta'] or detail['counts']['up'] + detail['counts']['down'] != detail['counts']['all']
                or len(detail['items']) > detail['limit'] or result['history']['stored']
                or any(not backend.space_history.contains(backend.scan, row['id'], item['node_id'])
                       for item in detail['items'])):
            findings.append({'level': 'severe', 'text': '目录变化与总量、导航或会话范围不一致'})
        records.append({'nodes': row['nodes'], 'limited': row['limited'], 'files': row['files'],
                        'changes': detail['counts']['all'], 'gaps': unknown['areas'], 'free': detail['free_delta'] is not None,
                        'seconds': result['stats']['seconds']})
    return findings, records


def check_plan(plan: dict, env: dict, insights: dict | None = None, junk_rows: list | None = None) -> list[dict]:
    """Sanity checks on a check-up result. Each finding: {'level': 'severe'|'warn', 'text': ...}.

    'severe' means a rule PanXu promises was broken (e.g. a personal file pre-ticked)."""
    out = []

    def add(level, text):
        out.append({'level': level, 'text': text})

    app_bases = [env[k] for k in ('LOCALAPPDATA', 'APPDATA', 'LOCALLOW', 'ProgramData') if env.get(k)]
    coverage = plan.get('coverage') or {}
    dup_scope = coverage.get('duplicates') or {}
    if 'checked_files' in dup_scope:
        accounted = sum(dup_scope.get(k, 0) for k in ('checked_files', 'candidate_errors', 'deferred_files'))
        if accounted != dup_scope['candidates']:
            add('severe', '已核对、读取异常和待比对的总数与候选数不符')
        internal = dup_scope.get('deferred_managed_files', 0)
        if (not 0 <= internal <= dup_scope.get('deferred_files', 0)
                or not 0 <= dup_scope.get('deferred_managed_bytes', 0) <= dup_scope.get('read_upper_bytes', 0)
                or dup_scope.get('split_managed') and not internal):
            add('severe', '程序和工程内部候选的数量或读取上限与待比对清单不符')
    if dup_scope.get('truncated'):
        if dup_scope.get('timed_out'):
            reason = '已达到本次内容比对的时间上限'
        elif dup_scope.get('split_managed'):
            reason = f'分步比对，另有 {dup_scope["deferred_managed_files"]:,} 个程序或工程内的候选可按需核对'
        elif dup_scope.get('deferred_files'):
            reason = f'内容读取量受限，尚有 {dup_scope["deferred_files"]:,} 个候选文件未完成比对'
        else:
            reason = '已达到本次体检的文件数上限'
        follow = '可在本次会话继续比对' if dup_scope.get('continuation_id') else '可按文件夹继续查找'
        add('warn', f'重复文件没有全部比对。{reason}，{follow}')
    if 'read_issue_counts' in dup_scope and sum(dup_scope['read_issue_counts'].values()) != dup_scope.get('read_errors', 0):
        add('severe', '查重异常明细与总数不符')
    if dup_scope.get('read_errors'):
        add('warn', f'查重时有 {dup_scope["read_errors"]:,} 处无法读取或文件发生变化，未作为重复依据')
    if 'reference_finished_with_gaps' in dup_scope:
        classified = sum(dup_scope.get(k, 0) for k in ('reference_completed', 'reference_finished_with_gaps',
                                                        'reference_cut_short'))
        if classified != dup_scope['reference_locations']:
            add('severe', '工程引用结果与位置总数不符')
    if dup_scope.get('references_complete') is False:
        add('warn', '部分工程引用未核对完。即使文件内容相同，也请先确认工程是否需要这些副本。')
    home = env.get('USERPROFILE', '')
    public = env.get('PUBLIC', '')
    users = os.path.dirname(home.rstrip('\\/')) if home else ''
    for item in plan.get('items', []):
        if item.get('kind') == 'dup':
            protected = [f for f in item.get('dup_files', []) if f.get('manual_reason') and f['path'] in item['paths']]
            if item.get('eligible') or item.get('selected') or (protected and not item.get('manual_only')):
                add('severe', f'重复文件的手动选择保护失效：{item["title"]}')
        if item.get('rule') in NEVER_AUTO_RULES and (item.get('selected') or item.get('eligible')):
            add('severe', f'仅限手动确认的规则允许自动勾选：{item["title"]}')
        if item.get('group') == 'info' and (item['action'] != 'none' or item.get('selected')):
            add('severe', f'仅供了解的项目进入了执行范围：{item["title"]}')
        if item['action'] == 'none':
            continue
        title = item['title']
        if item['selected'] and item['kind'] in ('app', 'service', 'startup'):
            add('severe', f'程序、服务或启动项被自动勾选（这些只能由你决定）：{title}')
        if item['kind'] == 'app' and item['action'] != 'uninstall':
            add('severe', f'程序没有交给它自己的卸载程序：{title}')
        if item['selected'] and item.get('personal'):
            add('severe', f'个人文件被自动勾选：{title}')
        elif item['selected'] and item['kind'] == 'paths':
            for p in item['paths']:
                if not any(paths.is_within(p, b) for b in app_bases):
                    add('severe', f'自动勾选了应用数据目录以外的文件夹：{title}（{p}）')
        for p in item['paths']:
            if users and paths.is_within(p, users) and home and not paths.is_within(p, home) \
                    and not (public and paths.is_within(p, public)):
                # only with 「其他账户的个人文件」 switched on, and then marked, personal and never ticked
                asked = plan.get('options', {}).get('other_accounts') and item.get('account') and item.get('personal')
                if not asked or item['selected']:
                    add('severe', f'方案里出现了其他账户的文件：{p}')
            if item.get('personal'):
                anon = paths.anonymize(p, env).replace('/', '\\')
                if anon.startswith('%') and '%' in anon[1:]:
                    rel = anon.split('%', 2)[2]
                else:
                    rel = os.path.splitdrive(anon)[1]
                below = [x for x in rel.strip('\\').split('\\') if x]
                if any(managed_dir(x) for x in below[:-1]):
                    add('severe', f'程序自己管理的文件夹里的文件被当成了个人文件：{p}')
        blocked = item.get('blocked') or ''
        if blocked and not blocked.startswith(('请先关闭', '需要管理员')):
            add('warn', f'方案里有受保护的位置（规则或 AI 指错了地方？）：{title}——{blocked}')
        # (a big Recycle Bin is just big: emptying it is never pre-ticked)
        if (item.get('size') or 0) > HUGE_ITEM and item.get('rule') != 'recycle_bin':
            if item.get('personal') and title.lower().endswith(DISK_IMAGES):
                add('warn', f'大型备份或虚拟磁盘：{title} {item["size"] / GB:.1f} GB，请核对备份链和快照，避免单独删除。')
            else:
                add('warn', f'一项异常大：{title} {item["size"] / GB:.1f} GB——如果不像真的，可能是规则找错了地方'
                            '（例如临时文件夹里放了别的东西）')
    counts: dict[str, int] = {}
    for item in plan.get('items', []):
        if item['group'] == 'review':
            counts[item['category']] = counts.get(item['category'], 0) + 1
    for category, n in counts.items():
        if n > MANY_IN_CATEGORY:
            if category == '重复文件':
                manual = sum(i.get('kind') == 'dup' and bool(i.get('manual_only')) for i in plan.get('items', []))
                add('warn', f'重复文件较多（{n} 组），其中 {manual} 组需要逐项确认。请抽查路径和工程用途，防止误判。')
            else:
                add('warn', f'「{category}」有 {n} 项，可能在误报')
    if insights:
        stats = insights.get('stats') or {}
        if stats.get('truncated'):
            add('warn', f'我的文件没有全部扫完：已到 {stats.get("limit", 0):,} 个文件上限，请按文件夹分批整理')
        groups = sum(1 for f in insights.get('findings', []) if f['kind'] == 'name_versions')
        if groups > MANY_VERSION_GROUPS:
            add('warn', f'「同一文件的多个版本」有 {groups} 组，可能把编号文件当成了版本')
    for row in junk_rows or []:
        if row.get('error'):
            add('warn', f'清理规则 {row["id"]} 扫描出错：{row["error"]}')
    for err in (plan.get('ai') or {}).get('errors') or []:
        add('warn', f'AI 出错：{err}')
    return out


def summary(plan: dict) -> dict:
    """What a later run is compared with."""
    cats: dict[str, dict] = {}
    for item in plan['items']:
        c = cats.setdefault(f'{item["group"]}/{item["category"]}', {'count': 0, 'size': 0})
        c['count'] += 1
        c['size'] += item['size'] or 0
    duplicates = (plan.get('coverage') or {}).get('duplicates') or {}
    space = (plan.get('coverage') or {}).get('space') or {}
    return {'time': time.time(), 'categories': cats,
            'space': {k: space[k] for k in ('files', 'dirs', 'denied', 'read_issues', 'protected', 'seconds', 'bytes') if k in space},
            'duplicates': {k: v for k, v in duplicates.items()
                           if isinstance(v, (bool, int, float))
                           or k in ('managed_build_counts', 'read_issue_counts', 'reference_issue_counts',
                                    'reference_exclusions', 'reference_review')},
            'auto': sorted(item['id'] + ' ' + item['title'] for item in plan['items'] if item['selected'])}


def compare(old: dict, new: dict) -> list[str]:
    lines = []
    for key in sorted(set(old['categories']) | set(new['categories'])):
        a, b = old['categories'].get(key), new['categories'].get(key)
        if a is None:
            lines.append(f'新出现：{key} {b["count"]} 项')
        elif b is None:
            lines.append(f'消失了：{key}（之前 {a["count"]} 项）')
        elif abs(b['count'] - a['count']) >= 10 and (b['count'] > a['count'] * 1.5 or b['count'] < a['count'] / 1.5):
            lines.append(f'变化很大：{key} {a["count"]} → {b["count"]} 项')
    added = sorted(set(new['auto']) - set(old['auto']))
    if added:
        lines.append('新加入自动勾选：' + '、'.join(a.split(' ', 1)[1] for a in added[:10]) + (' 等' if len(added) > 10 else ''))
    return lines


def _pts(item: dict) -> str:
    return f'[{points(item["score"])}分]' if item.get('score') is not None else ''


def _describe_exclusions(lines, phase, counts):
    labels = {'dot_path': '点号开头的文件或目录', 'managed_path': '工具或应用管理的位置',
              'protected_path': '系统或账户保护', 'excluded_path': '排除范围',
              'practice': '演练目录', 'protected_copy': '受保护的副本', 'private_config': '可能含凭据的配置',
              'other_account': '其他账户', 'outside_scope': '超出所选范围', 'link': '链接',
              'offline': '云端占位', 'missing': '已移动或不存在', 'busy': '占用中',
              'denied': '拒绝访问', 'unreadable': '读取失败', 'unknown': '其他限制'}
    parts = [f'{label} {counts[code]:,} 个' for code, label in labels.items() if counts and counts.get(code)]
    if parts:
        lines.append(phase + '跳过的位置可能有多种原因。' + '，'.join(parts) + '。')


def render(plan: dict, findings: list[dict], env: dict, seconds: float, full_paths: bool, drive: dict | None,
           ai_used: bool) -> str:
    show = (lambda p: p) if full_paths else (lambda p: paths.anonymize(p, env))
    lines = ['盘序 · 真实电脑检查（只读）  ' + time.strftime('%Y-%m-%d %H:%M'), '']
    if drive:
        lines.append(f'系统盘 {drive["root"]} 可用 {drive["free"] / GB:.1f} GB / {drive["total"] / GB:.1f} GB')
    lines.append(f'用时 {seconds:.0f} 秒；勾选门槛：{plan.get("threshold", DEFAULT_THRESHOLD)} 分；AI：{"使用了" if ai_used else "没有使用"}')
    lines.append('没有删除、移动或修改任何东西。' + ('' if full_paths else '路径里的用户名已替换成 %USERPROFILE% 等。'))
    coverage = plan.get('coverage') or {}
    space = coverage.get('space') or {}
    if space:
        lines.append('空间扫描：' + '、'.join(show(r) for r in space.get('roots', []))
                     + f'；{space.get("files", 0):,} 个文件，{space.get("dirs", 0):,} 个目录。')
        if space.get('protected'):
            lines.append(f'按内置规则跳过 {space["protected"]:,} 个保护位置，未计入读取错误和可释放空间。')
        if space.get('read_issues'):
            counts = space['read_issues']
            labels = {'denied': '拒绝访问', 'busy': '占用中', 'missing': '已移动或不存在', 'unreadable': '其他读取错误'}
            lines.append('空间统计不完整。' + '、'.join(f'{v} {counts[k]:,} 处' for k, v in labels.items() if counts.get(k)))
    dups = coverage.get('duplicates') or {}
    if dups:
        lines.append(f'查重列出 {dups.get("files", 0):,} 个文件，其中 {dups.get("candidates", 0):,} 个大小相同。'
                     f'已核对 {dups.get("checked_files", 0):,} 个，待比对 {dups.get("deferred_files", 0):,} 个，'
                     f'{dups.get("candidate_errors", 0):,} 个已变化或无法读取。')
        lines.append(f'内容比对读取 {dups.get("hashed_bytes", 0) / GB:.2f} GiB，'
                     f'确认 {dups.get("groups", 0):,} 组相同文件。副本占用不计入自动清理。')
        if dups.get('deferred_managed_files'):
            inside = dups['deferred_managed_files']
            lines.append(f'未比对的候选中，{inside:,} 个仅在程序或工程内，'
                         f'{dups["deferred_files"] - inside:,} 个所在批次含外部文件。')
        if dups.get('reused_digests'):
            lines.append(f'复用 {dups["reused_digests"]:,} 条摘要，少读 {dups.get("saved_reads", 0) / GB:.2f} GiB。')
        managed = dups.get('managed_build_counts', {})
        tools = [('Unity 工程缓存', managed.get('unity', 0)),
                 ('Rust 构建目录', managed.get('cargo', 0) + managed.get('external_cargo', 0)),
                 ('Python 虚拟环境', managed.get('venv', 0)), ('Node.js 依赖目录', managed.get('node', 0))]
        protected = [f'{count:,} 个 {name}' for name, count in tools if count]
        if protected:
            lines.append('单独保护 ' + '、'.join(protected) + '，未逐个查重。')
        stages = {'directory': '列目录', 'entry': '读属性', 'identity': '核对文件信息', 'sample': '抽样', 'full': '全文比对'}
        reasons = {'denied': '拒绝访问', 'busy': '被占用', 'missing': '已不存在', 'size': '大小变化',
                   'mtime': '修改时间不一致', 'protected': '受保护或离线', 'replaced': '文件已替换', 'unreadable': '读取失败'}
        for code, count in sorted(dups.get('read_issue_counts', {}).items()):
            stage, _, reason = code.partition(':')
            lines.append(f'  {stages.get(stage, "其他")} · {reasons.get(reason, "未能核实")} {count:,} 处')
        if dups.get('review_in_tool'):
            lines.append(f'首轮有 {dups["review_in_tool"]:,} 组涉及程序或工程，单独列在重复文件页。')
        if 'initial_pending' in dups:
            lines.append(f'从首轮剩余的 {dups["initial_pending"]:,} 个候选继续检查，'
                         f'新增 {dups["supplemental_groups"]:,} 组，保持原方案勾选。')
        if dups.get('reference_locations'):
            lines.append(f'为核对工程引用，查阅了 {dups["reference_files"]:,} 个文件，'
                         f'已完成 {dups["reference_completed"]:,} / {dups["reference_locations"]:,} 个位置的限定范围检查。')
            if dups.get('reference_cut_short') or dups.get('reference_finished_with_gaps'):
                lines.append(f'另有 {dups.get("reference_finished_with_gaps", 0):,} 个位置遍历结束但有跳过项，'
                             f'{dups.get("reference_cut_short", 0):,} 个位置因上限或暂停未走完。')
            if dups.get('reference_shared'):
                lines.append(f'嵌套工程间复用文本核对结果 {dups["reference_shared"]:,} 次。')
            _describe_exclusions(lines, '首轮', dups.get('reference_exclusions'))
        review = dups.get('reference_review')
        if review:
            lines.append(f'另行补查 {review["requested"]:,} 个位置。范围内查完 {review["complete"]:,} 个，'
                         f'有跳过项 {review["partial"]:,} 个，仍可继续 {review["pending"]:,} 个，'
                         f'受保护或无法进入 {review["skipped"]:,} 个。')
            lines.append(f'补查共读 {review["files"]:,} 个文件，{review["hits"]:,} 份副本有引用线索。'
                         '仅作本地提示，原体检判断和勾选不变。')
            _describe_exclusions(lines, '初始范围', review.get('unavailable_reasons'))
            _describe_exclusions(lines, '未能开始补查', review.get('skipped_reasons'))
            _describe_exclusions(lines, '常规补查', review.get('exclusions'))
            if review.get('shared_files'):
                lines.append(f'嵌套位置共享了 {review["shared_files"]:,} 次文件查阅，'
                             f'对应 {review["shared_bytes"] / GB:.2f} GiB。')
            completed = dups.get('reference_completed', 0) + review['complete']
            if (larger := review.get('larger')) is not None:
                completed += larger['complete']
                lines.append(f'对仍有大文本缺口的 {larger["requested"]:,} 个位置另查 2 至 {larger.get("max_mib", 16)} MiB 的文本，'
                             f'新增查完 {larger["complete"]:,} 个，仍有跳过项 {larger["partial"]:,} 个，'
                             f'待继续 {larger["pending"]:,} 个，受保护或无法进入 {larger["skipped"]:,} 个。')
                lines.append(f'另读 {larger["files"]:,} 份较大文本，{larger["added_hits"]:,} 份副本新增引用线索。'
                             '两次补查的位置可能重叠。')
                _describe_exclusions(lines, '未能开始较大文本补查', larger.get('skipped_reasons'))
                _describe_exclusions(lines, '较大文本补查', larger.get('exclusions'))
            reasons = {'round_limit': '已到设定轮数上限', 'time_limit': '已到本次时间上限',
                       'paused': '已暂停', 'stalled': '最后一轮没有进展，已停止重试',
                       'waiting_for_regular': '普通文本尚未查完，未开始查阅较大文本'}
            for label, part in (('普通文本', review), ('较大文本', larger)):
                if part and part.get('stop_reason') in reasons:
                    lines.append(f'{label}补查已执行 {part["passes"]} 轮。{reasons[part["stop_reason"]]}。')
            total = dups.get('reference_locations', 0)
            if total:
                lines.append(f'合计在限定范围内查完 {completed:,} / {total:,} 个位置，'
                             f'其余 {total - completed:,} 个位置有跳过项或尚未查完。')
            if states := review.get('final_states'):
                labels = {'complete': '补查完整', 'pending': '仍可继续', 'larger': '可另查大文本',
                          'protected': '仅保护或排除', 'limited': '其他检查边界',
                          'unavailable': '无法进入', 'attention': '变化或读取异常'}
                lines.append('首轮未完整的位置按最终状态各计一次。' + '、'.join(
                    f'{label} {states[k]:,} 个' for k, label in labels.items() if states.get(k)))
    titles = {'safe': '会自动勾选（执行前请核对）', 'review': '建议你看看', 'info': '仅供了解'}
    for n, (group, title) in enumerate(titles.items(), 1):
        rows = [i for i in plan['items'] if i['group'] == group]
        size = sum(i['size'] or 0 for i in rows)
        lines += ['', f'{"一二三"[n - 1]}、{title}  {len(rows)} 项  {size / GB:.2f} GB']
        if group == 'safe':
            for i in rows:
                where = show(i['paths'][0]) if i['paths'] else ''
                lines.append(f'  {_pts(i):>6} {i["title"]}  {(i["size"] or 0) / GB:.2f} GB  （{i["basis"][-1] if i.get("basis") else ""}）'
                             + (f'\n        {where}' if where else ''))
            continue
        cats: dict[str, list] = {}
        for i in rows:
            cats.setdefault(i['category'], []).append(i)
        for cat, items in cats.items():
            examples = '、'.join(f'{i["title"]}' + _pts(i)
                                + (f'（{i["blocked"]}）' if i.get('blocked') else '') for i in items[:3])
            lines.append(f'  {cat}：{len(items)} 项 {sum(i["size"] or 0 for i in items) / GB:.2f} GB  例：{examples}')
    lines += ['', f'四、值得注意（{len(findings)} 条）']
    if not findings:
        lines.append('  没有发现异常。')
    for f in findings:
        lines.append(('  ✖ 严重：' if f['level'] == 'severe' else '  ⚠ ') + f['text'])
    return '\n'.join(lines)


PROTECTED_REASONS = frozenset(('other_account', 'excluded_path', 'protected_copy', 'protected_path',
                               'dot_path', 'managed_path', 'practice', 'private_config'))
READ_REASONS = frozenset(('denied', 'busy', 'missing', 'unreadable'))


def _skipped_state(reason):
    if reason in PROTECTED_REASONS:
        return 'protected'
    if reason in ('outside_scope', 'link', 'offline'):
        return 'limited'
    return 'unavailable'


def _reference_state(issues, complete, available=True):
    """One final state per project root. Detailed reasons may still overlap."""
    if complete:
        return 'complete'
    if not available:
        return 'unavailable'
    if issues & {'timeout', 'budget', 'stopped', 'location_limit', 'project_config'}:
        return 'pending'
    if issues & (READ_REASONS | {'changed', 'encoding'}):
        return 'attention'
    if issues & {'large', 'oversized'}:
        return 'larger'
    if issues == {'excluded'}:
        return 'protected'
    return 'limited'


def follow_references(bridge, groups, max_passes=40, *, include_large=False, extended_size=False) -> dict:
    """Exercise the same bounded, cancellable review used by the UI. Never log source text or paths."""
    if type(max_passes) is not int or not 1 <= max_passes <= 240:
        raise ValueError('reference passes must be 1..240')
    if extended_size and not include_large:
        raise ValueError('extended text requires large references')
    retry = {'timeout', 'budget', 'location_limit', 'stopped', 'unreadable', 'changed', 'busy', 'project_config'}
    unavailable = {}
    by_key, initial, states = {}, {}, {}
    for group in groups:
        for f in group['files']:
            if key := f.get('ref_key'):
                initial.setdefault(key, set()).update((f.get('refs') or {}).get('issues', ()))
                if f.get('ref_boundary') or f.get('account') or f.get('blocked'):
                    unavailable[key] = f.get('ref_boundary') or ('other_account' if f.get('account') else 'protected_copy')
                else:
                    by_key.setdefault(key, {})[f['path']] = f.get('refs') or {}
    keys, bases = [], {}
    sizes = {'large', 'oversized'} if extended_size else {'large'}
    for key, issues in initial.items():
        states[key] = _reference_state(issues, False) if key in by_key else _skipped_state(unavailable[key])

    def remember(key, copies):
        if include_large and copies and all(r.get('inventory') and sizes.intersection(r.get('issues', ()))
                                           for r in copies.values()):
            bases[key] = {path: r.get('count', 0) for path, r in copies.items()}

    for key, copies in by_key.items():
        if any(retry.intersection(r.get('issues', ())) for r in copies.values()):
            keys.append(key)
        else:
            remember(key, copies)
    regular = _review_locations(bridge, keys, max_passes, remember=remember, states=states)
    if include_large:
        remaining = max_passes - regular['passes'] if not regular['pending'] else 0
        regular['larger'] = _review_locations(bridge, list(bases), remaining, large_bases=bases,
                                              extended_size=extended_size, states=states)
        if regular['pending'] and bases:
            regular['larger']['stop_reason'] = 'waiting_for_regular'
    regular['unavailable_reasons'] = dict(Counter(reason for k, reason in unavailable.items() if k not in by_key))
    regular['final_states'] = dict(Counter(states.values()))
    return regular


def _review_locations(bridge, keys, max_passes, *, remember=None, large_bases=None, extended_size=False, states=None):
    from panxu.api import REF_CONTINUOUS_SLICES, REF_EXTENDED_SLICES
    large_only = large_bases is not None
    label = '大文本补查' if large_only else '工程补查'
    total = dict(requested=len(keys), complete=0, partial=0, skipped=0, pending=len(keys), files=0,
                 hits=0, copies=0, bytes=0, passes=0, omitted=0, shared_files=0, shared_bytes=0)
    if large_only:
        total['added_hits'] = 0
        total['max_mib'] = 128 if extended_size else 16
    kinds = Counter()
    stopped = ''
    gaps, exclusions, skipped_reasons = Counter(), Counter(), Counter()
    for i in range(0, len(keys), 256):
        if total['passes'] >= max_passes:
            break
        chosen = keys[i:i + 256]
        cursor = ''
        while True:
            remaining = max_passes - total['passes']
            mode = 'extended' if remaining > REF_CONTINUOUS_SLICES else 'continuous'
            job = bridge.call('dup_references', {'ref_keys': chosen, 'resume_id': cursor, 'mode': mode,
                              'large_only': large_only, 'extended_size': extended_size,
                              'slice_limit': min(REF_EXTENDED_SLICES, remaining)})
            if not job['ok']:
                raise RuntimeError('无法启动工程引用补查')
            last_progress = 0.0
            while True:
                state = bridge.call('job', {'job_id': job['data']})['data']
                if state['status'] != 'running':
                    break
                p = state.get('progress') or {}
                if p.get('batch') and time.monotonic() - last_progress >= 20:
                    last_progress = time.monotonic()
                    print(f'{label}第 {total["passes"] + p["batch"]} 轮，本次新增 {p.get("searched", 0):,} 个文件，'
                          f'读取 {p.get("bytes", 0) / GB:.2f} GiB，'
                          f'已访问完 {p.get("done", 0)} / {len(chosen)} 个位置。', file=sys.stderr, flush=True)
                time.sleep(0.25)
            if state['status'] != 'done':
                raise RuntimeError('工程引用补查未完成')
            current = state['result']
            cursor = current['resume_id']
            total['passes'] += current['slices']
            print(f'{label}第 {total["passes"]} 轮，最近 {current["slices"]} 轮新增 {current["added_files"]:,} 个文件，'
                  f'本批剩余 {current["remaining"]} 个位置。', file=sys.stderr, flush=True)
            if current['stop_reason'] in ('paused', 'stalled', 'time_limit'):
                stopped = current['stop_reason']
            if not cursor or stopped or total['passes'] >= max_passes:
                break
        total['reused'] = total.get('reused', 0) + current.get('reused', 0)
        total['saved_bytes'] = total.get('saved_bytes', 0) + current.get('saved_bytes', 0)
        total['files'] += current['searched']
        total['bytes'] += current['bytes']
        total['shared_files'] += current.get('shared_files', 0)
        total['shared_bytes'] += current.get('shared_bytes', 0)
        total['skipped'] += len(current['skipped'])
        total['pending'] -= len(chosen) - current['remaining']
        for key in current['skipped']:
            reason = current['skipped_reasons'][key]
            skipped_reasons[reason] += 1
            if states is not None:
                states[key] = _skipped_state(reason)
        for key, row in current['reports'].items():
            labels = {v for c in row['copies'].values() for v in c.get('issues', ())}
            if states is not None:
                states[key] = _reference_state(labels, row['complete']) if row['finished'] else 'pending'
            kinds.update(c['kinds'][0] for c in row['copies'].values() if c.get('kinds'))
            if remember and row['finished']:
                remember(key, row['copies'])
            if large_only:
                total['added_hits'] += sum(entry['count'] > large_bases[key][path] for path, entry in row['copies'].items())
            total['complete'] += int(row['complete'])
            total['partial'] += int(row['finished'] and not row['complete'])
            total['copies'] += len(row['copies'])
            total['omitted'] += row.get('omitted', 0)
            total['hits'] += sum(bool(entry['count']) for entry in row['copies'].values())
            gaps.update({reason for entry in row['copies'].values() for reason in entry.get('issues', ())})
            exclusions.update({code for entry in row['copies'].values() for code in entry.get('exclusions', ())})
        if stopped:
            break
    if total['pending']:
        total['stop_reason'] = stopped or 'round_limit'
    total['skipped_reasons'] = dict(skipped_reasons)
    total['issues'] = dict(gaps)
    total['hit_kinds'] = dict(kinds)
    if exclusions:
        total['exclusions'] = dict(exclusions)
    return total


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description='Read-only check-up of this PC (nothing is changed).')
    parser.add_argument('--ai', action='store_true', help='also ask the configured model (anonymised names are sent)')
    parser.add_argument('--threshold', type=int, default=DEFAULT_THRESHOLD, help='勾选门槛 0-10 (default %(default)s)')
    parser.add_argument('--careful', action='store_true', help='same as --threshold 8 (稳妥)')
    parser.add_argument('--compare-space', action='store_true', help='repeat each space scope and audit deltas')
    parser.add_argument('--no-space', action='store_true', help='skip the local fixed drive scan')
    parser.add_argument('--no-other-drives', action='store_true', help='skip whole-disk enumeration of other drives; keep personal locations')
    duplicate_mode = parser.add_mutually_exclusive_group()
    duplicate_mode.add_argument('--no-dups', action='store_true', help='skip the duplicate search')
    duplicate_mode.add_argument('--continue-duplicates', action='store_true',
                                help='also compare pending batches locally, without the initial read or time limit')
    parser.add_argument('--fast-references', action='store_true',
                        help='allow two small sources from one folder at a time within the regular reference limits')
    parser.add_argument('--all-duplicates', action='store_true',
                        help='include internal program and project candidates in the bounded first pass')
    parser.add_argument('--continue-references', action='store_true',
                        help='review unfinished project locations locally (40 rounds by default, no AI)')
    parser.add_argument('--large-references', action='store_true',
                        help='also review texts over 2 MiB up to 16 MiB within the same --reference-passes budget')
    parser.add_argument('--extended-references', action='store_true',
                        help='explicitly raise the second pass ceiling from 16 to 128 MiB, still within all round caps')
    parser.add_argument('--reference-passes', type=int, metavar='N',
                        help='maximum 45-second rounds for --continue-references (1..240)')
    parser.add_argument('--exclude', action='append', default=[], metavar='DIR',
                        help='exclude a directory in this temporary profile (repeatable)')
    parser.add_argument('--out', help='also write the report to this file')
    parser.add_argument('--save', help='write a summary (JSON) to compare with later')
    parser.add_argument('--compare', help='compare with a summary written by --save')
    parser.add_argument('--full-paths', action='store_true', help='do not replace the user name in paths')
    parser.add_argument('--sandbox', help=argparse.SUPPRESS)  # run against a 演练环境 (tests of this tool)
    args = parser.parse_args(argv)
    if args.compare_space and args.no_space:
        parser.error('--compare-space requires space analysis')
    if args.fast_references and args.no_dups:
        parser.error('--fast-references requires duplicate checking')
    if args.all_duplicates and args.no_dups:
        parser.error('--all-duplicates requires duplicate checking')
    if args.continue_references and args.no_dups:
        parser.error('--continue-references requires duplicate checking')
    if args.large_references and not args.continue_references:
        parser.error('--large-references requires --continue-references')
    if args.extended_references and not args.large_references:
        parser.error('--extended-references requires --large-references')
    if args.reference_passes is not None and (not args.continue_references or not 1 <= args.reference_passes <= 240):
        parser.error('--reference-passes requires --continue-references and a value in 1..240')

    from panxu.api import Backend, Bridge
    from panxu.app import default_data_dir
    from panxu.settings import Settings

    real_data = default_data_dir()
    tmp = tempfile.mkdtemp(prefix='panxu-check-')
    sb = None
    try:
        if args.sandbox:
            from panxu import sandbox
            sb = sandbox.Sandbox(args.sandbox)
            sandbox.activate(sb)
        backend = Backend(os.path.join(tmp, 'data'), sandbox=sb)
        if args.exclude:
            backend.settings.update({'excluded_paths': [os.path.abspath(p) for p in args.exclude]})
        print(f'管理员模式 {backend.admin}', file=sys.stderr, flush=True)
        if args.ai:
            from panxu.ai_client import PRESET_BY_ID
            real = Settings(real_data)
            ai = real.get()['ai']
            preset = PRESET_BY_ID.get(ai.get('preset'), {})
            if preset.get('requires_login'):
                print('--ai 不读取订阅凭证。请在盘序设置页手动测试订阅连接。', file=sys.stderr)
                return 2
            key = ('' if preset.get('local') else os.environ.get('PANXU_AI_KEY', '')) or real.get_secret('ai_key:' + ai['preset'])
            if not key and preset.get('needs_key', True):
                print('--ai: 盘序里没有保存 API Key', file=sys.stderr)
                return 2
            backend.settings.update({'ai': ai})
            backend.settings.set_secret('ai_key:' + ai['preset'], key)
        bridge = Bridge(backend)
        options = {'use_ai': bool(args.ai), 'space_scan': not args.no_space, 'duplicates': not args.no_dups,
                   'auto_threshold': 8 if args.careful else max(0, min(10, args.threshold))}
        if args.fast_references:
            options['fast_references'] = True
        if args.all_duplicates:
            options['split_managed_duplicates'] = False
        if args.no_other_drives:
            options['selected_drives'] = [d['root'] for d in backend.m_drives() if d.get('system') and d.get('fixed')]
        started = time.time()
        r = bridge.call('checkup', {'options': options})
        if not r['ok']:
            print(r['error'], file=sys.stderr)
            return 2
        last, last_progress = '', 0.0
        while True:
            s = bridge.call('job', {'job_id': r['data']})['data']
            stage = (s.get('progress') or {}).get('stage_label') or ''
            if stage and stage != last:
                print('…' + stage, file=sys.stderr, flush=True)
                last = stage
            if time.time() - last_progress >= 15:
                count = (s.get('progress') or {}).get('count')
                if count:
                    print('  ' + count, file=sys.stderr, flush=True)
                last_progress = time.time()
            if s['status'] != 'running':
                break
            time.sleep(0.3)
        if s['status'] != 'done':
            print(f'体检没有完成：{s.get("error") or s["status"]}', file=sys.stderr)
            return 2
        plan = s['result']
        baseline = (plan.get('coverage') or {}).get('duplicates') or {}
        if args.continue_duplicates and baseline.get('continuation_id'):
            print(f'首轮确认 {baseline["groups"]:,} 组，已核对 {baseline["checked_files"]:,} 个候选，'
                  f'继续比对其余 {baseline["deferred_files"]:,} 个。', file=sys.stderr, flush=True)
            before = json.dumps(plan['items'], sort_keys=True)
            pending = bridge.call('dup_continue', {'continuation_id': baseline['continuation_id']})
            if not pending['ok']:
                print(pending['error'], file=sys.stderr)
                return 2
            last_progress = 0.0
            while True:
                status = bridge.call('job', {'job_id': pending['data']})['data']
                if status['status'] != 'running':
                    break
                if time.time() - last_progress >= 20:
                    progress = status.get('progress') or {}
                    text = (f'已查阅 {progress.get("searched", 0):,} 个工程文件' if progress.get('phase') == 'refs'
                            else f'本轮已检查 {progress.get("completed_files", 0):,} 个候选，'
                                 f'已读 {progress.get("bytes_done", 0) / GB:.2f} GiB')
                    print(text, file=sys.stderr, flush=True)
                    last_progress = time.time()
                time.sleep(0.4)
            if status['status'] != 'done':
                print('续查未完成', status.get('error') or status['status'], file=sys.stderr)
                return 2
            plan = bridge.call('plan')['data']
            current = plan['coverage']['duplicates']
            if (json.dumps(plan['items'], sort_keys=True) != before or current != status['result']['stats']
                    or current['deferred_files'] or current['candidates'] != baseline['candidates']):
                print('严重异常，续查改变了原方案、候选总数或未核对全部批次。', file=sys.stderr)
                return 2
            current['initial_pending'] = baseline['deferred_files']
            current['initial_groups'] = baseline['groups']
            current['initial_errors'] = baseline['candidate_errors']
            current['initial_checked'] = baseline['checked_files']
            current['initial_seconds'] = baseline['seconds']
            current['initial_wasted'] = baseline['wasted']
            groups = status['result']['groups']
            current['copies'] = sum(len(g['files']) for g in groups)
            current['managed_groups'] = sum(all(f.get('place') for f in g['files']) for g in groups)
            current['managed_additions'] = sum(g['id'] >= baseline['groups'] and all(f.get('place') for f in g['files'])
                                               for g in groups)
            current['ordinary_groups'] = sum(all(not (f.get('place') or f.get('manual_reason') or f.get('blocked'))
                                                 for f in g['files']) for g in groups)
            current['protected_builds'] = sum(f.get('place') == 'build' and bool(f.get('manual_reason'))
                                              for g in groups for f in g['files'])
        if args.continue_references:
            before = json.dumps(plan, sort_keys=True)
            review = follow_references(bridge, bridge.call('dup_result')['data']['groups'], args.reference_passes or 40,
                                       include_large=args.large_references, extended_size=args.extended_references)
            checks = [review, review['larger']] if args.large_references else [review]
            check_counts = plan['coverage'].get('duplicates') or {}
            checked = check_counts.get('reference_completed', 0) + sum(review['final_states'].values())
            if (json.dumps(bridge.call('plan')['data'], sort_keys=True) != before or
                    checked != check_counts.get('reference_locations', 0) or
                    any(sum(c[k] for k in ('complete', 'partial', 'skipped', 'pending')) != c['requested'] for c in checks)
                    or sum(c['passes'] for c in checks) > (args.reference_passes or 40)):
                print('严重异常，引用补查修改了原体检或统计不匹配。', file=sys.stderr)
                return 2
            plan['coverage']['duplicates']['reference_review'] = review
        env = backend.env
        findings = check_plan(plan, env, backend.insights, backend.junk_rows)
        if backend.scan is not None and backend.scan.complete:
            scan = backend.scan
            findings.extend(check_space(backend.m_space_treemap(scan.root.id), scan.stats,
                                        backend.m_space_issues(scan.finished_at)))
            findings.extend(check_folders(plan, scan))
            if args.compare_space:
                expected = len(scan.roots)
                del scan
                checks, readings = check_comparison(backend, expected)
                findings.extend(checks)
                print(f'空间复查 {len(readings)}/{expected} 个范围，'
                      f'变化区域 {sum(r["changes"] for r in readings)} 处', file=sys.stderr, flush=True)
        drive = next((d for d in bridge.call('drives')['data'] if d['system']), None)
        report = render(plan, findings, env, time.time() - started, args.full_paths, drive, bool(plan['ai'].get('used')))
        if args.compare:
            with open(args.compare, encoding='utf-8') as fh:
                changes = compare(json.load(fh), summary(plan))
            report += '\n\n五、和上次相比\n' + ('\n'.join('  ' + c for c in changes) if changes else '  没有明显变化。')
        print(report)
        if args.out:
            with open(args.out, 'w', encoding='utf-8') as fh:
                fh.write(report + '\n')
        if args.save:
            with open(args.save, 'w', encoding='utf-8') as fh:
                json.dump(summary(plan), fh, ensure_ascii=False, indent=1)
        if any(f['level'] == 'severe' for f in findings):
            return 2
        return 1 if findings else 0
    finally:
        if sb is not None:
            from panxu import sandbox
            sandbox.deactivate()
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == '__main__':
    sys.exit(main())
