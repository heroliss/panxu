/* Icons are local decoration. Keep identity, consent and AI independent of them. */
(function () {
  'use strict';
  const { h } = PX;
  const roles = {
    '浏览器': ['network', 'blue'], '文档编辑': ['document', 'blue'], '创作与渲染': ['photo', 'purple'],
    '开发工具': ['chip', 'purple'], '即时通信与会议': ['video', 'green'], '同步与下载': ['folder', 'blue'],
    '桌面 AI 工具': ['spark', 'purple'], '媒体与查看器': ['play', 'orange'], '受保护的进程': ['shield', 'gray'], '盘序及界面': ['mark', 'brand'],
  };
  const waiting = new Map(), cache = new Map(), tags = new WeakMap();
  let busy = false, scheduled = false, generation = 0;
  const observer = typeof IntersectionObserver === 'function' && new IntersectionObserver(entries => {
    for (const e of entries) {
      if (!e.isIntersecting) continue;
      observer.unobserve(e.target);
      enqueue(e.target, tags.get(e.target));
    }
  }, { rootMargin: '64px' });

  function icon(node, url) {
    if (!url || !node.isConnected) return;
    const image = h('img', { alt: '', width: 32, height: 32, decoding: 'async' });
    image.onload = () => {
      if (!node.isConnected) return;
      PX.clear(node).appendChild(image);
      node.dataset.tone = 'native';
    };
    // Only allow encoded PNGs from this specific local bridge method.
    if (typeof url === 'string' && url.startsWith('data:image/png;base64,') && url.length < 16000) image.src = url;
  }

  function enqueue(node, token) {
    if (!token) return;
    if (cache.has(token)) { icon(node, cache.get(token)); return; }
    if (!waiting.has(token)) waiting.set(token, new Set());
    waiting.get(token).add(node);
    if (!scheduled && !busy) { scheduled = true; setTimeout(fetchBatch, 45); }
  }

  async function fetchBatch() {
    scheduled = false;
    const batch = new Map();
    for (const [token, nodes] of waiting) {
      waiting.delete(token);
      if ([...nodes].some(n => n.isConnected)) batch.set(token, nodes);
      if (batch.size >= 12) break;
    }
    if (!batch.size) return;
    busy = true;
    const active = generation;
    try {
      const icons = await PX.api.call('resource_icons', { tokens: [...batch.keys()] });
      if (generation !== active) return;
      for (const [token, nodes] of batch) {
        const url = icons[token] || '';
        cache.set(token, url);
        if (cache.size > 160) cache.delete(cache.keys().next().value);
        for (const node of nodes) icon(node, url);
      }
    } catch { /* A missing icon should never interrupt a decision. */ }
    finally {
      busy = false;
      if (waiting.size) { scheduled = true; setTimeout(fetchBatch, 45); }
    }
  }

  PX.processBadge = row => {
    const [glyph, tone] = roles[row.role] || (row.reason === 'panxu' ? ['mark', 'brand']
      : row.protected ? ['shield', 'gray'] : ['apps', 'blue']);
    const node = h('span.process-badge', { 'aria-hidden': 'true', dataset: { tone } }, PX.icon(glyph));
    if (tone !== 'brand' && !PX.state.init.sandbox && row.token) {
      tags.set(node, row.token);
      if (observer) observer.observe(node);
      else enqueue(node, row.token);
    }
    return node;
  };
  PX.processBadge.remove = row => {
    const node = observer && row.querySelector('.process-badge');
    if (node) observer.unobserve(node);
  };
  PX.processBadge.forget = () => {
    generation++;
    if (observer) observer.disconnect();
    waiting.clear(); cache.clear();
  };
})();
