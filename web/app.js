(() => {
  'use strict';

  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

  const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const pad = (n) => String(n).padStart(2, '0');
  const fmtBytes = (n) => {
    n = Number(n) || 0;
    if (n < 1024) return `${n} B`;
    if (n < 1024 ** 2) return `${(n / 1024).toFixed(1)} KB`;
    if (n < 1024 ** 3) return `${(n / 1024 ** 2).toFixed(1)} MB`;
    return `${(n / 1024 ** 3).toFixed(2)} GB`;
  };
  const fmtNum = (n) => (Number(n) || 0).toLocaleString('en-US');
  const fmtTime = (iso) => {
    if (!iso) return '—';
    const d = new Date(iso);
    if (isNaN(d.getTime())) return String(iso).slice(0, 16);
    return `${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
  };
  const fmtFull = (iso) => {
    if (!iso) return '—';
    const d = new Date(iso);
    if (isNaN(d.getTime())) return String(iso).slice(0, 19).replace('T', ' ');
    return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
  };

  async function api(path, opts = {}) {
    const init = { headers: { 'Content-Type': 'application/json' }, ...opts };
    if (init.body && typeof init.body !== 'string') init.body = JSON.stringify(init.body);
    const res = await fetch(path, init);
    let data = null;
    try { data = await res.json(); } catch (e) { /* ignore */ }
    if (!res.ok) {
      let msg = data && (data.detail || data.error);
      if (msg && typeof msg !== 'string') msg = JSON.stringify(msg);
      throw new Error(msg || `请求失败 (${res.status})`);
    }
    return data;
  }

  const state = {
    view: 'computer', params: {}, overview: null,
    sites: [], sitesDefaultCount: 3, selectedSites: new Set(), runCount: null,
    tasks: [], activeTaskId: null,
    hotSources: [], schedules: [],
    categories: null, generated: null,
    library: null, topic: null,
    settings: null, engines: null,
    modalSchedule: null, modalTargetIds: [],
  };

  const NAV = [
    { view: 'computer', label: '我的电脑', icon: '<rect x="3" y="4" width="18" height="12" rx="2"/><path d="M8 20h8M12 16v4"/>' },
    { view: 'sites', label: '站点采集', icon: '<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3a14 14 0 0 1 0 18M12 3a14 14 0 0 0 0 18"/>' },
    { view: 'tasks', label: '任务中心', icon: '<path d="M8 6h13M8 12h13M8 18h13"/><circle cx="3.5" cy="6" r="1.2"/><circle cx="3.5" cy="12" r="1.2"/><circle cx="3.5" cy="18" r="1.2"/>' },
    { view: 'schedules', label: '热点与定时', icon: '<circle cx="12" cy="13" r="8"/><path d="M12 9v4l2.5 2.5M9 2h6"/>' },
    { view: 'library', label: '内容库', icon: '<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2Z"/>' },
    { view: 'categories', label: '分类标准', icon: '<path d="M20.6 13.4 11 3.8H4v7l9.6 9.6a2 2 0 0 0 2.8 0l4.2-4.2a2 2 0 0 0 0-2.8Z"/><circle cx="7.5" cy="7.5" r="1.2"/>' },
    { view: 'settings', label: '系统设置', icon: '<circle cx="12" cy="12" r="3"/><path d="M12 2v3M12 19v3M4.2 4.2l2.1 2.1M17.7 17.7l2.1 2.1M2 12h3M19 12h3M4.2 19.8l2.1-2.1M17.7 6.3l2.1-2.1"/>' },
  ];

  const VIEW_TITLE = {
    computer: '我的电脑', sites: '站点采集', tasks: '任务中心', schedules: '热点与定时',
    library: '内容库', categories: '分类标准', settings: '系统设置',
  };

  const TASK_STATUS = { queued: '排队中', running: '运行中', done: '已完成', failed: '失败', cancelled: '已停止', interrupted: '被中断' };
  const TASK_TYPE = { sites: '站点采集', hot: '热点采集', translate: '主题翻译' };
  const HOT_KINDS = { auto: '自动识别', weibo: '微博热搜', zhihu: '知乎热榜', baidu: '百度热搜', bilibili: 'B站热门', toutiao: '头条热榜', rss: 'RSS 订阅', json: 'JSON 接口', html: 'HTML 列表' };
  const TR_STATUS = { ok: '翻译完成', partial: '部分翻译', failed: '翻译失败', skipped: '未翻译', translated: '已翻译', copied: '原样复制', passed: '已完成' };
  const TR_BADGE = { ok: 'badge-green', translated: 'badge-green', copied: 'badge-dim', partial: 'badge-orange', failed: 'badge-red', skipped: 'badge-dim' };
  const ALL_RESOURCE_TYPES = ['文本', '图片', 'PDF', 'Word', 'Excel', 'PPT', '字幕', '音频', '视频'];

  /* ------------------------------------------------------------------ */
  /*  routing & boot                                                    */
  /* ------------------------------------------------------------------ */

  function parseHash() {
    const raw = (location.hash || '#/computer').replace(/^#\/?/, '');
    const [viewPart, queryPart] = raw.split('?');
    const view = (viewPart || 'computer').split('/')[0] || 'computer';
    const params = {};
    if (queryPart) new URLSearchParams(queryPart).forEach((v, k) => { params[k] = v; });
    return { view, params };
  }

  function go(view, params = {}) {
    const qs = new URLSearchParams();
    Object.entries(params).forEach(([k, v]) => { if (v !== undefined && v !== null && v !== '') qs.set(k, v); });
    const hash = `#/${view}` + (qs.toString() ? `?${qs}` : '');
    if (location.hash === hash) render();
    else location.hash = hash;
  }

  function initNav() {
    const nav = $('#nav');
    nav.innerHTML = NAV.map((n) => `<button class="nav-item" data-nav="${n.view}" data-action="go" data-view="${n.view}"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">${n.icon}</svg><span>${n.label}</span></button>`).join('');
  }

  function updateChrome(view, params) {
    $$('.nav-item').forEach((b) => b.classList.toggle('active', b.dataset.nav === view));
    const crumb = $('#crumb');
    const sub = {
      sites: '自定义网站 · 名称 · 抓取数量 · 自动翻译',
      tasks: '实时进度 · 日志 · 产出',
      schedules: '热榜源 · 定时计划',
      library: params.date ? `${params.date}${params.topic ? ' / ' + params.topic : ''}` : '按日期归档 · 原版 / 翻译版',
      categories: '自定义分类条件 · 本地关键词自动分类',
      settings: '离线翻译 · 爬虫 · ArchiveBox · 可选大模型',
      computer: '本地热点采集归档工作站',
    }[view] || '';
    crumb.innerHTML = `<span>${VIEW_TITLE[view] || 'HotVault'}</span>${sub ? `<span class="crumb-sub">${esc(sub)}</span>` : ''}`;
  }

  async function render(opts = {}) {
    const { view, params } = parseHash();
    state.view = view;
    state.params = params;
    updateChrome(view, params);
    const container = $('#view');
    if (!opts.silent) {
      container.innerHTML = '<div class="empty">加载中…</div>';
      container.className = 'view view-enter';
    }
    try {
      if (view === 'sites') await renderSites(container, params);
      else if (view === 'tasks') await renderTasks(container, params);
      else if (view === 'schedules') await renderSchedules(container, params);
      else if (view === 'library') await renderLibrary(container, params);
      else if (view === 'categories') await renderCategories(container, params);
      else if (view === 'settings') await renderSettings(container, params);
      else await renderComputer(container, params);
      if (!opts.keepScroll) container.scrollTop = 0;
    } catch (e) {
      console.error(e);
      container.innerHTML = `<div class="empty"><div class="big">页面加载失败</div><div class="small">${esc(e.message)}</div><div class="mt12"><button class="btn" data-action="refresh">重新加载</button></div></div>`;
    }
  }

  /* ------------------------------------------------------------------ */
  /*  overview & chrome                                                 */
  /* ------------------------------------------------------------------ */

  async function loadOverview() {
    state.overview = await api('/api/overview');
    paintEngineChrome();
    return state.overview;
  }

  function paintEngineChrome() {
    const en = state.overview && state.overview.engines;
    if (!en) return;
    const items = [
      { key: 'scrapling', name: 'Scrapling', ok: !!en.scrapling.ok, section: 'scrapling' },
      { key: 'archivebox', name: 'ArchiveBox', ok: !!en.archivebox.ok, section: 'archivebox' },
      { key: 'lingua', name: 'Argos离线翻译', ok: !!en.lingua.ok, section: 'lingua' },
      { key: 'llm', name: '大模型(可选)', ok: !!en.llm.ok, section: 'llm' },
    ];
    const chips = $('#engine-chips');
    if (chips) chips.innerHTML = items.map((i) => `<button class="chip-engine ${i.ok ? 'on' : 'off'}" data-action="go" data-view="settings" data-section="${i.section}" title="${i.ok ? '引擎就绪' : '未就绪 / 未配置'}"><i></i>${i.name}</button>`).join('');
    const mini = $('#sidebar-engines');
    if (mini) mini.innerHTML = items.map((i) => `<span class="engine-dot ${i.ok ? 'on' : 'off'}" data-action="go" data-view="settings" data-section="${i.section}" title="${i.name}">${i.name}</span>`).join('');
  }

  function startClock() {
    const tick = () => {
      const d = new Date();
      const wd = ['日', '一', '二', '三', '四', '五', '六'][d.getDay()];
      $('#clock').textContent = `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} 周${wd} ${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
    };
    tick();
    setInterval(tick, 1000);
  }

  /* ------------------------------------------------------------------ */
  /*  toast & modal                                                     */
  /* ------------------------------------------------------------------ */

  function toast(msg, type = 'info') {
    const w = $('#toast-wrap');
    const d = document.createElement('div');
    d.className = 'toast ' + (type === 'ok' ? 'ok' : type === 'err' ? 'err' : '');
    d.textContent = msg;
    w.appendChild(d);
    setTimeout(() => { d.style.opacity = '0'; d.style.transition = 'opacity .3s'; setTimeout(() => d.remove(), 330); }, 3400);
  }

  function openModal({ title, body, foot = '', wide = false }) {
    $('#modal-title').textContent = title;
    $('#modal-body').innerHTML = body;
    $('#modal-foot').innerHTML = foot;
    $('#modal').classList.toggle('wide', !!wide);
    $('#modal-mask').hidden = false;
  }

  function closeModal() {
    $('#modal-mask').hidden = true;
    if (location.hash.includes('add=1')) history.replaceState(null, '', '#/sites');
  }

  function confirmModal(title, text, okLabel, onOk) {
    window.__confirmCb = onOk;
    openModal({
      title,
      body: `<div style="font-size:13.5px;line-height:1.8">${esc(text)}</div>`,
      foot: `<button class="btn" data-action="close-modal">取消</button><button class="btn btn-danger" data-action="run-confirm">${esc(okLabel)}</button>`,
    });
  }

  /* ------------------------------------------------------------------ */
  /*  common fragments                                                  */
  /* ------------------------------------------------------------------ */

  function statusDot(status) { return `<span class="status-dot ${esc(status)}"></span>`; }

  function kindBadge(kind) {
    const k = kind || '文件';
    const map = { PPT: 'PPT', 压缩包: '压缩', 文件: '文件', 网页: 'HTML', 字幕: '字幕', 图片: '图片', 文本: '文本', 音频: '音频', 视频: '视频' };
    return `<span class="kind-badge k-${esc(k)}">${esc(map[k] || k)}</span>`;
  }

  function trBadge(status, label) {
    const cls = TR_BADGE[status] || 'badge-dim';
    return `<span class="badge ${cls}">${esc(label || TR_STATUS[status] || status || '—')}</span>`;
  }

  function categoryBadge(name) { return `<span class="badge badge-cyan">${esc(name || '其他')}</span>`; }
  function sourceBadge(type) { return type === 'hot' ? '<span class="badge badge-orange">热点</span>' : '<span class="badge badge-violet">站点</span>'; }

  function fileRow(f) {
    return `<div class="file-row">
      ${kindBadge(f.kind)}
      <div class="fname" title="${esc(f.path)}">${esc(f.name)}</div>
      <span class="badge badge-dim">${esc(f.sub || '')}</span>
      <span class="fsize">${fmtBytes(f.size)}</span>
      <button class="btn btn-xs" data-action="preview-file" data-path="${esc(f.path)}">预览</button>
      <a class="btn btn-xs" href="/api/raw?path=${encodeURIComponent(f.path)}&download=1" target="_blank" rel="noopener">下载</a>
      <button class="btn btn-xs btn-ghost" data-action="reveal" data-path="${esc(f.path)}">位置</button>
    </div>`;
  }

  /* ------------------------------------------------------------------ */
  /*  view: 我的电脑                                                    */
  /* ------------------------------------------------------------------ */

  async function renderComputer(container) {
    await loadOverview();
    const ov = state.overview;
    const st = ov.stats, en = ov.engines, cn = ov.counts, abx = ov.archivebox || {}, paths = ov.paths || {};
    const today = st.today;

    const statTile = (num, label, action, extra = '') => `
      <div class="card hoverable stat-tile" data-action="${action.view ? 'go' : action.action}" ${action.view ? `data-view="${action.view}"` : ''} ${action.date !== undefined ? `data-date="${action.date}"` : ''} ${extra}>
        <div class="num">${num}</div><div class="lab">${label}</div><div class="hint">点击查看 ›</div>
      </div>`;

    const drives = [
      {
        name: '内容库 · 抓取归档', sub: `今日新增 ${st.today_files} 个文件 · 累计 ${fmtBytes(st.total_bytes)}`,
        val: fmtBytes(st.total_bytes), bar: Math.min(100, Math.max(6, st.today_files * 4)),
        action: `data-action="go" data-view="library"`,
        icon: '<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2Z" fill="none" stroke="#3fe0ff" stroke-width="2"/>',
      },
      {
        name: '原版 / 翻译版 双目录', sub: '每个热点独立文件夹，原版与翻译版并列存放',
        val: `${st.total_topics} 个主题`, bar: 100, action: `data-action="go" data-view="library" data-date="${esc(today)}"`,
        icon: '<path d="M4 5h7v14H4zM13 5h7v14h-7z" fill="none" stroke="#b7a8ff" stroke-width="2"/>',
      },
      {
        name: `ArchiveBox 归档库 ${abx.version ? 'v' + esc(abx.version) : ''}`, sub: `${abx.topic_snapshots ?? 0} 个主题快照 · ${abx.warc_files ?? 0} 个 WARC 包`,
        val: `${abx.topic_snapshots ?? 0} 快照`, bar: Math.min(100, 10 + (abx.topic_snapshots ?? 0) * 8), section: 'archivebox',
        icon: '<ellipse cx="12" cy="6" rx="8" ry="3" fill="none" stroke="#3fe0ff" stroke-width="2"/><path d="M4 6v6c0 1.7 3.6 3 8 3s8-1.3 8-3V6M4 12v6c0 1.7 3.6 3 8 3s8-1.3 8-3v-6" fill="none" stroke="#3fe0ff" stroke-width="2"/>',
      },
      {
        name: `Argos 离线翻译器 v${esc(en.lingua.version || '—')}`, sub: 'Word · Excel · PPT · PDF · HTML · 字幕 · TXT/MD/CSV/JSON → 简体中文（不调用大模型）',
        val: en.lingua.ok ? '已就绪' : '未就绪', bar: en.lingua.ok ? 100 : 25, section: 'lingua',
        icon: '<path d="M4 5h9M8.5 5v2c0 3-2 5-4.5 6M6 9c1.5 2.5 3.5 4 5.5 4.5M14 19l3.5-9 3.5 9M15.2 16h4.6" fill="none" stroke="#8fe9ff" stroke-width="2" stroke-linecap="round"/>',
      },
    ];

    const quick = [
      { name: '新增采集站点', sub: '自定义网址 · 名称 · 数量', action: 'data-action="quick-add-site"', icon: '＋' },
      { name: '一键抓取全部热点', sub: '启用的热榜源逐条采集', action: 'data-action="run-all-hot"', icon: '⚡' },
      { name: '批量抓取站点', sub: '按数量采集选中站点', action: 'data-action="go" data-view="sites"', icon: '▶' },
      { name: '浏览内容库', sub: '按日期查看原版/翻译版', action: 'data-action="go" data-view="library"', icon: '▤' },
      { name: '分类标准与关键词', sub: '自定义分类 · 可选大模型生成标准', action: 'data-action="go" data-view="categories"', icon: '✦' },
      { name: '引擎与模型设置', sub: '离线翻译 / 爬虫 / 大模型(可选)', action: 'data-action="go" data-view="settings"', icon: '⚙' },
    ];

    const todayHtml = (ov.today_topics || []).length
      ? ov.today_topics.map((t, i) => `
        <div class="list-row" data-action="open-topic" data-date="${esc(t.date || today)}" data-topic="${esc(t.topic)}">
          <span class="list-idx">${pad(i + 1)}</span>
          <div class="list-main">
            <div class="list-title">${esc(t.title || t.topic)}</div>
            <div class="list-sub">${esc(t.source || '—')} · ${fmtTime(t.updated_at || t.crawled_at)} · 原版 ${t.files?.original ?? 0} / 翻译版 ${t.files?.translated ?? 0}</div>
          </div>
          ${categoryBadge(t.category)}
        </div>`).join('')
      : `<div class="empty"><div class="big">今天还没有采集内容</div><div class="small mb12">先到「站点采集」或「热点与定时」发起一次任务</div><button class="btn btn-primary btn-sm" data-action="go" data-view="sites">去站点采集</button> <button class="btn btn-sm" data-action="run-all-hot">立即抓取全部热点</button></div>`;

    const tasksHtml = (ov.recent_tasks || []).length
      ? ov.recent_tasks.map((t) => `
        <div class="list-row" data-action="open-task" data-id="${esc(t.id)}">
          ${statusDot(t.status)}
          <div class="list-main">
            <div class="list-title">${esc(t.title)}</div>
            <div class="list-sub">${esc(TASK_STATUS[t.status] || t.status)} · ${esc(t.stage || '')} · ${fmtTime(t.created_at)}</div>
          </div>
          <span class="badge ${t.status === 'done' ? 'badge-green' : t.status === 'failed' ? 'badge-red' : t.status === 'running' ? 'badge-cyan' : 'badge-dim'}">${t.progress ?? 0}%</span>
        </div>`).join('')
      : `<div class="empty"><div class="big">暂无任务记录</div><div class="small">抓取任务会在这里实时显示进度</div></div>`;

    container.innerHTML = `
      <div class="hero">
        <div>
          <h1>我的电脑</h1>
          <div class="sub">HotVault 热点采集 · 归档 · 翻译工作站 —— 自定义网站，定时抓取热点与全部附件，按日期归档，自动翻译成简体中文</div>
          <div class="hero-chips">
            <span class="chip">今日 ${esc(today)}</span>
            <span class="chip">已启用站点 ${cn.sites_enabled} / ${cn.sites}</span>
            <span class="chip">启用热点源 ${cn.hot_enabled} / ${cn.hot_sources}</span>
            <span class="chip">启用定时计划 ${cn.schedules_enabled} / ${cn.schedules}</span>
          </div>
        </div>
        <div class="page-actions">
          <button class="btn btn-primary" data-action="go" data-view="sites">进入站点采集</button>
          <button class="btn" data-action="go" data-view="schedules">热点与定时</button>
          <button class="btn" data-action="select-date" data-date="${esc(today)}">查看今日文件夹</button>
        </div>
      </div>

      <div class="section-title">系统概览 <span class="count">所有卡片均可点击跳转</span></div>
      <div class="grid g5">
        ${statTile(fmtNum(st.today_topics), '今日新增主题', { view: 'library', date: today })}
        ${statTile(fmtNum(st.today_files), '今日归档文件', { view: 'library', date: today })}
        ${statTile(fmtNum(st.total_topics), '累计主题总数', { view: 'library' })}
        ${statTile(`${cn.sites_enabled}/${cn.sites}`, '启用站点 / 全部站点', { view: 'sites' })}
        ${statTile(`${cn.schedules_enabled}/${cn.schedules}`, '启用定时 / 全部计划', { view: 'schedules' })}
      </div>

      <div class="section-title">我的磁盘与引擎 <span class="count">点击卡片查看对应目录或引擎详情</span></div>
      <div class="grid g4">
        ${drives.map((d) => `
          <div class="card hoverable drive-card" ${d.action ? d.action : `data-action="go" data-view="settings" data-section="${d.section}"`}>
            <div class="drive-head">
              <div class="drive-ico"><svg viewBox="0 0 24 24">${d.icon}</svg></div>
              <div style="min-width:0"><div class="drive-name">${d.name}</div><div class="drive-sub">${d.sub}</div></div>
            </div>
            <div class="row-between"><div class="drive-bar" style="flex:1"><i style="width:${d.bar}%"></i></div><span class="small" style="color:#9fe8ff;font-family:Consolas,monospace">${esc(d.val)}</span></div>
          </div>`).join('')}
      </div>

      <div class="section-title">快捷入口</div>
      <div class="quick-grid">
        ${quick.map((q) => `<button class="quick-item" ${q.action}><span class="q-ico">${q.icon}</span><span class="q-name">${q.name}</span><span class="q-sub">${q.sub}</span></button>`).join('')}
      </div>

      <div class="grid g2" style="margin-top:20px;align-items:start">
        <div class="card">
          <div class="row-between mb8"><div class="section-title" style="margin:0">今日主题 <span class="count">${esc(today)} · ${(ov.today_topics || []).length} 个</span></div><button class="btn btn-xs" data-action="select-date" data-date="${esc(today)}">查看全部 ›</button></div>
          ${todayHtml}
        </div>
        <div class="card">
          <div class="row-between mb8"><div class="section-title" style="margin:0">最近任务 <span class="count">${(ov.recent_tasks || []).length} 条</span></div><button class="btn btn-xs" data-action="go" data-view="tasks">任务中心 ›</button></div>
          ${tasksHtml}
        </div>
      </div>

      <div class="section-title">目录快捷方式</div>
      <div class="card row wrap" style="gap:8px">
        <button class="btn btn-sm" data-action="reveal" data-path="${esc(paths.output || '')}">打开内容库文件夹</button>
        <button class="btn btn-sm" data-action="reveal" data-path="${esc(paths.data || '')}">打开数据目录</button>
        <button class="btn btn-sm" data-action="go" data-view="settings" data-section="archivebox">ArchiveBox 归档库</button>
        <button class="btn btn-sm" data-action="go" data-view="settings" data-section="lingua">Argos 离线翻译引擎</button>
        <button class="btn btn-sm" data-action="go" data-view="settings" data-section="scrapling">Scrapling 爬虫引擎</button>
        <button class="btn btn-sm" data-action="refresh">刷新全部状态</button>
      </div>
    `;
  }

  /* ------------------------------------------------------------------ */
  /*  view: 站点采集                                                    */
  /* ------------------------------------------------------------------ */

  async function renderSites(container, params) {
    const [data, cats] = await Promise.all([api('/api/sites'), api('/api/categories')]);
    state.sites = data.sites || [];
    state.sitesDefaultCount = data.default_count || 3;
    state.categories = cats;
    if (state.runCount === null) state.runCount = state.sitesDefaultCount;
    const ids = new Set(state.sites.map((s) => s.id));
    state.selectedSites = new Set([...state.selectedSites].filter((x) => ids.has(x)));
    const selectedCount = state.selectedSites.size;
    const allSelected = state.sites.length > 0 && selectedCount === state.sites.length;

    const cards = state.sites.map((s) => {
      const sel = state.selectedSites.has(s.id);
      return `<div class="card site-card ${sel ? 'selected' : ''}">
        <div class="site-top">
          <span class="check-box ${sel ? 'on' : ''}" data-action="toggle-site-select" data-id="${esc(s.id)}" title="选中/取消">${sel ? '✓' : ''}</span>
          <div style="flex:1;min-width:0">
            <div class="row wrap" style="gap:6px">
              <span class="site-name">${esc(s.name)}</span>
              <span class="badge badge-cyan">${esc(HOT_KINDS[s.mode] ? (s.mode === 'auto' ? '自动模式' : s.mode === 'http' ? 'HTTP 直连' : '隐身浏览器') : s.mode)}</span>
              ${s.category_hint ? `<span class="badge badge-violet">分类提示：${esc(s.category_hint)}</span>` : ''}
              ${s.enabled ? '' : '<span class="badge badge-dim">已停用</span>'}
            </div>
            <div class="site-url" data-action="open-url" data-url="${esc(s.url)}" title="在浏览器打开 ${esc(s.url)}">${esc(s.url)}</div>
          </div>
        </div>
        <div class="site-meta small muted">
          <span>抓取数量上限 <b style="color:#9fe8ff">${s.max_pages} 页</b></span>
          <span>· 累计主题 ${s.topic_count || 0}</span>
          <span>· 上次运行 ${s.last_run ? fmtTime(s.last_run) + (s.last_status === 'failed' ? '（失败）' : '') : '尚未运行'}</span>
        </div>
        <div class="row wrap" style="gap:14px">
          <label class="switch sm"><input type="checkbox" data-change="site-field" data-id="${esc(s.id)}" data-field="translate" ${s.translate !== false ? 'checked' : ''}><span class="track"></span>自动翻译</label>
          <label class="switch sm"><input type="checkbox" data-change="site-field" data-id="${esc(s.id)}" data-field="attachments" ${s.attachments !== false ? 'checked' : ''}><span class="track"></span>下载附件</label>
          <label class="switch sm"><input type="checkbox" data-change="site-field" data-id="${esc(s.id)}" data-field="enabled" ${s.enabled !== false ? 'checked' : ''}><span class="track"></span>启用</label>
        </div>
        <div class="site-foot">
          <button class="btn btn-sm btn-primary" data-action="run-site" data-id="${esc(s.id)}">立即抓取</button>
          <button class="btn btn-sm" data-action="go" data-view="library" data-q="${esc(s.name)}">查看成果</button>
          <button class="btn btn-sm" data-action="edit-site" data-id="${esc(s.id)}">编辑</button>
          <button class="btn btn-sm btn-danger" data-action="delete-site" data-id="${esc(s.id)}">删除</button>
        </div>
      </div>`;
    }).join('');

    container.innerHTML = `
      <div class="page-head">
        <div>
          <h1 class="page-title">站点采集 <small>自定义网站 · 自定义名称 · 自定义抓取数量</small></h1>
          <p class="page-sub">每个站点抓取首页 + 最多 N 页正文，自动下载图片/附件/音视频/字幕，自动翻译为简体中文并按日期归档到「主题/原版 + 翻译版」。</p>
        </div>
        <div class="page-actions">
          <button class="btn" data-action="go" data-view="library">内容库</button>
          <button class="btn btn-primary" data-action="quick-add-site">＋ 新增站点</button>
        </div>
      </div>

      <div class="toolbar">
        <div class="row"><span class="small muted">本次抓取网站数量</span>
          <input class="input count-input" id="run-count" type="number" min="1" max="100" value="${esc(state.runCount)}" title="参与本次任务的站点数量（按选中与列表顺序截取）">
          <span class="small dim">个站点</span>
        </div>
        <div style="width:1px;height:20px;background:var(--line)"></div>
        <button class="btn btn-sm" data-action="select-all-sites">${allSelected ? '取消全选' : '全选站点'}</button>
        <span class="small muted">已选 <b style="color:#9fe8ff">${selectedCount}</b> / ${state.sites.length} 个站点</span>
        <div style="flex:1"></div>
        <button class="btn btn-primary" data-action="run-selected-sites" ${selectedCount === 0 ? 'disabled' : ''}>▶ 立即抓取选中站点</button>
      </div>

      ${state.sites.length ? `<div class="grid g3">${cards}</div>` : `<div class="empty"><div class="big">还没有采集站点</div><div class="small mb12">点击「新增站点」，填写名称、首页地址和抓取数量即可开始</div><button class="btn btn-primary" data-action="quick-add-site">＋ 新增站点</button></div>`}
    `;

    if (params.add === '1') openSiteModal(null);
  }

  function openSiteModal(site) {
    const s = site || { name: '', url: '', mode: 'auto', max_pages: 3, category_hint: '', translate: true, attachments: true, enabled: true };
    const cats = (state.categories && state.categories.categories) || [];
    openModal({
      title: site ? `编辑站点 · ${site.name}` : '新增采集站点',
      body: `
        <div class="form-row"><label class="input-label">站点名称（自定义，用于归档来源标注）</label><input class="input" id="sf-name" value="${esc(s.name)}" placeholder="例如：IT之家"></div>
        <div class="form-row"><label class="input-label">网站首页网址</label><input class="input" id="sf-url" value="${esc(s.url)}" placeholder="https://www.ithome.com/"></div>
        <div class="form-grid">
          <div class="form-row"><label class="input-label">抓取方式</label><select class="input" id="sf-mode">
            <option value="auto" ${s.mode === 'auto' ? 'selected' : ''}>自动（HTTP 优先，失败切隐身浏览器）</option>
            <option value="http" ${s.mode === 'http' ? 'selected' : ''}>HTTP 直连（Scrapling Fetcher）</option>
            <option value="browser" ${s.mode === 'browser' ? 'selected' : ''}>隐身浏览器（StealthyFetcher）</option>
          </select></div>
          <div class="form-row"><label class="input-label">抓取数量（该站点最多抓取页数，1–100）</label><input class="input" id="sf-pages" type="number" min="1" max="100" value="${s.max_pages || 3}"></div>
        </div>
        <div class="form-row"><label class="input-label">分类提示（可选，引导 AI 归入指定分类）</label><select class="input" id="sf-hint">
          <option value="">不指定（交给 AI 自动判断）</option>
          ${cats.map((c) => `<option value="${esc(c.name)}" ${s.category_hint === c.name ? 'selected' : ''}>${esc(c.name)}</option>`).join('')}
        </select></div>
        <div class="row wrap" style="gap:18px;margin-top:8px">
          <label class="switch"><input type="checkbox" id="sf-translate" ${s.translate !== false ? 'checked' : ''}><span class="track"></span>自动翻译为简体中文</label>
          <label class="switch"><input type="checkbox" id="sf-attach" ${s.attachments !== false ? 'checked' : ''}><span class="track"></span>下载图片/附件/音视频/字幕</label>
          <label class="switch"><input type="checkbox" id="sf-enabled" ${s.enabled !== false ? 'checked' : ''}><span class="track"></span>启用该站点</label>
        </div>`,
      foot: `<button class="btn" data-action="close-modal">取消</button><button class="btn btn-primary" data-action="save-site" data-id="${site ? esc(site.id) : ''}">${site ? '保存修改' : '创建站点'}</button>`,
    });
  }

  async function saveSite(id) {
    const name = $('#sf-name').value.trim();
    const url = $('#sf-url').value.trim();
    if (!name || !url) { toast('站点名称和网址不能为空', 'err'); return; }
    const body = {
      name, url, mode: $('#sf-mode').value,
      max_pages: parseInt($('#sf-pages').value, 10) || 3,
      category_hint: $('#sf-hint').value,
      translate: $('#sf-translate').checked, attachments: $('#sf-attach').checked, enabled: $('#sf-enabled').checked,
    };
    try {
      if (id) await api(`/api/sites/${id}`, { method: 'PUT', body });
      else await api('/api/sites', { method: 'POST', body });
      closeModal();
      toast(id ? '站点已更新' : '站点已创建', 'ok');
      await loadOverview();
      go('sites');
    } catch (e) { toast(e.message, 'err'); }
  }

  async function runSelectedSites() {
    const ids = [...state.selectedSites];
    if (!ids.length) { toast('请先勾选要抓取的站点', 'err'); return; }
    const count = parseInt(($('#run-count') || {}).value, 10) || state.runCount || 3;
    try {
      const r = await api('/api/sites/run', { method: 'POST', body: { ids, count } });
      toast(`已创建站点采集任务（${Math.min(count, ids.length)} 个站点）`, 'ok');
      go('tasks', { task: r.task_id });
    } catch (e) { toast(e.message, 'err'); }
  }

  async function runSite(id) {
    try {
      const r = await api(`/api/sites/${id}/run`, { method: 'POST' });
      toast('已创建站点采集任务', 'ok');
      go('tasks', { task: r.task_id });
    } catch (e) { toast(e.message, 'err'); }
  }

  /* ------------------------------------------------------------------ */
  /*  view: 任务中心                                                    */
  /* ------------------------------------------------------------------ */

  async function renderTasks(container, params) {
    const data = await api('/api/tasks?limit=60');
    state.tasks = data.tasks || [];
    let activeId = params.task || state.activeTaskId || (state.tasks[0] && state.tasks[0].id) || '';
    let active = null;
    if (activeId) {
      try { active = await api(`/api/tasks/${encodeURIComponent(activeId)}`); } catch (e) { active = null; }
    }
    if (!active && state.tasks.length) {
      activeId = state.tasks[0].id;
      try { active = await api(`/api/tasks/${encodeURIComponent(activeId)}`); } catch (e) { active = null; }
    }
    state.activeTaskId = activeId || null;

    const prevLog = $('#task-log');
    const prevTop = prevLog ? prevLog.scrollTop : null;
    const nearBottom = prevLog ? (prevLog.scrollHeight - prevLog.scrollTop - prevLog.clientHeight < 48) : true;

    const listHtml = state.tasks.length ? state.tasks.map((t) => {
      const sel = t.id === activeId;
      const cls = t.status === 'done' ? 'done' : t.status === 'failed' ? 'failed' : '';
      const stBadge = t.status === 'done' ? 'badge-green' : t.status === 'failed' ? 'badge-red' : t.status === 'running' ? 'badge-cyan' : t.status === 'queued' ? 'badge-orange' : 'badge-dim';
      return `<div class="card card-pad-sm task-card ${sel ? 'selected' : ''}" data-action="open-task" data-id="${esc(t.id)}">
        <div class="row-between">
          <div class="row" style="min-width:0">${statusDot(t.status)}<b class="ellipsis" style="font-size:13.5px">${esc(t.title)}</b></div>
          <span class="badge ${stBadge}">${esc(TASK_STATUS[t.status] || t.status)}</span>
        </div>
        <div class="row wrap small dim mt8" style="gap:6px">
          <span class="badge badge-dim">${esc(TASK_TYPE[t.type] || t.type)}</span>
          <span>${esc(t.stage || '')}</span><span>· ${fmtTime(t.created_at)}</span>
        </div>
        <div class="progress ${cls}"><i style="width:${Math.max(2, t.progress || 0)}%"></i></div>
        <div class="row wrap tiny dim mt8" style="gap:10px">
          <span>主题 <b style="color:#9fe8ff">${t.stats?.topics ?? 0}</b></span>
          <span>翻译 <b style="color:#8af5cb">${t.stats?.translated ?? 0}</b></span>
          <span>失败 <b style="color:#ff9aaa">${(t.stats?.failed ?? 0) + (t.stats?.errors ?? 0)}</b></span>
          <span style="flex:1"></span><span>${t.progress ?? 0}%</span>
        </div>
      </div>`;
    }).join('') : `<div class="empty"><div class="big">暂无任务</div><div class="small mb12">从站点采集或热点抓取发起第一个任务</div><button class="btn btn-primary btn-sm" data-action="go" data-view="sites">去站点采集</button> <button class="btn btn-sm" data-action="run-all-hot">立即抓取热点</button></div>`;

    let detailHtml = `<div class="empty"><div class="big">选择左侧任务查看日志与产出</div></div>`;
    if (active) {
      const topics = active.topics || [];
      const logs = (active.logs || []).join('\n') || '（暂无日志）';
      detailHtml = `
        <div class="row-between wrap" style="gap:8px">
          <div class="row" style="min-width:0">${statusDot(active.status)}<b style="font-size:15px">${esc(active.title)}</b></div>
          <span class="badge ${active.status === 'done' ? 'badge-green' : active.status === 'failed' ? 'badge-red' : active.status === 'running' ? 'badge-cyan' : 'badge-dim'}">${esc(TASK_STATUS[active.status] || active.status)}</span>
        </div>
        <div class="small muted mt8">${esc(active.stage || '')} ${active.error ? '· <span style="color:#ff9aaa">' + esc(active.error) + '</span>' : ''}</div>
        <div class="progress ${active.status === 'done' ? 'done' : active.status === 'failed' ? 'failed' : ''}"><i style="width:${Math.max(2, active.progress || 0)}%"></i></div>
        <div class="meta-grid">
          <div class="meta-box"><div class="k">任务编号</div><div class="v mono">${esc(active.id)}</div></div>
          <div class="meta-box"><div class="k">主题 / 翻译 / 失败</div><div class="v">${active.stats?.topics ?? 0} / ${active.stats?.translated ?? 0} / ${active.stats?.failed ?? 0}</div></div>
          <div class="meta-box"><div class="k">开始时间</div><div class="v">${fmtFull(active.started_at || active.created_at)}</div></div>
          <div class="meta-box"><div class="k">结束时间</div><div class="v">${fmtFull(active.ended_at)}</div></div>
        </div>
        <div class="page-actions mt12">
          ${['running', 'queued'].includes(active.status) ? `<button class="btn btn-sm btn-danger" data-action="cancel-task" data-id="${esc(active.id)}">停止任务</button>` : ''}
          <button class="btn btn-sm" data-action="go" data-view="library" data-date="${esc((active.topics && active.topics[0] || '').split('/')[0] || '')}">查看内容库</button>
          <button class="btn btn-sm" data-action="go" data-view="${active.type === 'hot' ? 'schedules' : 'sites'}">${active.type === 'hot' ? '热点与定时' : '站点采集'}</button>
        </div>
        ${topics.length ? `<div class="section-title" style="margin:14px 0 6px">产出的主题文件夹 <span class="count">${topics.length} 个</span></div>
          <div class="row wrap" style="gap:6px">${topics.map((tp) => { const [dt, ...rest] = tp.split('/'); const name = rest.join('/'); return `<button class="chip clickable" data-action="open-topic" data-date="${esc(dt)}" data-topic="${esc(name)}">${esc(name)}</button>`; }).join('')}</div>` : ''}
        <div class="section-title" style="margin:14px 0 6px">运行日志 <span class="count">${(active.logs || []).length} 行</span></div>
        <div class="log-panel" id="task-log">${esc(logs)}</div>`;
    }

    container.innerHTML = `
      <div class="page-head">
        <div>
          <h1 class="page-title">任务中心 <small>实时进度 · 运行日志 · 产出直达</small></h1>
          <p class="page-sub">所有采集与翻译任务都在后台线程执行；运行中的任务每 2 秒自动刷新，点击产出主题或任意任务即可跳转。</p>
        </div>
        <div class="page-actions">
          <button class="btn btn-sm" data-action="refresh">刷新</button>
          <button class="btn btn-sm btn-danger" data-action="clear-tasks">清空已完成任务</button>
          <button class="btn btn-sm btn-primary" data-action="go" data-view="sites">＋ 新建站点任务</button>
        </div>
      </div>
      <div class="task-layout">
        <div style="display:flex;flex-direction:column;gap:10px">${listHtml}</div>
        <div class="card task-detail">${detailHtml}</div>
      </div>
    `;

    const newLog = $('#task-log');
    if (newLog && prevTop !== null) newLog.scrollTop = nearBottom ? newLog.scrollHeight : prevTop;
  }

  /* ------------------------------------------------------------------ */
  /*  view: 热点与定时                                                  */
  /* ------------------------------------------------------------------ */

  function cronHuman(cron) {
    const presets = {
      '0 8 * * *': '每天 08:00', '0 */2 * * *': '每 2 小时', '0 */6 * * *': '每 6 小时', '0 * * * *': '每小时',
      '30 7 * * *': '每天 07:30', '0 12 * * *': '每天 12:00', '0 20 * * *': '每天 20:00', '0 9 * * 1': '每周一 09:00',
      '0 22 * * *': '每天 22:00', '*/30 * * * *': '每 30 分钟',
    };
    if (presets[cron]) return presets[cron];
    const p = (cron || '').split(/\s+/);
    if (p.length === 5) {
      if (p[1] === '*' && p[0] === '0') return '每小时';
      if (p[1] === '*' && /^\*\/\d+$/.test(p[0])) return `每 ${p[0].split('/')[1]} 分钟`;
      if (/^\*\/\d+$/.test(p[1]) && p[0] === '0') return `每 ${p[1].split('/')[1]} 小时`;
      if (/^\d+$/.test(p[0]) && /^\d+$/.test(p[1]) && p[2] === '*' && p[3] === '*' && p[4] === '*') return `每天 ${pad(p[1])}:${pad(p[0])}`;
    }
    return '按 Cron 规则执行';
  }

  function scheduleTargetLabel(s) {
    const tt = s.target_type;
    const ids = s.target_ids || [];
    if (tt === 'hot_all') return '全部已启用的热点源';
    if (tt === 'sites_all') return '全部已启用的站点';
    if (tt === 'hot_sources') {
      const names = ids.map((id) => (state.hotSources.find((x) => x.id === id) || {}).name).filter(Boolean);
      return names.length ? `热点源：${names.join('、')}` : '热点源：（未选择）';
    }
    if (tt === 'sites') {
      const names = ids.map((id) => (state.sites.find((x) => x.id === id) || {}).name).filter(Boolean);
      return names.length ? `站点：${names.join('、')}` : '站点：（未选择）';
    }
    return tt || '—';
  }

  async function renderSchedules(container) {
    const [hotData, schData, siteData] = await Promise.all([api('/api/hot/sources'), api('/api/schedules'), api('/api/sites')]);
    state.hotSources = hotData.sources || [];
    state.schedules = schData.schedules || [];
    state.sites = siteData.sites || [];
    const defaultMax = hotData.default_max_items || 5;

    const hotCards = state.hotSources.map((s) => `
      <div class="card hot-card ${s.enabled === false ? 'disabled' : ''}">
        <div class="row-between">
          <div class="row wrap" style="gap:6px;min-width:0">
            ${statusDot(s.enabled === false ? 'cancelled' : 'done')}
            <b style="font-size:14px">${esc(s.name)}</b>
            <span class="badge badge-violet">${esc(HOT_KINDS[s.kind] || s.kind)}</span>
            ${s.builtin ? '<span class="badge badge-dim">内置</span>' : ''}
          </div>
          <label class="switch sm" title="启用/停用"><input type="checkbox" data-change="hot-field" data-id="${esc(s.id)}" data-field="enabled" ${s.enabled !== false ? 'checked' : ''}><span class="track"></span></label>
        </div>
        <div class="small muted ellipsis" title="${esc(s.url)}">${esc(s.url)}</div>
        <div class="row wrap small dim" style="gap:8px">
          <span>每次抓取前</span>
          <input class="input" style="width:58px;padding:3px 6px;text-align:center" type="number" min="1" max="50" value="${s.max_items || defaultMax}" data-change="hot-max" data-id="${esc(s.id)}" title="每个热点源抓取的条目数量">
          <span>条热点</span>
          <span>· 翻译：${s.translate !== false ? '开' : '关'}</span>
          <span>· 附件：${s.include_attachments !== false ? '开' : '关'}</span>
        </div>
        <div class="site-foot">
          <button class="btn btn-sm btn-primary" data-action="run-hot-one" data-id="${esc(s.id)}">立即抓取</button>
          <button class="btn btn-sm" data-action="preview-hot" data-id="${esc(s.id)}">预览热榜</button>
          <button class="btn btn-sm" data-action="edit-hot" data-id="${esc(s.id)}">编辑</button>
          ${s.builtin ? '' : `<button class="btn btn-sm btn-danger" data-action="delete-hot" data-id="${esc(s.id)}">删除</button>`}
        </div>
      </div>`).join('');

    const schCards = state.schedules.map((s) => `
      <div class="card hot-card ${s.enabled ? '' : 'disabled'}">
        <div class="row-between">
          <div class="row wrap" style="gap:6px;min-width:0">
            ${statusDot(s.enabled ? 'done' : 'cancelled')}
            <b style="font-size:14px">${esc(s.name)}</b>
            ${s.enabled ? '<span class="badge badge-green">已启用</span>' : '<span class="badge badge-dim">已暂停</span>'}
          </div>
          <label class="switch sm" title="启用/暂停"><input type="checkbox" data-change="schedule-enabled" data-id="${esc(s.id)}" ${s.enabled ? 'checked' : ''}><span class="track"></span></label>
        </div>
        <div class="row wrap" style="gap:6px">
          <span class="badge badge-cyan mono">${esc(s.cron)}</span>
          <span class="small muted">${esc(cronHuman(s.cron))}</span>
        </div>
        <div class="small muted">目标：${esc(scheduleTargetLabel(s))}</div>
        <div class="small dim">下次运行：${s.next_run ? fmtFull(s.next_run) : (s.enabled ? '计算中…' : '未启用')} · 上次运行：${s.last_run ? fmtFull(s.last_run) : '尚未运行'}</div>
        ${s.last_result ? `<div class="small dim ellipsis" title="${esc(s.last_result)}">上次结果：${esc(s.last_result)}</div>` : ''}
        <div class="site-foot">
          <button class="btn btn-sm btn-primary" data-action="run-schedule" data-id="${esc(s.id)}">立即执行</button>
          <button class="btn btn-sm" data-action="edit-schedule" data-id="${esc(s.id)}">编辑</button>
          <button class="btn btn-sm btn-danger" data-action="delete-schedule" data-id="${esc(s.id)}">删除</button>
        </div>
      </div>`).join('');

    container.innerHTML = `
      <div class="page-head">
        <div>
          <h1 class="page-title">热点与定时 <small>定时爬取各大网站热点内容及相关附件</small></h1>
          <p class="page-sub">每条热点在日期文件夹下单独建立「原版 / 翻译版」两个文件夹；定时计划由 APScheduler 按 Cron 规则在后台自动执行。</p>
        </div>
        <div class="page-actions">
          <button class="btn btn-primary" data-action="run-all-hot">⚡ 一键抓取全部启用热点</button>
          <button class="btn" data-action="open-hot-modal">＋ 新增热点源</button>
          <button class="btn" data-action="open-schedule-modal">＋ 新建定时任务</button>
        </div>
      </div>

      <div class="section-title">热点源 <span class="count">${state.hotSources.length} 个 · 启用 ${state.hotSources.filter((s) => s.enabled !== false).length} 个 · 支持微博/知乎/百度/B站/头条/RSS/自定义</span></div>
      ${state.hotSources.length ? `<div class="grid g3">${hotCards}</div>` : '<div class="empty">暂无热点源，点击「新增热点源」添加</div>'}

      <div class="section-title" style="margin-top:24px">定时任务 <span class="count">${state.schedules.length} 个 · 启用 ${state.schedules.filter((s) => s.enabled).length} 个</span></div>
      ${state.schedules.length ? `<div class="grid g2">${schCards}</div>` : `<div class="empty"><div class="big">暂无定时任务</div><div class="small mb12">例如「每天 08:00 抓取全部热点」「每 2 小时热点追踪」</div><button class="btn btn-primary btn-sm" data-action="open-schedule-modal">＋ 新建定时任务</button></div>`}
    `;
  }

  function openHotModal(src) {
    const s = src || { name: '', url: '', kind: 'auto', max_items: 5, enabled: true, translate: true, include_attachments: true, item_selector: '' };
    openModal({
      title: src ? `编辑热点源 · ${src.name}` : '新增热点源',
      body: `
        <div class="form-row"><label class="input-label">热点源名称（自定义）</label><input class="input" id="hf-name" value="${esc(s.name)}" placeholder="例如：少数派热榜"></div>
        <div class="form-row"><label class="input-label">热榜地址 / RSS 地址 / 接口 URL</label><input class="input" id="hf-url" value="${esc(s.url)}" placeholder="https://sspai.com/ 或 https://example.com/feed.xml"></div>
        <div class="form-grid">
          <div class="form-row"><label class="input-label">解析类型</label><select class="input" id="hf-kind">
            ${Object.entries(HOT_KINDS).map(([k, v]) => `<option value="${k}" ${s.kind === k ? 'selected' : ''}>${v}</option>`).join('')}
          </select></div>
          <div class="form-row"><label class="input-label">每次抓取条数（1–50）</label><input class="input" id="hf-max" type="number" min="1" max="50" value="${s.max_items || 5}"></div>
        </div>
        <div class="form-row"><label class="input-label">列表链接 CSS 选择器（仅 HTML 列表 / 自动识别时可填，留空由引擎自动识别）</label><input class="input" id="hf-selector" value="${esc(s.item_selector || '')}" placeholder="例如：.news-list a.title"></div>
        <div class="form-hint mb12">内置解析：微博热搜、知乎热榜、百度热搜、B站热门、头条热榜、RSS/Atom；自定义网站可选择「自动识别」或「HTML 列表」并填写链接选择器。</div>
        <div class="row wrap" style="gap:18px">
          <label class="switch"><input type="checkbox" id="hf-enabled" ${s.enabled !== false ? 'checked' : ''}><span class="track"></span>启用</label>
          <label class="switch"><input type="checkbox" id="hf-attach" ${s.include_attachments !== false ? 'checked' : ''}><span class="track"></span>抓取热点页面及附件</label>
          <label class="switch"><input type="checkbox" id="hf-translate" ${s.translate !== false ? 'checked' : ''}><span class="track"></span>自动翻译为简体中文</label>
        </div>`,
      foot: `<button class="btn" data-action="close-modal">取消</button><button class="btn btn-primary" data-action="save-hot" data-id="${src ? esc(src.id) : ''}">${src ? '保存修改' : '创建热点源'}</button>`,
    });
  }

  async function saveHot(id) {
    const name = $('#hf-name').value.trim();
    const url = $('#hf-url').value.trim();
    if (!name || !url) { toast('热点源名称和 URL 不能为空', 'err'); return; }
    const body = {
      name, url, kind: $('#hf-kind').value, max_items: parseInt($('#hf-max').value, 10) || 5,
      item_selector: $('#hf-selector').value.trim(),
      enabled: $('#hf-enabled').checked, include_attachments: $('#hf-attach').checked, translate: $('#hf-translate').checked,
    };
    try {
      if (id) await api(`/api/hot/sources/${id}`, { method: 'PUT', body });
      else await api('/api/hot/sources', { method: 'POST', body });
      closeModal();
      toast(id ? '热点源已更新' : '热点源已创建', 'ok');
      state.hotSources = (await api('/api/hot/sources')).sources || [];
      render({ keepScroll: true });
    } catch (e) { toast(e.message, 'err'); }
  }

  async function previewHot(id) {
    openModal({ title: '热榜预览', body: '<div class="empty">正在拉取热榜…</div>', foot: '<button class="btn" data-action="close-modal">关闭</button>', wide: true });
    try {
      const res = await api(`/api/hot/sources/${id}/preview`, { method: 'POST' });
      const src = state.hotSources.find((x) => x.id === id) || {};
      if (!res.ok || !(res.items || []).length) {
        $('#modal-body').innerHTML = `<div class="empty"><div class="big">未获取到热榜条目</div><div class="small">${esc(res.error || '该热点源暂时不可用，或类型选择不正确（可尝试「自动识别」或「RSS」）')}</div></div>`;
        return;
      }
      $('#modal-body').innerHTML = `<div class="small muted mb8">${esc(src.name)} · 实时拉取 ${res.items.length} 条（点击任意条目可在浏览器打开原文）</div>` +
        res.items.map((it, i) => `<div class="hot-item" data-action="open-url" data-url="${esc(it.url)}">
          <span class="hot-rank ${i < 3 ? 'top3' : ''}">${i + 1}</span>
          <div style="flex:1;min-width:0"><div class="list-title">${esc(it.title)}</div><div class="tiny dim">${it.hot ? esc(String(it.hot)) : ''}${it.summary ? (it.hot ? ' · ' : '') + esc(String(it.summary).slice(0, 90)) : ''}</div></div>
        </div>`).join('');
      $('#modal-foot').innerHTML = `<button class="btn" data-action="close-modal">关闭</button><button class="btn btn-primary" data-action="run-hot-one" data-id="${esc(id)}">立即抓取该热点源</button>`;
    } catch (e) {
      $('#modal-body').innerHTML = `<div class="empty">${esc(e.message)}</div>`;
    }
  }

  async function runHotOne(id) {
    try {
      closeModal();
      const r = await api(`/api/hot/sources/${id}/run`, { method: 'POST' });
      toast('已创建热点采集任务', 'ok');
      go('tasks', { task: r.task_id });
    } catch (e) { toast(e.message, 'err'); }
  }

  async function runAllHot() {
    const enabled = state.hotSources.filter((s) => s.enabled !== false);
    if (state.hotSources.length && enabled.length === 0) { toast('没有启用的热点源，请先启用至少一个', 'err'); return; }
    try {
      const r = await api('/api/hot/run', { method: 'POST', body: {} });
      toast('已创建热点采集任务', 'ok');
      go('tasks', { task: r.task_id });
    } catch (e) { toast(e.message, 'err'); }
  }

  function scheduleTargetsHtml(type, selectedIds) {
    if (type === 'hot_sources' || type === 'sites') {
      const list = type === 'hot_sources' ? state.hotSources : state.sites;
      const sel = new Set(selectedIds || []);
      if (!list.length) return `<div class="form-hint">暂无可选对象，请先添加${type === 'hot_sources' ? '热点源' : '站点'}。</div>`;
      return `<div class="form-hint mb8">勾选要定时抓取的对象：</div><div class="row wrap">` +
        list.map((x) => `<label class="rt-check"><input type="checkbox" class="sc-target" value="${esc(x.id)}" ${sel.has(x.id) ? 'checked' : ''}>${esc(x.name)}</label>`).join('') + '</div>';
    }
    return `<div class="form-hint">将抓取${type === 'hot_all' ? '全部已启用的热点源（各自默认条数）' : '全部已启用的站点（各自抓取数量上限）'}。</div>`;
  }

  function openScheduleModal(sch) {
    const s = sch || { name: '', cron: '0 8 * * *', target_type: 'hot_all', target_ids: [], enabled: true };
    state.modalTargetIds = [...(s.target_ids || [])];
    const presets = [['0 8 * * *', '每天 08:00'], ['0 */2 * * *', '每 2 小时'], ['0 12 * * *', '每天 12:00'], ['0 20 * * *', '每天 20:00'], ['30 7 * * *', '每天 07:30'], ['0 9 * * 1', '每周一 09:00'], ['*/30 * * * *', '每 30 分钟']];
    openModal({
      title: sch ? `编辑定时任务 · ${sch.name}` : '新建定时任务',
      body: `
        <div class="form-row"><label class="input-label">任务名称</label><input class="input" id="sc-name" value="${esc(s.name)}" placeholder="例如：每日热点早报"></div>
        <div class="form-row"><label class="input-label">抓取目标</label><select class="input" id="sc-type" data-change="schedule-type">
          <option value="hot_all" ${s.target_type === 'hot_all' ? 'selected' : ''}>全部已启用的热点源</option>
          <option value="hot_sources" ${s.target_type === 'hot_sources' ? 'selected' : ''}>指定热点源（可多选）</option>
          <option value="sites_all" ${s.target_type === 'sites_all' ? 'selected' : ''}>全部已启用的站点</option>
          <option value="sites" ${s.target_type === 'sites' ? 'selected' : ''}>指定站点（可多选）</option>
        </select></div>
        <div class="form-row" id="sc-targets">${scheduleTargetsHtml(s.target_type, s.target_ids)}</div>
        <div class="form-row"><label class="input-label">执行周期（Cron：分 时 日 月 周）</label><input class="input mono" id="sc-cron" value="${esc(s.cron)}" placeholder="0 8 * * *"></div>
        <div class="row wrap mb12" style="gap:6px"><span class="small dim">常用预设：</span>${presets.map(([c, label]) => `<button class="chip clickable cron-preset" data-action="set-cron" data-cron="${c}">${label} · ${c}</button>`).join('')}</div>
        <label class="switch"><input type="checkbox" id="sc-enabled" ${s.enabled !== false ? 'checked' : ''}><span class="track"></span>保存后立即启用（后台按计划自动执行）</label>`,
      foot: `<button class="btn" data-action="close-modal">取消</button><button class="btn btn-primary" data-action="save-schedule" data-id="${sch ? esc(sch.id) : ''}">${sch ? '保存修改' : '创建定时任务'}</button>`,
    });
  }

  async function saveSchedule(id) {
    const name = $('#sc-name').value.trim();
    const cron = $('#sc-cron').value.trim();
    const type = $('#sc-type').value;
    if (!cron) { toast('请填写 Cron 表达式', 'err'); return; }
    const ids = $$('.sc-target:checked').map((x) => x.value);
    const body = { name: name || '未命名定时任务', cron, target_type: type, target_ids: ids, enabled: $('#sc-enabled').checked };
    try {
      if (id) await api(`/api/schedules/${id}`, { method: 'PUT', body });
      else await api('/api/schedules', { method: 'POST', body });
      closeModal();
      toast(id ? '定时任务已更新' : '定时任务已创建', 'ok');
      await render({ keepScroll: true });
    } catch (e) { toast(e.message, 'err'); }
  }

  /* ------------------------------------------------------------------ */
  /*  view: 内容库                                                      */
  /* ------------------------------------------------------------------ */

  function matchTopic(t, q, cat, src) {
    if (cat && t.category !== cat) return false;
    if (src && t.source_type !== src) return false;
    if (q) {
      const hay = [t.title, t.summary, t.source, (t.tags || []).join(' '), t.category, t.topic].join(' ').toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  }

  async function renderLibrary(container, params) {
    if (!state.overview) { try { await loadOverview(); } catch (e) { /* ignore */ } }
    const lib = await api('/api/library');
    state.library = lib;
    const dates = lib.dates || [];
    const q = (params.q || '').trim();
    const ql = q.toLowerCase();
    const cat = params.cat || '';
    const src = params.src || '';
    let date = params.date || '';
    let topic = params.topic || '';
    if (topic && !date) {
      for (const d of dates) { if ((d.topics || []).some((t) => t.topic === topic)) { date = d.date; break; } }
    }
    const dateObj = dates.find((d) => d.date === date);
    const totalTopics = dates.reduce((n, d) => n + (d.topics || []).length, 0);

    const allCats = [...new Set(dates.flatMap((d) => (d.topics || []).map((t) => t.category || '其他')))].sort();

    const leftHtml = dates.length ? `
      <div class="date-block">
        <div class="date-head ${!date ? 'active' : ''}" data-action="select-date" data-date="">
          <span>全部日期</span><span class="badge badge-dim">${totalTopics}</span>
        </div>
      </div>` + dates.map((d) => {
        const topics = (d.topics || []).filter((t) => matchTopic(t, ql, cat, src));
        return `<div class="date-block">
          <div class="date-head ${date === d.date && !topic ? 'active' : ''}" data-action="select-date" data-date="${esc(d.date)}">
            <span>${esc(d.date)}</span><span class="badge ${date === d.date ? 'badge-cyan' : 'badge-dim'}">${topics.length}${topics.length !== d.count ? '/' + d.count : ''}</span>
          </div>
          ${topics.map((t) => `<div class="topic-link ${topic === t.topic && date === d.date ? 'active' : ''}" data-action="open-topic" data-date="${esc(d.date)}" data-topic="${esc(t.topic)}">
            <div class="tl-title">${esc(t.title || t.topic)}</div>
          </div>`).join('')}
        </div>`;
      }).join('') : `<div class="empty"><div class="small">暂无日期目录</div></div>`;

    let mainHtml = '';
    if (topic && dateObj) {
      mainHtml = await topicDetailHtml(date, topic, params.tab || 'original');
    } else if (topic) {
      mainHtml = `<div class="empty"><div class="big">未找到主题</div><div class="small mb12">该主题可能已被移除或路径已变更</div><button class="btn btn-sm btn-primary" data-action="go" data-view="library">返回内容库</button></div>`;
    } else {
      const list = [];
      const sourceDates = date ? dates.filter((d) => d.date === date) : dates;
      sourceDates.forEach((d) => (d.topics || []).forEach((t) => { if (matchTopic(t, ql, cat, src)) list.push({ ...t, date: t.date || d.date }); }));
      const cardsHtml = list.map((t) => `
        <div class="card hoverable topic-card" data-action="open-topic" data-date="${esc(t.date)}" data-topic="${esc(t.topic)}">
          <div class="row wrap" style="gap:6px">${categoryBadge(t.category)}${sourceBadge(t.source_type)}<span class="badge badge-dim">${esc(t.date)}</span></div>
          <div style="font-size:14.5px;font-weight:700;line-height:1.45" class="clamp2">${esc(t.title || t.topic)}</div>
          <div class="small muted clamp2">${esc(t.summary || '暂无摘要')}</div>
          <div class="row wrap tiny dim" style="gap:8px">
            <span>${esc(t.source || '—')}</span><span>· ${fmtTime(t.updated_at || t.crawled_at)}</span>
            <span style="flex:1"></span>
            <span class="badge badge-cyan">原版 ${t.files?.original ?? 0}</span>
            <span class="badge ${t.has_translated ? 'badge-green' : 'badge-dim'}">翻译版 ${t.files?.translated ?? 0}</span>
            ${trBadge(t.translation?.status, TR_STATUS[t.translation?.status])}
          </div>
        </div>`).join('');
      mainHtml = `
        <div class="filter-bar">
          <input class="input" id="lib-search" type="text" placeholder="搜索标题 / 摘要 / 标签 / 来源…" value="${esc(q)}" data-enter="apply-lib-filter">
          <select class="input" id="lib-cat" data-change="apply-lib-filter">
            <option value="">全部分类</option>${allCats.map((c) => `<option value="${esc(c)}" ${cat === c ? 'selected' : ''}>${esc(c)}</option>`).join('')}
          </select>
          <select class="input" id="lib-src" data-change="apply-lib-filter">
            <option value="">全部来源类型</option><option value="site" ${src === 'site' ? 'selected' : ''}>站点采集</option><option value="hot" ${src === 'hot' ? 'selected' : ''}>热点采集</option>
          </select>
          <button class="btn btn-sm btn-primary" data-action="apply-lib-filter">筛选</button>
          <button class="btn btn-sm" data-action="reset-lib-filter">重置</button>
          <span class="small muted">共 <b style="color:#9fe8ff">${list.length}</b> 个主题</span>
        </div>
        ${cardsHtml ? `<div class="topic-grid">${cardsHtml}</div>` : `<div class="empty"><div class="big">${totalTopics ? '没有符合筛选条件的主题' : '内容库还是空的'}</div><div class="small mb12">${totalTopics ? '试试更换关键词或分类' : '采集任务完成后，内容会按「日期 / 主题 / 原版 + 翻译版」自动归档到这里'}</div>${totalTopics ? '<button class="btn btn-sm" data-action="reset-lib-filter">清除筛选</button>' : '<button class="btn btn-primary btn-sm" data-action="go" data-view="sites">去站点采集</button> <button class="btn btn-sm" data-action="run-all-hot">立即抓取热点</button>'}</div>`}
      `;
    }

    container.innerHTML = `
      <div class="page-head">
        <div>
          <h1 class="page-title">内容库 <small>按日期归档 · 每个热点独立文件夹 · 原版 / 翻译版</small></h1>
          <p class="page-sub">目录结构：<span class="mono">output/YYYY-MM-DD/主题名/原版|翻译版</span>；点击左侧日期或主题、以及任意文件按钮都可直接跳转或预览。</p>
        </div>
        <div class="page-actions">
          <button class="btn btn-sm" data-action="refresh">刷新</button>
          <button class="btn btn-sm" data-action="select-date" data-date="${esc(new Date().toISOString().slice(0, 10))}">今日</button>
          <button class="btn btn-sm" data-action="reveal" data-path="${esc((state.overview && state.overview.paths && state.overview.paths.output) || '')}">打开内容库文件夹</button>
        </div>
      </div>
      <div class="library-layout">
        <div class="card side-panel">
          <div class="section-title" style="margin:2px 0 8px">日期 / 主题 <span class="count">${dates.length} 天 · ${totalTopics} 个</span></div>
          ${leftHtml}
        </div>
        <div style="min-width:0">${mainHtml}</div>
      </div>
    `;
  }

  async function topicDetailHtml(date, topic, tab) {
    let detail;
    try { detail = await api(`/api/topic/${encodeURIComponent(date)}/${encodeURIComponent(topic)}`); }
    catch (e) { return `<div class="empty"><div class="big">主题加载失败</div><div class="small">${esc(e.message)}</div></div>`; }
    state.topic = detail;
    const m = detail.meta || {};
    const files = detail.files || { original: [], translated: [] };
    const report = detail.report || {};
    const tr = m.translation || {};
    const abx = m.archivebox || {};
    const origCount = files.original.length;
    const transCount = files.translated.length;
    const tabDefs = [['original', `原版文件 (${origCount})`], ['translated', `翻译版文件 (${transCount})`], ['report', `翻译报告 (${(report.items || []).length})`]];
    const curTab = tabDefs.some((t) => t[0] === tab) ? tab : 'original';

    let tabBody = '';
    if (curTab === 'original' || curTab === 'translated') {
      const list = curTab === 'original' ? files.original : files.translated;
      if (list.length) tabBody = `<div class="card" style="padding:8px">${list.map(fileRow).join('')}</div>`;
      else if (curTab === 'original') tabBody = `<div class="empty"><div class="big">原版目录为空</div></div>`;
      else tabBody = `<div class="empty"><div class="big">还没有翻译版文件</div><div class="small mb12">${m.translation?.status === 'skipped' || !m.translation ? '可能离线翻译器未就绪或任务时关闭了翻译' : '翻译未生成任何文件'}</div><button class="btn btn-primary btn-sm" data-action="translate-topic" data-date="${esc(date)}" data-topic="${esc(topic)}">立即用离线翻译器翻译为简体中文</button></div>`;
    } else if (curTab === 'report') {
      const items = report.items || [];
      tabBody = items.length ? `
        <div class="card">
          <div class="row wrap mb12" style="gap:6px">
            ${trBadge(report.summary?.status, TR_STATUS[report.summary?.status])}
            <span class="badge badge-dim">共 ${report.summary?.total ?? items.length}</span>
            <span class="badge badge-green">已翻译 ${report.summary?.translated ?? 0}</span>
            <span class="badge badge-dim">原样复制 ${report.summary?.copied ?? 0}</span>
            <span class="badge badge-orange">部分 ${report.summary?.partial ?? 0}</span>
            <span class="badge badge-red">失败 ${report.summary?.failed ?? 0}</span>
            <span class="badge badge-dim">跳过 ${report.summary?.skipped ?? 0}</span>
            <span class="small dim">更新于 ${fmtFull(report.updated_at)}</span>
          </div>
          ${items.map((it) => `<div class="file-row">
            ${trBadge(it.status, TR_STATUS[it.status] || it.status)}
            <div class="fname" title="${esc(it.src)} → ${esc(it.dst)}"><span style="color:#cfe0ff">${esc((it.src || '').split('/').pop())}</span> <span class="dim">→ 翻译版 ${esc((it.dst || '').split('/').slice(1, -1).join('/'))}/</span></div>
            <span class="small dim">${it.note ? esc(it.note) + ' · ' : ''}${it.elapsed ? Number(it.elapsed).toFixed(1) + 's' : ''}${it.tokens ? ' · ' + it.tokens + ' tokens' : ''}${it.error ? ' · ' + esc(String(it.error).slice(0, 80)) : ''}</span>
          </div>`).join('')}
        </div>` : `<div class="empty"><div class="big">暂无翻译报告</div><div class="small mb12">点击「重新翻译」后会自动生成逐文件翻译结果</div><button class="btn btn-primary btn-sm" data-action="translate-topic" data-date="${esc(date)}" data-topic="${esc(topic)}">立即翻译为简体中文</button></div>`;
    }

    const trText = tr.status ? `${TR_STATUS[tr.status] || tr.status} · 成功 ${tr.ok ?? 0} / 共 ${tr.total ?? 0}` : '尚未翻译';
    const abxText = abx.ok ? '已存档（WARC + HTML）' : abx.skipped ? '已跳过' : abx.error ? '失败：' + String(abx.error).slice(0, 30) : '未存档';

    return `
      <div class="row wrap mb12" style="gap:8px">
        <button class="btn btn-sm" data-action="select-date" data-date="${esc(date)}">← 返回 ${esc(date)} 列表</button>
        <button class="btn btn-sm" data-action="select-date" data-date="">全部日期</button>
      </div>
      <div class="card detail-hero">
        <div class="row wrap" style="gap:6px">
          ${categoryBadge(m.category)}${sourceBadge(m.source_type)}<span class="badge badge-dim">${esc(date)}</span>
          ${(m.tags || []).slice(0, 6).map((t) => `<span class="chip">#${esc(t)}</span>`).join('')}
        </div>
        <h2 class="detail-title" style="margin-top:8px">${esc(m.title || topic)}</h2>
        ${m.summary ? `<div class="small muted" style="line-height:1.7">${esc(m.summary)}</div>` : ''}
        <div class="page-actions mt12">
          <button class="btn btn-sm btn-primary" data-action="translate-topic" data-date="${esc(date)}" data-topic="${esc(topic)}">重新翻译</button>
          <button class="btn btn-sm" data-action="reclassify-topic" data-date="${esc(date)}" data-topic="${esc(topic)}">重新分类</button>
          <button class="btn btn-sm" data-action="reveal" data-path="${esc(date + '/' + topic)}">打开主题文件夹</button>
          <button class="btn btn-sm" data-action="reveal" data-path="${esc(date + '/' + topic + '/原版')}">打开原版</button>
          <button class="btn btn-sm" data-action="reveal" data-path="${esc(date + '/' + topic + '/翻译版')}">打开翻译版</button>
          ${m.url ? `<button class="btn btn-sm" data-action="open-url" data-url="${esc(m.url)}">浏览器打开原文 ↗</button>` : ''}
        </div>
        <div class="meta-grid">
          <div class="meta-box"><div class="k">来源</div><div class="v">${esc(m.source || '—')}</div></div>
          <div class="meta-box"><div class="k">抓取 / 更新时间</div><div class="v">${fmtFull(m.updated_at || m.crawled_at)}</div></div>
          <div class="meta-box"><div class="k">正文字数</div><div class="v">${fmtNum(m.word_count || 0)} 字</div></div>
          <div class="meta-box"><div class="k">文件数量</div><div class="v">原版 ${origCount} · 翻译版 ${transCount}</div></div>
          <div class="meta-box"><div class="k">翻译状态</div><div class="v">${esc(trText)}</div></div>
          <div class="meta-box"><div class="k">ArchiveBox 快照</div><div class="v">${esc(abxText)}</div></div>
          <div class="meta-box"><div class="k">分类方式</div><div class="v">${m.classification?.by === 'llm' ? '大模型（旧数据）' : '本地关键词规则（不调用大模型）'}${m.score ? ' · 置信 ' + Number(m.score).toFixed(2) : ''}</div></div>
          <div class="meta-box"><div class="k">分类依据</div><div class="v small">${esc((m.classification && m.classification.reason) || '—')}</div></div>
        </div>
      </div>
      <div class="tabs">
        ${tabDefs.map(([k, label]) => `<button class="tab ${curTab === k ? 'active' : ''}" data-action="open-topic" data-date="${esc(date)}" data-topic="${esc(topic)}" data-tab="${k}">${label}</button>`).join('')}
      </div>
      ${tabBody}
    `;
  }

  function applyLibFilter() {
    const q = ($('#lib-search') || {}).value || '';
    const cat = ($('#lib-cat') || {}).value || '';
    const src = ($('#lib-src') || {}).value || '';
    go('library', { date: state.params.date || '', q, cat, src });
  }

  /* ------------------------------------------------------------------ */
  /*  view: 分类标准                                                   */
  /* ------------------------------------------------------------------ */

  async function renderCategories(container) {
    const data = await api('/api/categories');
    state.categories = data;
    const cats = data.categories || [];
    const std = data.standard || {};
    const target = std.target_resource_types || [];
    const model = (state.overview && state.overview.engines && state.overview.engines.llm && state.overview.engines.llm.model) || '未配置';
    const gen = state.generated;

    const genHtml = gen ? `
      <div class="gen-result" id="gen-result">
        <div class="row-between wrap" style="gap:8px">
          <div class="row wrap" style="gap:6px"><span class="badge badge-green">AI 已生成方案</span><span class="badge badge-cyan">${(gen.categories || []).length} 个分类</span><span class="badge badge-dim">相关度阈值 ${gen.standard?.relevance_threshold ?? '—'}</span><span class="badge badge-dim">最少 ${gen.standard?.min_words ?? 0} 字</span></div>
          <div class="page-actions"><button class="btn btn-sm" data-action="discard-generated">放弃</button><button class="btn btn-sm btn-primary" data-action="apply-generated">应用并保存为分类标准</button></div>
        </div>
        <div class="small muted mt8">原始需求：${esc(gen.raw_description || '')}</div>
        <div class="grid g3 mt12">
          ${(gen.categories || []).map((c) => `<div class="cat-card" style="border:1px solid var(--line);border-radius:11px;padding:10px;background:rgba(255,255,255,.02)">
            <b>${esc(c.name)}</b><div class="tiny muted">${esc(c.description || '')}</div>
            <div class="kw-wrap">${(c.keywords || []).slice(0, 10).map((k) => `<span class="kw">${esc(k)}</span>`).join('')}</div>
            <div class="tiny dim">采集：${esc((c.resource_types || []).join(' / '))}${c.min_words ? ' · 至少 ' + c.min_words + ' 字' : ''}</div>
          </div>`).join('')}
        </div>
        ${gen.standard ? `<div class="small muted mt12">抓取标准：资源类型 ${esc((gen.standard.target_resource_types || []).join('、'))} · 最少 ${gen.standard.min_words ?? 0} 字 · 相关度阈值 ${gen.standard.relevance_threshold ?? '—'} · 自动翻译：${gen.standard.auto_translate ? '是' : '否'}${gen.standard.notes ? ' · ' + esc(gen.standard.notes) : ''}</div>` : ''}
      </div>` : `<div id="gen-result"></div>`;

    container.innerHTML = `
      <div class="page-head">
        <div>
          <h1 class="page-title">分类标准 <small>自定义分类条件 · 本地关键词自动分类</small></h1>
          <p class="page-sub">每个主题在采集时由本地关键词规则自动归类（不调用大模型、不产生 API 费用）。你可以手动维护分类与关键词；也可以在下方用一句话让大模型生成一套「分类 + 关键词 + 资源类型 + 抓取标准」，确认保存后才生效，采集过程仍然只走本地规则。</p>
        </div>
        <div class="page-actions">
          <button class="btn btn-sm" data-action="refresh">重新加载</button>
          <button class="btn btn-sm btn-primary" data-action="open-cat-modal">＋ 新增分类</button>
        </div>
      </div>

      <div class="card gen-panel">
        <div class="row-between wrap mb8">
          <div class="section-title" style="margin:0">可选：用一句话生成分类标准 <span class="count">仅手动点击时调用 · 当前模型：${esc(model)}</span></div>
          <div class="row wrap" style="gap:6px">
            <button class="chip clickable" data-action="fill-prompt" data-text="我关注 AI 大模型、芯片与消费电子新品：重点抓取科技资讯、产品发布、行业融资，过滤广告和促销，要图片与视频，正文至少 150 字。">示例：科技数码</button>
            <button class="chip clickable" data-action="fill-prompt" data-text="我关注财经与商业：A股、港股、美股行情，公司财报与投融资，宏观政策解读；不要股评荐股和营销软文，要 PDF 研报和 Excel 数据。">示例：财经商业</button>
            <button class="chip clickable" data-action="fill-prompt" data-text="我关注游戏与二次元：新游发布、版本更新、电竞资讯、动漫周边；不要低质搬运和广告，要图片、视频和字幕，正文至少 80 字。">示例：游戏二次元</button>
          </div>
        </div>
        <textarea class="input" id="gen-prompt" placeholder="例如：我关注人工智能与创业投资，想抓取科技媒体的热点新闻、发布会视频和研报 PDF，过滤广告和营销软文，正文至少 100 字……"></textarea>
        <div class="row-between wrap mt12">
          <div class="small dim">生成后可预览，不会直接覆盖现有分类；点击「应用并保存」才生效。采集与翻译过程不会调用大模型。</div>
          <button class="btn btn-primary" id="gen-btn" data-action="gen-categories">✦ 让大模型生成分类标准</button>
        </div>
        ${genHtml}
      </div>

      <div class="section-title">全局抓取标准 <span class="count">所有采集任务共用</span></div>
      <div class="card">
        <div class="form-row"><label class="input-label">目标资源类型（决定抓取哪些附件与文件）</label>
          <div class="row wrap" style="gap:6px">
            ${ALL_RESOURCE_TYPES.map((r) => `<label class="rt-check"><input type="checkbox" class="std-rt" value="${r}" ${target.includes(r) ? 'checked' : ''}>${r}</label>`).join('')}
          </div>
        </div>
        <div class="form-grid">
          <div class="form-row"><label class="input-label">正文最少字数（低于此值仍归档但标记低相关）</label><input class="input" id="std-minwords" type="number" min="0" value="${std.min_words ?? 0}"></div>
          <div class="form-row"><label class="input-label">相关度阈值（0–1，越高越严格）</label><input class="input" id="std-rel" type="number" min="0" max="1" step="0.05" value="${std.relevance_threshold ?? 0.3}"></div>
        </div>
        <div class="form-row"><label class="input-label">补充抓取标准（说明关注领域 / 过滤条件，供人工与手动生成标准参考）</label><textarea class="input" id="std-notes" placeholder="例如：过滤广告、软文和标题党；优先保留原创深度内容；涉及公司财报需保留 PDF 原文">${esc(std.notes || '')}</textarea></div>
        <div class="row-between wrap">
          <label class="switch"><input type="checkbox" id="std-autotrans" ${std.auto_translate !== false ? 'checked' : ''}><span class="track"></span>采集完成后自动翻译为简体中文</label>
          <button class="btn btn-primary" data-action="save-standard">保存抓取标准</button>
        </div>
      </div>

      <div class="section-title">分类列表 <span class="count">${cats.length} 个分类 · 每个主题会被自动归入其中一个</span></div>
      <div class="grid g3">
        ${cats.map((c) => `<div class="card cat-card">
          <div class="row-between">
            <div class="row" style="gap:6px"><span class="badge badge-cyan">${esc(c.name)}</span>${c.name === '其他' ? '<span class="badge badge-dim">兜底分类</span>' : ''}</div>
            <div class="row" style="gap:4px">
              <button class="btn btn-xs" data-action="edit-cat" data-id="${esc(c.id)}">编辑</button>
              ${c.name === '其他' ? '' : `<button class="btn btn-xs btn-danger" data-action="delete-cat" data-id="${esc(c.id)}">删除</button>`}
            </div>
          </div>
          <div class="small muted" style="min-height:34px">${esc(c.description || '暂无描述')}</div>
          <div class="kw-wrap">${(c.keywords || []).map((k) => `<span class="kw">${esc(k)}</span>`).join('')}${(c.exclude_keywords || []).map((k) => `<span class="kw excl">排除:${esc(k)}</span>`).join('')}</div>
          <div class="tiny dim">资源类型：${esc((c.resource_types || []).join(' / '))}${c.min_words ? ' · 至少 ' + c.min_words + ' 字' : ''}</div>
        </div>`).join('')}
        <button class="card hoverable cat-card" style="align-items:center;justify-content:center;min-height:120px;border-style:dashed;cursor:pointer" data-action="open-cat-modal">
          <span style="font-size:22px;color:var(--accent)">＋</span><span class="small">新增自定义分类</span>
        </button>
      </div>
    `;
  }

  async function genCategories() {
    const prompt = ($('#gen-prompt') || {}).value.trim();
    if (!prompt) { toast('请先描述你关注的领域和采集要求', 'err'); return; }
    const btn = $('#gen-btn');
    if (btn) { btn.disabled = true; btn.textContent = '大模型生成中，请稍候…'; }
    try {
      const res = await api('/api/categories/generate', { method: 'POST', body: { prompt } });
      state.generated = res;
      await render({ keepScroll: true });
      const el = $('#gen-result');
      if (el && el.scrollIntoView) el.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
      toast(`已生成 ${res.categories.length} 个分类的抓取标准，可预览后应用`, 'ok');
    } catch (e) {
      toast(e.message, 'err');
      if (btn) { btn.disabled = false; btn.textContent = '✦ 让大模型生成分类标准'; }
    }
  }

  async function applyGenerated() {
    if (!state.generated) return;
    try {
      const res = await api('/api/categories/apply', { method: 'POST', body: { categories: state.generated.categories, standard: state.generated.standard } });
      state.generated = null;
      toast(`已应用并保存 ${res.count} 个分类与新的抓取标准`, 'ok');
      await render({ keepScroll: true });
    } catch (e) { toast(e.message, 'err'); }
  }

  async function saveStandard() {
    const types = $$('.std-rt:checked').map((x) => x.value);
    if (!types.length) { toast('至少选择一种目标资源类型', 'err'); return; }
    try {
      await api('/api/categories/standard', { method: 'PUT', body: {
        target_resource_types: types,
        min_words: parseInt($('#std-minwords').value, 10) || 0,
        relevance_threshold: parseFloat($('#std-rel').value) || 0.3,
        auto_translate: $('#std-autotrans').checked,
        notes: $('#std-notes').value.trim(),
      } });
      toast('抓取标准已保存', 'ok');
      await render({ keepScroll: true });
    } catch (e) { toast(e.message, 'err'); }
  }

  function openCatModal(cat) {
    const c = cat || { name: '', description: '', keywords: [], exclude_keywords: [], resource_types: ['文本', '图片'], min_words: 0 };
    openModal({
      title: cat ? `编辑分类 · ${cat.name}` : '新增自定义分类',
      body: `
        <div class="form-grid">
          <div class="form-row"><label class="input-label">分类名称</label><input class="input" id="cf-name" value="${esc(c.name)}" placeholder="例如：人工智能"></div>
          <div class="form-row"><label class="input-label">正文最少字数（0 表示不限）</label><input class="input" id="cf-min" type="number" min="0" value="${c.min_words || 0}"></div>
        </div>
        <div class="form-row"><label class="input-label">分类描述（供关键词分类与手动生成标准参考）</label><input class="input" id="cf-desc" value="${esc(c.description || '')}" placeholder="例如：AI 大模型、芯片、消费电子、产品发布与行业融资"></div>
        <div class="form-row"><label class="input-label">包含关键词（逗号或顿号分隔）</label><input class="input" id="cf-kw" value="${esc((c.keywords || []).join('、'))}" placeholder="AI、大模型、芯片、手机"></div>
        <div class="form-row"><label class="input-label">排除关键词（命中则降低该分类得分，逗号分隔）</label><input class="input" id="cf-excl" value="${esc((c.exclude_keywords || []).join('、'))}" placeholder="广告、促销、抽奖"></div>
        <div class="form-row"><label class="input-label">关注资源类型</label><div class="row wrap" style="gap:6px">
          ${ALL_RESOURCE_TYPES.map((r) => `<label class="rt-check"><input type="checkbox" class="cf-rt" value="${r}" ${(c.resource_types || []).includes(r) ? 'checked' : ''}>${r}</label>`).join('')}
        </div></div>`,
      foot: `<button class="btn" data-action="close-modal">取消</button><button class="btn btn-primary" data-action="save-cat" data-id="${cat ? esc(cat.id) : ''}">${cat ? '保存修改' : '创建分类'}</button>`,
    });
  }

  async function saveCat(id) {
    const name = $('#cf-name').value.trim();
    if (!name) { toast('分类名称不能为空', 'err'); return; }
    const split = (s) => s.replace(/，/g, ',').replace(/、/g, ',').split(',').map((x) => x.trim()).filter(Boolean);
    const body = {
      name, description: $('#cf-desc').value.trim(),
      keywords: split($('#cf-kw').value), exclude_keywords: split($('#cf-excl').value),
      resource_types: $$('.cf-rt:checked').map((x) => x.value),
      min_words: parseInt($('#cf-min').value, 10) || 0,
    };
    try {
      if (id) await api(`/api/categories/${id}`, { method: 'PUT', body });
      else await api('/api/categories', { method: 'POST', body });
      closeModal();
      toast(id ? '分类已更新' : '分类已创建', 'ok');
      await render({ keepScroll: true });
    } catch (e) { toast(e.message, 'err'); }
  }

  /* ------------------------------------------------------------------ */
  /*  view: 系统设置                                                    */
  /* ------------------------------------------------------------------ */

  async function renderSettings(container, params) {
    const [setRes, engRes] = await Promise.all([api('/api/settings'), api('/api/engines')]);
    state.settings = setRes.settings;
    state.engines = engRes;
    const s = setRes.settings, p = setRes.paths;
    const llmCfg = s.llm || {}, trCfg = s.translate || {}, crCfg = s.crawl || {};
    const trCaps = (engRes.lingua && engRes.lingua.models) || [];
    const keyPh = llmCfg.has_key ? `已保存 ${llmCfg.key_hint || '••••'}（留空保持不变）` : '请输入 API Key，例如 sk-...';

    container.innerHTML = `
      <div class="page-head">
        <div>
          <h1 class="page-title">系统设置 <small>离线翻译 · 爬虫归档 · 可选大模型</small></h1>
          <p class="page-sub">所有配置保存在本地 <span class="mono">data/settings.json</span>。翻译用本地 Argos 机器翻译模型，采集分类用本地关键词规则，都不调用大模型；API Key 仅用于你手动点击「生成分类标准」时，保存在本机且前端只显示脱敏提示。</p>
        </div>
        <div class="page-actions">
          <button class="btn btn-sm" data-action="go" data-view="computer">← 返回我的电脑</button>
          <button class="btn btn-sm btn-primary" data-action="save-settings">保存全部设置</button>
        </div>
      </div>
      <div class="settings-layout">

        <div class="card setting-card" id="sec-llm">
          <div class="row-between"><h3>大模型接入（可选：仅手动生成分类标准）</h3>${llmCfg.has_key ? '<span class="badge badge-green">已配置 API Key</span>' : '<span class="badge badge-orange">未配置 API Key</span>'}</div>
          <div class="desc">仅在分类标准页面点击「让大模型生成分类标准」时才会调用（OpenAI 兼容接口，默认 DeepSeek）。<b>采集自动分类、翻译均完全本地运行，不会调用大模型，也不需要 API Key。</b></div>
          <div class="form-grid">
            <div class="form-row"><label class="input-label">API Key</label><input class="input" id="set-key" type="password" autocomplete="off" placeholder="${esc(keyPh)}"></div>
            <div class="form-row"><label class="input-label">接口地址 Base URL</label><input class="input" id="set-base" value="${esc(llmCfg.base_url || '')}" placeholder="https://api.deepseek.com/v1"></div>
          </div>
          <div class="form-row"><label class="input-label">模型名称</label>
            <div class="row wrap" style="gap:6px">
              <input class="input mono" id="set-model" style="flex:1;min-width:180px" value="${esc(llmCfg.model || '')}" placeholder="deepseek-flash">
              <button class="btn btn-sm" data-action="set-model" data-model="deepseek-flash">deepseek-flash</button>
              <button class="btn btn-sm" data-action="set-model" data-model="deepseek-v4-pro">deepseek-v4-pro</button>
            </div>
          </div>
          <div class="row-between wrap">
            <span class="small dim" id="llm-result">点击「测试连接」发送一条测试消息（仅测试手动生成分类标准用）</span>
            <div class="row"><button class="btn btn-sm" data-action="test-llm">测试连接</button><button class="btn btn-sm btn-primary" data-action="save-settings">保存设置</button></div>
          </div>
        </div>

        <div class="card setting-card" id="sec-lingua">
          <div class="row-between"><h3>离线翻译器（Argos Translate 本地推理）</h3><span class="badge ${engRes.lingua.ok ? 'badge-green' : 'badge-orange'}">v${esc(engRes.lingua.version || '—')} ${engRes.lingua.ok ? '已加载' : '未就绪'}</span></div>
          <div class="desc">使用本地 <b>Argos Translate / CTranslate2</b> 机器翻译模型把文件译为简体中文并保持原格式：Word / Excel / PPT / PDF（回填版式）/ HTML / 字幕 / TXT / Markdown / CSV / JSON。不调用 DeepSeek 或任何大模型 API，无需联网；图片、音视频原样复制到翻译版。</div>
          <div class="form-grid">
            <div class="form-row"><label class="input-label">已就绪语言 → 简体中文（离线模型）</label>
              <div class="input" style="display:flex;align-items:center;overflow:auto;white-space:normal;min-height:38px">${trCaps.length ? esc(trCaps.join('  ｜  ')) : '未读取到已安装语言包（可运行 scripts\\install_argos_models.py）'}</div>
            </div>
            <div class="form-row"><label class="input-label">目标语言</label><input class="input" value="简体中文（各格式保持原排版）" disabled></div>
          </div>
          <div class="form-grid">
            <div class="form-row"><label class="input-label">单文件大小上限（MB，超过则仅复制原文）</label><input class="input" id="set-tr-maxmb" type="number" min="1" max="500" value="${trCfg.max_file_mb ?? 50}"></div>
            <div class="form-row" style="display:flex;align-items:flex-end;gap:18px;padding-bottom:4px">
              <label class="switch"><input type="checkbox" id="set-tr-enabled" ${trCfg.enabled !== false ? 'checked' : ''}><span class="track"></span>启用自动翻译</label>
              <label class="switch"><input type="checkbox" id="set-tr-html" ${trCfg.translate_html !== false ? 'checked' : ''}><span class="track"></span>翻译整页 HTML</label>
            </div>
          </div>
          <div class="row-between wrap">
            <span class="small dim" id="tr-result">${trCaps.length ? '离线语言包：' + esc(trCaps.slice(0, 4).join(' / ')) + ' · 不调用大模型' : '未读取到离线语言包'}</span>
            <div class="row"><button class="btn btn-sm" data-action="test-translate">测试翻译引擎</button><button class="btn btn-sm btn-primary" data-action="save-settings">保存设置</button></div>
          </div>
        </div>

        <div class="card setting-card" id="sec-crawl">
          <div class="row-between"><h3>爬虫与采集设置（Scrapling + ArchiveBox）</h3><span class="badge badge-green">v${esc(engRes.scrapling.version || '0.5.4')}</span></div>
          <div class="desc">Scrapling 负责页面抓取（HTTP 直连 + 隐身浏览器自动降级），ArchiveBox 负责 WARC/HTML/资源 快照归档。</div>
          <div class="form-grid">
            <div class="form-row"><label class="input-label">默认抓取方式</label><select class="input" id="set-mode">
              <option value="auto" ${crCfg.default_mode === 'auto' ? 'selected' : ''}>自动（HTTP 优先，失败切隐身浏览器）</option>
              <option value="http" ${crCfg.default_mode === 'http' ? 'selected' : ''}>HTTP 直连</option>
              <option value="browser" ${crCfg.default_mode === 'browser' ? 'selected' : ''}>隐身浏览器</option>
            </select></div>
            <div class="form-row"><label class="input-label">单页请求超时（秒）</label><input class="input" id="set-timeout" type="number" min="5" max="180" value="${crCfg.request_timeout ?? 25}"></div>
            <div class="form-row"><label class="input-label">默认本次抓取网站数量</label><input class="input" id="set-sites" type="number" min="1" max="100" value="${crCfg.max_sites_per_run ?? 3}"></div>
            <div class="form-row"><label class="input-label">默认每个站点抓取页数</label><input class="input" id="set-pages" type="number" min="1" max="100" value="${crCfg.default_max_pages ?? 4}"></div>
            <div class="form-row"><label class="input-label">单附件大小上限（MB）</label><input class="input" id="set-attmb" type="number" min="1" max="2048" value="${crCfg.max_attachment_mb ?? 80}"></div>
            <div class="form-row"><label class="input-label">每页最多下载图片数</label><input class="input" id="set-img" type="number" min="0" max="200" value="${crCfg.max_images ?? 12}"></div>
            <div class="form-row"><label class="input-label">浏览器动态加载额外等待（毫秒）</label><input class="input" id="set-waitms" type="number" min="0" max="15000" step="500" value="${crCfg.browser_wait_ms ?? 1500}"></div>
            <div class="form-row"><label class="input-label">Cookie 文件（Netscape cookies.txt，留空自动用 data/cookies/cookies.txt）</label><input class="input" id="set-cookiefile" type="text" placeholder="data/cookies/cookies.txt" value="${esc(crCfg.cookies_file || '')}"></div>
            <div class="form-row"><label class="input-label">读取本机浏览器 Cookie（用于 yt-dlp，关闭浏览器后生效）</label><select class="input" id="set-cookiebrowser">
              <option value="" ${!crCfg.cookies_from_browser ? 'selected' : ''}>不使用</option>
              <option value="edge" ${crCfg.cookies_from_browser === 'edge' ? 'selected' : ''}>Microsoft Edge</option>
              <option value="chrome" ${crCfg.cookies_from_browser === 'chrome' ? 'selected' : ''}>Google Chrome</option>
              <option value="firefox" ${crCfg.cookies_from_browser === 'firefox' ? 'selected' : ''}>Firefox</option>
              <option value="brave" ${crCfg.cookies_from_browser === 'brave' ? 'selected' : ''}>Brave</option>
            </select></div>
          </div>
          <div class="desc">音视频下载已接入 <b>yt-dlp</b>（HLS/DASH 分片、临时签名链接、Cookie 登录、数百个视频站点）与 <b>curl_cffi</b>（浏览器 TLS 指纹伪装）；遇到登录/付费墙/验证码时，在浏览器手动登录后导出 cookies.txt 放到 <code>data/cookies/cookies.txt</code> 即可。DRM 加密视频受版权保护，不提供破解。</div>
          <div class="row wrap" style="gap:18px">
            <label class="switch"><input type="checkbox" id="set-abx" ${crCfg.use_archivebox !== false ? 'checked' : ''}><span class="track"></span>启用 ArchiveBox 快照归档（WARC + HTML + 资源）</label>
            <label class="switch"><input type="checkbox" id="set-dl" ${crCfg.download_attachments !== false ? 'checked' : ''}><span class="track"></span>下载图片 / 附件 / 音视频 / 字幕</label>
          </div>
          <div class="row-between mt12"><span class="small dim">修改后点击保存，下一次任务生效。</span><button class="btn btn-sm btn-primary" data-action="save-settings">保存设置</button></div>
        </div>

        <div class="card setting-card" id="sec-engines">
          <h3>引擎状态</h3>
          <div class="desc">点击「测试」会真实调用对应引擎（Scrapling 抓取 example.com、ArchiveBox 检查 CLI、Argos 离线翻译一段测试文本、可选大模型发送一条测试消息）。采集自动分类与翻译不依赖大模型。</div>
          <div class="engine-row" id="sec-scrapling">
            <div class="e-name">Scrapling <span class="badge badge-green">v${esc(engRes.scrapling.version || '0.5.4')}</span></div>
            <div class="e-desc">页面抓取引擎：Fetcher（HTTP）+ StealthyFetcher（隐身浏览器）</div>
            <span class="e-result" id="eng-res-scrapling"></span>
            <button class="btn btn-sm" data-action="test-engine" data-engine="scrapling">测试</button>
          </div>
          <div class="engine-row" id="sec-archivebox">
            <div class="e-name">ArchiveBox <span class="badge ${engRes.archivebox.ok ? 'badge-green' : 'badge-orange'}">${esc(engRes.archivebox.archivebox || '0.9.77')}</span></div>
            <div class="e-desc">网页归档引擎：abx-dl 一次性快照（WARC + HTML + 资源 + 文本 + 哈希），归档库位于 data/archivebox</div>
            <span class="e-result" id="eng-res-archivebox"></span>
            <button class="btn btn-sm" data-action="test-engine" data-engine="archivebox">测试</button>
            <button class="btn btn-sm" data-action="reveal" data-path="${esc(p.archivebox || '')}">打开归档库</button>
          </div>
          <div class="engine-row" id="sec-lingua-row">
            <div class="e-name">Argos Translate 离线翻译器 <span class="badge ${engRes.lingua.ok ? 'badge-green' : 'badge-orange'}">v${esc(engRes.lingua.version || '—')}</span></div>
            <div class="e-desc">多格式文档翻译：本地 CTranslate2 推理，保持原排版输出简体中文，不调用大模型；语言包位于 engines/argos/packages</div>
            <span class="e-result" id="eng-res-lingua"></span>
            <button class="btn btn-sm" data-action="test-engine" data-engine="lingua">测试</button>
          </div>
          <div class="engine-row">
            <div class="e-name">大模型（可选） <span class="badge ${llmCfg.has_key ? 'badge-green' : 'badge-orange'}">${llmCfg.has_key ? '已配置' : '未配置'}</span></div>
            <div class="e-desc">仅手动生成分类标准时使用（采集自动分类/翻译不调用）· 当前模型：<span class="mono">${esc(llmCfg.model || '—')}</span></div>
            <span class="e-result" id="eng-res-llm"></span>
            <button class="btn btn-sm" data-action="test-engine" data-engine="llm">测试</button>
          </div>
        </div>

        <div class="card setting-card" id="sec-archivebox">
          <h3>数据与目录</h3>
          <div class="desc">以下目录均为本机真实路径，点击「打开」会在资源管理器中定位。</div>
          <div class="path-row"><span class="p-label">项目根目录</span><span class="p-val">${esc(p.root)}</span><button class="btn btn-xs" data-action="reveal" data-path="${esc(p.root)}">打开</button></div>
          <div class="path-row"><span class="p-label">内容库（输出）</span><span class="p-val">${esc(p.output)}</span><button class="btn btn-xs" data-action="reveal" data-path="${esc(p.output)}">打开</button><button class="btn btn-xs" data-action="go" data-view="library">浏览</button></div>
          <div class="path-row"><span class="p-label">数据目录</span><span class="p-val">${esc(p.data)}</span><button class="btn btn-xs" data-action="reveal" data-path="${esc(p.data)}">打开</button></div>
          <div class="path-row"><span class="p-label">ArchiveBox 库</span><span class="p-val">${esc(p.archivebox)}</span><button class="btn btn-xs" data-action="reveal" data-path="${esc(p.archivebox)}">打开</button></div>
          <div class="path-row"><span class="p-label">离线翻译引擎（Argos）</span><span class="p-val">${esc(p.argos || p.lingua)}</span><button class="btn btn-xs" data-action="reveal" data-path="${esc(p.argos || p.lingua)}">打开</button></div>
        </div>

      </div>
    `;

    if (params.section) {
      setTimeout(() => {
        const map = { llm: 'sec-llm', lingua: 'sec-lingua', scrapling: 'sec-scrapling', archivebox: 'sec-archivebox', crawl: 'sec-crawl' };
        const el = document.getElementById(map[params.section] || ('sec-' + params.section));
        if (el) { el.scrollIntoView({ behavior: 'smooth', block: 'center' }); el.classList.add('flash-highlight'); setTimeout(() => el.classList.remove('flash-highlight'), 1800); }
      }, 80);
    }
  }

  async function saveSettings() {
    const val = (id) => { const e = $(id); return e ? e.value.trim() : undefined; };
    const num = (id) => { const v = val(id); return v === undefined ? undefined : (parseFloat(v) || 0); };
    const chk = (id) => { const e = $(id); return e ? e.checked : undefined; };
    const payload = {
      llm: { base_url: val('#set-base'), model: val('#set-model') },
      translate: { max_file_mb: num('#set-tr-maxmb'), enabled: chk('#set-tr-enabled'), translate_html: chk('#set-tr-html') },
      crawl: {
        default_mode: val('#set-mode'), request_timeout: num('#set-timeout'), max_sites_per_run: num('#set-sites'),
        default_max_pages: num('#set-pages'), max_attachment_mb: num('#set-attmb'), max_images: num('#set-img'),
        use_archivebox: chk('#set-abx'), download_attachments: chk('#set-dl'),
        browser_wait_ms: num('#set-waitms'), cookies_file: val('#set-cookiefile'), cookies_from_browser: val('#set-cookiebrowser'),
      },
    };
    Object.keys(payload.llm).forEach((k) => payload.llm[k] === undefined && delete payload.llm[k]);
    Object.keys(payload.translate).forEach((k) => payload.translate[k] === undefined && delete payload.translate[k]);
    Object.keys(payload.crawl).forEach((k) => payload.crawl[k] === undefined && delete payload.crawl[k]);
    const keyEl = $('#set-key');
    if (keyEl && keyEl.value.trim()) payload.llm.api_key = keyEl.value.trim();
    try {
      const res = await api('/api/settings', { method: 'PUT', body: { settings: payload } });
      state.settings = res.settings;
      if (keyEl) {
        keyEl.value = '';
        const l = res.settings.llm;
        keyEl.placeholder = l.has_key ? `已保存 ${l.key_hint || '••••'}（留空保持不变）` : '请输入 API Key，例如 sk-...';
      }
      toast('设置已保存', 'ok');
      try { await loadOverview(); } catch (e) { /* ignore */ }
      if (state.view === 'settings') {
        const eng = await api('/api/engines');
        state.engines = eng;
        const llmBadge = $('#sec-llm .badge');
        if (llmBadge) { llmBadge.textContent = res.settings.llm.has_key ? '已配置 API Key' : '未配置 API Key'; llmBadge.className = 'badge ' + (res.settings.llm.has_key ? 'badge-green' : 'badge-orange'); }
      }
    } catch (e) { toast(e.message, 'err'); }
  }

  async function testLlm() {
    const el = $('#llm-result');
    if (el) { el.textContent = '正在测试…'; el.style.color = 'var(--muted)'; }
    try {
      const r = await api('/api/settings/test-llm', { method: 'POST' });
      if (el) { el.textContent = r.ok ? `连接成功：${r.reply}（${r.ms}ms）` : `连接失败：${String(r.error || '').slice(0, 160)}`; el.style.color = r.ok ? 'var(--green)' : 'var(--orange)'; }
      toast(r.ok ? '大模型连接成功' : '大模型连接失败', r.ok ? 'ok' : 'err');
    } catch (e) { if (el) el.textContent = '测试失败：' + e.message; toast(e.message, 'err'); }
  }

  async function testTranslate() {
    const el = $('#tr-result');
    if (el) { el.textContent = '正在调用本地 Argos 离线翻译器测试（无需联网/大模型，约需数秒）…'; el.style.color = 'var(--muted)'; }
    try {
      const r = await api('/api/settings/test-translate', { method: 'POST' });
      if (el) { el.textContent = r.ok ? `翻译测试通过 · v${r.version || ''} · ${r.elapsed || 0}s · 输出 ${r.reply || ''}（${r.status || 'translated'}）` : `翻译测试失败：${String(r.error || '').slice(0, 180)}`; el.style.color = r.ok ? 'var(--green)' : 'var(--orange)'; }
      toast(r.ok ? '翻译引擎测试通过' : '翻译引擎测试失败', r.ok ? 'ok' : 'err');
    } catch (e) { if (el) el.textContent = '测试失败：' + e.message; toast(e.message, 'err'); }
  }

  async function testEngine(engine, btn) {
    const el = document.getElementById('eng-res-' + engine);
    const old = btn ? btn.textContent : '';
    if (btn) { btn.disabled = true; btn.textContent = '测试中…'; }
    if (el) { el.textContent = '测试中…'; el.classList.remove('err'); }
    try {
      const r = await api('/api/engines/test', { method: 'POST', body: { engine } });
      if (el) { el.textContent = (r.ok ? '✓ ' : '✗ ') + String(r.detail || ''); el.classList.toggle('err', !r.ok); }
      toast(r.ok ? `${engine} 测试通过` : `${engine} 测试失败`, r.ok ? 'ok' : 'err');
    } catch (e) {
      if (el) { el.textContent = '✗ ' + e.message; el.classList.add('err'); }
      toast(e.message, 'err');
    } finally {
      if (btn) { btn.disabled = false; btn.textContent = old || '测试'; }
    }
  }

  /* ------------------------------------------------------------------ */
  /*  actions                                                           */
  /* ------------------------------------------------------------------ */

  async function handleAction(el, e) {
    const a = el.dataset.action;
    const id = el.dataset.id || '';
    switch (a) {
      case 'go': {
        const params = {};
        if (el.dataset.section) params.section = el.dataset.section;
        if (el.dataset.date) params.date = el.dataset.date;
        if (el.dataset.q) params.q = el.dataset.q;
        go(el.dataset.view || 'computer', params);
        break;
      }
      case 'refresh': render({ keepScroll: true }); break;
      case 'close-modal': closeModal(); break;
      case 'run-confirm': { const cb = window.__confirmCb; window.__confirmCb = null; closeModal(); if (cb) await cb(); break; }
      case 'select-date': go('library', el.dataset.date ? { date: el.dataset.date } : {}); break;
      case 'open-topic': go('library', { date: el.dataset.date, topic: el.dataset.topic, tab: el.dataset.tab || '' }); break;
      case 'open-task': state.activeTaskId = id; go('tasks', { task: id }); break;
      case 'open-url': { try { await api('/api/open-url', { method: 'POST', body: { url: el.dataset.url } }); toast('已在浏览器打开链接', 'ok'); } catch (err) { toast(err.message, 'err'); } break; }
      case 'reveal': { try { await api('/api/reveal', { method: 'POST', body: { path: el.dataset.path || '' } }); } catch (err) { toast(err.message, 'err'); } break; }

      /* computer */
      case 'quick-add-site': state.autoAdd = true; go('sites', { add: '1' }); break;
      case 'run-all-hot': await runAllHot(); break;

      /* sites */
      case 'toggle-site-select': {
        if (state.selectedSites.has(id)) state.selectedSites.delete(id); else state.selectedSites.add(id);
        await render({ keepScroll: true, silent: true });
        break;
      }
      case 'select-all-sites': {
        if (state.selectedSites.size === state.sites.length) state.selectedSites = new Set();
        else state.selectedSites = new Set(state.sites.map((s) => s.id));
        await render({ keepScroll: true, silent: true });
        break;
      }
      case 'run-selected-sites': await runSelectedSites(); break;
      case 'run-site': await runSite(id); break;
      case 'edit-site': { const s = state.sites.find((x) => x.id === id); if (s) openSiteModal(s); break; }
      case 'save-site': await saveSite(id); break;
      case 'delete-site': {
        const s = state.sites.find((x) => x.id === id);
        confirmModal('删除站点', `确定删除站点「${s ? s.name : id}」吗？已归档的内容不会被删除，仅移除该采集配置。`, '确认删除', async () => {
          try { await api(`/api/sites/${id}`, { method: 'DELETE' }); state.selectedSites.delete(id); toast('站点已删除', 'ok'); await loadOverview(); render({ keepScroll: true, silent: true }); } catch (err) { toast(err.message, 'err'); }
        });
        break;
      }

      /* tasks */
      case 'cancel-task': { try { await api(`/api/tasks/${id}/cancel`, { method: 'POST' }); toast('已请求停止任务，将在当前步骤完成后停止', 'ok'); render({ keepScroll: true, silent: true }); } catch (err) { toast(err.message, 'err'); } break; }
      case 'clear-tasks': {
        confirmModal('清空已完成任务', '将清空任务列表中所有「已完成 / 失败 / 已停止 / 被中断」的记录（不影响已归档的内容库文件）。', '确认清空', async () => {
          try { const r = await api('/api/tasks/clear', { method: 'POST' }); toast(`已清理 ${r.removed} 条任务记录`, 'ok'); state.activeTaskId = null; go('tasks'); } catch (err) { toast(err.message, 'err'); }
        });
        break;
      }

      /* hot */
      case 'open-hot-modal': openHotModal(null); break;
      case 'edit-hot': { const s = state.hotSources.find((x) => x.id === id); if (s) openHotModal(s); break; }
      case 'save-hot': await saveHot(id); break;
      case 'delete-hot': {
        const s = state.hotSources.find((x) => x.id === id);
        confirmModal('删除热点源', `确定删除热点源「${s ? s.name : id}」吗？`, '确认删除', async () => {
          try { await api(`/api/hot/sources/${id}`, { method: 'DELETE' }); toast('热点源已删除', 'ok'); render({ keepScroll: true, silent: true }); } catch (err) { toast(err.message, 'err'); }
        });
        break;
      }
      case 'preview-hot': await previewHot(id); break;
      case 'run-hot-one': await runHotOne(id); break;

      /* schedules */
      case 'open-schedule-modal': openScheduleModal(null); break;
      case 'edit-schedule': { const s = state.schedules.find((x) => x.id === id); if (s) openScheduleModal(s); break; }
      case 'save-schedule': await saveSchedule(id); break;
      case 'delete-schedule': {
        const s = state.schedules.find((x) => x.id === id);
        confirmModal('删除定时任务', `确定删除定时任务「${s ? s.name : id}」吗？删除后后台将不再按计划执行。`, '确认删除', async () => {
          try { await api(`/api/schedules/${id}`, { method: 'DELETE' }); toast('定时任务已删除', 'ok'); render({ keepScroll: true, silent: true }); } catch (err) { toast(err.message, 'err'); }
        });
        break;
      }
      case 'run-schedule': {
        try { const r = await api(`/api/schedules/${id}/run`, { method: 'POST' }); toast('已创建定时任务对应的采集任务', 'ok'); go('tasks', { task: r.task_id }); } catch (err) { toast(err.message, 'err'); }
        break;
      }
      case 'set-cron': { const input = $('#sc-cron'); if (input) input.value = el.dataset.cron; break; }

      /* library */
      case 'apply-lib-filter': applyLibFilter(); break;
      case 'reset-lib-filter': go('library', state.params.date ? { date: state.params.date } : {}); break;
      case 'preview-file': await previewFile(el.dataset.path); break;
      case 'translate-topic': {
        const date = el.dataset.date, topic = el.dataset.topic;
        try { const r = await api(`/api/topic/${encodeURIComponent(date)}/${encodeURIComponent(topic)}/translate`, { method: 'POST' }); toast('已创建翻译任务', 'ok'); go('tasks', { task: r.task_id }); } catch (err) { toast(err.message, 'err'); }
        break;
      }
      case 'reclassify-topic': {
        const date = el.dataset.date, topic = el.dataset.topic;
        try { await api(`/api/topic/${encodeURIComponent(date)}/${encodeURIComponent(topic)}/reclassify`, { method: 'POST' }); toast('已按最新分类标准重新分类', 'ok'); await render({ keepScroll: true, silent: true }); } catch (err) { toast(err.message, 'err'); }
        break;
      }

      /* categories */
      case 'fill-prompt': { const t = $('#gen-prompt'); if (t) { t.value = el.dataset.text || ''; t.focus(); } break; }
      case 'gen-categories': await genCategories(); break;
      case 'apply-generated': await applyGenerated(); break;
      case 'discard-generated': state.generated = null; await render({ keepScroll: true, silent: true }); break;
      case 'save-standard': await saveStandard(); break;
      case 'open-cat-modal': openCatModal(null); break;
      case 'edit-cat': { const c = (state.categories.categories || []).find((x) => x.id === id); if (c) openCatModal(c); break; }
      case 'save-cat': await saveCat(id); break;
      case 'delete-cat': {
        const c = (state.categories.categories || []).find((x) => x.id === id);
        confirmModal('删除分类', `确定删除分类「${c ? c.name : id}」吗？已归档主题的分类名称不会被修改。`, '确认删除', async () => {
          try { await api(`/api/categories/${id}`, { method: 'DELETE' }); toast('分类已删除', 'ok'); await render({ keepScroll: true, silent: true }); } catch (err) { toast(err.message, 'err'); }
        });
        break;
      }

      /* settings */
      case 'save-settings': await saveSettings(); break;
      case 'test-llm': await testLlm(); break;
      case 'test-translate': await testTranslate(); break;
      case 'test-engine': await testEngine(el.dataset.engine, el); break;
      case 'set-model': { const m = $('#set-model'); if (m) { m.value = el.dataset.model; toast('已填入模型名，点击「保存设置」生效', 'ok'); } break; }
      default: break;
    }
  }

  async function previewFile(path) {
    openModal({
      title: '文件预览', body: '<div class="empty">加载中…</div>', wide: true,
      foot: `<button class="btn" data-action="close-modal">关闭</button><button class="btn" data-action="reveal" data-path="${esc(path)}">打开所在位置</button><a class="btn btn-primary" href="/api/raw?path=${encodeURIComponent(path)}&download=1" target="_blank" rel="noopener">下载原文件</a>`,
    });
    try {
      const f = await api('/api/file?path=' + encodeURIComponent(path));
      let body = '';
      if (f.kind === 'text') body = `<div class="small muted mb8">${esc(path)} · ${fmtBytes(f.size)}${f.truncated ? ' · 文件较大，仅显示前 200KB' : ''}</div><pre class="preview-text">${esc(f.content)}</pre>`;
      else if (f.kind === 'image') body = `<div class="small muted mb8">${esc(path)} · ${fmtBytes(f.size)}</div><img class="preview-img" alt="${esc(f.name)}" src="${esc(f.raw_url)}">`;
      else if (f.kind === 'pdf') body = `<div class="small muted mb8">${esc(path)} · ${fmtBytes(f.size)}</div><iframe class="preview-frame" src="${esc(f.raw_url)}" title="PDF 预览"></iframe>`;
      else if (f.kind === 'video') body = `<div class="small muted mb8">${esc(path)} · ${fmtBytes(f.size)}</div><video class="preview-media" controls src="${esc(f.raw_url)}"></video>`;
      else if (f.kind === 'audio') body = `<div class="small muted mb8">${esc(path)} · ${fmtBytes(f.size)}</div><audio style="width:100%" controls src="${esc(f.raw_url)}"></audio>`;
      else body = `<div class="empty"><div class="big">${esc(f.name)}</div><div class="small mb12">${fmtBytes(f.size)} · 该文件类型暂不支持内嵌预览，可下载后用本机程序打开</div><a class="btn btn-primary" href="${esc(f.raw_url)}&download=1" target="_blank" rel="noopener">下载文件</a></div>`;
      $('#modal-body').innerHTML = body;
    } catch (e) {
      $('#modal-body').innerHTML = `<div class="empty"><div class="big">预览失败</div><div class="small">${esc(e.message)}</div></div>`;
    }
  }

  /* ------------------------------------------------------------------ */
  /*  delegated events                                                  */
  /* ------------------------------------------------------------------ */

  document.addEventListener('click', (e) => {
    const el = e.target.closest('[data-action]');
    if (!el) return;
    if (el.disabled) return;
    if (e.target.closest('a[href]') && el.tagName === 'A') return;
    e.preventDefault();
    handleAction(el, e).catch((err) => { console.error(err); toast(err.message || String(err), 'err'); });
  });

  document.addEventListener('change', async (e) => {
    const el = e.target.closest('[data-change]');
    if (!el) return;
    const kind = el.dataset.change;
    const id = el.dataset.id;
    try {
      if (kind === 'site-field') {
        const body = {}; body[el.dataset.field] = el.checked;
        await api(`/api/sites/${id}`, { method: 'PUT', body });
        toast('站点设置已保存', 'ok');
        const s = state.sites.find((x) => x.id === id); if (s) s[el.dataset.field] = el.checked;
        await render({ keepScroll: true, silent: true });
      } else if (kind === 'hot-field') {
        const body = {}; body[el.dataset.field] = el.checked;
        await api(`/api/hot/sources/${id}`, { method: 'PUT', body });
        toast('热点源已更新', 'ok');
        const s = state.hotSources.find((x) => x.id === id); if (s) s[el.dataset.field] = el.checked;
        await render({ keepScroll: true, silent: true });
      } else if (kind === 'hot-max') {
        const v = Math.max(1, Math.min(50, parseInt(el.value, 10) || 5));
        el.value = v;
        await api(`/api/hot/sources/${id}`, { method: 'PUT', body: { max_items: v } });
        toast(`每次抓取条数已设为 ${v}`, 'ok');
      } else if (kind === 'schedule-enabled') {
        await api(`/api/schedules/${id}`, { method: 'PUT', body: { enabled: el.checked } });
        toast(el.checked ? '定时任务已启用' : '定时任务已暂停', 'ok');
        await render({ keepScroll: true, silent: true });
      } else if (kind === 'schedule-type') {
        state.modalTargetIds = $$('.sc-target:checked').map((x) => x.value);
        const box = $('#sc-targets');
        if (box) box.innerHTML = scheduleTargetsHtml(el.value, state.modalTargetIds);
      } else if (kind === 'apply-lib-filter') {
        applyLibFilter();
      }
    } catch (err) { toast(err.message, 'err'); await render({ keepScroll: true, silent: true }); }
  });

  document.addEventListener('input', (e) => {
    if (e.target && e.target.id === 'run-count') state.runCount = e.target.value;
  });

  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && !$('#modal-mask').hidden) { closeModal(); return; }
    if (e.key !== 'Enter') return;
    const t = e.target;
    if (t && t.id === 'global-search') {
      const q = t.value.trim();
      go('library', q ? { q } : {});
    } else if (t && t.dataset && t.dataset.enter) {
      e.preventDefault();
      if (t.dataset.enter === 'apply-lib-filter') applyLibFilter();
    }
  });

  $('#modal-mask').addEventListener('click', (e) => { if (e.target.id === 'modal-mask') closeModal(); });

  /* ------------------------------------------------------------------ */
  /*  polling                                                           */
  /* ------------------------------------------------------------------ */

  let pollTick = 0;
  setInterval(async () => {
    if (document.hidden) return;
    pollTick++;
    try {
      if (state.view === 'tasks') {
        const running = (state.tasks || []).some((t) => ['queued', 'running'].includes(t.status));
        if (running && $('#modal-mask').hidden) await render({ keepScroll: true, silent: true });
      } else if (state.view === 'computer' && pollTick % 4 === 0 && $('#modal-mask').hidden) {
        await render({ keepScroll: true, silent: true });
      }
    } catch (e) { /* ignore polling errors */ }
  }, 2000);

  window.addEventListener('hashchange', () => render());

  /* ------------------------------------------------------------------ */
  /*  boot                                                              */
  /* ------------------------------------------------------------------ */

  async function boot() {
    initNav();
    startClock();
    if (!location.hash) history.replaceState(null, '', '#/computer');
    try { await loadOverview(); } catch (e) { console.warn('overview load failed', e); }
    await render();
  }

  window.HotVault = { go, render, state };
  boot();
})();