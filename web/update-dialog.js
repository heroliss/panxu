// The dialog owns the user's short-lived restart choice. The backend owns the transfer.
(() => {
  const { h } = PX;
  let opened = null;
  const set = (el, value) => { if (el.textContent !== value) el.textContent = value; };
  const transferring = (a) => a.phase === 'preparing' && a.total > 0 && a.received > 0;
  const pct = (a) => Math.min(100, Math.floor(a.received / a.total * 100));

  function meter() {
    const count = h('span.update-size');
    const bar = PX.progressBar(null);
    bar.setAttribute('aria-label', '新版下载进度');
    const line = h('span');
    const root = h('div.update-stats', h('div.update-amount', line, count), bar);
    root.refresh = (a) => {
      const moving = transferring(a);
      set(line, a.message || '');
      set(count, moving ? `${PX.fmt.bytes(a.received)} / ${PX.fmt.bytes(a.total)} · ${pct(a)}%` : '');
      bar.hidden = a.phase !== 'preparing';
      bar.classList.toggle('indeterminate', !moving);
      if (moving) {
        bar.firstChild.style.width = pct(a) + '%';
        bar.setAttribute('aria-valuenow', String(pct(a)));
      } else {
        bar.firstChild.style.width = '';
        bar.removeAttribute('aria-valuenow');
      }
    };
    return root;
  }

  function open(s, { download, downloadLabel, dateLabel }) {
    if (opened || !s?.has_update) return;
    const version = s.latest_version;
    const opts = (s.packages || []).filter((p) => p.sha256);
    const current = PX.state.init.package?.kind;
    let selected = opts.find((p) => p.kind === current) || opts[0];
    const setup = opts.find(p => p.kind === 'setup');
    const size = setup?.size_label;
    const picker = h('div.update-picker', { role: 'radiogroup', 'aria-label': '选择手动下载的文件' });
    for (const p of opts) {
      picker.append(h('label.update-option', h('input', { type: 'radio', name: 'release-kind', checked: p === selected,
        onchange: () => { selected = p; } }),
      h('span', h('b', downloadLabel(p) + (p.kind === current ? ' · 与当前相同' : '')),
        h('span.small.muted', p.kind === 'setup' ? '安装到当前用户' : '完整解压后使用')),
      h('span.small', p.size_label)));
    }
    const stats = meter();
    const caption = h('b', { role: 'status' });
    const step = h('span.update-step');
    const error = h('div.release-error.small', { role: 'alert', hidden: true });
    const hero = h('div.release-state', h('div.release-icon', PX.icon('refresh'), PX.icon('check'), PX.icon('warn')),
      h('div.update-info', h('div.update-amount', caption, step), stats, error));
    const hint = h('div.release-hint.small', { role: 'status' });
    const publisher = h('div.release-publisher.small.muted',
      'Windows 可能提示“未知发布者”。请核对来源和文件名，有疑问可取消。',
      setup?.name ? h('bdi', setup.name) : null);
    const manualButton = h('button.btn.small', { type: 'button', onclick: () => {
      if (manualButton.disabled || !selected) return;
      modal.close();
      download(s, selected).catch(PX.fail);
    } }, '仅下载并校验');
    const manual = h('details.update-more', h('summary', '手动下载安装版或免安装版'), picker,
      h('div.release-download', h('span.small.muted', PX.state.init.sandbox ? '模拟下载，不联网、不保存文件。'
        : '保存到下载目录，不会自动安装。'), manualButton));
    const skip = h('button.btn.small.quiet', { type: 'button', onclick: () => {
      if (!switching) { modal.close(); PX.updater.ignore(version); }
    } }, '跳过此版');
    const settings = h('button.btn.small.quiet', { type: 'button', onclick: () => {
      if (!switching) { modal.close(); PX.go('settings', { section: 'about' }); }
    } }, '更新设置');
    const release = h('button.btn.small.quiet', { type: 'button', onclick: () => PX.updater.openUrl('release') }, '官方发布页');
    const intro = h('div.small.muted.release-current', `当前 v${s.current_version}`,
      s.published_at ? '  ·  ' + s.published_at + ' 发布' : '',
      ['cloud', 'site'].includes(s.source) && !PX.state.init.sandbox ? '  ·  清单签名已验证' : '');
    const body = h('div.release-body', intro, hero, hint, publisher, manual,
      s.state === 'error' ? h('p.small.muted', '上次检查未成功，以下是先前的版本记录。') : null,
      s.notes?.length ? h('div.update-notes-wrap', h('b.small', '主要更新'),
        h('ul.update-notes', s.notes.map((line) => h('li', line)))) : null,
      h('div.release-links', release, settings, skip));
    let state = s, primary, later, armedUntil = 0, switching = false, waiting = false, restartFailed = false;
    const isActive = () => opened === dialog && !document.hidden && !body.closest('[inert]');
    const canRestart = () => !PX.activeJob?.() && !state.automatic?.busy && isActive();
    function fail(err) {
      restartFailed = switching;
      switching = waiting = false;
      armedUntil = 0;
      error.hidden = false;
      set(error, err.message || '未能开始更新，请稍后重试');
      render(state);
    }
    async function restart() {
      if (switching || !canRestart() || !isReady()) return;
      armedUntil = 0;
      switching = true;
      render(state);
      try {
        const result = await PX.api.call('update_restart', { version });
        if (result?.simulated) {
          modal.close();
          PX.toast('已模拟重启更新，未更改本机程序');
          PX.updater.start();
        }
      } catch (e) { fail(e); }
    }
    function isReady() {
      return state.has_update && !state.ignored && state.latest_version === version
        && state.automatic?.version === version && state.automatic.phase === 'ready';
    }
    async function act() {
      if (waiting || switching || primary.disabled || !isActive()) return false;
      restartFailed = false;
      error.hidden = true;
      const a = state.automatic || {};
      if (state.ignored) { await PX.updater.resume(version); return false; }
      if (!a.supported || a.reason === 'unsigned') {
        if (selected) { download(s, selected).catch(PX.fail); return true; }
        await PX.updater.openUrl('release');
        return false;
      }
      if (armedUntil) { armedUntil = 0; render(state); return false; }
      if (!canRestart()) return false;
      const metered = a.phase === 'metered';
      if (metered && !await PX.confirm({ title: '使用当前网络下载？', body: h('p',
        '本次将下载' + (size || '更新包') + '，可能消耗计费流量。校验后将重启盘序。'), ok: '下载并重启' })) return false;
      if (!canRestart() || state.latest_version !== version || state.ignored) return false;
      if (isReady()) { await restart(); return false; }
      armedUntil = performance.now() + 300000;
      if (a.phase === 'preparing') { render(state); return false; }
      waiting = true;
      render(state);
      try {
        const next = await PX.api.call('update_prepare', { version, metered });
        waiting = false;
        PX.updater.update(next);
      } catch (e) { fail(e); }
      return false;
    }
    function visibility() {
      if (document.hidden && armedUntil) { armedUntil = 0; render(state); }
    }
    const dialog = { render };
    const modal = PX.modal({
      title: `发现新版本 v${version}`, body, canClose: () => !switching,
      actions: [
        { label: '稍后', ref: (el) => { later = el; } },
        { label: '立即更新并重启', kind: 'primary', ref: (el) => { primary = el; }, onClick: act },
      ],
      onClose() {
        armedUntil = 0;
        opened = null;
        document.removeEventListener('visibilitychange', visibility);
      },
    });
    opened = dialog;
    document.addEventListener('visibilitychange', visibility);
    render(s);

    function render(next) {
      if (opened !== dialog) return;
      state = next;
      const a = next.automatic || {};
      const stale = !next.has_update || next.latest_version !== version || (a.version && a.version !== version && a.phase !== 'updated');
      const phase = stale || next.ignored ? 'idle' : a.phase;
      const ready = isReady(), preparing = phase === 'preparing', metered = phase === 'metered';
      const busy = a.busy || PX.activeJob?.() || a.reason === 'busy';
      const paused = phase === 'blocked' || metered;
      const manualOnly = !a.supported || a.reason === 'unsigned';
      const fallback = manualOnly && !next.ignored;
      const checking = next.state === 'checking';
      if (paused || busy || stale || manualOnly || next.ignored || !isActive()
          || performance.now() >= armedUntil || (a.retry_at && a.reason !== 'starting')) armedUntil = 0;
      if (stale || next.ignored) { restartFailed = false; error.hidden = true; }
      const retryRestart = restartFailed && ready;
      const title = switching ? '正在重启盘序' : stale ? '版本信息已变化' : next.ignored ? '已跳过这个版本'
        : waiting ? '正在准备更新' : retryRestart ? '未能重启盘序' : ready ? '更新已就绪' : preparing ? '正在下载和校验'
          : metered ? '已暂停下载' : phase === 'blocked' ? '暂时无法更新' : fallback ? '可以手动下载'
            : phase === 'waiting' ? '等待更新' : '可以立即更新';
      hero.dataset.tone = !error.hidden ? 'error' : paused || stale ? 'warn' : ready && !switching ? 'ok' : 'info';
      stats.hidden = !error.hidden;
      set(caption, !error.hidden && !retryRestart ? '未能准备更新' : title);
      set(step, switching ? '3 / 3' : ready ? '2 / 3' : preparing ? '1 / 3' : '');
      const text = stale ? '请关闭后重新检查更新。' : switching ? '正在核对程序并连接 Windows 更新进程，请留意系统提示。'
        : next.ignored ? '取消跳过后可继续更新。' : waiting ? '正在核对正式版清单…'
          : ready ? '下载和校验已完成，重启盘序即可使用新版。'
            : a.message || (manualOnly ? '此运行位置不支持自动替换。'
              : '本次将下载' + (size ? ' ' + size : '更新包') + '，校验通过后重启盘序。');
      stats.refresh({ ...a, phase: waiting ? 'waiting' : phase,
        message: text + (a.retry_at && !waiting ? ' · 预计 ' + dateLabel(a.retry_at, true) + (a.reason === 'starting' ? ' 继续' : ' 重试') : '') });
      const defer = a.mode !== 'auto' ? (a.once ? '直接退出会清除本次下载。' : '不会改变更新偏好。')
        : !ready ? '完成校验后可重启盘序。' : a.admin ? '也可等下次普通启动时更新。' : '也可等完全退出后更新。';
      set(hint, stale || next.ignored || switching ? '' : retryRestart
        ? '已保留当前窗口，重试时会重新核对更新包。' + defer : fallback
        ? '手动下载仅保存文件，需自行安装或解压。' : busy ? '当前有任务进行中，完成后才能重启。'
          : armedUntil ? '校验通过后将自动重启盘序。关闭或隐藏弹窗可取消本次重启。'
            : metered ? '可以等到连接非计费网络，或确认使用当前网络。'
              : paused ? '当前版本仍可使用。可以稍后重试或手动下载。'
                : '重启后需重新检查和勾选，设置和操作记录会保留。' + defer);
      publisher.hidden = !!(PX.state.init.sandbox || fallback || next.ignored || stale || !setup);
      manual.hidden = !selected || preparing || (ready && !retryRestart) || switching || stale || next.ignored || waiting || !!armedUntil;
      if ((fallback || retryRestart) && !manual.hidden && !manual.dataset.shown) { manual.open = true; manual.dataset.shown = '1'; }
      manualButton.hidden = fallback;
      manualButton.disabled = !!(manual.hidden || checking);
      settings.disabled = skip.disabled = release.disabled = !!(switching || waiting);
      skip.hidden = !!(stale || next.ignored || armedUntil);
      set(later, stale || next.ignored ? '关闭' : armedUntil ? '转到后台，先不重启' : preparing ? '后台下载' : '稍后');
      later.disabled = switching;
      primary.hidden = !!stale;
      primary.disabled = !!(waiting || switching || stale || (checking && !armedUntil) || (!next.ignored && !fallback && busy));
      set(primary, switching ? '正在重启…' : waiting ? '正在准备…' : next.ignored ? '取消跳过'
        : fallback ? selected ? '下载并校验' : '打开发布页' : armedUntil ? '取消自动重启'
          : retryRestart ? '重试并重启' : ready ? '重启盘序并更新' : preparing ? '完成后自动重启' : metered ? '继续下载并重启'
            : phase === 'blocked' ? '重试并重启' : '立即更新并重启');
      if (armedUntil && ready && !waiting && !checking && canRestart()) restart();
    }
  }
  PX.releaseDialog = { open, meter, refresh: (s) => opened?.render(s) };
})();
