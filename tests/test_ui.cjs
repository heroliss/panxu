// node tests/test_ui.cjs — pure UI helpers (no DOM needed)
'use strict';
const assert = require('assert');
global.window = global;
const PX = require('../web/ui.js');
require('../web/guide.js');
assert.strictEqual(PX.guide.find('Ｃ 盘满了')[0].page, 'space');
assert.strictEqual(PX.guide.find('磁盘空间变化')[0].section, 'changes');
assert.match(PX.guide.find('整目录删除')[0].tip, /核对目录树.*跳过/);
assert.strictEqual(PX.guide.find('误删')[0].page, 'history');
assert.strictEqual(PX.guide.find('相同照片')[0].page, 'dups');
assert.strictEqual(PX.guide.find('继续查重')[0].page, 'dups');
assert.match(PX.guide.find('分步比对')[0].tip, /同大小.*深入比对/);
assert.match(PX.guide.find('加快工程引用检查')[0].tip, /同时读两份.*上限/);
assert.match(PX.guide.find('暂停比对')[0].tip, /继续比对.*续查新增/);
assert.match(PX.guide.find('工程引用')[0].tip, /完整路径.*备份/);
assert.match(PX.guide.find('引用补查')[0].tip, /本机.*动态加载/);
assert.match(PX.guide.find('连续补查')[0].tip, /连续补查/);
assert.match(PX.guide.find('Ollama')[0].tip, /本机模型/);
assert.match(PX.guide.find('Claude')[0].tip, /手动咨询/);
assert.strictEqual(PX.guide.find('托盘')[0].section, 'general');
assert.strictEqual(PX.guide.find('更新包')[0].section, 'about');
assert.match(PX.guide.find('试复核')[0].tip, /虚构副本/);
assert.strictEqual(PX.guide.find('Gradle')[0].page, 'junk');
assert.strictEqual(PX.guide.find('隐私')[0].page, 'settings');
assert.strictEqual(PX.guide.find('隐私')[0].section, 'ai');
assert.strictEqual(PX.guide.find('排除目录')[0].section, 'exclude');
assert.strictEqual(PX.guide.find('主题')[0].section, 'general');
assert.strictEqual(PX.guide.find('自动勾选')[0].section, 'scope');
assert.strictEqual(PX.guide.find('', 'large')[0].page, 'large');
assert.strictEqual(PX.guide.find('???不存在的主题').length, 0);
assert.strictEqual(new Set(PX.guide.find('').map((t) => t.page)).size, 11);
assert.strictEqual(PX.guide.find('CPU')[0].page, 'resources');
assert.match(PX.guide.find('悬浮窗')[0].tip, /拖动.*贴边条.*任务栏/);
assert.match(PX.guide.find('温度')[0].tip, /封装温度/);
assert.match(PX.guide.find('一键内存清理')[0].tip, /允许.*最小化.*盘序.*受保护/);
require('./test_activity_ui.cjs');
require('./test_dup_batch_ui.cjs');
require('./test_live_scan_ui.cjs');
const updateDone = require('./test_update_dialog.cjs');
const aiStatusDone = require('./test_ai_status_ui.cjs');
const advisorDone = require('./test_advisor_ui.cjs');
const dupPreviewDone = require('./test_dup_preview_ui.cjs');
const referenceDone = require('./test_reference_ui.cjs');
const junkDone = require('./test_junk_ui.cjs');
const deleteDone = require('./test_delete_ui.cjs');
const recoveryDone = require('./test_recovery_ui.cjs');
const spaceViewDone = require('./test_space_view_ui.cjs');
const spaceIssuesDone = require('./test_space_issues_ui.cjs');
const spaceHistoryDone = require('./test_space_history_ui.cjs');
const resourcesDone = require('./test_resources_ui.cjs');
const meterDone = require('./test_meter_ui.cjs');

PX.sel.restore({ rules: ['same', 'expanded', 'missing', 'busy'], paths: ['mine'] });
PX.sel.reconcileRules([{ id: 'same', available: true }, { id: 'expanded', available: true, review_changed: true },
  { id: 'new', available: true, selected: true }, { id: 'busy', available: true, blocked: 'in use' }]);
assert.deepStrictEqual(PX.sel.export(), { rules: ['same'], paths: ['mine'], items: [] });
PX.sel.restore({ rules: ['same', 'changed', 'manually-reviewed', 'vanished'], paths: ['file'] });
PX.sel.reconcileRules([{ id: 'same', available: true }, { id: 'changed', available: true, review_changed: true, reset_pick: true },
  { id: 'manually-reviewed', available: true, review_changed: true, reset_pick: false }]);
assert.deepStrictEqual(PX.sel.export(), { rules: ['same', 'manually-reviewed'], paths: ['file'], items: [] });
PX.sel.restore({});
assert.strictEqual(PX.scoreTick({ score: 100, personal: true, account: 'Other' }, 5, true), null);
assert.strictEqual(PX.scoreTick({ score: 100, eligible: true, review_changed: true }, 5, false), null);
assert.strictEqual(PX.scoreTick({ score: 100, personal: true, manual_only: true }, 5, true), null);
assert.strictEqual(PX.bulkPlanItem({ kind: 'rule', action: 'delete', eligible: false }), false);
assert.strictEqual(PX.bulkPlanItem({ kind: 'rule', action: 'delete', eligible: true }), true);
assert.strictEqual(PX.bulkPlanItem({ kind: 'paths', action: 'recycle', hold_reason: '用途不明' }), false);
assert.strictEqual(PX.bulkPlanItem({ kind: 'paths', action: 'recycle', personal: true }), true);
assert.strictEqual(PX.bulkPlanItem({ kind: 'dup', action: 'recycle', personal: true, manual_only: true }), false);
assert.strictEqual(PX.bulkPlanItem({ action: 'disable', eligible: true }), false);
{
  const pending = { status: 'pending', action: 'recycle', group: 'review' };
  assert.strictEqual(PX.planFilter({ ...pending, blocked: '已占用' }, true), 'blocked');
  assert.strictEqual(PX.planFilter({ ...pending, group: 'info', action: 'none' }, true), 'info');
  assert.strictEqual(PX.planFilter({ ...pending, action: 'uninstall' }, true), 'review');
  assert.strictEqual(PX.planFilter({ ...pending, status: 'done' }, false), null);
  assert.strictEqual(PX.planFilter({ ...pending, group: 'safe' }, false), 'review');
  assert.strictEqual(PX.planFilter(pending, true), 'selected');
  const items = Array.from({ length: 95 }, (_, i) => ({ ...pending, group: i < 24 ? 'safe' : i < 82 ? 'review' : 'info',
    action: i < 82 ? 'recycle' : 'none', blocked: i === 81 ? '已占用' : null }));
  const count = (selected) => items.reduce((by, it, i) => { by[PX.planFilter(it, selected(i))]++; return by; },
    { selected: 0, review: 0, blocked: 0, info: 0 });
  assert.deepStrictEqual(count((i) => i < 24), { selected: 24, review: 57, blocked: 1, info: 13 });
  assert.deepStrictEqual(count((i) => i < 25), { selected: 25, review: 56, blocked: 1, info: 13 });
  assert.deepStrictEqual(count(() => false), { selected: 0, review: 81, blocked: 1, info: 13 });
}
const cacheRule = { name: '应用缓存' }, cache = { available: true, size: 123, eligible: true };
const ready = { visible: true, reason: '', ready: true, bulk: true, unknown: false };
assert.deepStrictEqual(PX.junkStatus(cacheRule, cache, false), ready);
assert.match(PX.junkStatus(cacheRule, { unreadable: 1, vanished: 1 }, true).reason, /内容有变化/);
assert.match(PX.junkStatus(cacheRule, { unreadable: 2, vanished: 1 }, true).reason, /无法读取/);
assert.strictEqual(PX.junkStatus(cacheRule, { unreadable: 1, vanished: 1, error: '拒绝访问' }, true).reason, '拒绝访问');
assert.deepStrictEqual(PX.junkStatus(cacheRule, { ...cache, review_changed: true }, true), { ...ready, bulk: false });
assert.deepStrictEqual(PX.junkStatus(cacheRule, { ...cache, held: [{}] }, true), ready);
for (const row of [{ ...cache, scope_blocked: true }, { ...cache, running: ['app'] }, { busy_files: 1 }, { held: [{}] },
  { unreadable: 1 }, { needs_admin: true }, { error: '未知' }, { ...cache, blocked: '重新检查' }]) {
  const state = PX.junkStatus(cacheRule, row, false);
  assert(state.visible && state.reason && !state.bulk && !state.ready && !state.unknown);
}
assert.strictEqual(PX.junkStatus({ admin: true }, cache, false).ready, false);
assert.strictEqual(PX.junkStatus(cacheRule, { available: false, running: ['other channel'] }, false).visible, false);
assert.strictEqual(PX.junkStatus(cacheRule, { ...cache, size: null, eligible: false }, true).unknown, true);
const original = { path: 'source.png', mtime: 10, ai: { verdict: 'delete' } };
const built = { ...original, path: 'b', mtime: 5, place: 'build' };
const manual = { ...original, path: 'protected.tga', manual_reason: '工程素材' };
const extraCopy = { ...original, path: 'copy2.png', mtime: 15 };
const database = { ...original, path: 'state.vscdb', manual_reason: '数据库' };
const recovery = { ...extraCopy, path: 'state.vscdb.BACKUP', manual_reason: '备份' };
assert.strictEqual(PX.duplicateKind({ files: [database, recovery] }), 'caution');
assert.strictEqual(PX.copyPlanNote({ keeps: ['D:\\data\\notes.db'], paths: ['D:\\data\\notes.db.bak'] }),
  '保留「notes.db」，确认后移走「notes.db.bak」');
assert.strictEqual(PX.copyPlanNote({ keep: 'D:\\images\\shot.png', paths: ['E:\\images\\shot.png'] }),
  '保留「D:\\images\\shot.png」，确认后移走「E:\\images\\shot.png」');
assert.strictEqual(PX.copyPlanNote({ keeps: [], paths: ['only'], why: '全部移到回收站' }), '全部移到回收站');
assert.match(PX.copyPlanNote({ keeps: ['one'], paths: ['x', 'y'] }), /等 2 份/);
assert.match(PX.copyPlanNote({ keeps: ['a'.repeat(110)], paths: ['x'] }), /展开核对完整路径/);
assert.deepStrictEqual([...PX.copyWarnings([database, recovery], new Set([recovery.path]))], [[recovery.path, '备份']]);
assert.strictEqual(PX.copyWarnings([original, extraCopy], new Set([extraCopy.path])).size, 0);
assert.match(PX.copyWarnings([original, built], new Set([original.path])).get(original.path), /不再保留独立/);
assert.match(PX.copyWarnings([{ path: 'D:\\原件.png' }, { path: 'E:\\备件.png' }], new Set(['D:\\原件.png'])).get('D:\\原件.png'), /不同磁盘/);
for (const byAI of [false, true]) {
  assert.deepStrictEqual(PX.bulkCopies([database, recovery], 'newest', byAI), []);
  assert.deepStrictEqual(PX.bulkCopies([original, recovery], 'oldest', byAI), []);
}
const listed = { children: [{ path: 'D:\\here', size: 2 }], files: [] };
const found = { items: [{ path: 'C:\\demo', size: 17 }, { path: 'C:\\demo\\files', size: 8 },
  { path: 'C:\\demo2', size: 21 }, { path: 'D:\\protected', size: 64, blocked: 'protected' }] };
const picks = new Set([listed.children[0].path, ...found.items.map((x) => x.path)]);
assert.deepStrictEqual(PX.spaceSelection(listed, found, true, picks), {
  paths: ['C:\\demo', 'C:\\demo\\files', 'C:\\demo2'], targets: ['C:\\demo', 'C:\\demo2'], bytes: 38 });
assert.deepStrictEqual(PX.spaceSelection(listed, null, true, picks), { paths: [], targets: [], bytes: 0 });
assert.deepStrictEqual(PX.spaceSelection(listed, found, false, picks), {
  paths: ['D:\\here'], targets: ['D:\\here'], bytes: 2 });
const copyGroups = [{ files: [original, extraCopy] }, { files: [manual, built] }];
assert.deepStrictEqual(PX.reviewableFindings([{ id: 'empty', kind: 'empty_folders', files: [original] },
  { id: 'files', files: [original, { path: 'private', account: 'guest' }, { path: 'skip', blocked: 'excluded' }] }]),
[{ id: 'files', files: [original] }]);
const namedFile = { name: '最终版.docx', path: 'E:\\文档\\最终版.docx' };
const namedCopy = { name: '最终版 - 副本.docx', path: 'E:\\存档\\最终版 - 副本.docx',
  note: '和「最终版.docx」内容完全相同', ai: { reason: '保留最终版.docx' } };
assert(PX.matchesFilePath(namedFile, '最终版.DOCX'));
assert(PX.matchesFilePath(namedCopy, 'e:/存档'));
assert(!PX.matchesFilePath(namedCopy, '最终版.docx'));
assert(PX.matchesFilePath(namedCopy, ''));
const readyForReview = { files: [original, { path: 'inside', place: 'project' }] };
assert.deepStrictEqual(PX.duplicateReviewGroups([readyForReview, { files: [original, built] },
  { files: [original, { place: 'project', blocked: 'protected' }] }, { files: [original, extraCopy] }]), [readyForReview]);
const beforeScan = { groups: [{ content_id: 'same', files: [original, extraCopy, built] }] };
for (const newer of [{ mtime: 17 }, { size: 200 }, { manual_only: true }, { disk_image: true },
  { ai: { verdict: 'keep' } }, { manual_reason: '发现配套文件' }, { refs: { count: 1 } }, { refs: { complete: false } },
  { place: 'program' }, { blocked: '受保护' }]) {
  const changed = { groups: [{ content_id: 'same', files: [original, { ...extraCopy, ...newer }, built] }] };
  const picked = new Set([original.path]);
  assert.strictEqual(PX.reconcileCopies(beforeScan, changed, picked), 1);
  assert.strictEqual(picked.size, 0);
  assert.strictEqual(PX.reconcileCopies(changed, changed, new Set([original.path])), 0);
}
const priorTicks = new Set([original.path, extraCopy.path, 'other']);
assert.strictEqual(PX.reconcileCopies(beforeScan, { groups: [{ content_id: 'same', files: [built, original, extraCopy] }] }, priorTicks), 0);
assert.strictEqual(PX.reconcileCopies(beforeScan, { groups: [{ content_id: 'same', files: [original, extraCopy] }] }, priorTicks), 2);
assert.deepStrictEqual([...priorTicks], ['other']);
priorTicks.add(original.path);
assert.strictEqual(PX.reconcileCopies(beforeScan, { groups: [{ ...beforeScan.groups[0], content_id: 'changed' }] }, priorTicks), 1);
assert.deepStrictEqual(PX.suggestCopies(copyGroups, new Set(), 'oldest'), [extraCopy]);
assert.deepStrictEqual(PX.suggestCopies(copyGroups, new Set([original.path]), 'oldest'), []);
assert.deepStrictEqual(PX.suggestCopies(copyGroups, new Set([original.path]), 'oldest', true), []);
const folderRows = [{ verdict: 'clean' }, { verdict: 'keep' }, { verdict: 'review', expanded: true },
  { verdict: 'review' }, { verdict: 'clean', blocked: 'protected' }, { verdict: 'unknown' }].map((s, path) => ({ ...s, path }));
assert.deepStrictEqual(PX.actionableFolders(folderRows, new Set(folderRows.map((s) => s.path))), [folderRows[0], folderRows[3]]);
for (const byAI of [true, false]) {
  for (const place of ['build', 'program', 'project', 'near']) {
    assert.deepStrictEqual(PX.bulkCopies([original, { ...built, place }], 'oldest', byAI), []);
    assert.deepStrictEqual(PX.bulkCopies([original, extraCopy, { ...built, place }], 'oldest', byAI), [extraCopy]);
  }
  assert.deepStrictEqual(PX.bulkCopies([original, built, extraCopy], 'oldest', byAI), [extraCopy]);
  assert.deepStrictEqual(PX.bulkCopies([manual, built], 'oldest', byAI), []);
  assert.deepStrictEqual(PX.bulkCopies([original, extraCopy], 'newest', byAI), [original]);
}

// Moving to the bin and later emptying it must not count the same bytes twice.
const impact = PX.planImpact([{ action: 'recycle', size: 700 }, { action: 'delete', size: 250 },
  { action: 'delete', rule: 'component_store', size: 0 }, { action: 'disable' }, { action: 'service' },
  { action: 'uninstall', size: 300 }, { action: 'none', size: 900 }, { action: 'delete', size: 150, blocked: 'in use' },
  { action: 'delete', size: 900, status: 'done' }]);
assert.deepStrictEqual(impact, { direct: 250, directCount: 2, unmeasured: 1, bin: 700, binCount: 1, changes: 2 });
assert.strictEqual(PX.directEstimate(impact), '250 B + 未知');
assert.strictEqual(PX.directEstimate(PX.planImpact([{ action: 'delete', rule: 'component_store' }])), '无法估算');
assert.match(PX.completedImpact({ deleted: { bytes: 800 }, permanent: { bytes: 50 }, recycled: { bytes: 200 } }),
  /直接释放 850 B.*回收站 200 B.*尚未释放/);
assert.ok(!PX.completedImpact({ recycled: { bytes: 200 } }).includes('直接释放'));
{
  const sys = { id: 'component_store', name: '组件存储清理（WinSxS）', freed: 0, files: 0 };
  const denied = { ...sys, error: 'Windows 拒绝访问', error_code: '0x80070005', advice: '请先完成更新' };
  const partial = { ...sys, error: '清理工具未完成', skipped: '跳过了部分位置' };
  const done = { id: 'thumbcache', name: '缩略图缓存', freed: 7347640, files: 4 };
  const held = { name: '缓存', failed: 2, in_use: 2 };
  assert.strictEqual(PX.junkStatus({ ...sys, admin: true }, { ...cache, size: 0 }, true).unknown, true);
  assert.strictEqual(PX.junkIssue(null), null);
  assert.strictEqual(PX.junkIssue(done), null);
  assert.strictEqual(PX.junkOutcome([done], 15, true).title, '已停止清理');
  assert.strictEqual(PX.junkOutcome([done], 15, true).tone, 'info');
  assert.match(PX.junkOutcome([{ error: '失败' }], 0, true).title, /已停止.*出错/);
  assert.match(PX.completedImpact({ cancelled: true, deleted: { bytes: 30 } }), /已停止处理.*30 B/);
  const retained = { ...done, outside_review: 3, partial_reason: '保留变动文件' };
  assert.match(PX.completedImpact(retained), /已保留 3 个扫描后/);
  assert.strictEqual(PX.junkOutcome([retained]).tone, 'info');
  assert.strictEqual(PX.junkIssue(retained).tone, 'info');
  assert.match(PX.junkIssue({ ...retained, failed: 1 }).text, /未能清理.*已保留 3 个/);
  assert.strictEqual(PX.junkIssue({ ...retained, failed: 1 }).tone, 'bad');
  assert.strictEqual(PX.junkOutcome([done], done.freed).tone, 'good');
  assert.strictEqual(PX.junkOutcome([denied]).title, '清理未完成');
  assert.strictEqual(PX.junkOutcome([partial]).tone, 'bad');
  assert.strictEqual(PX.junkIssue(partial).text, partial.error);
  assert.strictEqual(PX.junkIssue(partial).code, '');
  assert.strictEqual(PX.junkIssue({ error: '回收站未能清空' }).tone, 'bad');
  assert.strictEqual(PX.junkIssue(denied).advice, denied.advice);
  assert.strictEqual(PX.junkIssue({ skipped: '需要管理员权限' }).tone, 'warn');
  assert.strictEqual(PX.junkOutcome([{ skipped: '请先关闭' }]).title, '本次未清理');
  const mix = PX.junkOutcome([done, held, denied], done.freed);
  assert.strictEqual(mix.title, '部分完成 · 1 项出错');
  assert.strictEqual(mix.tone, 'warn');
  assert.strictEqual(mix.issues[0].issue.code, '0x80070005');
  assert.strictEqual(mix.issues[1].issue.tone, 'warn');
  assert.match(mix.issues[1].issue.text, /2 个文件正在使用/);
  assert.match(PX.junkIssue({ ...held, failed: 5 }).text, /3 个文件未能清理/);
  assert.strictEqual(PX.junkIssue({ ...held, failed: 5 }).tone, 'bad');
  assert.match(PX.junkIssue({ held: [{ app: '应用' }, '浏览器'] }).text, /应用、浏览器/);
  assert.strictEqual(PX.junkIssue({ partial_reason: '部分文件保留' }).tone, 'warn');
  const partialBin = PX.junkIssue({ recycle: {}, partial_reason: '回收站中仍有 1 项', unmeasured: true });
  assert.strictEqual(partialBin.tone, 'warn');
  assert.match(partialBin.text, /回收站中仍有 1 项.*未取得完整/);
  assert.match(PX.junkOutcome([{ ...sys, restart_required: true }]).title, /需重启 Windows/);
  assert.match(PX.completedImpact({ restart_required: true }), /需重启 Windows/);
}
assert.strictEqual(PX.changeText(0), '未变化');
assert.strictEqual(PX.changeText(null), '未能完整测量');
assert.strictEqual(PX.changeText(-2048), '减少 2 KB');
assert.strictEqual(PX.changeText(4294967296), '增加 4.0 GB');
assert.match(PX.junkOutcome([{ unmeasured: true }]).title, /未能测量/);
const uncertainReceipt = PX.completedImpact({ unconfirmed: { count: 2, bytes: 300 } });
assert.match(uncertainReceipt, /2 项还原状态待核实/);
assert.doesNotMatch(uncertainReceipt, /直接释放|移入回收站/);
const mixedBin = { kind: 'recycle', freed: 800, details: { permanent_bytes: 50, unconfirmed_bytes: 300 } };
assert.strictEqual(PX.historyReleased(mixedBin), 50);
assert.strictEqual(PX.historyBinned(mixedBin), 450);
assert.strictEqual(PX.historyBinned({ ...mixedBin, state: 'interrupted' }), 0);
const history = [{ kind: 'recycle', freed: 100 }, { kind: 'junk', freed: 95 },
  { kind: 'recycle', freed: 80, details: { permanent_bytes: 20 } }];
assert.strictEqual(history.reduce((n, row) => n + PX.historyReleased(row), 0), 115);
const bin = { estimate: 8192, free_delta: { C: 4096, D: -1024 }, measured: true, remaining: [0, 0] };
assert.match(PX.recycleSummary(bin), /8 KB.*增加 3 KB.*复核为空/);
assert.match(PX.recycleSummary({ ...bin, remaining: null, free_delta: {} }), /未能测得.*未能复核/);
assert.match(PX.recycleSummary({ ...bin, remaining: [54, 1], measured: false, free_delta: { C: -17 } }),
  /部分磁盘可用空间减少 17 B.*仍有 1 项/);

// Home-only defaults migrate without changing standalone tools; an empty disk selection stays empty.
const homeDisks = [{ root: 'C:\\', fixed: true, system: true }, { root: 'D:\\', fixed: true }, { root: 'F:\\', removable: true }];
const savedOptions = Object.freeze({ use_ai: true, selected_drives: ['D:\\'], duplicates: false });
assert.deepStrictEqual(PX.runOptions(savedOptions, true), { ...savedOptions, use_ai: false });
assert.strictEqual(PX.runOptions(savedOptions, false, false).use_ai, false);
assert.strictEqual(PX.runOptions(savedOptions).use_ai, true);
const unit = 1024 ** 3;
const twoDrives = [{ ...homeDisks[0], total: 50 * unit, free: 7 * unit }, { ...homeDisks[1], total: 900 * unit, free: 80 * unit }];
assert.match(PX.spaceAdvice(twoDrives).title, /C: 空间告急/);
assert.match(PX.spaceAdvice(twoDrives.slice(1)).title, /D: 空间紧张/);
assert.strictEqual(PX.spaceAdvice([]).page, 'mine');
assert.match(PX.spaceAdvice([{}]).title, /暂无/);
assert.deepStrictEqual(PX.checkupDriveRoots(homeDisks), ['C:\\', 'D:\\']);
assert.deepStrictEqual(PX.checkupDriveRoots(homeDisks, { selected_drives: ['C:\\'] }), ['C:\\']);
assert.deepStrictEqual(PX.checkupDriveRoots(homeDisks, { selected_drives: ['d:/', 'F:\\', 'X:\\'] }), ['D:\\', 'F:\\']);
assert.deepStrictEqual(PX.checkupDriveRoots(homeDisks, { selected_drives: [] }), []);
const noAIScopes = Object.fromEntries(PX.checkupAIScopes.map(([key]) => [key, false]));
assert.strictEqual(PX.checkupAIEnabled({ ai_scopes: noAIScopes }), false);
assert.strictEqual(PX.checkupAIEnabled({ use_ai: false }), false);
assert.strictEqual(PX.checkupAIEnabled({ duplicates: false, ai_scopes: { ...noAIScopes, duplicates: true } }), false);
assert.strictEqual(PX.checkupAIEnabled({ ai_scopes: { ...noAIScopes, files: true } }), true);
// Coverage describes the completed run, with derived large-file results and partial startup coverage.
const coverage = PX.checkupCoverage({ options: { duplicates: false }, coverage: { space: null, startup: { count: 3 } } });
assert.strictEqual(coverage.find((r) => r.page === 'space').status, '未检查');
assert.deepStrictEqual(coverage.find((r) => r.page === 'space').extra, ['large', '大文件']);
assert.strictEqual(coverage.find((r) => r.page === 'dups').status, '未检查');
assert.strictEqual(coverage.find((r) => r.page === 'startup').status, '部分覆盖');
assert.strictEqual(coverage.find((r) => r.page === 'apps').status, '未覆盖');
const partial = PX.checkupCoverage({ options: { cross_drive_duplicates: false },
  personal_scan: { truncated: true }, coverage: { space: { incomplete: true }, duplicates: { truncated: true } } });
assert.strictEqual(partial.find((r) => r.page === 'space').status, '有跳过项');
const guardedSpace = { incomplete: true, files: 734, protected: 12 };
const guardedCard = PX.checkupCoverage({ coverage: { space: guardedSpace } }).find(r => r.page === 'space');
assert.equal(guardedCard.status, '已检查');
assert.match(guardedCard.note, /自动跳过 12 个保护位置/);
assert.doesNotMatch(PX.spaceReadNote(guardedSpace, true), /拒绝访问|读取失败|提权/);
assert.match(PX.guide.find('系统隐藏文件')[0].tip, /自动保护.*普通隐藏文件/);
assert.strictEqual(partial.find((r) => r.page === 'mine').status, '部分完成');
assert.strictEqual(partial.find((r) => r.page === 'dups').status, '部分完成');
assert.match(partial.find((r) => r.page === 'dups').note, /同一磁盘/);
const refs = { references_complete: false, reference_completed: 7, reference_locations: 12 };
const testDrives = [{ root: 'C:\\', fixed: true, system: true }, { root: 'E:/', fixed: true }, { root: 'F:', fixed: false }];
assert.deepStrictEqual(PX.checkupDriveRoots(testDrives, { selected_drives: ['e:\\', 'c:'] }), ['C:\\', 'E:/']);
assert.deepStrictEqual(PX.checkupDriveRoots(testDrives, { selected_drives: 'C:' }), []);
assert.deepStrictEqual(PX.checkupDriveRoots(testDrives, { selected_drives: [] }), []);
assert.deepStrictEqual(PX.checkupDriveRoots(testDrives, { selected_drives: ['e:/folder/', 'f:\\'] }), ['F:']);
const aiReady = (preset, model, features, extras = {}) => PX.checkupAIReady({
  settings: { ai: { preset, model } }, presets: [{ id: preset, ...features }], ...extras });
assert.strictEqual(aiReady('chatgpt', 'model', { needs_key: false, requires_login: true }, { has_key: true }), false);
assert.strictEqual(aiReady('chatgpt', 'model', { requires_login: true }, { has_login: true }), true);
assert.strictEqual(aiReady('chatgpt', '  ', { requires_login: true }, { has_login: true }), false);
assert.strictEqual(aiReady('lmstudio', 'local', { needs_key: false, local: true }), true);
assert.strictEqual(aiReady('custom', 'model', {}), false);
assert.match(PX.fileRiskNote({ place: 'program', ai: { verdict: 'delete' } }), /保留/);
assert.match(PX.fileRiskNote({ refs: { complete: false } }), /动态加载/);
assert.match(PX.fileRiskNote({ refs: { complete: true, count: 1 } }), /同名引用/);
assert.strictEqual(PX.fileRiskNote({}), '');
{
  const original = { ...refs, scan_id: 'original', groups: 7, deferred_files: 'private.txt', wasted: 16 * 1024 ** 2,
    roots: ['E:\\private.txt'], read_errors: -1, read_issue_counts: { 'private.txt': 1 } };
  const plan = { coverage: { duplicates: original, space: { files: 365, denied: Infinity, errors: ['private.txt'] } } };
  const tool = { stats: { ...original, scan_id: 'standalone', reference_completed: 4 }, groups: [{ path: 'private.txt' }] };
  const previous = PX.dupReferences;
  PX.dupReferences = { progress: (id) => id === 'original' ? { complete: 2, partial: 1, waiting: 2 } : null };
  const text = PX.inquirySummary(plan, tool);
  assert.match(text, /已统计文件数 365/);
  assert.match(text, /组数 7 组/);
  assert.match(text, /查完的位置数 9/);
  assert.match(text, /可继续补查的位置数 2/);
  assert.match(PX.referenceNote(original), /补查后.*9 \/ 12.*2 个可继续/);
  assert.doesNotMatch(text, /original|standalone|private|Infinity|读取异常数|待比对候选文件数/);
  const impact = { direct: 2048, directCount: 2, bin: 'private.txt', binCount: 1, unmeasured: -2, changes: 'private.txt' };
  const draft = PX.inquirySummary(plan, tool, impact);
  assert.match(draft, /永久清理项数 2.*\n.*2 KB/);
  assert.match(draft, /不会立即释放空间/);
  assert.doesNotMatch(draft, /private|无法估算|系统设置变更数/);
  assert.match(PX.inquirySummary(null, tool), /查完的位置数 4/);
  assert.doesNotMatch(PX.inquirySummary({ coverage: {} }, tool), /工程引用/);
  original.superseded = true;
  assert.match(PX.inquirySummary(plan, tool), /查完的位置数 4/);
  assert.doesNotMatch(PX.inquirySummary(plan, null), /工程引用/);
  assert.match(PX.referenceNote(original), /7 \/ 12/);
  PX.dupReferences = previous;
}
assert.deepStrictEqual(PX.comparisonRatio({ candidates: 10001, checked_files: 10000 }).text, '99%');
assert.strictEqual(PX.comparisonRatio({ candidates: 10001, checked_files: 1 }).text, '<1%');
assert.strictEqual(PX.comparisonRatio({ candidates: 100, checked_files: 100 }).text, '100%');
assert.strictEqual(PX.comparisonRatio({ candidates: 0, checked_files: 0 }), null);
assert.strictEqual(PX.comparisonRatio({ candidates: 6, checked_files: 9 }), null);
const diagnostic = { read_errors: 8, candidate_errors: 1, checked_files: 10,
  read_issue_counts: { 'identity:mtime': 6, 'directory:denied': 1, 'sample:missing': 1 } };
assert.strictEqual(PX.readIssues(diagnostic).length, 3);
assert.strictEqual(PX.duplicateSkips(diagnostic), '查重跳过 8 处（含 1 个候选）');
assert.strictEqual(PX.duplicateSkips({ read_errors: 7 }), '查重跳过 7 处');
assert.strictEqual(PX.duplicateSkips({ read_errors: 1, candidate_errors: 1 }), '查重跳过 1 个候选');
assert.strictEqual(PX.duplicateSkips({ read_errors: 0 }), '');
assert.deepStrictEqual(PX.readIssueTotals(diagnostic), { before: 7, during: 1, changed: 1 });
assert.strictEqual(PX.readIssueTotals({ ...diagnostic, read_errors: 9 }), null);
assert.strictEqual(PX.readIssueTotals({}), null);
assert.deepStrictEqual(PX.readIssueTotals({ read_errors: 10,
  read_issue_counts: { 'directory:denied': 1, 'full:replaced': 4, 'sample:size': 2, 'full:denied': 3 } }),
{ before: 1, during: 9, changed: 6 });
assert.strictEqual(PX.protectedBuildNote({}), '');
assert.strictEqual(PX.protectedBuildNote({ managed_build_counts: { unity: 3, cargo: 2, external_cargo: 1, other: 4 } }),
  '3 个 Unity 工程缓存、3 个 Rust 构建目录');
assert.strictEqual(PX.protectedBuildNote({ managed_build_counts: { unity: 'unknown', cargo: -1 } }), '');
assert.strictEqual(PX.protectedBuildNote({ managed_build_counts: { venv: 4, node: 13 } }),
  '4 个 Python 虚拟环境、13 个 Node.js 依赖目录');
assert.strictEqual(PX.protectedBuildNote({ managed_build_counts: { venv: 'all', node: Infinity } }), '');
assert.match(PX.duplicateLimits(diagnostic), /修改时间不一致 6 处.*拒绝访问 1 处/);
assert.doesNotMatch(PX.duplicateLimits(diagnostic), /已不存在/);
assert.match(PX.duplicateLimits({ truncated: true, hash_limit: 16 * 1024 ** 3, deferred_files: 1238 }),
  /16\.0 GB.*1,238 个候选/);
assert.match(PX.duplicateLimits({ read_errors: 2 }), /2 处无法读取/);
assert.strictEqual(PX.duplicateLimits({ truncated: false }), '');
assert.match(PX.checkupCoverage({ coverage: { space: { files: 200, denied: 2, cloud_files: 3, incomplete: true } } })
  .find((r) => r.page === 'space').note, /200 个文件.*2 处无法读取.*3 个云端/);
assert.strictEqual(PX.checkupCoverage({ coverage: { duplicates: { read_errors: 2 } } })
  .find((r) => r.page === 'dups').status, '部分完成');
const refRow = PX.checkupCoverage({ coverage: { duplicates: refs } }).find((r) => r.page === 'dups');
assert.strictEqual(refRow.status, '部分完成');
assert.match(refRow.note, /工程引用.*7 \/ 12/);
assert.match(PX.referenceNote({ references_complete: false }), /未核对完/);
assert.strictEqual(PX.referenceNote({ references_complete: true }), '');
{
  const pace = PX.referencePace(1000);
  const p = { total: 177, done: 176, searched: 270000, steps: 300000 };
  assert.deepStrictEqual(pace(p, 1000), { time: '0:00', recent: '' });
  assert.match(pace({ ...p, searched: 270120, bytes: 3 * 1024 ** 2 }, 11000).recent, /近 10 秒新查阅 120 个文件 · 3.0 MB/);
  assert.match(pace({ ...p, searched: 270120, steps: 300031 }, 26000).recent, /近 15 秒新检查 31 个目录或文件/);
  assert.match(pace({ ...p, searched: 270120, steps: 300031 }, 41000).recent, /近 15 秒暂无新计数/);
  assert.deepStrictEqual(pace({ searched: 3, steps: 4 }, 3724000), { time: '1:02:03', recent: '' });
  const partial = { slices: 2, remaining: 1, added_files: 15, added_bytes: 8 * 1024 ** 2 };
  const stall = PX.referenceOutcome({ ...partial, stop_reason: 'stalled' }, true);
  assert.match(stall.title, /最后一轮没有进展.*1 个位置可继续/);
  assert.match(stall.detail, /15 个较大文本.*8.0 MB/);
  assert(stall.warn);
  for (const [reason, message] of [['round_limit', /本次 2 轮/], ['time_limit', /时间上限/], ['paused', /已暂停/]]) {
    const outcome = PX.referenceOutcome({ ...partial, stop_reason: reason });
    assert.match(outcome.title, message);
    assert.match(outcome.title, /可继续/);
  }
  const done = { ...partial, remaining: 0, stop_reason: 'finished', reports: { A: {}, B: {} } };
  assert.match(PX.referenceOutcome(done).title, /跳过项.*保留/);
  assert.match(PX.referenceOutcome({ ...done, complete: true }).title, /本批 2 个位置已查完限定范围/);
  assert.match(PX.referenceOutcome({ ...partial, remaining: 0, stop_reason: 'unavailable' }).title, /无法进入/);
}
const skippedRef = { ref_key: 'session', place_root: 'D:\\code', refs: { complete: false, issues: ['timeout', 'large'] } };
assert(PX.canReviewRefs(skippedRef));
assert(PX.canReviewRefs({ ...skippedRef, refs: { complete: false, issues: ['location_limit'] } }));
const locationReview = PX.reviewLocations([{ files: [skippedRef, { ...skippedRef, blocked: '排除' }] },
  { files: [{ ...skippedRef, ref_key: 'other', account: 'other' }] }]);
assert.strictEqual(locationReview.length, 2);
assert.strictEqual(locationReview[0].files.length, 2);
assert.strictEqual(locationReview[0].file, skippedRef);
assert.strictEqual(PX.referenceAction(null, false), 'start');
assert.strictEqual(PX.referenceAction({ finished: false }, true), 'resume');
assert.strictEqual(PX.referenceAction({ finished: false }, false), 'restart');
assert.strictEqual(PX.referenceAction({ finished: true, complete: false }, true), 'report');
assert.strictEqual(PX.referenceAction({ finished: true, complete: true }, false), 'report');
assert(!locationReview[1].file);
assert(!PX.canReviewRefs({ ...skippedRef, account: 'other' }));
assert(!PX.canReviewRefs({ ...skippedRef, blocked: '已排除' }));
assert(!PX.canReviewRefs({ ...skippedRef, ref_key: undefined }));
assert(!PX.canReviewRefs({ ...skippedRef, refs: { complete: false, issues: ['excluded', 'large'] } }));
assert.match(PX.referenceGaps(skippedRef.refs), /时间上限.*2 MiB/);
{
  const one = { ref_key: 'exclude', place_root: 'D:\\demo', refs: { complete: false, issues: ['excluded'],
    exclusions: ['dot_path', 'managed_path'] } };
  const rows = PX.reviewLocations([{ files: [one, { ...one }] }]);
  assert.match(PX.referenceGaps(rows[0]), /点号.*管理/);
  assert.match(PX.referenceBoundaryHint('dot_path'), /跳过/);
  assert.deepStrictEqual(PX.referenceReview(rows).causes.map((c) => c.code).sort(), ['dot_path', 'managed_path']);
  const reports = new Map([['exclude', { finished: true, copies: { a: { issues: ['excluded'],
    exclusions: ['excluded_path'] } } }]]);
  assert.deepStrictEqual(PX.referenceReview(rows, reports).causes.map((c) => c.code), ['excluded_path']);
  assert.strictEqual(PX.canReviewRefs(one), false);
}
{
  const loc = (key, issues) => ({ ref_key: key, place_root: 'D:\\' + key, refs: { complete: false, issues } });
  const limited = loc('assets', ['large', 'excluded']);
  const rows = PX.reviewLocations([{ files: [limited, { ...limited }, loc('locked', ['link'])] }]);
  const fixed = PX.referenceReview(rows);
  assert.deepStrictEqual(fixed.ready, []);
  assert.strictEqual(fixed.skipped.length, 2);
  assert.match(fixed.hint, /跳过.*查看原因/);
  assert.doesNotMatch(fixed.hint, /补查|可以继续/);
  assert.deepStrictEqual(Object.fromEntries(fixed.causes.map((c) => [c.code, c.rows.length])),
    { large: 1, excluded: 1, link: 1 }, 'one location may have several gaps, never count copies twice');
  const held = PX.reviewLocations([{ files: [
    { ...loc('excluded', ['timeout']), ref_boundary: 'excluded_path' },
    { ...loc('out', ['timeout']), ref_boundary: 'outside_scope' },
    loc('moved', ['timeout']), loc('locked', ['timeout']), loc('offline', ['timeout'])] }]);
  const reasons = new Map([['moved', 'missing'], ['locked', 'denied'], ['offline', 'offline']]);
  const boundary = PX.referenceReview(held, new Map(), reasons);
  assert.deepStrictEqual(boundary.causes.map(c => c.code).sort(), ['denied', 'excluded_path', 'missing', 'offline', 'outside_scope']);
  assert.strictEqual(boundary.protectedRows.length, 1);
  assert.strictEqual(boundary.limited.length, 2);
  assert.strictEqual(boundary.attention.length, 2);
  assert.strictEqual(boundary.ready.length, 0);
  assert.match(PX.referenceOutcome({ skipped: ['a'], skipped_reasons: { a: 'missing' }, stop_reason: 'unavailable' }).title, /不存在/);
  assert.match(PX.referenceBoundaryHint('denied'), /无需.*修改/);
  assert.equal(PX.folderReadNote({}), '');
  assert.match(PX.folderReadNote({ read_issue: 'busy' }), /正在占用.*只展示已读/);
  assert.match(PX.folderReadNote({ read_issue: 'link', unavailable: true }), /链接.*隐藏/);
  assert.match(PX.referenceBoundaryHint('outside_scope'), /完整工程/);
  assert.match(PX.spaceReadNote({ denied: 2, read_issues: { denied: 1, missing: 1 } }), /拒绝访问 1 处.*位置已不存在 1 处.*管理员/);
  assert.doesNotMatch(PX.spaceReadNote({ denied: 1, read_issues: { missing: 1 } }), /管理员|权限/);
  assert.match(PX.spaceReadNote({ denied: 1, read_issues: { denied: 1 } }, true), /管理员也可能.*无需修改权限/);
  assert.match(PX.spaceReadNote({ denied: 1, read_issues: { denied: 1 } }, true, true), /提权前/);
  assert.equal(PX.spaceIssueDetail({ operation: 'list', winerror: 5 }), '列出目录失败 · Windows 错误 5');
  assert.equal(PX.spaceIssueDetail({ operation: 'entry', entry: false }), '读取目录内某一项的属性失败');
  assert.equal(PX.spaceIssueDetail({ operation: 'enumerate', winerror: 'secret' }), '列出目录时中断');
  assert.equal(PX.spaceIssueDetail({ operation: 'attributes', winerror: -1 }), '读取目录属性失败');
  const more = PX.reviewLocations([{ files: [skippedRef, loc('full', ['timeout']), loc('ended', ['budget']),
    loc('stale', ['timeout']), loc('unavailable', ['unreadable']), loc('other', ['budget'])] }]);
  const reports = new Map([['full', { complete: true, finished: true, copies: {} }],
    ['ended', { complete: false, finished: true, copies: { a: { issues: ['large'] }, b: { issues: ['large'] } } }],
    ['stale', { complete: false, finished: false, copies: {} }]]);
  const batch = PX.referenceReview(more, reports, new Set(['unavailable']), ['session']);
  assert.deepStrictEqual(batch.ready.map((r) => r.key).sort(), ['other', 'stale']);
  assert.strictEqual(batch.resuming.length, 1);
  assert.strictEqual(batch.complete, 1);
  assert.strictEqual(batch.skipped.length, 2);
  assert.match(batch.hint, /继续/);
  assert.deepStrictEqual(batch.causes.map((c) => c.code).sort(), ['large', 'unavailable']);
  assert.deepStrictEqual(batch.larger.map((r) => r.key), ['ended']);
  const large = { ...limited, refs: { ...limited.refs, inventory: 'local' } };
  const only = PX.reviewLocations([{ files: [large] }]);
  assert(PX.canReviewLarge(large));
  assert(!PX.canReviewLarge({ ...large, account: 'other' }));
  assert(!PX.canReviewLarge({ ...large, blocked: '已排除' }));
  assert(PX.canReviewLarge({ ...large, refs: { ...large.refs, issues: ['oversized'] } }));
  assert(!PX.canReviewLarge({ ...large, refs: { ...large.refs, issues: ['too_large'] } }));
  assert(PX.canReviewRefs({ ...large, refs: { ...large.refs, issues: ['project_config'] } }));
  assert.match(PX.referenceReview(only).hint, /可另查较大文本/);
  const largeReports = new Map([['assets', { finished: false, large_only: true, copies: {} }]]);
  assert.strictEqual(PX.referenceReview(only, largeReports, new Set(), ['assets']).resuming.length, 1);
  assert.strictEqual(PX.referenceReview(only, largeReports).larger.length, 1);
  largeReports.set('assets', { finished: true, large_only: true, copies: { a: { issues: ['excluded'] } } });
  assert.strictEqual(PX.referenceReview(only, largeReports).larger.length, 0);
  assert.match(PX.referenceReview(only, largeReports).hint, /按规则跳过.*查看原因/);
  const protectedStats = { reference_locations: 192, reference_completed: 88, reference_protected: 104, references_complete: false };
  assert.match(PX.referenceNote(protectedStats), /88 \/ 192.*按规则跳过 104/);
  assert.equal(PX.checkupCoverage({ coverage: { duplicates: protectedStats } }).find(r => r.page === 'dups').status, '有保护项');
  assert.equal(PX.referenceReview(only, largeReports).protectedRows.length, 1);
  const supplemental = { copies: { a: { issues: ['oversized', 'excluded'] } }, large_only: true, finished: true };
  largeReports.set('assets', supplemental);
  assert.equal(PX.referenceReview(only, largeReports).larger.length, 1);
  supplemental.extended_size = true;
  assert.equal(PX.referenceReview(only, largeReports).larger.length, 0);
  const evidence = { count: 2, found: ['scene.unity', 'art.json'], kinds: ['unity', 'path'] };
  assert.match(PX.refSources(evidence), /Unity 资源标识.*scene.unity\n工程相对路径.*art.json/);
  assert.match(PX.fileRiskNote({ refs: evidence }), /Unity 资源标识/);
  assert.match(PX.referenceReview(more).hint, /6 个位置可补查/);
  assert.match(PX.referenceReview(more.filter((r) => r.key === 'full'), reports).hint, /已补查.*查看报告/);
  const tally = PX.referenceBreakdown({ reference_completed: 7, reference_locations: 13 }, batch);
  assert.strictEqual(tally.total, 13);
  assert.strictEqual(tally.full, true);
  assert.deepStrictEqual(tally.counts.map(([id, , n]) => [id, n]), [['checked', 8], ['waiting', 1],
    ['ready', 2], ['larger', 1], ['attention', 1]]);
  assert.strictEqual(PX.referenceBreakdown({ reference_completed: 7, reference_locations: 14 }, batch).total, 6);
  const filtered = PX.filterReferenceRows(more, batch.ready, ' d:/STALE ');
  assert.deepStrictEqual(filtered.shown.map((r) => r.key), ['stale']);
  assert.deepStrictEqual(filtered.actionable, filtered.shown);
  assert.strictEqual(PX.filterReferenceRows(more, batch.ready, 'ended').actionable.length, 0);
  assert.strictEqual(PX.filterReferenceRows(more, batch.ready, 'missing').shown.length, 0);
}
assert.strictEqual(PX.duplicateBuckets([{ files: [skippedRef] }], new Set()).refs.length, 1);
const partialDups = { candidates: 9002, checked_files: 2560, deferred_files: 6440, candidate_errors: 2, paused: true,
  hash_limit: 16 * 1024 ** 3, read_upper_bytes: 160 * 1024 ** 3, continuation_id: 'one' };
assert.match(PX.duplicateCoverage(partialDups), /已核对 2,560.*待比对 6,440.*2 个/);
assert.strictEqual(PX.duplicateAdditions({}), '');
assert.strictEqual(PX.duplicateAdditions({ added_groups: 55, supplemental_groups: 59 }), '续查累计新增 59 组，本轮新增 55 组');
assert.strictEqual(PX.duplicateAdditions({ added_groups: 0 }), '续查新增 0 组');
assert.doesNotMatch(PX.duplicateLimits(partialDups), /读取上限/);
assert.match(PX.duplicateLimits(partialDups), /已暂停/);
const dupsRow = (stats, active = false) => PX.checkupCoverage({ coverage: { duplicates: stats } }, active).find((r) => r.page === 'dups');
{
  const step = { candidates: 1000, checked_files: 30, deferred_files: 970, deferred_managed_files: 970,
    split_managed: true, continuation_id: 'queue', truncated: true, hash_limit: 1600,
    read_upper_bytes: 4000, deferred_managed_bytes: 4000 };
  assert.equal(PX.duplicateQueue(step).optional, true);
  const stale = { ...step, continuation_id: undefined };
  assert.equal(dupsRow(stale).status, '部分完成');
  assert.match(PX.duplicateQueueDetail(stale), /尚未比对/);
  assert.doesNotMatch(PX.duplicateQueueDetail({ ...step, superseded: true }), /按需/);
  assert.match(PX.duplicateOutcome({ stats: step, groups: [] }), /尚未确认.*深入比对/);
  assert.match(PX.duplicateOutcome({ stats: stale, groups: [{}] }), /已确认 1 组.*970 个候选/);
  assert.match(PX.duplicateOutcome({ stats: { ...step, paused: true, added_groups: 2 } }, true), /已暂停.*2 组/);
  assert.match(PX.duplicateOutcome({ stats: { read_errors: 1 }, groups: [] }), /跳过/);
  assert.doesNotMatch(PX.navMark('dups', { pending: 970, internal: 970, split_managed: true, can_continue: true })[1], /没有发现/);
  const counts = { reference_locations: 30, reference_completed: 3, reference_finished_with_gaps: 10, reference_cut_short: 17 };
  assert.equal(PX.referencePass(counts), '限定范围查完 3 个 · 遍历结束但有跳过项 10 个 · 到达上限或暂停 17 个');
  assert.equal(PX.referencePass({ ...counts, reference_locations: 31 }), '');
  assert.equal(PX.referencePass({ ...counts, reference_finished_with_gaps: -1, reference_cut_short: 28 }), '');
  assert.equal(PX.referencePass({ ...counts, reference_finished_with_gaps: 0, reference_cut_short: 27 }).includes('跳过项'), false);
  assert.equal(PX.referencePass({}), '');
  assert.equal(dupsRow(step).status, '可深入比对');
  assert.deepEqual(dupsRow(step).details.map(pair => pair[0]), ['内容比对', '分步保留']);
  assert.equal(dupsRow(step, true).details.length, 0);
  const detailed = dupsRow({ ...step, ...counts, references_complete: false, read_errors: 2,
    managed_build_counts: { cargo: 2 } }).details;
  assert.deepEqual(detailed.map(pair => pair[0]), ['内容比对', '分步保留', '读取限制', '工程引用', '另行保护']);
  assert.match(detailed[3][1], /^共 30 个位置.*到达上限或暂停 17/);
  assert.match(detailed[4][1], /2 个 Rust/);
  assert.equal(PX.duplicateLimits(step), '');
  assert.match(dupsRow(step).note, /已核对 30 个.*970 个候选仅在程序或工程内/);
  assert.doesNotMatch(dupsRow(step).note, /达到|超时|读取上限|全部核对/);
  assert.match(PX.duplicateQueueTitle(step), /已比对/);
  assert.equal(PX.comparisonRatio(step).text, '3%');
  assert.match(PX.duplicateQueueTitle({ ...step, checked_files: 0 }), /都在程序或工程内/);
  assert.equal(dupsRow({ ...step, file_limit_reached: true, file_limit: 400000 }).status, '部分完成');
  assert.equal(dupsRow({ ...step, read_errors: 1 }).status, '部分完成');
  assert.equal(dupsRow({ ...step, split_managed: false }).status, '部分完成');
  assert.equal(PX.duplicateQueue({ ...step, deferred_managed_files: 999 }), null);
  const both = { ...step, deferred_managed_files: 920, deferred_managed_bytes: 3750 };
  assert.equal(PX.duplicateQueue(both).outsideBytes, 250);
  assert.equal(PX.duplicateQueue(both).outside, 50);
  assert.equal(dupsRow(both).status, '部分完成');
  assert.match(PX.duplicateQueueTitle(both), /50 个候选待比对/);
  assert.match(dupsRow(both).note, /待比对 50 个.*920 个候选/);
  assert.equal(PX.duplicateQueue({ ...both, deferred_managed_bytes: 4500 }).outsideBytes, null);
  assert.match(PX.navMark('dups', { count: 1, pending: 970, internal: 970, split_managed: true, can_continue: true })[1],
    /970 个程序或工程内的候选可按需比对/);
}
assert.strictEqual(dupsRow(partialDups, true).status, '正在比对');
assert.doesNotMatch(dupsRow(partialDups, true).note, /已暂停/);
assert.strictEqual(dupsRow(partialDups).note.match(/6,440/g).length, 1);
assert.match(dupsRow({ ...partialDups, superseded: true }).note, /工具页已重新查找/);
const readFail = { candidates: 8, checked_files: 6, candidate_errors: 2, read_errors: 2 };
assert.strictEqual(dupsRow(readFail).status, '部分完成');
assert.doesNotMatch(dupsRow(readFail).note, /2 处/);
assert.match(dupsRow({ ...readFail, read_errors: 5 }).note, /2 个已变化.*3 处/);
assert.strictEqual(PX.duplicateKind({ files: [original, extraCopy] }), 'loose');
assert.strictEqual(PX.duplicateKind({ files: [built, original] }), 'mixed');
assert.strictEqual(PX.duplicateKind({ files: [built, { place: 'project' }] }), 'project');
assert.strictEqual(PX.duplicateKind({ files: [{ place: 'program' }, { place: 'program' }] }), 'program');
assert.strictEqual(PX.duplicateKind({ files: [manual, original] }), 'caution');
assert.strictEqual(PX.duplicateKind({ files: [original, { blocked: '受保护' }] }), 'caution');
assert(PX.acrossDrives({ files: [{ path: 'C:\\a' }, { path: 'E:\\a' }] }));
assert(!PX.acrossDrives({ files: [{ path: 'C:\\a' }, { path: 'c:\\b' }] }));
assert(PX.acrossDrives({ files: [{ path: 'C:\\a' }, { path: '\\\\archive\\backups\\a' }] }));
assert(PX.acrossDrives({ files: [{ path: '\\\\archive\\work\\a' }, { path: '\\\\archive\\backups\\a' }] }));
assert(!PX.acrossDrives({ files: [{ path: '\\\\archive\\Work\\a' }, { path: '//ARCHIVE/work/b' }] }));
const across = { files: [{ path: 'C:\\X.zip' }, { path: 'D:\\copy.zip' }], continued: true };
assert.deepStrictEqual(PX.bulkCopies(across.files, 'oldest'), []);
assert.strictEqual(PX.bulkPlanItem({ personal: true, action: 'recycle', dup_files: across.files }), false);
assert.strictEqual(PX.scoreTick({ score: 100, personal: true, dup_files: across.files }, 5, true), null);
const buckets = PX.duplicateBuckets([across, { files: [manual, built] }, { files: [built, built] }], new Set(['D:\\copy.zip']));
assert.deepStrictEqual([buckets.all.length, buckets.loose.length, buckets.caution.length, buckets.build.length], [3, 1, 1, 1]);
assert.deepStrictEqual(buckets.cross, buckets.continued);
{
  const ref = key => ({ place: 'project', place_root: key, ref_key: key, refs: { complete: false, issues: ['timeout'] } });
  const managed = { files: [ref('big'), ref('big')] }, mixed = { files: [ref('small'), { path: 'download.zip', manual_reason: '备份' }] };
  const groups = [managed, mixed, across];
  const grouped = PX.duplicateBuckets(groups, new Set());
  assert.deepEqual(grouped.ordinary, [mixed, across]);
  assert.equal(grouped.caution.includes(mixed), true);
  const rows = PX.reviewLocations(groups);
  assert.equal(rows[0].key, 'small');
  assert.equal(rows[0].ordinary, true);
  assert.equal(PX.filterReferenceRows(rows.filter(r => r.ordinary), PX.referenceReview(rows).ready, '').actionable.length, 1);
  assert.equal(grouped.selected.length, 0);
}
assert.deepStrictEqual(buckets.selected, [across]);
assert.deepStrictEqual(PX.duplicatePageCopies(across.files, '', new Set(['D:\\copy.zip']), true)[0], across.files[1]);
assert.deepStrictEqual(PX.duplicatePageCopies(across.files, 'x.zip', new Set(['D:\\copy.zip']), true)[0], across.files[0]);
const longGroup = [...Array.from({ length: 13 }, (_, i) => ({ path: 'C:\\copies\\photo-' + i })), { path: 'D:\\backup\\photo-0' }];
const shownCopies = PX.duplicatePageCopies(longGroup, '', new Set(), false);
assert.strictEqual(shownCopies[1], longGroup.at(-1));
assert.strictEqual(longGroup[1].path, 'C:\\copies\\photo-1');
assert.deepStrictEqual(new Set(shownCopies), new Set(longGroup));
assert.strictEqual(PX.duplicatePageCopies(longGroup, 'photo-11', new Set(), false)[0], longGroup[11]);
assert.strictEqual(PX.duplicatePageCopies(longGroup, '', new Set([longGroup[8].path]), true)[0], longGroup[8]);
assert.strictEqual(PX.duplicateProgress({ phase: 'refs', done: 1, total: 2 }, 0.99, true).references, true);
const absent = new Set([original.path, 'unrelated']);
assert.strictEqual(PX.reconcileCopies(beforeScan, { groups: [] }, absent), 1);
assert.deepStrictEqual([...absent], ['unrelated']);
const resumed = PX.duplicateProgress({ phase: 'full', completed_files: 945, total_files: 5540,
  bytes_done: 3 * 1024 ** 3, confirmed: 130 }, 0, true);
assert.match(resumed.text, /945.*5,540.*130 组.*3\.0 GB/);
assert(Math.abs(resumed.fraction - 945 / 5540) < 0.001);
const largeDup = PX.duplicateProgress({ phase: 'full', bytes_done: 3 * 1024 ** 3, bytes_total: 4 * 1024 ** 3 });
const quickDup = PX.duplicateProgress({ phase: 'quick', done: 2, total: 5 }, largeDup.fraction);
assert.strictEqual(quickDup.fraction, largeDup.fraction);
const refDup = PX.duplicateProgress({ phase: 'refs', searched: 2405, done: 0, total: 10 }, quickDup.fraction);
assert.match(refDup.text, /2,405 个文件/);
assert(refDup.fraction > quickDup.fraction);
assert.strictEqual(PX.duplicateProgress({ phase: 'listing', files: 123 }).fraction, null);
const residueCoverage = PX.checkupCoverage({ coverage: { apps: { residues: true, folders: 2, registry: 1 } } });
assert.strictEqual(residueCoverage.find((r) => r.name === '应用').page, 'residues');
assert.strictEqual(residueCoverage.find((r) => r.name === '应用').status, '部分覆盖');
// 检查应用与服务: the programs and third-party services count as checked; its AI scopes need the switch
const full = PX.checkupCoverage({ ai: { scopes: ['startup', 'apps', 'services'] }, coverage: { startup: { count: 6, ai_count: 4 },
  services: { count: 9, ai_count: 9, suggested: 2 }, apps: { residues: true, folders: 1, registry: 0, listed: 40, ai_count: 31, suggested: 3 } } });
assert.strictEqual(full.find((r) => r.page === 'startup').status, '已检查');
assert.match(full.find((r) => r.page === 'startup').note, /第三方服务 9 个，AI 解释了 9 个，2 个建议改为手动/);
assert.strictEqual(full.find((r) => r.name === '应用').status, '已检查');
assert.strictEqual(full.find((r) => r.name === '应用').page, 'apps');
assert.match(full.find((r) => r.name === '应用').note, /40 个程序，AI 解释了 31 个，3 个可以考虑卸载/);
assert.strictEqual(PX.checkupCoverage({ coverage: { services: { count: 1, error: 'denied' } } }).find((r) => r.page === 'startup').status, '有跳过项');
assert.strictEqual(PX.checkupAIEnabled({ apps_services: false, ai_scopes: { ...noAIScopes, apps: true, services: true } }), false);
assert.strictEqual(PX.checkupAIEnabled({ ai_scopes: { ...noAIScopes, services: true } }), true);

// sorting: by a column, either way; missing values last both ways; ties by the next key, then as given
const S = { size: { label: '大小', kind: 'num', get: (r) => r.size }, name: { label: '名称', kind: 'text', get: (r) => r.name },
  mtime: { label: '修改时间', kind: 'date', get: (r) => r.mtime } };
const sortable = [{ name: 'c1', size: 5, mtime: 3 }, { name: 'b10', size: null, mtime: 1 }, { name: 'b9', size: 5, mtime: 2 }, { name: 'A', size: 9 }];
const names = (rows) => rows.map((r) => r.name);
assert.deepStrictEqual(names(PX.sortRows(sortable, S, { key: 'size', dir: 'desc' })), ['A', 'c1', 'b9', 'b10']);
assert.deepStrictEqual(names(PX.sortRows(sortable, S, { key: 'size', dir: 'asc' })), ['c1', 'b9', 'A', 'b10'], 'missing stays last');
assert.deepStrictEqual(names(PX.sortRows(sortable, S, { key: 'size', dir: 'desc' }, 'name')), ['A', 'b9', 'c1', 'b10'], 'a tie follows the next key');
assert.deepStrictEqual(names(PX.sortRows(sortable, S, { key: 'name', dir: 'asc' })).slice(0, 3), ['A', 'b9', 'b10'], 'numbers in names count as numbers');
assert.deepStrictEqual(names(PX.sortRows(sortable, S, { key: 'mtime', dir: 'asc' })), ['b10', 'b9', 'c1', 'A']);
assert.deepStrictEqual(names(PX.sortRows(sortable, S, { key: 'nope', dir: 'asc' })), names(sortable), 'an unknown key keeps the order');
assert.deepStrictEqual(PX.sortPick(S, { key: 'size', dir: 'desc' }, 'size'), { key: 'size', dir: 'asc' }, 'the same column turns round');
assert.deepStrictEqual(PX.sortPick(S, { key: 'size', dir: 'asc' }, 'name'), { key: 'name', dir: 'asc' }, 'names start A→Z');
assert.deepStrictEqual(PX.sortPick(S, { key: 'name', dir: 'asc' }, 'mtime'), { key: 'mtime', dir: 'asc' }, 'dates start with the oldest');
assert.deepStrictEqual(PX.sortPick(S, { key: 'name', dir: 'asc' }, 'size'), { key: 'size', dir: 'desc' }, 'sizes start with the largest');
assert.strictEqual(PX.aiRank({ verdict: 'delete' }) > PX.aiRank({ verdict: 'keep' }), true);
assert.strictEqual(PX.aiRank({ suggestion: 'uninstall' }) > PX.aiRank({ suggestion: 'optional' }), true);
assert.strictEqual(PX.aiRank(null), null);
// the places to look in, without those another one covers
assert.deepStrictEqual(PX.topRoots([String.raw`C:\Users\me\Documents`, String.raw`C:\Users\me`, String.raw`C:\ `.trim(), String.raw`D:\资料`, String.raw`D:\ `.trim(), String.raw`F:\Docs`]),
  [String.raw`C:\ `.trim(), String.raw`D:\ `.trim(), String.raw`F:\Docs`]);
assert.deepStrictEqual(PX.topRoots([String.raw`D:\a`, String.raw`d:\A\ `.trim(), String.raw`D:\ab`]), [String.raw`D:\a`, String.raw`D:\ab`], 'the same folder once; a sibling with a longer name stays');

require('../web/space-chart.js');
{
  const { compact, percent } = PX.spaceChart;
  const blocks = [{ id: 1, size: 801 }, { id: 2, size: 150 }, { id: 3, size: 10 },
    { id: 4, size: 5 }, { id: null, kind: 'direct', size: 4, count: 3 }, { kind: 'folded', size: 30, count: 50 }];
  const tiles = compact(blocks, 1000, 10);
  assert.deepStrictEqual(tiles.map((t) => t.size), [801, 150, 45, 4]);
  assert.strictEqual(tiles[2].count, 52);
  assert.strictEqual(tiles[3].kind, 'direct');
  assert.strictEqual(compact(blocks, 1000, 1)[1].count, 53);
  assert.deepStrictEqual([percent(0, 0), percent(1, 9500), percent(9999, 10000), percent(3, 3), percent(4, 3)],
    ['', '<0.1%', '>99.9%', '100%', '']);
  const folders = Array.from({length: 1241}, (_, i) => ({path: 'folder-' + i, size: i + 1}));
  const wide = folders.slice().reverse();
  const sum = wide.reduce((n, r) => n + r.size, 0);
  const groups = PX.spaceChart.partition([{ id: 0, size: wide[0].size },
    { kind: 'folded', size: sum - wide[0].size, count: 1240 }], wide, sum);
  assert.strictEqual(groups.length, 6);
  assert.deepStrictEqual(groups.flatMap((t) => wide.slice(t.start, t.stop)), wide);
  assert.strictEqual(groups.reduce((n, g) => n + g.size, 0), sum);
  const page = PX.spacePage(folders, 0, 'folder-1240');
  assert.deepStrictEqual([page.items.length, page.start, page.page, page.last], [41, 1200, 10, 10]);
  assert.strictEqual(PX.spacePage(folders, 5).items.length, 120);
  assert.strictEqual(PX.spacePage([], 3).page, 0);
  const checked = new Set(['folder-100', 'folder-1240']);
  assert.deepStrictEqual(PX.spaceSelection({ children: page.items }, null, false, checked).targets, ['folder-1240']);
  assert.deepStrictEqual([...checked], ['folder-100', 'folder-1240']);
}

// treemap: areas proportional, inside bounds, no overlap of total area
const items = [{ size: 60 }, { size: 25 }, { size: 10 }, { size: 4 }, { size: 1 }, { size: 0 }];
const rects = PX.treemap(items, 0, 0, 400, 300);
assert.strictEqual(rects.length, 5, 'zero-size items are skipped');
const area = rects.reduce((s, r) => s + r.w * r.h, 0);
assert.ok(Math.abs(area - 120000) < 1e-6, 'covers the whole box');
for (const r of rects) {
  assert.ok(r.x >= -1e-9 && r.y >= -1e-9 && r.x + r.w <= 400 + 1e-6 && r.y + r.h <= 300 + 1e-6, 'inside bounds');
  assert.ok(Math.abs((r.w * r.h) / 120000 - r.item.size / 100) < 1e-9, 'area proportional');
}
assert.deepStrictEqual(PX.treemap([], 0, 0, 10, 10), []);
assert.deepStrictEqual(PX.treemap([{ size: 5 }], 0, 0, 0, 10), []);

// formatting
assert.strictEqual(PX.fmt.bytes(0), '0 B');
assert.strictEqual(PX.fmt.bytes(1536), '2 KB');
assert.strictEqual(PX.fmt.bytes(5.25 * 1024 ** 3), '5.3 GB');
assert.strictEqual(PX.fmt.bytes(150 * 1024 ** 3), '150 GB');
assert.strictEqual(PX.fmt.bytes(null), '—');
assert.deepStrictEqual(PX.fmt.split(1024 ** 4 * 2), ['2.0', 'TB']);
assert.strictEqual(PX.fmt.seconds(75), '1 分 15 秒');
// Disk usage is distinct from content length, including a completely sparse (zero allocation) file.
assert.strictEqual(PX.sizeDifference({ size: 128 * 1024, logical_size: 62.5 * 1024 ** 3 }), '标称 62.5 GB，实际占用 128 KB');
assert.strictEqual(PX.sizeDifference({ size: 0, logical_size: 1024 ** 3 }), '标称 1.0 GB，实际占用 0 B');
assert.strictEqual(PX.sizeDifference({ size: 1024, logical_size: 1024 }), '');
assert.strictEqual(PX.sizeDifference({ size: 1024 }), '');
assert.strictEqual(PX.sizeDifference({ size: null, logical_size: 1024 }), '');
assert.strictEqual(PX.copySize({ size: 0 }, 1024 ** 3), 0, 'zero allocation must not fall back to logical size');
assert.strictEqual(PX.copySize({}, 1024), 1024, 'old records retain their original size');
assert.strictEqual(PX.duplicateWaste({ size: 1024 ** 3, files: [{ size: 128 * 1024 }, { size: 0 }, { size: 64 * 1024 }] }),
  64 * 1024, 'remaining duplicate copies count their own allocation');
// places under the user folder read like Explorer
const R = String.raw;
assert.strictEqual(PX.fmt.place(R`C:\Users\me\Documents\项目A`, R`C:\Users\me`), R`文档\项目A`);
assert.strictEqual(PX.fmt.place(R`c:\users\ME\Downloads`, R`C:\Users\me\ `.trim()), '下载');
assert.strictEqual(PX.fmt.place(R`C:\Users\me`, R`C:\Users\me`), '用户文件夹');
assert.strictEqual(PX.fmt.place(R`C:\Users\meme\x`, R`C:\Users\me`), R`C:\Users\meme\x`);
assert.strictEqual(PX.fmt.place(R`D:\资料`, R`C:\Users\me`), R`D:\资料`);
// 演练环境: simulated drive folders read as drive letters; real paths are untouched
PX.state.init = { drives: [{ root: R`C:\Temp\sb\C\ `.trim(), letter: 'C:' }, { root: R`D:\ `.trim() }] };
assert.strictEqual(PX.displayPath(R`C:\Temp\sb\C\Users\demo`), R`C:\Users\demo`);
assert.strictEqual(PX.displayPath(R`c:\temp\SB\c`), R`C:\ `.trim());
assert.strictEqual(PX.displayPath(R`C:\Temp\sb\Cx\y`), R`C:\Temp\sb\Cx\y`);
assert.strictEqual(PX.displayPath(R`D:\资料`), R`D:\资料`);
assert.strictEqual(PX.fmt.place(R`C:\Temp\sb\C\data`, R`C:\Temp\sb\C\Users\demo`), R`C:\data`);
// 建议清理度 shown as 0-10 points, rounded half up like the backend (checkup.points)
assert.strictEqual(PX.points(95), 10);
assert.strictEqual(PX.points(75), 8);
assert.strictEqual(PX.points(74), 7);
assert.strictEqual(PX.points(null), null);
assert.strictEqual(PX.scoreLevel(75), 'hi');
assert.strictEqual(PX.scoreLevel(74), 'mid');
assert.strictEqual(PX.scoreLevel(45), 'mid');
assert.strictEqual(PX.scoreLevel(44), 'lo');
PX.state.init = null;

// 按分数勾选: a threshold ticks eligible items by score; guarded items and (unless included) your files are left alone
const eight = { eligible: true, score: 80 }, six = { eligible: true, score: 60 }, mine = { personal: true, score: 90 },
  guarded = { eligible: false, score: 95 };
assert.deepStrictEqual([eight, six, mine, guarded].map((it) => PX.scoreTick(it, 7, false)), [true, false, null, null]);
assert.strictEqual(PX.scoreTick(mine, 7, true), true);
assert.deepStrictEqual([eight, six, mine, guarded].map((it) => PX.scoreTick(it, 'none', false)), [false, false, false, false]);
// the highlighted choice follows the ticks: the one picked, a threshold giving the same ticks, or none (by hand)
const plan = [eight, six, mine, guarded];
const ticks = (...on) => (it) => on.includes(it);
const ORDER = (picked) => [picked, 5, 'none', 9, 8, 7, 6, 5];
assert.strictEqual(PX.scoreMatch(plan, ticks(eight, six), false, ORDER(null)), 5, 'the check-up threshold');
assert.strictEqual(PX.scoreMatch(plan, ticks(eight), false, ORDER(7)), 7, 'the one just picked');
assert.strictEqual(PX.scoreMatch(plan, ticks(eight), false, ORDER(null)), 8, 'the first that gives the same ticks');
assert.strictEqual(PX.scoreMatch(plan, ticks(eight, guarded), false, ORDER(8)), 8, 'a guarded item ticked by hand does not count');
assert.strictEqual(PX.scoreMatch(plan, ticks(six), false, ORDER(8)), null, 'ticked by hand');
assert.strictEqual(PX.scoreMatch(plan, ticks(eight, six), true, ORDER(5)), null, 'your files included but not ticked');
assert.strictEqual(PX.scoreMatch(plan, ticks(), false, ORDER('none')), 'none');
assert.strictEqual(PX.scoreMatch(plan, ticks(), false, ORDER(8)), 'none', 'unticked by hand: 全不选, not ≥ 9 (which ticks nothing here either)');
assert.strictEqual(PX.scoreMatch(plan, ticks(), false, ORDER(9)), 9, 'but ≥ 9 stays highlighted when it was clicked');

// where a duplicate copy lives: the same words as duplicates.place_label
assert.strictEqual(PX.placeText({ place: 'project', place_root: R`E:\工程\萍萍瑜伽故事\代码工程` }), R`代码工程「萍萍瑜伽故事\代码工程」`);
assert.strictEqual(PX.placeText({ place: 'build', place_root: R`E:\游戏\ `.trim() }), '工程「游戏」的构建输出');
assert.strictEqual(PX.placeText({ place: 'program', place_root: R`D:\Tools\Snipaste` }), R`程序文件夹「Tools\Snipaste」`);
assert.strictEqual(PX.placeText({ place: 'near', place_root: R`E:\公用工程\萍萍瑜伽故事` }), R`「公用工程\萍萍瑜伽故事」里的代码工程旁边`);
assert.strictEqual(PX.placeText({ path: 'x' }), '');
const dupPy = require('fs').readFileSync(require('path').join(__dirname, '..', 'panxu', 'duplicates.py'), 'utf8');
for (const words of ['的构建输出', '里的代码工程旁边', "'程序文件夹'", "'代码工程'"]) assert.ok(dupPy.includes(words), 'python says it the same way: ' + words);

// reasons in an expanded row: evidence for cleaning, a caution, or the model's
for (const line of ['内置规则：公认可以重建的缓存和临时文件', '可能是旧版本留下的：3 年没有修改过', '旁边有更新的版本「IntelliJIdea2025.2」',
  '「已安装的应用」里找不到对应的程序', '内容逐字节相同', '保留一份，内容不会丢失', '随时可以重新启用']) assert.strictEqual(PX.basisKind(line), 'plus', line);
for (const line of ['最近 7 天内还有改动：可能还有程序在用', '里面有「Saved」文件夹：可能是存档、个人资料或备份', '属于仍在使用的程序「Adobe」：里面可能还有设置或许可证',
  '不在应用数据目录：只能由你决定', '没有经过 AI 复核', '里面有程序文件（.exe / .dll）：可能是程序本身，删掉后它就不能运行了',
  '「a.woff」被「src\\style.css」提到：删掉这份，用到它的地方很可能出问题', '内置规则，但删除后无法恢复：无法从回收站恢复']) assert.strictEqual(PX.basisKind(line), 'warn', line);
assert.strictEqual(PX.basisKind('AI：可清理（把握 86%）'), 'ai');

// 「打开」 is for documents; programs, installers, scripts and shortcuts would run
for (const p of [R`C:\a\report.PDF`, R`C:\a\movie.mkv`, R`C:\a\photos.zip`, R`C:\a\notes`, R`C:\a.b\readme.txt`]) assert.ok(PX.canOpen(p), p);
for (const p of [R`C:\a\setup.EXE`, R`C:\a\run.bat`, R`C:\a\x.ps1`, R`C:\a\app.lnk`, R`C:\a\pkg.msi`, R`C:\a\w.vbs`, R`C:\a\k.reg`]) {
  assert.ok(!PX.canOpen(p), p);
}
// the same list as the backend's api.RUNS_CODE
const api = require('fs').readFileSync(require('path').join(__dirname, '..', 'panxu', 'api.py'), 'utf8');
const pyList = api.slice(api.indexOf('RUNS_CODE = {'), api.indexOf('}', api.indexOf('RUNS_CODE = {'))).match(/'(\.[^']+)'/g).map((s) => s.slice(1, -1));
for (const ext of pyList) assert.ok(!PX.canOpen('x' + ext), 'web and api agree on ' + ext);

// one-line paths (PX.pathText): a fixed min-width on the head padded 「E:」 into a gap before the
// name, and a percentage cap on the tail cut short names inside the shrink-to-fit box
const css = require('fs').readFileSync(require('path').join(__dirname, '..', 'web', 'app.css'), 'utf8');
const rule = (sel) => (css.match(new RegExp('^\\' + sel + ' \\{([^}]*)\\}', 'm')) || [])[1] || '';
assert.ok(/min-width: calc-size\(max-content, min\(size, 3em\)\)/.test(rule('.pt-head')), 'the head keeps min(3em, itself)');
assert.ok(!/min-width: [\d.]+em/.test(rule('.pt-head')), 'no fixed min-width on the head');
assert.ok(rule('.pt-tail') && !/max-width: [^;]*%/.test(rule('.pt-tail')), 'no percentage cap on the name');
// the name's share of the shrink must round to zero in Blink's 1/64 px layout units, or its last letter is cut
assert.ok(Number((rule('.pt-head').match(/flex: 0 (\d+) auto/) || [])[1]) >= 1e6, 'the head gives way first, by a wide margin');
// A duplicate group on 首页 and its individual copies on the tool page share one selection.
const copies = { kind: 'dup', id: 'dup:sample', paths: ['D:\\copy.png', 'E:\\copy.png'] };
PX.sel.set(copies, true);
assert.ok(PX.sel.paths.has('D:\\copy.png') && PX.sel.paths.has('E:\\copy.png'));
PX.sel.paths.delete('D:\\copy.png');
assert.ok(!PX.sel.has(copies), 'a partial copy selection must not execute the whole home group');
PX.sel.paths.add('D:\\copy.png');
assert.ok(PX.sel.has(copies));
PX.sel.set(copies, false);
assert.ok(!PX.sel.paths.has('E:\\copy.png'));
// Long lists fold by one rule on every page: five rows, unless the list is only a couple longer.
assert.strictEqual(PX.foldCount(5, false), 5);
assert.strictEqual(PX.foldCount(PX.FOLD_SHOW + PX.FOLD_SLACK, false), 7);
assert.strictEqual(PX.foldCount(8, false), PX.FOLD_SHOW);
assert.strictEqual(PX.foldCount(8, true), 8);
// Another account's file is the user's to tick, never the score's (it is personal, so only 「包括我的文件」 reaches it).
assert.strictEqual(PX.scoreTick({ personal: true, account: '家人', score: 90, eligible: false }, 7, false), null);
// The navigation marks a tool only when it has results; only junk's figure is green (space to get back).
assert.deepStrictEqual(PX.navMark('mine', undefined), [null, '', '']);
assert.deepStrictEqual(PX.navMark('junk', { size: 3 * 1024 ** 3, found: 5 * 1024 ** 3 }).filter((x, i) => i !== 1), ['3.0 GB', 'gain']);
assert.strictEqual(PX.navMark('junk', { size: 3 * 1024 ** 3, found: 5 * 1024 ** 3 }, 1024 ** 3)[0], '1.0 GB');
assert.strictEqual(PX.navMark('junk', { size: 0, found: 0 })[0], true);
const nav = { size: 4 * 1024 ** 3, found: 16 * 1024 ** 3 };
const pending = { kind: 'rule', status: 'pending', size: 3 * 1024 ** 3 };
const restored = { items: [
  { ...pending, rule: 'temp' }, { ...pending, rule: 'done', status: 'done' },
  { ...pending, rule: 'locked', blocked: '请关闭' }, { ...pending, kind: 'paths', rule: 'x' },
  { ...pending, rule: 'new-admin' },
] };
const resumedRules = new Set(['done', 'locked', 'x']);
assert.strictEqual(PX.navMark('junk', nav, PX.planRuleBytes(restored, resumedRules))[0], true);
resumedRules.add('temp');
assert.strictEqual(PX.planRuleBytes(restored, resumedRules), pending.size);
assert.match(PX.navMark('junk', nav, pending.size)[1], /已选 3.0 GB/);
assert.match(PX.navMark('junk', nav)[1], /建议清理 4.0 GB/);
assert.match(PX.navMark('junk', nav, 1024)[1], /已选 1 KB/);
assert.strictEqual(PX.navMark('mine', { size: 2 * 1024 ** 3, count: 4 })[2], '');
assert.strictEqual(PX.navMark('dups', { size: 10, count: 0 })[0], true);
assert.strictEqual(PX.navMark('dups', { size: 8 * 1024 ** 3, count: 2456 })[0], '2,456 组');
assert.strictEqual(PX.navMark('dups', { pending: 1, count: 0, can_continue: true })[0], '可续查');
assert.strictEqual(PX.navMark('dups', { pending: 1, count: 0 })[0], '待复查');
assert.strictEqual(PX.navMark('dups', { count: 0, incomplete: true })[0], '有遗漏');
assert.strictEqual(PX.navMark('startup', { count: 2 })[0], '2 项');
assert.strictEqual(PX.navMark('space', { size: 0 })[0], true);
// Elevation is another process: explicit shared choices must survive its UI initialization.
PX.sel.rules.add('user_temp'); PX.sel.paths.add('D:\\keep.txt'); PX.sel.items.add('startup:sample');
const restartChoice = PX.sel.export();
PX.sel.rules.clear(); PX.sel.paths.clear(); PX.sel.items.clear();
PX.sel.restore(restartChoice);
assert.deepStrictEqual(PX.sel.export(), restartChoice);

// Audit regressions: basisKind caution precedence, trailing dot/space executable guard, and prototype-safe icons
for (const warnLine of [
  'AI 只看了文件名，没有看内容：旧版可能还有新版删掉的段落，所以分数不因此提高',
  '绿色软件和未登记的程序也可能使用它，未匹配不等于已卸载',
  '这 3 份都会移到回收站：这个文件一份都不剩了',
  '删除后失去回退旧系统的机会',
  '没有运行记录，但不知道最近有没有用过',
]) assert.strictEqual(PX.basisKind(warnLine), 'warn', warnLine);
assert.strictEqual(PX.basisKind('AI 建议卸载：常驻弹窗'), 'ai');
for (const dangerous of ['C:\\a\\script.py', 'C:\\a\\help.chm', 'C:\\a\\evil.exe.', 'C:\\a\\evil.exe ', 'C:\\a\\drop.scf']) {
  assert.ok(!PX.canOpen(dangerous), dangerous);
}
assert.ok(/\[hidden\],\s*\.hidden\s*\{\s*display:\s*none\s*!important;\s*\}/.test(css),
  '[hidden] must always beat display:flex on banners such as #ai-health-banner');

// Drive space health indicator thresholds (normal / tight / critical)
const GB = 1024 ** 3;
assert.deepStrictEqual(PX.driveHealth({ total: 500 * GB, free: 120 * GB, system: true }), ['', '', '']);
assert.deepStrictEqual(PX.driveHealth({ total: 250 * GB, free: 15 * GB, system: true }), ['tight', '空间紧张', 'warn']);
assert.deepStrictEqual(PX.driveHealth({ total: 500 * GB, free: 6 * GB, system: true }), ['crit', '空间告急', 'bad']);
assert.deepStrictEqual(PX.driveHealth({ total: 1000 * GB, free: 90 * GB, system: false }), ['tight', '空间紧张', 'warn']);
assert.deepStrictEqual(PX.driveHealth({ total: 1000 * GB, free: 40 * GB, system: false }), ['crit', '空间告急', 'bad']);

async function earlyCancellation() {
  const line = {}, button = {}, calls = [];
  const pending = PX.cancelOnStart(line, '正在停止', async (id) => { calls.push(id); return true; });
  assert.strictEqual(await pending.stop(button), false);
  assert.strictEqual(button.disabled, true);
  assert.strictEqual(line.textContent, '正在停止');
  assert.deepStrictEqual(calls, []);
  await pending.started('one');
  await pending.stop(button);
  assert.deepStrictEqual(calls, ['one']);
  const retry = PX.cancelOnStart(line, '正在停止', async (id) => {
    if (calls.push(id) === 2) throw Error('offline');
    return false;
  });
  await retry.started('two');
  await retry.stop(button);
  assert.strictEqual(button.disabled, false);
  await retry.stop(button);
  assert.match(line.textContent, /任务已结束/);
  assert.deepStrictEqual(calls, ['one', 'two', 'two']);
}
Promise.all([updateDone, aiStatusDone, advisorDone, dupPreviewDone, referenceDone, junkDone, deleteDone, recoveryDone, spaceViewDone, spaceIssuesDone, spaceHistoryDone, resourcesDone, meterDone, earlyCancellation()]).then(() => {
  if (!process.exitCode) console.log('ui tests passed');
});
