/* Compact, local-only previews. The bridge accepts scan and group identities, never a path. */
(function () {
  'use strict';
  const { h, fmt } = PX;
  const MB = 1024 * 1024;
  const policy = /* build:preview-policy */ {};
  const formats = new Map(Object.entries(policy.types));
  const types = {
    image: ['图片', 'svg psd raw dng cr2 cr3 nef arw raf orf'],
    video: ['视频', 'mov mp4 m4v mkv webm avi flv wmv mts m2ts mpg mpeg 3gp'],
    audio: ['音频', 'wav mp3 wma flac ogg opus m4a aac mid midi aiff ape'],
    text: ['文本与代码', ''],
    document: ['文档', 'pdf doc xls ppt rtf epub odt odp ods pages key numbers'],
    archive: ['压缩包', '7z rar gz tgz tar bz2 xz cab iso zst'],
    program: ['程序与安装包', 'exe dll msi msp sys appx msix apk dmg lnk'],
    other: ['其他', ''],
  };
  const byExt = new Map();
  for (const [type, [, list]] of Object.entries(types)) {
    for (const ext of list.split(' ')) if (ext) byExt.set(ext, type);
  }
  const category = { office: 'document', listing: 'archive', text: 'text', image: 'image' };
  const nameOf = path => path.split(/[\\/]/).pop();
  const extOf = path => /\.([a-z0-9]{1,12})$/i.exec(path)?.[1].toLowerCase() || '';
  const privateName = new RegExp(policy.privateName, 'i');
  const actions = { image: '看图片', listing: '看目录', wave: '看波形', pdf: '看首页', media: '看信息', source: '看源码' };
  function describe(g) {
    // Choose a displayable file before a renamed or oversized copy. Prefer an actual image.
    let fallback, best, limited;
    for (let i = 0; i < g.files.length; i++) {
      const file = g.files[i];
      if (file.account || file.blocked || privateName.test(nameOf(file.path))) continue;
      fallback ??= i;
      const format = formats.get(extOf(file.path));
      if (!format) continue;
      if (g.size > format[1] * MB) { limited ??= i; continue; }
      if (format[0] === 'image') { best = i; break; }
      best ??= i;
    }
    const index = best ?? limited ?? fallback ?? 0;
    const file = g.files[index], ext = extOf(file.path);
    const [format, limit] = formats.get(ext) || [];
    const kind = byExt.get(ext) || category[format] || 'other';
    const [label] = types[kind];
    const tooLarge = best == null && limited != null;
    const readable = best != null && g.size > 0;
    const action = !readable ? '看详情' : actions[format] || (['xlsx', 'xltx'].includes(ext) ? '看表名' : '读摘录');
    return { index, file, ext, label, kind, format, readable, action, limit, tooLarge, protected: fallback == null };
  }

  const fileLabels = { program: '应用程序', document: '文档', image: '图片', archive: '压缩包', text: '文本', other: '文件' };
  const specific = { dll: '程序组件', sys: '系统组件', msi: '安装包', msp: '安装包', dmg: '磁盘映像', lnk: '快捷方式',
    iso: '磁盘映像', psd: '设计稿', raw: '原始照片', epub: '电子书', svg: '矢量图',
    prefab: '预制体', unity: '场景', blend: '三维工程', fbx: '三维模型', obj: '三维模型', glb: '三维模型',
    woff: '字体', woff2: '字体', otf: '字体', ttf: '字体', ttc: '字体',
    sqlite: '数据库', sqlite3: '数据库', db: '数据库', mdb: '数据库', accdb: '数据库' };
  function fileLabel(info) {
    return Object.hasOwn(specific, info.ext) ? specific[info.ext] : fileLabels[info.kind] || info.label;
  }
  const covers = { program: 'coverApp', archive: 'coverZip', document: 'coverDoc', text: 'coverText',
    audio: 'coverAudio', video: 'coverFilm', image: 'coverPhoto', other: 'coverDoc' };
  function artwork(info) {
    const label = fileLabel(info);
    const icon = label === '字体' ? 'coverFont' : label === '数据库' ? 'coverDatabase' :
      ['预制体', '三维工程', '三维模型', '场景'].includes(label) ? 'coverModel' : covers[info.kind];
    return h('span.dup-file-art.' + info.kind, { 'aria-hidden': 'true' },
      PX.icon(icon), info.protected ? h('i', PX.icon('lock')) : null);
  }
  function fileTile(button, info, reason = '') {
    const type = fileLabel(info);
    const caption = reason || (info.protected ? '仅信息' : info.readable ? info.action : type);
    const ext = info.ext && info.ext.length <= 7 ? info.ext.toUpperCase() : type;
    button.replaceChildren(artwork(info), h('span.dup-file-copy', h('b', ext),
      h('span', ext === caption ? '看详情' : caption)), h('span.dup-peek', PX.icon('chev')));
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
  const activeReads = new Set();
  let epoch = 0, currentScan = '', observer, timer = 0;
  let nextDetail, opened, scrollRoot, idleAfter = 0;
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

  function media(result, small) {
    const cover = typeof result.data === 'string' && /^data:image\/(png|jpeg);base64,/.test(result.data);
    const video = result.label.includes('影片');
    return h('span.dup-media-card' + (cover ? '.with-cover' : ''), cover ?
      h('img', { src: result.data, alt: '内嵌封面', decoding: 'async', draggable: 'false' }) : PX.icon(video ? 'video' : 'audio'),
    h('span.dup-media-copy', h('b', result.title || result.label), h('span', small && cover ? result.label.split(' ')[0] :
      result.text || (result.title ? result.label : ''))));
  }

  function showThumb(button, result) {
    if (picture(result)) {
      button.classList.add('has-photo');
      button.replaceChildren(h('img', { src: result.data, alt: '', decoding: 'async', draggable: 'false' }),
        ...(result.pages ? [h('span.dup-page-count', 'PDF · ' + fmt.count(result.pages) + ' 页')] : []),
        h('span.dup-enlarge', PX.icon('search')));
      button.title = (result.pages ? '查看 PDF 首页 · 共 ' + fmt.count(result.pages) + ' 页' :
        '查看大图 · ' + result.width + ' × ' + result.height) + ' · 仅在本机显示';
    } else if (result?.kind === 'media') {
      button.classList.add('has-excerpt');
      button.replaceChildren(media(result, true));
    } else if (result?.kind === 'wave') {
      button.classList.add('has-excerpt');
      button.replaceChildren(wave(result));
    } else if (result?.kind === 'text' || result?.kind === 'zip') {
      const zip = result.kind === 'zip';
      const excerpt = zip ? result.entries.map(entry => entry.name).join(' · ') : result.text;
      button.classList.add('has-excerpt');
      button.replaceChildren(h('span.dup-excerpt-type', zip ? button._previewTask.info.ext.toUpperCase() + ' · ' + fmt.count(result.count) + ' 个文件' : result.label || '文本摘录'),
        h('span.dup-excerpt', { dir: 'auto' }, excerpt.trim().replace(/\s+/g, ' ') || '内容为空'));
    } else {
      throw new Error('无可用预览');
    }
  }

  function failedPreview(button, task, error) {
    // Only use known client labels. A native codec's message can include a private path.
    const message = String(error?.message || '');
    const reason = /已变化|重新(?:扫描|查重)/.test(message) ? '需复查'
      : /受保护|已排除|不在本地/.test(message) ? '仅信息'
        : /加密/.test(message) ? '已加密' : '看详情';
    fileTile(button, task.info, reason);
    const detail = reason === '需复查' ? '文件可能已变化，请重新查重' :
      reason === '已加密' ? '文件已加密' : /像素过多/.test(message) ? '图片像素超出解码预算' :
        /解码器/.test(message) ? '图片损坏或本机缺少解码器' : '未载入预览，可点开查看原因';
    button.title = detail + ' · ' + nameOf(task.info.file.path);
    button.setAttribute('aria-label', button.title);
  }

  // Two native read slots. Keep a single PDF renderer, and let a photo pass a slow PDF.
  // Never reset activeReads on navigation: old requests still occupy their slots until settled.
  function startRead(kind, run) {
    activeReads.add(kind);
    run().finally(() => {
      activeReads.delete(kind);
      resume();
    });
  }
  function resume() {
    if (nextDetail) {
      const { kind, run } = nextDetail;
      if (activeReads.size >= 2 || activeReads.has(kind)) return;
      nextDetail = null;
      startRead(kind, run);
    } else if (waiting.size) schedule(16);
  }
  function canLoadThumb() {
    return !opened && !nextDetail && !activeReads.has('thumb') && !activeReads.has('detail') && !document.hidden;
  }
  function drain() {
    timer = 0;
    if (!canLoadThumb()) return;
    const delay = idleAfter - performance.now();
    if (delay > 0) { schedule(Math.ceil(delay)); return; }
    const priority = item => item.info.format === 'pdf' ? 2 : item.info.format === 'image' ? 0 : 1;
    const queue = [...waiting].sort((a, b) => priority(a[1]) - priority(b[1]));
    for (const [button, task] of queue) {
      const kind = task.info.format === 'pdf' ? 'pdf' : 'thumb';
      if (activeReads.has(kind)) return; // PDFs are last. The active renderer will wake this queue.
      waiting.delete(button);
      if (!button.isConnected || task.epoch !== epoch || !task.visible) continue;
      startRead(kind, async () => {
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
      });
      return;
    }
  }
  function schedule(delay) {
    if (!timer && canLoadThumb()) timer = setTimeout(drain, delay);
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
              fileTile(target, item.info);
              target.title = item.title;
            }
          } else if (!item.failed && !item.loading && !shown) waiting.set(target, item);
        }
        if (waiting.size) schedule(80);
      };
      observer = new IntersectionObserver(changed, { root: scrollRoot, rootMargin: '96px 0px' });
    }
    button._previewTask = task;
    observer.observe(button);
  }
  const automatic = (mode, format) => mode === 'rich' || (mode === 'images' && format === 'image');

  function page(scan, groups, mode, locate, headlineFor = g => g.files[0]) {
    if (scan !== currentScan) reset(true);
    currentScan = scan;
    return function badge(g) {
      const info = describe(g);
      const note = info.protected ? '受保护，仅显示信息' : info.tooLarge ? '超过 ' + info.limit + ' MiB，仅显示信息' : '';
      const label = [info.action, nameOf(headlineFor(g).path), note].filter(Boolean).join(' · ');
      const title = label + ' · 仅在本机显示';
      const button = h('button.dup-badge.' + info.kind, { type: 'button', title,
        'aria-label': label, 'aria-haspopup': 'dialog', onclick: () => viewer(scan, groups, g, mode, locate, headlineFor) });
      fileTile(button, info);
      if (scan && g.content_id && info.readable && automatic(mode, info.format) && window.IntersectionObserver) {
        button.classList.add('auto-preview');
        observe(button, { epoch, title, info, params: params(scan, g, info, false) });
      }
      return button;
    };
  }

  function detailTask(run, pdf = false) {
    nextDetail = { kind: pdf ? 'pdf' : 'detail', run };
    resume();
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

  // Display the full-file digest the scanner actually compared. The edge sample for
  // larger files is only a filter and must never appear as evidence of equality.
  function proof(group) {
    const { size, files, content_id: digest } = group;
    const { smallLimit, smallBits, largeBits } = policy.fingerprint;
    const small = size <= smallLimit;
    const bits = small ? smallBits : largeBits;
    if (!Number.isSafeInteger(size) || size <= 0 || !files || files.length < 2
        || typeof digest !== 'string' || digest.length !== bits / 4 || !/^[a-f0-9]+$/.test(digest)) {
      return h('div.dup-proof-missing.small.muted', '本组没有可展示的完整指纹，请重新查重后核对。');
    }
    const summary = `${fmt.count(files.length)} 份大小相同，完整内容指纹一致`;
    const line = h('div.dup-proof-summary',
      h('b', PX.icon('check'), summary), h('span', `每份 ${fmt.count(size)} 字节`));
    const bytes = small ? '这组文件较小，初次计算就覆盖了整个文件。'
      : '先按大小和文件首尾筛选，再比较完整文件的指纹。仅首尾相同不会列为重复。';
    const detail = h('div.dup-proof-note', { hidden: true },
      bytes + ' 文件名、位置和日期可以不同。这里显示扫描时的结果，文件版本未变时可复用本机指纹。'
        + '移到回收站前会重新读取整组文件，包括保留的副本。');
    const toggle = h('button.btn.small.quiet.dup-proof-more', { type: 'button', 'aria-expanded': 'false',
      onclick() {
        detail.hidden = !detail.hidden;
        toggle.setAttribute('aria-expanded', String(!detail.hidden));
      } }, PX.icon('chev'), '如何判重');
    return h('section.dup-proof', { 'aria-label': '扫描时的判重依据' }, line,
      h('div.dup-proof-digest', h('span', 'BLAKE2b-' + bits), h('code', { dir: 'ltr' }, digest),
        h('button.btn.small.quiet', { type: 'button', title: '复制完整的十六进制指纹',
          onclick: () => PX.copyText(digest, '已复制完整内容指纹') }, PX.icon('copy'), '复制指纹')), toggle, detail);
  }

  function sourceNotes(refs) {
    if (!refs) return null;
    const gap = !refs.complete && PX.referenceGaps(refs);
    if (!refs.count && !gap) return null;
    const sources = (refs.found || []).slice(0, 5);
    return h('div.dup-copy-ref.small',
      refs.count && sources.length ? h('details', { open: sources.length === 1 },
        h('summary', `${fmt.count(refs.count)} 个文件含引用线索`),
        sources.map((path, i) => h('div.dup-ref-path', h('b', PX.refKind(refs, i)), h('bdi', path))),
        refs.count > sources.length ? h('span.muted', `仅列出 ${sources.length} 个来源`) : null)
        : refs.count ? h('span', '已发现引用线索，建议保留。') : null,
      gap ? h('div.muted', gap + '，请先保留。') : null);
  }

  function viewer(scan, groups, first, mode, locate, headlineFor) {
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
      if (!candidate?.content_id || candidate.size > policy.prefetch) return;
      const info = describe(candidate);
      if (!info.readable || info.format === 'pdf' || !automatic(mode, info.format)) return;
      warmTimer = setTimeout(() => {
        if (!active() || document.hidden || activeReads.size || nextDetail) return;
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
    const evidence = h('div.dup-proof-slot');
    const status = h('div.small.muted.dup-view-status', { role: 'status' });
    let photo = null, drag = null, pageWidth = false;
    const zoom = h('button.btn.quiet.small.dup-zoom', { type: 'button', hidden: true, disabled: true,
      title: '也可以点图片放大，放大后可拖动或滚动', onclick: () => toggleZoom() });
    function zoomLabel(expanded) {
      zoom.setAttribute('aria-pressed', String(expanded));
      zoom.replaceChildren(PX.icon('search'), expanded ? '适应窗口' : pageWidth ? '按页宽查看' : '放大预览');
    }
    function toggleZoom(event) {
      if (!photo?.naturalWidth) return;
      const expanded = stage.classList.contains('magnified');
      if (expanded) {
        stage.classList.remove('magnified');
        photo.style.width = '';
        stage.scrollLeft = stage.scrollTop = 0;
      } else {
        const w = photo.naturalWidth, h = photo.naturalHeight;
        const fit = Math.min(stage.clientWidth / w, stage.clientHeight / h);
        const scale = Math.max(1, fit * 2);
        // Fit portrait pages to the available width including the scrollbar. Clicking still zooms around a point.
        if (pageWidth && !event) {
          stage.classList.add('magnified');
          photo.style.width = '100%';
          stage.scrollLeft = stage.scrollTop = 0;
          zoomLabel(true);
          return;
        }
        const point = (offset, viewport, pixels) => Math.max(0, Math.min(1, .5 + (offset - viewport / 2) / (pixels * fit)));
        const x = event ? point(event.offsetX, stage.clientWidth, w) : .5;
        const y = event ? point(event.offsetY, stage.clientHeight, h) : (h > w ? 0 : .5);
        stage.classList.add('magnified');
        photo.style.width = Math.round(w * scale) + 'px';
        stage.scrollLeft = x * w * scale - stage.clientWidth / 2;
        stage.scrollTop = y * h * scale - stage.clientHeight / 2;
      }
      zoomLabel(!expanded);
    }
    function displayPicture(result, name) {
      pageWidth = !!result.pages && result.height * stage.clientWidth > result.width * stage.clientHeight;
      photo = h('img', { src: result.data, alt: name, decoding: 'async', draggable: 'false',
        onpointerdown: e => {
          drag = null;
          if (e.pointerType !== 'mouse' || e.button || !stage.classList.contains('magnified')) return;
          drag = { id: e.pointerId, x: e.clientX, y: e.clientY, left: stage.scrollLeft, top: stage.scrollTop };
          photo.setPointerCapture(e.pointerId);
        },
        onpointermove: e => {
          if (!drag || drag.id !== e.pointerId || !(e.buttons & 1)) return;
          const dx = e.clientX - drag.x, dy = e.clientY - drag.y;
          if (!drag.moved && Math.abs(dx) + Math.abs(dy) < 4) return;
          drag.moved = true;
          stage.scrollLeft = drag.left - dx;
          stage.scrollTop = drag.top - dy;
        },
        onpointercancel: () => { drag = null; },
        onclick: e => { if (!drag?.moved) toggleZoom(e); drag = null; } });
      stage.replaceChildren(photo);
      zoomLabel(false);
      zoom.disabled = zoom.hidden = false;
    }
    const body = h('div.dup-view', h('div.dup-view-top', heading, h('div.dup-view-nav', prev, position, next), evidence),
      h('div.dup-view-grid', stage, side), h('div.dup-view-bottom', status));
    const modal = PX.modal({ title: '本机预览', body, wide: true,
      actions: [{ spacer: true, node: h('div.dup-view-tools',
        h('span.small.muted.dup-view-safe', PX.icon('shield'), '仅在本机 · 不发送给 AI'), zoom) },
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
      const name = nameOf(info.file.path), headline = headlineFor(g), title = nameOf(headline.path);
      const active = () => !closed && currentScan === scan && seq === serial && stage.isConnected;
      prev.disabled = at === 0;
      next.disabled = at === groups.length - 1;
      if (document.activeElement === prev && prev.disabled) next.focus();
      else if (document.activeElement === next && next.disabled) prev.focus();
      position.textContent = `${fmt.count(at + 1)} / ${fmt.count(groups.length)} 组`;
      const source = info.readable && name !== title ? ' · 预览取自 ' + name : '';
      heading.replaceChildren(h('b', { title }, title), h('span.small.muted', { title: source ? name : '' },
        `${info.label} · ${g.files.length} 份 · 每份 ${fmt.bytes(g.size)}${source}`));
      if (document.activeElement === zoom || stage.contains(document.activeElement) || side.contains(document.activeElement)
          || evidence.contains(document.activeElement)) modal.box.focus({ preventScroll: true });
      if (evidence.group !== g) {
        evidence.replaceChildren(proof(g));
        evidence.group = g;
      }
      zoom.disabled = zoom.hidden = true;
      photo = drag = null;
      stage.classList.remove('magnified');
      stage.replaceChildren();
      stage.scrollLeft = stage.scrollTop = 0;
      side.replaceChildren(h('b', '副本位置'), h('p.small.muted', '同一内容可能有不同用途，请先核对位置。'));
      side.scrollTop = side.scrollLeft = 0;
      // Keep both the matched copy and the real preview source in view, even in a group of thousands.
      const front = headline === info.file ? [headline] : [headline, info.file];
      let offset = 0, cursor = 0;
      function paths() {
        const count = Math.min(offset + 10, g.files.length);
        for (; offset < count; offset++) {
          let file = front[offset];
          if (!file) {
            while (front.includes(g.files[cursor])) cursor++;
            file = g.files[cursor++];
          }
          const refs = PX.dupReferences?.latest?.(file) || file.refs;
          side.appendChild(h('div.dup-view-copy',
            h('div.dup-copy-head', h('span.small', file === info.file && info.readable ? '预览来源'
              : file === headline && source ? '当前文件' : '副本 ' + (offset + 1)),
              h('span.grow'), PX.copyPathButton(file.path), PX.revealButton(file.path)),
            h('div.dup-copy-path', PX.displayPath(file.path).split(/([\\/])/).map((part, i) => i % 2 ? [part, h('wbr')] : part)), h('span.small.muted', '修改于 ' + fmt.date(file.mtime)),
            sourceNotes(refs)));
        }
        if (offset < g.files.length) side.appendChild(h('button.btn.small', { type: 'button',
          onclick: e => { e.currentTarget.remove(); paths(); } }, '再看 ' + Math.min(10, g.files.length - offset) + ' 份'));
      }
      paths();
      status.textContent = '';
      stage.setAttribute('aria-busy', 'false');
      const placeholder = (note, action) => {
        stage.replaceChildren(h('div.dup-view-note', artwork(info),
          h('b', [fileLabel(info), info.ext.toUpperCase()].filter(Boolean).join(' · ')), h('span', note), action));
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
      const pdf = info.format === 'pdf';
      stage.replaceChildren(h('div.small.muted', pdf ? '正在生成 PDF 首页，可以继续翻组。' : '正在准备预览…'));
      const fetchCurrent = () => detailTask(async () => {
        if (!active()) return;
        try {
          const result = await PX.api.call('dup_preview', params(scan, g, info, true));
          if (!active()) return;
          if (picture(result)) {
            displayPicture(result, name);
            status.textContent = result.pages ? `PDF 首页 · 共 ${fmt.count(result.pages)} 页` :
              `原图 ${result.width} × ${result.height} 像素${['gif', 'webp', 'apng'].includes(info.ext) ? ' · 动图只显示第一帧' : ''}`;
          } else if (result.kind === 'media') {
            stage.replaceChildren(media(result, false));
            status.textContent = result.label + (result.data ? ' · 内嵌封面' : '') + ' · 仅显示文件信息，未播放';
          } else if (result.kind === 'wave') {
            stage.replaceChildren(wave(result));
            status.textContent = `${result.rate / 1000} kHz · ${result.bits} 位 · ${result.channels === 1 ? '单声道' : '立体声'} · 采样波形，未播放音频`;
          } else if (result.kind === 'text') {
            stage.replaceChildren(h('pre', { tabindex: 0, 'aria-label': '纯文本摘录' }, result.text));
            status.textContent = info.format === 'source' ? '只显示 SVG 源码，不加载外部资源或运行脚本。'
              : result.label ? result.label + ' · 仅供辨认，不含格式或嵌入内容。'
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
      }, pdf);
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

  PX.dupPreviews = { reset, filter, describe, page, release, proof };
})();
