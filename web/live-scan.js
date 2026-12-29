// Early evidence is kept outside the plan, cache, file viewer and shared selection.
(() => {
  'use strict';
  const { h, fmt } = PX;
  const config = {
    junk: ['垃圾项目', 'broom', '已发现的项目', '项', '仅列已统计大小的项目，仍需检查占用和保护条件。'],
    space: ['空间占用', 'drive', '较大的文件', '个示例', '展示本地占用较大的文件，可能包含系统和应用需要的文件。'],
    mine: ['我的文件', 'folder', '已查看的文件类型', '个文件', '按类型汇总。归属、用途和整理建议还在核对。'],
    dups: ['重复文件', 'copy', '本轮内容相同的文件', '组', '显示每组一个文件名和其余副本占用。工程用途仍待核对。'],
    apps: ['应用', 'apps', '已有大小的应用', '个应用', '仅供了解应用占用，安装目录可能含有共享文件。'],
  };
  const text = (el, value) => { if (el.textContent !== value) el.textContent = value; };
  let latest = null, jobId = '', kind = '', pinned = '', paused = false, frozen = null, view;
  const slots = 5;

  function make() {
    const heading = h('h3', '阶段预览');
    const total = h('span.preview-tally.num');
    const freeze = h('button.btn.small.quiet', { type: 'button', onclick: () => {
      paused = !paused;
      frozen = paused ? latest : null;
      freeze.setAttribute('aria-pressed', String(paused));
      text(freeze, paused ? '继续刷新' : '暂停刷新');
      text(status, paused ? '仅暂停预览，检查仍在继续' : '只读 · 结果还会变化');
      if (!paused) render();
    }, 'aria-pressed': 'false' }, '暂停刷新');
    const status = h('span.small.muted', '只读 · 结果还会变化');
    const tabs = h('div.preview-tabs', { role: 'group', 'aria-label': '查看不同阶段的预览' });
    const controls = new Map();
    for (const id of ['', ...Object.keys(config)]) {
      const el = h('button', { type: 'button', onclick: () => { pinned = id; render(); } },
        id ? [PX.icon(config[id][1]), config[id][0]] : '跟随检查');
      controls.set(id, el);
      tabs.appendChild(el);
    }
    const explanation = h('div.small.muted.preview-explain');
    const list = h('ul.preview-facts');
    const rows = Array.from({ length: slots }, () => {
      const name = h('span.preview-name'), detail = h('span.preview-count'), bytes = h('b.num');
      const fill = h('i');
      const row = h('li', { hidden: true }, name, detail, h('span.preview-track', { 'aria-hidden': 'true' }, fill), bytes);
      list.appendChild(row);
      return { row, name, detail, bytes, fill };
    });
    const card = h('section.live-preview', { hidden: true, 'aria-label': '阶段预览，仅供查看' },
      h('div.preview-top', h('b', '阶段预览'), status, freeze), tabs,
      h('div.preview-summary', heading, total), list, explanation);
    return { card, heading, total, status, tabs, controls, rows, explanation, freeze };
  }

  function render() {
    if (!view || !view.card.isConnected) return;
    const sections = (frozen || latest)?.sections.filter(s => config[s.kind] && s.rows?.length) || [];
    view.card.hidden = !sections.length;
    if (!sections.length) return;
    const section = sections.find(s => s.kind === pinned) || sections.at(-1);
    const id = section.kind;
    view.tabs.hidden = sections.length < 2;
    for (const [key, el] of view.controls) {
      el.hidden = !!key && !sections.some(s => s.kind === key);
      el.setAttribute('aria-pressed', String(key === pinned));
    }
    const [, , title, unit, note] = config[id];
    const residues = kind === 'app_residues_scan';
    text(view.heading, residues ? '正在核对的应用数据' : title);
    const prefix = id === 'dups' ? '其余副本 ' : id === 'space' ? '合计 ' : '';
    text(view.total, `${fmt.count(section.count)} ${unit} · ${prefix}${fmt.bytes(section.size)}`);
    const largest = Math.max(1, ...section.rows.map(row => row.size));
    view.rows.forEach(({ row, name, detail, bytes, fill }, i) => {
      const data = section.rows[i];
      row.hidden = !data;
      if (!data) return;
      text(name, data.name);
      name.title = data.name;
      text(detail, id === 'dups' ? `${fmt.count(data.count)} 份` : id === 'mine' ? `${fmt.count(data.count)} 个` : '');
      text(bytes, fmt.bytes(data.size));
      fill.style.width = (data.size ? Math.max(1, data.size * 100 / largest) : 0) + '%';
    });
    const action = id === 'apps' || residues ? '' : '检查完成后再勾选。';
    text(view.explanation, (residues ? '仅展示较大的文件，还需核对安装和卸载记录。' : note) + action);
  }

  PX.scanFeed = {
    mount(container) {
      view = make();
      if (paused) {
        text(view.freeze, '继续刷新');
        view.freeze.setAttribute('aria-pressed', 'true');
        text(view.status, '仅暂停预览，检查仍在继续');
      }
      container.appendChild(view.card);
      render();
    },
    track(job) {
      if (job.id !== jobId) {
        jobId = job.id; latest = frozen = null; pinned = ''; paused = false;
      }
      const next = job.progress?.preview;
      if (!next || next.seq <= (latest?.seq || 0)) return;
      kind = job.kind;
      latest = next;
      if (!paused) render();
    },
    finish(id) {
      if (jobId !== id) return;
      if (view) view.card.hidden = true;
      view = latest = frozen = null;
      jobId = pinned = '';
      paused = false;
    },
  };

  // The native bridge and the activity poll can both report the same progress.
  // Keep controls and animated bars mounted through the whole stage.
  // A stage can change without remounting the card or restarting its animation.
  PX.showPlanProgress = (root, p, impact, stopping) => {
    let box = root.querySelector('.plan-progress');
    if (!box) {
      box = root.appendChild(h('section.working.plan-progress',
        h('div.line', h('span.big'), h('span.muted')), PX.progressBar(null),
        h('div.cur'), h('div.junk-wait')));
    }
    const junk = p.stage === 'junk', bin = p.stage === 'recycle';
    const system = junk && PX.componentMaintenance(p.detail);
    const current = junk || bin ? p.freed || 0 : 0;
    const total = bin ? impact.bin : junk && !impact.unmeasured && !system ? impact.direct : 0;
    const label = bin ? '正在移入回收站' : system ? '正在维护 Windows 组件' : junk ? '正在清理'
      : p.stage === 'startup' ? '正在禁用开机启动' : p.stage === 'services' ? '正在调整服务' : '准备处理';
    const summary = bin ? `计划移入 ${fmt.bytes(impact.bin)}，暂不释放空间`
      : junk ? `预计直接释放 ${PX.directEstimate(impact)}` : '只处理已确认的项目';
    PX.workText(box, '.big', label);
    PX.workText(box, '.muted', (current ? `已处理 ${fmt.bytes(current)} · ` : '') + summary);
    PX.workText(box, '.cur', p.detail ? PX.displayPath(p.detail) : '');
    const note = box.querySelector('.junk-wait');
    text(note, stopping ? '已请求停止，正在等待当前操作结束。已完成的操作会保留记录。' : system ? PX.componentWait : '');
    note.hidden = !note.textContent;
    PX.workBar(box.querySelector('.progress'), total && current ? Math.min(.98, current / total) : null);
  };

  PX.workText = (root, selector, value) => {
    const field = root.querySelector(selector);
    if (field) text(field, value);
  };
  PX.workBar = (bar, fraction) => {
    const known = Number.isFinite(fraction);
    bar.classList.toggle('indeterminate', !known);
    if (!known) {
      bar.firstChild.style.width = '';
      bar.removeAttribute('aria-valuenow');
      return;
    }
    const value = Math.round(Math.max(0, Math.min(1, fraction)) * 1000) / 10;
    if (bar.getAttribute('aria-valuenow') === String(value)) return;
    bar.firstChild.style.width = value + '%';
    bar.setAttribute('aria-valuenow', String(value));
  };
})();
