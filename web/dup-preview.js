/* Compact, local-only previews. The bridge accepts scan and group identities, never a path. */
(function () {
  'use strict';
  const { h, fmt } = PX;
  const MB = 1024 * 1024;
  const types = {
    image: ['图片', 'photo', 'jpg jpeg jfif png gif bmp webp heic heif avif svg tif tiff psd raw dng'],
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
  function describe(g) {
    // A group can contain renamed copies. Describe just the one visible source we can actually inspect.
    const at = g.files.findIndex(f => !f.account && !f.blocked);
    const index = Math.max(0, at);
    const file = g.files[index], ext = extOf(file.path);
    const kind = byExt.get(ext) || 'other';
    const [label, icon] = types[kind];
    const readable = at >= 0 && g.size > 0 && g.size <= 24 * MB && (
      kind === 'text' || ext === 'zip' || ['jpg', 'jpeg', 'jfif', 'png', 'gif', 'bmp', 'webp'].includes(ext));
    const action = readable ? (kind === 'text' ? '读摘录' : ext === 'zip' ? '看目录' : '看图片') : '看详情';
    return { index, file, ext, label, icon, kind, readable, action };
  }

  function filter(groups, selected, onChange) {
    const counts = new Map();
    const filtered = [];
    for (const g of groups) {
      const type = byExt.get(extOf((g.files.find(f => !f.account && !f.blocked) || g.files[0]).path)) || 'other';
      counts.set(type, (counts.get(type) || 0) + 1);
      if (!selected || type === selected) filtered.push(g);
    }
    const select = h('select.dup-type-filter', { 'aria-label': '按文件类型筛选', onchange: e => onChange(e.target.value) },
      h('option', { value: '', selected: !selected }, '全部类型 · ' + fmt.count(groups.length)),
      Object.entries(types).filter(([kind]) => counts.has(kind) || selected === kind).map(([kind, [label]]) =>
        h('option', { value: kind, selected: selected === kind }, label + ' · ' + fmt.count(counts.get(kind) || 0))));
    return { select, filtered };
  }

  // At most one thumbnail decode and one expanded preview can be outstanding.
  // The cache lives only on this page. No image data enters state, job history or AI requests.
  const cache = new Map(), waiting = new Map();
  let bytes = 0, epoch = 0, currentScan = '', observer, running = false, timer = 0;
  let detailInFlight = false, nextDetail, opened, scrollRoot, idleAfter = 0;
  function onScroll() { idleAfter = performance.now() + 100; }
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
    if (clear) { currentScan = ''; cache.clear(); bytes = 0; opened?.close(); }
  }

  function remember(key, result) {
    const prior = cache.get(key);
    if (prior) { cache.delete(key); bytes -= prior.data.length; }
    cache.set(key, result);
    bytes += result.data.length;
    while (bytes > 2 * MB || cache.size > 24) {
      const first = cache.keys().next().value;
      bytes -= cache.get(first).data.length;
      cache.delete(first);
    }
  }
  const picture = r => r?.kind === 'image' && typeof r.data === 'string' && /^data:image\/(?:png|jpeg);base64,/.test(r.data);
  const params = (scan, g, info, detail) => ({
    scan_id: scan, group_id: g.id, content_id: g.content_id, index: info.index, detail,
  });

  function showThumb(button, result) {
    if (!picture(result)) return;
    button.classList.add('has-photo');
    button.replaceChildren(h('img', { src: result.data, alt: '', decoding: 'async', draggable: 'false' }),
      h('span.dup-enlarge', PX.icon('search')));
    button.title = '查看大图 · ' + result.width + ' × ' + result.height + ' · 只在本机预览';
  }
  async function drain() {
    timer = 0;
    if (running || detailInFlight || opened) return;
    const delay = idleAfter - performance.now();
    if (delay > 0) { schedule(Math.ceil(delay)); return; }
    running = true;
    try {
      for (const [button, task] of waiting) {
        waiting.delete(button);
        if (!button.isConnected || task.epoch !== epoch || !task.visible) continue;
        const known = cache.get(task.key);
        if (known) { remember(task.key, known); showThumb(button, known); continue; }
        try {
          const r = await PX.api.call('dup_preview', task.params);
          if (task.epoch !== epoch || !button.isConnected) continue;
          if (picture(r)) { remember(task.key, r); if (task.visible) showThumb(button, r); }
        } catch {
          task.failed = true;
          if (button.isConnected) button.title = '缩略图暂不可用，点开查看详情';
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
    if (!window.IntersectionObserver) return;
    if (!observer) {
      const active = epoch;
      scrollRoot = document.getElementById('main');
      scrollRoot.addEventListener('scroll', onScroll, { passive: true });
      observer = new IntersectionObserver(entries => {
        if (active !== epoch) return;
        for (const entry of entries) {
          const target = entry.target;
          const item = target._previewTask;
          item.visible = entry.isIntersecting && target.isConnected;
          if (!item.visible) {
            waiting.delete(target);
            if (target.classList.contains('has-photo')) {
              target.classList.remove('has-photo');
              target.replaceChildren(PX.icon(item.icon), h('span', '看图片'));
            }
          } else if (!item.failed && !target.classList.contains('has-photo')) {
            const hit = cache.get(item.key);
            if (hit) { remember(item.key, hit); showThumb(target, hit); }
            else waiting.set(target, item);
          }
        }
        // Let fast scrolling settle. Offscreen rows are removed before any disk access.
        if (waiting.size) schedule(110);
      }, { root: scrollRoot, rootMargin: '72px 0px' });
    }
    button._previewTask = task;
    observer.observe(button);
  }
  function page(scan, groups, enabled) {
    if (scan !== currentScan || !enabled) reset(true);
    currentScan = scan;
    return function badge(g) {
      const info = describe(g);
      const key = JSON.stringify([scan, g.id, g.content_id, info.index, info.file.path]);
      const label = info.action + ' · ' + nameOf(info.file.path);
      const button = h('button.dup-badge.' + info.kind, { type: 'button', title: label + ' · 仅在本机显示',
        'aria-label': label, 'aria-haspopup': 'dialog', onclick: () => viewer(scan, groups, g, enabled) },
      PX.icon(info.icon), h('span', info.readable ? info.action : info.ext.slice(0, 6).toUpperCase() || '详情'));
      if (enabled && scan && g.content_id && info.readable && info.kind === 'image' && g.size <= 8 * MB) {
        observe(button, { key, epoch, icon: info.icon, params: params(scan, g, info, false) });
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

  function viewer(scan, groups, first, enabled) {
    let at = groups.indexOf(first), seq = 0, closed = false;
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
      actions: [{ spacer: true, node: h('span.small.muted.dup-view-safe', PX.icon('shield'), '仅在本机显示，不发送给 AI') },
        { label: '关闭', kind: 'primary' }],
      onClose: () => {
        closed = true;
        seq++;
        nextDetail = opened = null;
        stage.replaceChildren();
        if (waiting.size) schedule(100);
      } });
    opened = modal;
    modal.box.classList.add('dup-view-modal');
    modal.box.addEventListener('keydown', e => {
      if (e.isComposing || e.altKey || e.shiftKey || e.metaKey || e.ctrlKey
          || e.target.closest('pre, .dup-zip-rows') || !['ArrowLeft', 'ArrowRight'].includes(e.key)) return;
      e.preventDefault();
      move(e.key === 'ArrowRight' ? 1 : -1);
    });
    function move(delta) {
      if (at + delta < 0 || at + delta >= groups.length) return;
      at += delta;
      display(false);
    }
    function display(explicit) {
      const serial = ++seq;
      const g = groups[at], info = describe(g);
      const name = nameOf(info.file.path);
      const active = () => !closed && currentScan === scan && seq === serial && stage.isConnected;
      prev.disabled = at === 0;
      next.disabled = at === groups.length - 1;
      if (document.activeElement === prev && prev.disabled) next.focus();
      else if (document.activeElement === next && next.disabled) prev.focus();
      position.textContent = `本页 ${at + 1} / ${groups.length}`;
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
      const placeholder = (note, action) => {
        stage.replaceChildren(h('div.dup-view-note', PX.icon(info.icon), h('b', info.ext.toUpperCase() || info.label),
          h('span', note), action));
      };
      if (!info.readable) {
        const note = info.file.blocked || info.file.account ? '此文件属于其他账户或受保护，不读取内容。'
          : g.size > 24 * MB && ['image', 'text', 'archive'].includes(info.kind)
            ? '文件超过 24 MiB，只显示扫描时记录的信息。' : guidance[info.kind] || guidance.other;
        placeholder(note);
        return;
      }
      if (!explicit && (info.kind !== 'image' || !enabled || g.size > 8 * MB)) {
        placeholder('点下方按钮后才会读取这一份文件。', h('button.btn', { type: 'button', onclick: () => display(true) }, info.action));
        return;
      }
      status.textContent = '正在核对本机文件…';
      stage.replaceChildren(h('div.small.muted', '正在准备预览…'));
      detailTask(async () => {
        if (!active()) return;
        try {
          const result = await PX.api.call('dup_preview', params(scan, g, info, true));
          if (!active()) return;
          if (picture(result)) {
            stage.replaceChildren(h('img', { src: result.data, alt: name, decoding: 'async', draggable: 'false' }));
            status.textContent = `原图 ${result.width} × ${result.height} 像素 · 适应窗口${['gif', 'webp'].includes(info.ext) ? ' · 动图只显示第一帧' : ''}`;
          } else if (result.kind === 'text') {
            stage.replaceChildren(h('pre', { tabindex: 0, 'aria-label': '纯文本摘录' }, result.text));
            status.textContent = result.truncated ? '仅显示开头部分，最多 3,000 个字符。' : '以纯文本显示，不运行代码。';
          } else if (result.kind === 'zip') {
            stage.replaceChildren(h('div.dup-zip-rows', { tabindex: 0, 'aria-label': '压缩包目录' }, result.entries.length
              ? result.entries.map(entry => h('div', PX.icon('file'), h('span', entry.name), h('span.muted', fmt.bytes(entry.size))))
              : '目录中没有文件。'));
            status.textContent = `共 ${fmt.count(result.count)} 个文件 · 已列出 ${result.entries.length} 个 · 未解压`;
          } else throw new Error('这份文件无法预览。');
        } catch (e) {
          if (active()) { status.textContent = '本次未显示文件内容。'; placeholder(e.message || '无法读取文件。'); }
        }
      });
    }
    display(true);
  }

  function release(row) {
    const badge = row.querySelector('.dup-badge');
    if (badge) { waiting.delete(badge); observer?.unobserve(badge); }
  }

  PX.dupPreviews = { reset, filter, describe, page, release };
})();
