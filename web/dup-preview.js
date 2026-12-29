/* Compact, local-only previews. The bridge accepts scan and group identities, never a path. */
(function () {
  'use strict';
  const { h, fmt } = PX;
  const MB = 1024 * 1024;
  const types = {
    image: ['图片', 'photo', 'jpg jpeg jpe jfif png gif bmp webp heic heif avif svg tif tiff psd raw dng'],
    video: ['视频', 'video', 'mov mp4 m4v mkv webm avi flv wmv mts m2ts mpg mpeg'],
    audio: ['音频', 'audio', 'wav mp3 wma flac ogg opus m4a aac mid midi aiff'],
    text: ['文本与代码', 'document', 'txt md markdown log csv tsv srt vtt lrc json jsonl xml yaml yml toml ini html htm css js ts jsx tsx py rs c cpp h hpp cs java go sql vue tex'],
    document: ['文档', 'document', 'pdf doc docx xls xlsx ppt pptx rtf epub odt odp ods pages key numbers'],
    archive: ['压缩包', 'archive', 'zip 7z rar gz tgz tar bz2 xz cab'],
    program: ['程序与安装包', 'apps', 'exe dll msi msp sys appx msix apk dmg bat cmd lnk ps1'],
    other: ['其他', 'file', ''],
  };
  const byExt = new Map();
  for (const [type, [, , list]] of Object.entries(types)) for (const ext of list.split(' ')) byExt.set(ext, type);
  const nameOf = (path) => path.split(/[\\/]/).pop();
  const extOf = (path) => /\.([a-z0-9]{1,12})$/i.exec(path)?.[1].toLowerCase() || '';
  const raster = new Set('jpg jpeg jpe jfif png bmp gif webp tif tiff avif heic heif'.split(' '));
  const textDocs = new Set(['docx', 'pptx', 'xlsx']);
  const privateName = /(?:^|[._ -])(?:passwords?|secrets?|credentials?|tokens?|id_rsa|私钥|密码)(?:[._ -]|$)/i;
  function describe(g) {
    // Prefer a usable member, even when the first copy has a different extension.
    let fallback, best;
    for (let i = 0; i < g.files.length; i++) {
      const file = g.files[i];
      if (file.account || file.blocked || privateName.test(nameOf(file.path))) continue;
      fallback ??= i;
      const ext = extOf(file.path);
      if (raster.has(ext)) { best = i; break; }
      if (ext === 'zip' || ext === 'wav' || textDocs.has(ext) || byExt.get(ext) === 'text') best ??= i;
    }
    const index = best ?? fallback ?? 0;
    const file = g.files[index], ext = extOf(file.path);
    const kind = byExt.get(ext) || 'other';
    const [label, icon] = types[kind];
    const limit = ext === 'gif' ? 4 : 24;
    const tooLarge = best != null && g.size > limit * MB;
    const readable = best != null && g.size > 0 && !tooLarge;
    const action = !readable ? '看详情' : kind === 'image' ? '看图片' : ext === 'zip' ? '看目录'
      : ext === 'wav' ? '看波形' : ext === 'xlsx' ? '看表名' : '读摘录';
    return { index, file, ext, label, icon, kind, readable, action, limit, tooLarge, protected: fallback == null };
  }

  function filter(groups, selected, onChange) {
    const counts = new Map();
    const filtered = [];
    for (const g of groups) {
      const type = describe(g).kind;
      counts.set(type, (counts.get(type) || 0) + 1);
      if (!selected || type === selected) filtered.push(g);
    }
    const select = h('select.dup-type-filter', { 'aria-label': '按文件类型筛选', onchange: e => onChange(e.target.value) },
      h('option', { value: '', selected: !selected }, '全部类型 · ' + fmt.count(groups.length)),
      Object.entries(types).filter(([kind]) => counts.has(kind) || selected === kind).map(([kind, [label]]) =>
        h('option', { value: kind, selected: selected === kind }, label + ' · ' + fmt.count(counts.get(kind) || 0))));
    return { select, filtered };
  }

  // Only the backend caches previews. Re-entry checks the file on disk before reusing pixels.
  const waiting = new Map();
  let epoch = 0, currentScan = '', observer, running = false, timer = 0;
  let detailInFlight = false, nextDetail, opened, scrollRoot, idleAfter = 0;
  function onScroll() { idleAfter = performance.now() + 95; }
  document.addEventListener?.('visibilitychange', () => {
    if (!document.hidden && waiting.size) schedule(75);
  });
  function forget() { PX.api.call('dup_preview_clear', {}).catch(() => {}); }
  function reset(clear) {
    epoch++;
    observer?.disconnect();
    scrollRoot?.removeEventListener('scroll', onScroll);
    scrollRoot = null;
    idleAfter = 0;
    observer = null;
    waiting.clear();
    clearTimeout(timer);
    timer = 0;
    if (clear) {
      if (currentScan) forget();
      currentScan = '';
      opened?.close();
    }
  }

  const picture = r => r?.kind === 'image' && typeof r.data === 'string' && /^data:image\/(?:png|jpeg);base64,/.test(r.data);
  const params = (scan, g, info, detail) => ({
    scan_id: scan, group_id: g.id, content_id: g.content_id, index: info.index, detail,
  });

  function wave(r) {
    const seconds = Math.round(r.seconds);
    const duration = Math.floor(seconds / 60) + ':' + String(seconds % 60).padStart(2, '0');
    return h('div.dup-wave', { role: 'img', 'aria-label': '音频波形，时长 ' + duration },
      h('div.dup-peaks', r.peaks.map(peak => h('i', { style: { height: Math.max(3, Math.min(100, peak)) + '%' } }))),
      h('span.dup-wave-time', duration));
  }

  function showThumb(button, result) {
    if (picture(result)) {
      button.classList.add('has-photo');
      button.replaceChildren(h('img', { src: result.data, alt: '', decoding: 'async', draggable: 'false' }),
        h('span.dup-enlarge', PX.icon('search')));
      button.title = '查看大图 · ' + result.width + ' × ' + result.height + ' · 仅在本机显示';
    } else if (result?.kind === 'wave') {
      button.classList.add('has-excerpt');
      button.replaceChildren(wave(result));
    } else if (result?.kind === 'text' || result?.kind === 'zip') {
      const zip = result.kind === 'zip';
      const excerpt = zip ? result.entries.map(entry => entry.name).join(' · ') : result.text;
      button.classList.add('has-excerpt');
      button.replaceChildren(h('span.dup-excerpt-type', zip ? 'ZIP · ' + fmt.count(result.count) + ' 个文件' : result.label || '文本摘录'),
        h('span.dup-excerpt', { dir: 'auto' }, excerpt.trim().replace(/\s+/g, ' ') || '内容为空'));
    } else {
      throw new Error('无可用预览');
    }
  }

  function failedPreview(button, task, error) {
    // Only use known client labels. A native codec's message can include a private path.
    const message = String(error?.message || '');
    const reason = /已变化|重新扫描/.test(message) ? '文件已变化'
      : /受保护|已排除|不在本地/.test(message) ? '受保护或离线'
        : /像素过多|超过|过大/.test(message) ? '超过预览上限'
          : /加密/.test(message) ? '文件已加密'
            : /解码器/.test(message) ? '无法解码' : '未能预览';
    button.classList.add('preview-failed');
    button.replaceChildren(PX.icon(task.icon), h('span', reason));
    button.title = reason + ' · 点开查看说明';
    button.setAttribute('aria-label', reason + ' · ' + task.label);
  }

  async function drain() {
    timer = 0;
    if (running || detailInFlight || opened || document.hidden) return;
    const delay = idleAfter - performance.now();
    if (delay > 0) { schedule(Math.ceil(delay)); return; }
    running = true;
    try {
      for (const [button, task] of waiting) {
        waiting.delete(button);
        if (!button.isConnected || task.epoch !== epoch || !task.visible) continue;
        task.loading = true;
        button.setAttribute('aria-busy', 'true');
        try {
          const r = await PX.api.call('dup_preview', task.params);
          if (task.epoch === epoch && button.isConnected && task.visible) showThumb(button, r);
        } catch (error) {
          task.failed = true;
          if (task.epoch === epoch && button.isConnected) failedPreview(button, task, error);
        } finally {
          button.setAttribute('aria-busy', 'false');
          task.loading = false;
        }
        break;
      }
    } finally {
      running = false;
      if (waiting.size) schedule(16);
    }
  }
  function schedule(delay) {
    if (!timer && !running && !detailInFlight && !opened) timer = setTimeout(drain, delay);
  }
  function observe(button, task) {
    if (!observer) {
      const active = epoch;
      scrollRoot = document.getElementById('main');
      scrollRoot.addEventListener('scroll', onScroll, { passive: true });
      const changed = entries => {
        if (active !== epoch) return;
        for (const { target, isIntersecting } of entries) {
          const item = target._previewTask;
          if (!item) continue;
          item.visible = isIntersecting && target.isConnected;
          const shown = target.classList.contains('has-photo') || target.classList.contains('has-excerpt');
          if (!item.visible) {
            waiting.delete(target);
            if (shown) {
              target.classList.remove('has-photo');
              target.classList.remove('has-excerpt');
              target.replaceChildren(PX.icon(item.icon), h('span', item.action));
            }
          } else if (!item.failed && !item.loading && !shown) waiting.set(target, item);
        }
        if (waiting.size) schedule(80);
      };
      observer = window.IntersectionObserver
        ? new IntersectionObserver(changed, { root: scrollRoot, rootMargin: '96px 0px' })
        : fallbackObserver(scrollRoot, changed);
    }
    button._previewTask = task;
    observer.observe(button);
  }
  function fallbackObserver(root, changed) {
    // Older webviews can still lazily show the visible rows. Only the current page is mounted.
    const targets = new Set();
    let frame;
    const queue = () => {
      if (frame) return;
      frame = requestAnimationFrame(() => {
        frame = 0;
        const viewport = root.getBoundingClientRect();
        changed([...targets].map(target => {
          const box = target.getBoundingClientRect();
          return { target, isIntersecting: box.bottom >= viewport.top - 96 && box.top <= viewport.bottom + 96 };
        }));
      });
    };
    root.addEventListener('scroll', queue, { passive: true });
    window.addEventListener('resize', queue);
    return {
      observe(target) { targets.add(target); queue(); },
      unobserve(target) { targets.delete(target); },
      disconnect() {
        cancelAnimationFrame(frame);
        root.removeEventListener('scroll', queue);
        window.removeEventListener('resize', queue);
        targets.clear();
      },
    };
  }
  const automatic = (mode, kind) => mode === 'rich' || (mode === 'images' && kind === 'image');

  function page(scan, groups, mode, locate) {
    if (scan !== currentScan) reset(true);
    currentScan = scan;
    return function badge(g) {
      const info = describe(g);
      const note = info.tooLarge ? '超过 ' + info.limit + ' MiB' : info.protected ? '受保护' : '';
      const label = (note || info.action) + ' · ' + nameOf(info.file.path);
      const button = h('button.dup-badge.' + info.kind, { type: 'button', title: label + ' · 仅在本机显示',
        'aria-label': label, 'aria-haspopup': 'dialog', onclick: () => viewer(scan, groups, g, mode, locate) },
      PX.icon(info.icon), h('span', note || (info.readable ? info.action : info.ext.slice(0, 6).toUpperCase() || '详情')));
      if (scan && g.content_id && info.readable && automatic(mode, info.kind)) {
        if (info.kind !== 'image') button.classList.add('auto-excerpt');
        observe(button, { epoch, label, icon: info.icon, action: info.action, params: params(scan, g, info, false) });
      }
      return button;
    };
  }

  function detailTask(run) {
    if (detailInFlight) { nextDetail = run; return; }
    detailInFlight = true;
    run().finally(() => {
      detailInFlight = false;
      const next = nextDetail;
      nextDetail = null;
      if (next) detailTask(next);
      else if (waiting.size) schedule(30);
    });
  }

  const guidance = {
    image: '这种图片格式暂不直接显示。请在资源管理器中核对原件。',
    video: '视频不自动播放或解码。可对照位置和时间，留意剪辑工程或相册引用。',
    audio: '音频不自动播放。移走文件前请确认播放器或工程是否依赖当前位置。',
    document: '这类文档不在此处解析。请在熟悉的应用里确认版本和用途。',
    program: '为避免运行程序或脚本，只显示文件信息。程序组件请优先通过卸载或修复来管理。',
    archive: '此格式不展开目录。压缩包可能同时是安装介质或独立备份。',
    other: '只展示文件信息。删除前请先确认用途和备份位置。',
  };

  function viewer(scan, groups, first, mode, locate) {
    const enabled = mode === 'images' || mode === 'rich';
    let at = groups.indexOf(first), seq = 0, closed = false;
    let direction = 1, detailTimer = 0, warmTimer = 0;
    function cancelPending() {
      clearTimeout(detailTimer);
      clearTimeout(warmTimer);
      nextDetail = null;
    }
    function prepareAdjacent(active) {
      if (!enabled || !active()) return;
      const candidate = groups[at + direction];
      if (!candidate?.content_id || candidate.size > 8 * MB) return;
      const info = describe(candidate);
      if (!info.readable || !automatic(mode, info.kind)) return;
      warmTimer = setTimeout(() => {
        if (!active() || document.hidden || detailInFlight || running) return;
        // Discard the result at the bridge. Only a validated cache entry can be reused.
        detailTask(async () => {
          try { await PX.api.call('dup_preview', { ...params(scan, candidate, info, true), warm: true }); }
          catch { /* A failed prefetch must not interrupt the current preview. */ }
        });
      }, 220);
    }
    const position = h('span.small.muted');
    const prev = h('button.btn.small', { type: 'button', onclick: () => move(-1), title: '上一组（←）' }, '上一组');
    const next = h('button.btn.small', { type: 'button', onclick: () => move(1), title: '下一组（→）' }, '下一组');
    const heading = h('div.dup-view-heading', { 'aria-live': 'polite' });
    const stage = h('div.dup-view-stage');
    const side = h('div.dup-view-side');
    const status = h('div.small.muted.dup-view-status', { role: 'status' });
    const body = h('div.dup-view', h('div.dup-view-top', heading, h('div.dup-view-nav', prev, position, next)),
      h('div.dup-view-grid', stage, side), status);
    const modal = PX.modal({ title: '本机预览', body, wide: true,
      actions: [{ spacer: true, node: h('span.small.muted.dup-view-safe', PX.icon('shield'), '仅在本机 · 不发送给 AI') },
        ...(locate ? [{ label: '定位这组', value: 'locate' }] : []),
        { label: '关闭', kind: 'primary' }],
      onClose: value => {
        closed = true;
        seq++;
        cancelPending();
        opened = null;
        if (!enabled && currentScan === scan) forget();
        stage.replaceChildren();
        if (waiting.size) schedule(100);
        if (value === 'locate' && currentScan === scan) locate?.(at, groups[at]);
      } });
    opened = modal;
    modal.box.classList.add('dup-view-modal');
    modal.box.addEventListener('keydown', e => {
      if (e.isComposing || e.altKey || e.shiftKey || e.metaKey || e.ctrlKey
          || !['ArrowLeft', 'ArrowRight'].includes(e.key)) return;
      e.preventDefault();
      move(e.key === 'ArrowRight' ? 1 : -1);
    });
    function move(delta) {
      if (at + delta < 0 || at + delta >= groups.length) return;
      direction = delta;
      at += delta;
      display(false);
    }
    function display(explicit) {
      cancelPending();
      const serial = ++seq;
      const g = groups[at], info = describe(g);
      const name = nameOf(info.file.path);
      const active = () => !closed && currentScan === scan && seq === serial && stage.isConnected;
      prev.disabled = at === 0;
      next.disabled = at === groups.length - 1;
      if (document.activeElement === prev && prev.disabled) next.focus();
      else if (document.activeElement === next && next.disabled) prev.focus();
      position.textContent = `${fmt.count(at + 1)} / ${fmt.count(groups.length)} 组`;
      heading.replaceChildren(h('b', { title: name }, name), h('span.small.muted',
        `${info.label} · ${g.files.length} 份 · 每份 ${fmt.bytes(g.size)}`));
      if (stage.contains(document.activeElement) || side.contains(document.activeElement)) modal.box.focus({ preventScroll: true });
      stage.replaceChildren();
      stage.scrollTop = 0;
      side.replaceChildren(h('b', '副本位置'), h('p.small.muted', '查重时内容相同。请分别核对位置和用途。'));
      side.scrollTop = 0;
      let offset = 0;
      function paths() {
        const count = Math.min(offset + 10, g.files.length);
        for (; offset < count; offset++) {
          const file = g.files[offset];
          side.appendChild(h('div.dup-view-copy',
            h('div.dup-copy-head', h('span.small', offset === info.index && info.readable ? '预览来源' : '副本 ' + (offset + 1)),
              h('span.grow'), PX.copyPathButton(file.path), PX.revealButton(file.path)),
            h('div.dup-copy-path', PX.displayPath(file.path)), h('span.small.muted', '修改于 ' + fmt.date(file.mtime))));
        }
        if (offset < g.files.length) side.appendChild(h('button.btn.small', { type: 'button',
          onclick: e => { e.currentTarget.remove(); paths(); } }, '再看 ' + Math.min(10, g.files.length - offset) + ' 份'));
      }
      paths();
      status.textContent = '';
      stage.setAttribute('aria-busy', 'false');
      const placeholder = (note, action) => {
        stage.replaceChildren(h('div.dup-view-note', PX.icon(info.icon), h('b', info.ext.toUpperCase() || info.label),
          h('span', note), action));
      };
      if (!info.readable) {
        const note = info.protected ? '此组没有可安全预览的副本，未读取内容。'
          : info.tooLarge
            ? `文件超过 ${info.limit} MiB，只显示扫描时记录的信息。` : guidance[info.kind] || guidance.other;
        placeholder(note);
        prepareAdjacent(active);
        return;
      }
      if (!explicit && !enabled) {
        placeholder('当前为手动预览模式。', h('button.btn', { type: 'button', onclick: () => display(true) }, info.action));
        return;
      }
      stage.setAttribute('aria-busy', 'true');
      status.textContent = '正在核对本机文件…';
      stage.replaceChildren(h('div.small.muted', '正在准备预览…'));
      const fetchCurrent = () => detailTask(async () => {
        if (!active()) return;
        try {
          const result = await PX.api.call('dup_preview', params(scan, g, info, true));
          if (!active()) return;
          if (picture(result)) {
            stage.replaceChildren(h('img', { src: result.data, alt: name, decoding: 'async', draggable: 'false' }));
            status.textContent = `原图 ${result.width} × ${result.height} 像素 · 适应窗口${['gif', 'webp'].includes(info.ext) ? ' · 动图只显示第一帧' : ''}`;
          } else if (result.kind === 'wave') {
            stage.replaceChildren(wave(result));
            status.textContent = `${result.rate / 1000} kHz · ${result.bits} 位 · ${result.channels === 1 ? '单声道' : '立体声'} · 采样波形，未播放音频`;
          } else if (result.kind === 'text') {
            stage.replaceChildren(h('pre', { tabindex: 0, 'aria-label': '纯文本摘录' }, result.text));
            status.textContent = result.label ? result.label + ' · 仅供辨认，不含格式或嵌入内容。'
              : result.truncated ? '仅显示开头部分，最多 3,000 个字符。' : '以纯文本显示，不运行代码。';
          } else if (result.kind === 'zip') {
            stage.replaceChildren(h('div.dup-zip-rows', { tabindex: 0, 'aria-label': '压缩包目录' }, result.entries.length
              ? result.entries.map(entry => h('div', PX.icon('file'), h('span', entry.name), h('span.muted', fmt.bytes(entry.size))))
              : '目录中没有文件。'));
            status.textContent = `共 ${fmt.count(result.count)} 个文件 · 已列出 ${result.entries.length} 个 · 未解压`;
          } else throw new Error('这份文件无法预览。');
        } catch (e) {
          if (active()) {
            status.textContent = '本次未显示文件内容。';
            placeholder(e.message || '无法读取文件。', h('button.btn.small', { type: 'button', onclick: () => display(true) }, '重试这组'));
          }
        } finally {
          if (active()) {
            stage.setAttribute('aria-busy', 'false');
            prepareAdjacent(active);
          }
        }
      });
      // A key held down skips intermediate files. A deliberate first click starts immediately.
      if (explicit) fetchCurrent();
      else detailTimer = setTimeout(fetchCurrent, 65);
    }
    display(true);
  }

  function release(row) {
    const badge = row.querySelector('.dup-badge');
    if (badge) {
      waiting.delete(badge);
      observer?.unobserve(badge);
      if (badge._previewTask) badge._previewTask.visible = false;
      delete badge._previewTask;
    }
  }

  PX.dupPreviews = { reset, filter, describe, page, release };
})();
