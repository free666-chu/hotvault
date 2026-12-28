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
    fileTypes: null,
    settings: null, engines: null,
    videoInfo: null, videoJobs: [],
    modalSchedule: null, modalTargetIds: [],
  };

  const NAV = [
    { view: 'computer', label: '我的电脑', icon: '<rect x="3" y="4" width="18" height="12" rx="2"/><path d="M8 20h8M12 16v4"/>' },
    { view: 'sites', label: '站点采集', icon: '<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3a14 14 0 0 1 0 18M12 3a14 14 0 0 0 0 18"/>' },
    { view: 'tasks', label: '任务中心', icon: '<path d="M8 6h13M8 12h13M8 18h13"/><circle cx="3.5" cy="6" r="1.2"/><circle cx="3.5" cy="12" r="1.2"/><circle cx="3.5" cy="18" r="1.2"/>' },
    { view: 'schedules', label: '热点与定时', icon: '<circle cx="12" cy="13" r="8"/><path d="M12 9v4l2.5 2.5M9 2h6"/>' },
    { view: 'library', label: '内容库', icon: '<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2Z"/>' },
    { view: 'filetypes', label: '文件分类', icon: '<path d="M4 4h7v7H4zM13 4h7v7h-7zM4 13h7v7H4zM13 13h7v7h-7z"/>' },
    { view: 'videotrans', label: '视频剪辑与翻译', icon: '<rect x="2.5" y="5" width="13" height="14" rx="2"/><path d="m15.5 10 5-3v10l-5-3z"/>' },
    { view: 'categories', label: '分类标准', icon: '<path d="M20.6 13.4 11 3.8H4v7l9.6 9.6a2 2 0 0 0 2.8 0l4.2-4.2a2 2 0 0 0 0-2.8Z"/><circle cx="7.5" cy="7.5" r="1.2"/>' },
    { view: 'settings', label: '系统设置', icon: '<circle cx="12" cy="12" r="3"/><path d="M12 2v3M12 19v3M4.2 4.2l2.1 2.1M17.7 17.7l2.1 2.1M2 12h3M19 12h3M4.2 19.8l2.1-2.1M17.7 6.3l2.1-2.1"/>' },
  ];

  const VIEW_TITLE = {
    computer: '我的电脑', sites: '站点采集', tasks: '任务中心', schedules: '热点与定时',
    library: '内容库', filetypes: '文件分类', videotrans: '视频剪辑与翻译', categories: '分类标准', settings: '系统设置',
  };

  const TASK_STATUS = { queued: '排队中', running: '运行中', done: '已完成', failed: '失败', cancelled: '已停止', interrupted: '被中断' };
  const TASK_TYPE = { sites: '站点采集', hot: '热点采集', translate: '主题翻译' };
  const HOT_KINDS = { auto: '自动识别', weibo: '微博热搜', zhihu: '知乎热榜', baidu: '百度热搜', bilibili: 'B站热门', toutiao: '头条热榜', rss: 'RSS / 新闻聚合', json: 'JSON 接口', html: 'HTML 列表', roblox: 'Roblox 热门榜', steam: 'Steam 商店榜', netflix: 'Netflix Tudum', dailymotion: 'Dailymotion 热门', wattpad: 'Wattpad 热门', issuu: 'Issuu 趋势', stackexchange: 'Stack Exchange 热门' };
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
      filetypes: '按文件类型自动归类 · 图片 / 视频 / Word / PDF / 网页 / 文本',
      videotrans: '视频剪辑 · 音色学习 · 翻译配音 · 一体化工作区',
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
      else if (view === 'filetypes') await renderFileTypes(container, params);
      else if (view === 'videotrans') await renderVideoTrans(container, params);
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
      { key: 'scrapling', name: 'Scrapling', ok: !!en.scrapling.ok, section: 'scrapling', view: 'settings' },
      { key: 'archivebox', name: 'ArchiveBox', ok: !!en.archivebox.ok, section: 'archivebox', view: 'settings' },
      { key: 'lingua', name: 'Argos离线翻译', ok: !!en.lingua.ok, section: 'lingua', view: 'settings' },
      { key: 'videotrans', name: '视频翻译', ok: !!en.videotrans.ok, section: 'videotrans', view: 'videotrans' },
      { key: 'llm', name: '大模型(可选)', ok: !!en.llm.ok, section: 'llm', view: 'settings' },
    ];
    const chips = $('#engine-chips');
    if (chips) chips.innerHTML = items.map((i) => `<button class="chip-engine ${i.ok ? 'on' : 'off'}" data-action="go" data-view="${i.view}" data-section="${i.section}" title="${i.ok ? '引擎就绪' : '未就绪 / 未配置'}"><i></i>${i.name}</button>`).join('');
    const mini = $('#sidebar-engines');
    if (mini) mini.innerHTML = items.map((i) => `<span class="engine-dot ${i.ok ? 'on' : 'off'}" data-action="go" data-view="${i.view}" data-section="${i.section}" title="${i.name}">${i.name}</span>`).join('');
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
              ${s.profile ? `<span class="badge badge-green" title="${esc(s.profile.strategy)}">专属解析：${esc(s.profile.label)}</span>` : ''}
              ${s.category_hint ? `<span class="badge badge-violet">分类提示：${esc(s.category_hint)}</span>` : ''}
              ${s.enabled ? '' : '<span class="badge badge-dim">已停用</span>'}
            </div>
            <div class="site-url" data-action="open-url" data-url="${esc(s.url)}" title="在浏览器打开 ${esc(s.url)}">${esc(s.url)}</div>
            ${s.profile ? `<div class="small muted" style="margin-top:4px;line-height:1.5">策略：${esc(s.profile.strategy)}</div>` : ''}
          </div>
        </div>
        <div class="site-meta small muted">
          <span>抓取数量上限 <b style="color:#9fe8ff">${s.max_pages} 页</b></span>
          <span>· 子域名 <b style="color:#9fe8ff">${s.include_subdomains !== false ? '同时抓取' : '不抓取'}</b></span>
          <span>· 累计主题 ${s.topic_count || 0}</span>
          <span>· 上次运行 ${s.last_run ? fmtTime(s.last_run) + (s.last_status === 'failed' ? '（失败）' : '') : '尚未运行'}</span>
        </div>
        <div class="row wrap" style="gap:14px">
          <label class="switch sm"><input type="checkbox" data-change="site-field" data-id="${esc(s.id)}" data-field="include_subdomains" ${s.include_subdomains !== false ? 'checked' : ''}><span class="track"></span>同时抓取子域名</label>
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
          <h1 class="page-title">站点采集 <small>自定义网站 · 自定义名称 · 自定义抓取数量 · 同时抓取子域名</small></h1>
          <p class="page-sub">每个站点按专属策略抓取最多 N 条真实内容（已为 13 个常见站点分别配置 RSS / 浏览器渲染 / yt-dlp / 公开接口 / 趋势榜 / 官方摘要等路径），自动剔除导航、页脚、登录壳等无意义页面，自动下载图片/附件/音视频/字幕，自动翻译为简体中文并按日期归档到「主题/原版 + 翻译版」。</p>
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
    const s = site || { name: '', url: '', mode: 'auto', max_pages: 3, category_hint: '', translate: true, attachments: true, include_subdomains: true, enabled: true };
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
        <div class="form-row"><label class="input-label">分类提示（可选，引导本地关键词规则优先归入指定分类）</label><select class="input" id="sf-hint">
          <option value="">不指定（交给本地关键词自动判断）</option>
          ${cats.map((c) => `<option value="${esc(c.name)}" ${s.category_hint === c.name ? 'selected' : ''}>${esc(c.name)}</option>`).join('')}
        </select></div>
        <div class="row wrap" style="gap:18px;margin-top:8px">
          <label class="switch"><input type="checkbox" id="sf-subdomains" ${s.include_subdomains !== false ? 'checked' : ''}><span class="track"></span>同时抓取子域名（如 blog./news./m.）</label>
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
      include_subdomains: $('#sf-subdomains').checked,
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

      <div class="section-title">热点源 <span class="count">${state.hotSources.length} 个 · 启用 ${state.hotSources.filter((s) => s.enabled !== false).length} 个 · 支持国内热榜 / 海外娱乐平台 / RSS / 自定义</span></div>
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

  function matchTopic(t, q, cat, src, quality) {
    if (cat && t.category !== cat) return false;
    if (src && t.source_type !== src) return false;
    const qlvl = (t.quality || {}).level || '';
    if (quality === 'valid' && !['ok', 'video', 'feed', 'trend'].includes(qlvl)) return false;
    if (quality === 'low' && !['low', 'summary', 'fallback'].includes(qlvl)) return false;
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
    const quality = params.quality || 'valid';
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
        const topics = (d.topics || []).filter((t) => matchTopic(t, ql, cat, src, quality));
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
      sourceDates.forEach((d) => (d.topics || []).forEach((t) => { if (matchTopic(t, ql, cat, src, quality)) list.push({ ...t, date: t.date || d.date }); }));
      const qLevelBadge = (t) => {
        const lv = (t.quality || {}).level || '';
        if (lv === 'summary' || lv === 'fallback') return '<span class="badge badge-orange">仅摘要/回退</span>';
        if (lv === 'low') return '<span class="badge badge-red">无有效正文</span>';
        if (lv === 'feed') return '<span class="badge badge-cyan">官方摘要 / 资讯</span>';
        if (lv === 'trend') return '<span class="badge badge-cyan">趋势榜数据</span>';
        return '';
      };
      const cardsHtml = list.map((t) => `
        <div class="card hoverable topic-card" data-action="open-topic" data-date="${esc(t.date)}" data-topic="${esc(t.topic)}">
          <div class="row wrap" style="gap:6px">${categoryBadge(t.category)}${sourceBadge(t.source_type)}<span class="badge badge-dim">${esc(t.date)}</span>${qLevelBadge(t)}</div>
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
          <select class="input" id="lib-quality" data-change="apply-lib-filter" title="按正文质量筛选">
            <option value="valid" ${quality === 'valid' ? 'selected' : ''}>仅有效正文（推荐）</option>
            <option value="all" ${quality === 'all' ? 'selected' : ''}>全部质量</option>
            <option value="low" ${quality === 'low' ? 'selected' : ''}>仅低质/回退条目</option>
          </select>
          <button class="btn btn-sm btn-primary" data-action="apply-lib-filter">筛选</button>
          <button class="btn btn-sm" data-action="reset-lib-filter">重置</button>
          <button class="btn btn-sm" data-action="cleanup-library" title="把 ArchiveBox 整站镜像的 JS/CSS/字体等程序文件移到 data/archivebox，不删除">清理程序文件</button>
          <button class="btn btn-sm" data-action="cleanup-silent-videos" title="把没有音轨或完全静音的视频移到 data/archivebox/silent_videos_quarantine，不删除">清理无声视频</button>
          <span class="small muted">共 <b style="color:#9fe8ff">${list.length}</b> 个主题${quality === 'valid' ? '（已隐藏低质/回退条目）' : ''}</span>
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
          <button class="btn btn-sm" data-action="go" data-view="filetypes">按文件类型分类</button>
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
    const abxText = abx.location && abx.skipped ? '已移出内容库（' + abx.location + '）' : abx.ok ? '已存档（WARC + HTML）' : abx.skipped ? '已跳过（默认不抓整站镜像，避免程序文件污染）' : abx.error ? '失败：' + String(abx.error).slice(0, 30) : '未存档';
    const q = m.quality || {};
    const qLevel = q.level || '';
    const qBadge = qLevel === 'summary' ? '<span class="badge badge-orange">仅页面摘要（正文为导航/脚本壳）</span>'
      : qLevel === 'low' ? '<span class="badge badge-red">无有效正文</span>'
      : qLevel === 'video' ? '<span class="badge badge-green">视频页元数据</span>'
      : qLevel === 'feed' ? '<span class="badge badge-cyan">官方 RSS 摘要 / 资讯</span>'
      : qLevel === 'trend' ? '<span class="badge badge-cyan">趋势榜数据</span>'
      : qLevel === 'fallback' ? '<span class="badge badge-orange">段落回退抽取</span>' : '';
    const qText = { ok: '正文有效（主体内容抽取成功）', video: '视频页：提取频道/发布时间/时长/简介', feed: '官方 RSS 摘要 / 资讯：原站不可直抓，保存标题、摘要、发布时间与配图', trend: '趋势榜数据：X 首页登录墙，保存话题、排名、讨论量与搜索链接', fallback: '回退段落抽取', summary: '仅页面摘要：页面主体是导航、页脚或脚本壳，未抓到有效正文', low: '无有效正文（已保留原网页快照）' }[qLevel] || '—';

    return `
      <div class="row wrap mb12" style="gap:8px">
        <button class="btn btn-sm" data-action="select-date" data-date="${esc(date)}">← 返回 ${esc(date)} 列表</button>
        <button class="btn btn-sm" data-action="select-date" data-date="">全部日期</button>
      </div>
      <div class="card detail-hero">
        <div class="row wrap" style="gap:6px">
          ${categoryBadge(m.category)}${sourceBadge(m.source_type)}<span class="badge badge-dim">${esc(date)}</span>
          ${qBadge}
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
          <div class="meta-box"><div class="k">正文质量</div><div class="v small">${esc(qText)}</div></div>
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
    const quality = ($('#lib-quality') || {}).value || 'valid';
    go('library', { date: state.params.date || '', q, cat, src, quality });
  }

  /* ------------------------------------------------------------------ */
  /*  view: 文件分类（按文件类型）                                      */
  /* ------------------------------------------------------------------ */

  const FT_COLORS = {
    word: '#7ca7ff', pdf: '#ff8a9b', image: '#ffc26e', video: '#ff9edb',
    audio: '#c4a6ff', subtitle: '#7fe3f0', web: '#79b8ff', text: '#9fb6d6',
    excel: '#7fe8b8', ppt: '#ffab73', data: '#d8a6ff', archive: '#f59bc1', other: '#9ca3af',
  };

  function ftColor(key) { return FT_COLORS[key] || '#9ca3af'; }

  function ftFileRow(f) {
    const c = ftColor(f.type_key);
    const sub = [f.date, f.topic_title || f.topic, f.variant_name, f.sub].filter(Boolean).join(' · ');
    return `<div class="file-row ft-file-row">
      <span class="kind-badge ft-kind-badge" style="color:${c};border-color:${c}55;background:${c}14" title="${esc(f.ext || '无扩展名')}">${esc(f.type_name)}</span>
      <div class="fname ft-fname" title="${esc(f.path)}">
        <div class="ellipsis" style="font-weight:600">${esc(f.name)}</div>
        <div class="small dim ellipsis">${esc(sub)}</div>
      </div>
      <span class="badge ${f.variant === 'original' ? 'badge-violet' : 'badge-green'}">${esc(f.variant_name)}</span>
      <span class="fsize">${fmtBytes(f.size)}</span>
      <button class="btn btn-xs" data-action="preview-file" data-path="${esc(f.path)}">预览</button>
      <a class="btn btn-xs" href="/api/raw?path=${encodeURIComponent(f.path)}&download=1" target="_blank" rel="noopener">下载</a>
      <button class="btn btn-xs" data-action="open-topic" data-date="${esc(f.date)}" data-topic="${esc(f.topic)}">主题</button>
      <button class="btn btn-xs btn-ghost" data-action="reveal" data-path="${esc(f.path)}">位置</button>
    </div>`;
  }

  function ftMoreHtml(d) {
    if (!d || !d.files || d.files.length >= d.filtered_count) return '';
    return `<button class="btn btn-sm" id="ft-more-btn" data-action="ft-load-more">加载更多（已显示 ${fmtNum(d.files.length)} / ${fmtNum(d.filtered_count)}）</button>`;
  }

  function ftCurrentFilters(extra = {}) {
    const s = (state.fileTypes && state.fileTypes.scope) || {};
    const q = $('#ft-search') ? $('#ft-search').value.trim() : (s.q || '');
    const variant = $('#ft-variant') ? $('#ft-variant').value : (s.variant || '');
    const date = $('#ft-date') ? $('#ft-date').value : (s.date || '');
    const type = extra.type !== undefined ? extra.type : (s.type || '');
    return { type, variant, date, q };
  }

  async function renderFileTypes(container, params) {
    if (!state.overview) { try { await loadOverview(); } catch (e) { /* ignore */ } }
    const qs = new URLSearchParams();
    ['type', 'variant', 'date', 'q'].forEach((k) => { if (params[k]) qs.set(k, params[k]); });
    const data = await api('/api/file-types' + (qs.toString() ? '?' + qs.toString() : ''));
    state.fileTypes = data;
    const scope = data.scope || {};
    const activeType = scope.type || '';
    const activeCat = (data.categories || []).find((c) => c.key === activeType);
    const total = data.total_files || 0;
    const totalBytes = data.total_bytes || 0;
    const allCard = `<button class="card card-pad-sm ft-type-card ${!activeType ? 'active' : ''}" data-action="ft-select-type" data-type="" style="--ft-color:#3fe0ff">
        <div class="row-between"><span class="ft-type-name"><i class="ft-dot"></i>全部文件</span><span class="ft-type-count">${fmtNum(total)}</span></div>
        <div class="small dim ft-type-meta">${fmtBytes(totalBytes)} · 原版 ${fmtNum(data.total_original)} · 翻译版 ${fmtNum(data.total_translated)}</div>
      </button>`;
    const typeCards = (data.categories || []).map((c) => {
      const col = ftColor(c.key);
      return `<button class="card card-pad-sm ft-type-card ${activeType === c.key ? 'active' : ''} ${c.count ? '' : 'zero'}" data-action="ft-select-type" data-type="${esc(c.key)}" style="--ft-color:${col}" title="${esc(c.desc || '')}">
        <div class="row-between"><span class="ft-type-name"><i class="ft-dot"></i>${esc(c.name)}</span><span class="ft-type-count">${fmtNum(c.count)}</span></div>
        <div class="small dim ft-type-meta">${fmtBytes(c.bytes)} · 原版 ${fmtNum(c.original)} · 翻译版 ${fmtNum(c.translated)}</div>
      </button>`;
    }).join('');
    const rows = (data.files || []).map(ftFileRow).join('');
    const dates = data.dates || [];
    const emptyHtml = total
      ? `<div class="empty"><div class="big">没有符合筛选条件的文件</div><div class="small mb12">试试切换类型、版本或清空搜索关键词</div><button class="btn btn-sm" data-action="reset-ft-filter">清除筛选</button></div>`
      : `<div class="empty"><div class="big">内容库还没有可分类的文件</div><div class="small mb12">采集任务完成后，图片、视频、Word、PDF、网页等会自动出现在这里</div><button class="btn btn-primary btn-sm" data-action="go" data-view="sites">去站点采集</button></div>`;

    container.innerHTML = `
      <div class="page-head">
        <div>
          <h1 class="page-title">文件分类 <small>按文件类型自动归类 · 原版 / 翻译版</small></h1>
          <p class="page-sub">自动扫描内容库里每个主题的 <span class="mono">原版</span> 与 <span class="mono">翻译版</span> 文件，按图片、视频、音频、Word、PDF、网页、文本等类型归类；已自动过滤 <span class="mono">_docx_img_cache</span>、ArchiveBox 镜像、脚本等程序文件，结果可预览、下载或跳回所属主题。</p>
        </div>
        <div class="page-actions">
          <button class="btn btn-sm" data-action="refresh">刷新</button>
          <button class="btn btn-sm" data-action="cleanup-silent-videos" title="把没有音轨或完全静音的视频移到隔离区，不删除">清理无声视频</button>
          <button class="btn btn-sm" data-action="go" data-view="library">返回内容库</button>
          <button class="btn btn-sm" data-action="reveal" data-path="${esc((state.overview && state.overview.paths && state.overview.paths.output) || '')}">打开内容库文件夹</button>
        </div>
      </div>
      <div class="row wrap mb12" style="gap:6px">
        <span class="badge badge-cyan">共 ${fmtNum(total)} 个内容文件</span>
        <span class="badge badge-dim">${fmtBytes(totalBytes)}</span>
        <span class="badge badge-violet">原版 ${fmtNum(data.total_original)}</span>
        <span class="badge badge-green">翻译版 ${fmtNum(data.total_translated)}</span>
        <span class="badge badge-dim">${fmtNum(data.total_topics)} 个主题</span>
      </div>
      <div class="ft-type-grid">${allCard}${typeCards}</div>
      <div class="filter-bar ft-filter-bar">
        <input class="input" id="ft-search" type="text" placeholder="搜索文件名 / 主题 / 日期 / 分类…" value="${esc(scope.q || '')}" data-enter="apply-ft-filter">
        <select class="input" id="ft-variant" data-change="apply-ft-filter">
          <option value="">全部版本</option>
          <option value="original" ${scope.variant === 'original' ? 'selected' : ''}>原版</option>
          <option value="translated" ${scope.variant === 'translated' ? 'selected' : ''}>翻译版</option>
        </select>
        <select class="input" id="ft-date" data-change="apply-ft-filter">
          <option value="">全部日期</option>
          ${dates.map((d) => `<option value="${esc(d.date)}" ${scope.date === d.date ? 'selected' : ''}>${esc(d.date)}（${d.count}）</option>`).join('')}
        </select>
        <button class="btn btn-sm btn-primary" data-action="apply-ft-filter">筛选</button>
        <button class="btn btn-sm" data-action="reset-ft-filter">重置</button>
        <span class="small muted">筛选结果 <b style="color:#9fe8ff">${fmtNum(data.filtered_count)}</b> 个${activeCat ? ' · ' + esc(activeCat.name) : ''}</span>
      </div>
      <div class="section-title" style="margin:16px 2px 8px">文件列表 <span class="count">显示 <span id="ft-shown">${fmtNum((data.files || []).length)}</span> / ${fmtNum(data.filtered_count)} · 按日期与主题归档</span></div>
      <div class="card" style="padding:8px" id="ft-file-list">${rows || emptyHtml}</div>
      <div class="mt12" id="ft-more">${ftMoreHtml(data)}</div>
    `;
  }

  function applyFtFilter() { go('filetypes', ftCurrentFilters()); }

  async function loadMoreFileTypes() {
    const d = state.fileTypes;
    if (!d) return;
    const s = d.scope || {};
    const qs = new URLSearchParams();
    if (s.type) qs.set('type', s.type);
    if (s.variant) qs.set('variant', s.variant);
    if (s.date) qs.set('date', s.date);
    if (s.q) qs.set('q', s.q);
    qs.set('limit', d.limit || 300);
    qs.set('offset', (d.files || []).length);
    const btn = $('#ft-more-btn');
    if (btn) { btn.disabled = true; btn.textContent = '加载中…'; }
    try {
      const r = await api('/api/file-types?' + qs.toString());
      const box = $('#ft-file-list');
      if (box) box.insertAdjacentHTML('beforeend', (r.files || []).map(ftFileRow).join(''));
      state.fileTypes = { ...d, files: (d.files || []).concat(r.files || []) };
      const shown = $('#ft-shown'); if (shown) shown.textContent = fmtNum(state.fileTypes.files.length);
      const more = $('#ft-more'); if (more) more.innerHTML = ftMoreHtml(state.fileTypes);
    } catch (err) {
      toast(err.message, 'err');
      if (btn) { btn.disabled = false; btn.textContent = `加载更多（已显示 ${fmtNum((d.files || []).length)} / ${fmtNum(d.filtered_count)}）`; }
    }
  }

  /* ------------------------------------------------------------------ */
  /*  view: 视频翻译（pyVideoTrans）                                     */
  /* ------------------------------------------------------------------ */

  const VT_STATUS = { queued: '排队中', running: '处理中', done: '已完成', failed: '失败', cancelled: '已取消', interrupted: '被中断' };
  const VT_STATUS_BADGE = { queued: 'badge-orange', running: 'badge-cyan', done: 'badge-green', failed: 'badge-red', cancelled: 'badge-dim', interrupted: 'badge-dim' };

  function vtOptionHtml(items, selected) {
    return (items || []).map((it) => {
      const val = it.value !== undefined ? it.value : it.code;
      const sel = String(val) === String(selected) ? ' selected' : '';
      return `<option value="${esc(val)}"${sel}>${esc(it.name)}</option>`;
    }).join('');
  }

  function vtMediaUrl(jid, rel) {
    const parts = String(rel || '').split('/').map((x) => encodeURIComponent(x)).join('/');
    return `/vt-media/${encodeURIComponent(jid)}/${parts}`;
  }

  function voiceProfileListHtml(info) {
    const profiles = info.voice_profiles || [];
    if (!profiles.length) {
      return `<div class="small dim">还没有学习过音色。上传一段 3–10 秒清晰人声，点「学习音色」即可生成可复用的本地音色。</div>`;
    }
    return `<div class="small muted mb8">已学习音色 ${profiles.length} 个（保存在本机，可反复用于不同视频翻译）</div>` + profiles.map((p) => `
      <div style="border:1px solid var(--line);border-radius:9px;padding:8px 10px;margin-bottom:6px">
        <div class="row-between wrap" style="gap:8px">
          <div style="min-width:0">
            <b>${esc(p.name || '未命名音色')}</b>
            <span class="badge badge-cyan">${esc(String(p.language || 'auto').toUpperCase())}</span>
            <span class="tiny muted">${esc(p.duration_sec || 0)} 秒</span>
            <div class="tiny muted" style="word-break:break-all;margin-top:3px">参考文字：${esc(p.ref_text || '')}</div>
          </div>
          <div class="row wrap" style="gap:6px">
            <button class="btn btn-sm" data-action="vt-voice-use" data-id="${esc(p.id)}">设为配音音色</button>
            <button class="btn btn-sm" data-action="vt-voice-preview" data-id="${esc(p.id)}">试听音色</button>
            <button class="btn btn-sm" data-action="vt-voice-delete" data-id="${esc(p.id)}">删除</button>
          </div>
        </div>
        <div id="vp-audio-${esc(p.id)}" class="mt8">${p.preview_url ? `<audio controls preload="none" src="${esc(p.preview_url)}?t=${esc(p.preview_mtime || 0)}" style="height:28px;max-width:260px"></audio>` : '<span class="tiny dim">点「试听音色」用这段声音合成一句示例（CPU 首次约 1 分钟）</span>'}</div>
      </div>`).join('');
  }

  function vtSyncVoiceUi() {
    const info = state.videoInfo || {};
    const sel = $('#vt-voice');
    if (sel) {
      const cur = sel.value || '__clone__';
      sel.innerHTML = vtOptionHtml(info.voices, '__clone__');
      if ([...sel.options].some((o) => o.value === cur)) sel.value = cur;
    }
    const list = $('#vp-list');
    if (list) list.innerHTML = voiceProfileListHtml(info);
  }

  function vtEngineHtml(info) {
    const ok = !!info.ok;
    const zp = (info.voice_modules && info.voice_modules.zipvoice) || {};
    const multi = (info.voice_modules && info.voice_modules.multi_speaker) || {};
    const models = (info.models || []).map((m) => `<span class="badge ${m.ready ? 'badge-green' : 'badge-dim'}" title="${m.ready ? '模型已下载到本地' : '首次使用会自动从 HuggingFace 镜像下载'}">${esc(String(m.name).split('（')[0])}${m.ready ? ' 已就绪' : ' 未下载'}</span>`).join(' ');
    const ff = info.ffmpeg || {};
    return `<div class="row-between wrap" style="gap:8px">
        <div class="row wrap" style="gap:8px">
          <span class="badge ${ok ? 'badge-green' : 'badge-orange'}">${ok ? 'pyVideoTrans 已就绪' : 'pyVideoTrans 未就绪'}</span>
          <span class="small muted">v${esc(info.version || '')} · 任务 ${info.active_jobs || 0} 个进行中</span>
        </div>
        <button class="btn btn-sm" data-action="vt-test-engine">测试引擎</button>
      </div>
      <div class="vt-info-grid mt12">
        <div class="meta-box"><div class="k">运行环境</div><div class="v">${info.python_ok ? 'Python 独立环境已安装' : '缺少 Python 环境'} · ${info.package_count || 0} 个依赖包</div></div>
        <div class="meta-box"><div class="k">FFmpeg</div><div class="v">${ff.ok ? esc(ff.source || '可用') : '未找到（视频合成会失败）'}</div></div>
        <div class="meta-box"><div class="k">磁盘剩余</div><div class="v">${esc(info.disk?.free_gb ?? '—')} GB / ${esc(info.disk?.total_gb ?? '—')} GB</div></div>
        <div class="meta-box"><div class="k">引擎目录</div><div class="v mono" style="font-size:11px;word-break:break-all">${esc(info.path || '')}</div></div>
      </div>
      <div class="row wrap mt12" style="gap:6px;align-items:center"><span class="small muted">本地 Whisper 识别模型：</span>${models}</div>
      <div class="row wrap mt8" style="gap:6px;align-items:center"><span class="small muted">音色学习模块：</span><span class="badge ${zp.ready ? 'badge-green' : 'badge-orange'}" title="${esc(zp.note || '')}">${esc(zp.name || 'ZipVoice 音色克隆')}${zp.ready ? ' · 已就绪（' + esc(zp.size_mb || 0) + ' MB）' : ' · 未就绪'}</span></div>
      <div class="row wrap mt8" style="gap:6px;align-items:center"><span class="small muted">多角色自动配音：</span><span class="badge ${multi.ready ? 'badge-green' : 'badge-orange'}" title="${esc(multi.note || '')}">${multi.ready ? '人声分离 + 说话人识别 + 分角色克隆 · 已就绪' : '模型未就绪' + (multi.missing && multi.missing.length ? '（缺少 ' + esc(multi.missing.join('、')) + '）' : '')}</span></div>
      <div class="small muted mt8">翻译通道只提供 Google / Microsoft 免费机器翻译（不调用大模型）；配音可选「多角色自动配音」（自动分离背景音、识别说话人、按每个角色克隆原音色并混回背景音，支持中/英文），也可提前学习单人音色用于指定配音，或用 Edge-TTS 在线语音 / 不配音。首次使用某个识别模型时会自动下载到本地。</div>
      <div class="small mt8" id="vt-test-result" style="color:var(--muted)"></div>`;
  }

  function vtJobCard(j) {
    const o = j.options || {};
    const active = ['queued', 'running'].includes(j.status);
    const stBadge = VT_STATUS_BADGE[j.status] || 'badge-dim';
    const info = state.videoInfo || {};
    const langName = (code) => (info.languages || []).find((x) => x.code === code)?.name || code;
    const trName = (v) => (info.translators || []).find((x) => Number(x.value) === Number(v))?.name || `通道 ${v}`;
    const subName = (v) => (info.subtitle_types || []).find((x) => Number(x.value) === Number(v))?.name || `方式 ${v}`;
    const voiceName = (v) => (info.voices || []).find((x) => x.value === v)?.name || v;
    const files = j.result_files || [];
    const videos = files.filter((f) => f.kind === 'video');
    const audios = files.filter((f) => f.kind === 'audio');
    const others = files.filter((f) => !['video', 'audio'].includes(f.kind));
    const mainVideo = videos[0];
    let media = '';
    if (mainVideo) {
      const url = vtMediaUrl(j.id, mainVideo.rel);
      media += `<div class="mt12"><video class="vt-video" controls playsinline preload="metadata" src="${url}"></video></div>`;
    } else if (audios.length) {
      media += `<div class="mt12"><audio controls preload="metadata" style="width:100%" src="${vtMediaUrl(j.id, audios[0].rel)}"></audio></div>`;
    }
    const fileLinks = files.map((f) => {
      const url = vtMediaUrl(j.id, f.rel);
      const tag = f.kind === 'video' ? '视频' : f.kind === 'audio' ? '音频' : f.kind === 'subtitle' ? '字幕' : '文件';
      return `<a class="btn btn-sm" href="${url}" download="${esc(f.name)}" target="_blank" rel="noopener">下载${tag} · ${esc(f.name)}（${fmtBytes(f.size)}）</a>`;
    }).join(' ');
    const logsTail = (j.logs_tail || []).join('\n');
    const speakers = j.speakers || [];
    const spkHtml = speakers.length ? `<div class="mt8"><div class="small muted">自动识别到 ${j.speaker_count || speakers.length} 个角色，已分别从原视频学习音色并按角色配音、混回背景音：</div><div class="row wrap mt8" style="gap:6px">${speakers.map((s) => `<div class="meta-box" style="min-width:200px;flex:1"><div class="k">${esc(s.name || s.speaker)} · ${esc(s.line_count || 0)} 句对白${s.reference_text ? '' : ' · 未截到参考音频'}</div><div class="v small" style="font-weight:400">${esc(s.reference_text || '')}</div>${s.reference_wav ? `<audio controls preload="none" src="${vtMediaUrl(j.id, s.reference_wav)}" style="height:28px;max-width:240px;margin-top:4px"></audio>` : ''}</div>`).join('')}</div></div>` : '';
    return `<div class="card card-pad-sm vt-job">
      <div class="row-between wrap" style="gap:8px">
        <div class="row" style="min-width:0;gap:8px"><b class="ellipsis" style="font-size:14px">${esc(j.filename)}</b>${active ? '<span class="status-dot running"></span>' : ''}</div>
        <span class="badge ${stBadge}">${esc(VT_STATUS[j.status] || j.status)}</span>
      </div>
      <div class="small muted mt8">${esc(j.stage || '')} ${j.error ? '· <span style="color:#ff9aaa">' + esc(j.error) + '</span>' : ''}</div>
      ${j.note ? `<div class="small mt8" style="color:#ffcc66">${esc(j.note)}</div>` : ''}
      <div class="progress ${j.status === 'done' ? 'done' : j.status === 'failed' ? 'failed' : ''}"><i style="width:${Math.max(2, j.progress || 0)}%"></i></div>
      <div class="row wrap tiny dim mt8" style="gap:10px">
        <span>${esc(langName(o.source_lang))} → ${esc(langName(o.target_lang))}</span>
        <span>模型 ${esc(o.model_name || '')}</span>
        <span>${esc(trName(o.translate_type))}</span>
        <span>${esc(subName(o.subtitle_type))}</span>
        <span>配音：${esc(voiceName(o.voice_role))}</span>
        ${o.clip_only ? '<span>仅剪辑导出</span>' : ''}
        ${(o.trim_start > 0 || o.trim_end > 0) ? `<span>剪辑 ${o.trim_start || 0}s → ${o.trim_end > 0 ? o.trim_end + 's' : '结尾'}</span>` : ''}
        <span>${fmtTime(j.created_at)}</span>
        <span style="flex:1"></span><span>${j.progress ?? 0}%</span>
      </div>
      ${spkHtml}
      ${media}
      ${fileLinks ? `<div class="row wrap mt12" style="gap:6px">${fileLinks}</div>` : ''}
      ${logsTail && active ? `<pre class="vt-log-tail">${esc(logsTail)}</pre>` : ''}
      <div class="row wrap mt12" style="gap:6px">
        <button class="btn btn-sm" data-action="vt-logs" data-id="${esc(j.id)}">查看完整日志</button>
        ${active ? `<button class="btn btn-sm btn-danger" data-action="vt-cancel" data-id="${esc(j.id)}">取消任务</button>` : ''}
        <button class="btn btn-sm" data-action="reveal" data-path="${esc(j.output_dir || '')}">打开所在位置</button>
        ${active ? '' : `<button class="btn btn-sm btn-ghost" data-action="vt-delete" data-id="${esc(j.id)}">删除记录</button>`}
      </div>
    </div>`;
  }

  function vtJobsHtml() {
    const jobs = state.videoJobs || [];
    if (!jobs.length) return `<div class="empty"><div class="big">还没有剪辑 / 翻译任务</div><div class="small">在上方选择视频，填好剪辑时间（可选）和配音音色，点击「开始剪辑并翻译」即可。</div></div>`;
    return jobs.map(vtJobCard).join('');
  }

  async function refreshVideoJobs(alsoInfo = false) {
    const data = await api('/api/video/jobs?limit=50');
    state.videoJobs = data.jobs || [];
    const box = $('#vt-jobs');
    if (box) box.innerHTML = vtJobsHtml();
    const cnt = $('#vt-job-count');
    if (cnt) cnt.textContent = `${state.videoJobs.length} 个`;
    if (alsoInfo) {
      const info = await api('/api/video/info');
      state.videoInfo = info;
      const card = $('#vt-engine-card');
      if (card) card.innerHTML = vtEngineHtml(info);
    }
  }

  function vtUpdateFileName() {
    const input = $('#vt-file');
    const label = $('#vt-file-name');
    if (!label) return;
    const f = input && input.files && input.files[0];
    label.textContent = f ? `${f.name} · ${fmtBytes(f.size)}` : '支持 MP4 / MOV / MKV / AVI / WEBM / MP3 / WAV 等常见视频音频';
  }

  function vtBindDrop() {
    const drop = $('#vt-drop');
    if (!drop) return;
    const stop = (e) => { e.preventDefault(); e.stopPropagation(); };
    ['dragenter', 'dragover'].forEach((ev) => drop.addEventListener(ev, (e) => { stop(e); drop.classList.add('drag'); }));
    ['dragleave', 'drop'].forEach((ev) => drop.addEventListener(ev, (e) => { stop(e); drop.classList.remove('drag'); }));
    drop.addEventListener('drop', (e) => {
      const files = e.dataTransfer && e.dataTransfer.files;
      if (!files || !files.length) return;
      const input = $('#vt-file');
      try {
        const dt = new DataTransfer();
        dt.items.add(files[0]);
        input.files = dt.files;
        vtUpdateFileName();
      } catch (err) { toast('当前浏览器不支持拖放赋值，请点击选择文件', 'err'); }
    });
  }

  async function renderVideoTrans(container) {
    const [info, jobsData] = await Promise.all([api('/api/video/info'), api('/api/video/jobs?limit=50')]);
    state.videoInfo = info;
    state.videoJobs = jobsData.jobs || [];
    container.innerHTML = `
      <div class="page-head">
        <div>
          <h1 class="page-title">视频剪辑与翻译 <small>剪辑片段 · 音色学习 · 自动多角色配音 · 背景音保留</small></h1>
          <p class="page-sub">同一个工作区完成：选视频（可填开始/结束秒数剪辑）→ 从当前视频学习单人音色，或直接选「多角色自动配音」：系统自动提取音频、分离人声与背景音、识别多个说话人、为每个角色学习独立音色并按其角色翻译配音，最后混回背景音合成成片；也可以只导出剪辑片段。翻译走免费机器翻译，不调用大模型。</p>
        </div>
        <div class="page-actions">
          <button class="btn btn-sm" data-action="vt-refresh-info">刷新引擎状态</button>
          <button class="btn btn-sm btn-primary" data-action="go" data-view="tasks">查看采集任务</button>
        </div>
      </div>
      <div class="card card-pad mb12" id="vt-engine-card">${vtEngineHtml(info)}</div>
      <div class="card card-pad mb12" id="vt-voice-learn">
        <div class="row-between wrap" style="gap:8px">
          <div>
            <div class="section-title" style="margin:0">① 选视频 → ② 剪辑片段 → ③ 学习音色 / 翻译配音</div>
          </div>
          <span class="badge ${info.voice_modules?.zipvoice?.ready ? 'badge-green' : 'badge-orange'}">${info.voice_modules?.zipvoice?.ready ? '音色模块已就绪' : '音色模块未就绪'}</span>
        </div>
        <div class="form-grid mt12">
          <div class="form-row">
            <label class="input-label">① 选择视频 / 音频文件（剪辑、音色学习、翻译共用这个文件）</label>
            <label class="vt-drop" id="vt-drop">
              <input type="file" id="vt-file" accept="video/*,audio/*" hidden>
              <span class="vt-drop-title">点击选择文件，或把视频 / 音频拖到这里</span>
              <span class="small muted" id="vt-file-name">支持 MP4 / MOV / MKV / AVI / WEBM / MP3 / WAV 等常见视频音频</span>
            </label>
          </div>
          <div class="form-row">
            <label class="input-label">或填写本机文件完整路径（不复制文件，直接读取）</label>
            <input class="input" id="vt-local-path" placeholder="例如 D:\\videos\\test.mp4" autocomplete="off">
            <div class="form-hint">两处都填时优先使用上传的文件；仅本机路径时无需上传，剪辑和音色学习都直接读这个文件。</div>
          </div>
        </div>

        <div class="mt12" style="border-top:1px solid var(--line);padding-top:10px">
          <div class="section-title" style="margin:0 0 8px">② 剪辑片段 <small>可选：填开始/结束秒数；留空则处理整段；只剪辑不翻译时勾选下面选项</small></div>
          <div class="vt-opts-grid">
            <div class="form-row"><label class="input-label">开始时间（秒）</label><input class="input" id="vt-trim-start" type="number" min="0" step="0.1" placeholder="0" autocomplete="off"></div>
            <div class="form-row"><label class="input-label">结束时间（秒，留空=到结尾）</label><input class="input" id="vt-trim-end" type="number" min="0" step="0.1" placeholder="例如 30" autocomplete="off"></div>
            <div class="form-row"><label class="input-label">只导出剪辑片段（不翻译）</label><label class="row" style="gap:8px;align-items:center;height:36px"><input type="checkbox" id="vt-clip-only"><span class="small">只剪辑并导出片段，不识别语音/不翻译/不配音</span></label></div>
          </div>
          <div class="form-hint">示例：开始 5、结束 25 → 剪出第 5 秒到第 25 秒；开始 5、结束留空 → 从第 5 秒剪到结尾。不填时间则直接使用整段视频进入翻译。</div>
        </div>

        <div class="mt12" style="border-top:1px solid var(--line);padding-top:10px">
          <div class="section-title" style="margin:0 0 8px">③ 音色学习（可选） <small>手动学习单个音色：ZipVoice 本地克隆，直接从上面的当前视频（从开始时间起截 10 秒）学习说话人音色，学完自动设为配音音色；要多说话人自动分角色，请在 ④ 选「多角色自动配音」</small></div>
          <div class="vt-opts-grid">
            <div class="form-row"><label class="input-label">音色名称</label><input class="input" id="vp-name" placeholder="例如 当前视频说话人" maxlength="40" autocomplete="off"></div>
            <div class="form-row"><label class="input-label">可选：另传 3–10 秒人声样本</label><input type="file" class="input" id="vp-file" accept="audio/*,video/*"><div class="form-hint">不选则直接用上面「① 选择的视频/本机路径」提取人声</div></div>
            <div class="form-row"><label class="input-label">参考文字（可选，不填自动识别）</label><input class="input" id="vp-text" placeholder="留空则用本地 Whisper 自动转写" autocomplete="off"></div>
            <div class="form-row"><label class="input-label">语言</label><select class="input" id="vp-lang"><option value="auto">自动检测</option><option value="zh">中文</option><option value="en">英文</option></select></div>
          </div>
          <div class="row wrap mt12" style="gap:10px;align-items:center">
            <button class="btn btn-primary" id="vp-learn-btn" data-action="vt-voice-learn">从当前视频学习音色</button>
            <span class="small muted">学习完成后会自动切换到「已学习音色」并用于下面的翻译配音；如果不手动学习，直接在上方配音音色里选「多角色自动配音」，系统会自动按说话人角色分流、学习音色并配音。</span>
          </div>
          <div id="vp-list" class="mt12">${voiceProfileListHtml(info)}</div>
        </div>

        <div class="mt12" style="border-top:1px solid var(--line);padding-top:10px">
          <div class="section-title" style="margin:0 0 8px">④ 翻译与配音设置 <small>只剪辑不翻译时下面设置会被忽略</small></div>
          <div class="vt-opts-grid">
            <div class="form-row"><label class="input-label">源语言（视频里的语言）</label><select class="input" id="vt-source">${vtOptionHtml(info.languages, 'en')}</select></div>
            <div class="form-row"><label class="input-label">目标语言（翻译成）</label><select class="input" id="vt-target">${vtOptionHtml(info.languages, 'zh-cn')}</select></div>
            <div class="form-row"><label class="input-label">语音识别模型（本地 faster-whisper）</label><select class="input" id="vt-model">${vtOptionHtml(info.models, info.default_model || 'tiny')}</select><div class="form-hint">默认用 small：tiny 对快速中文口语识别错误率高，错误字幕会连带把翻译和配音拖成又长又乱。</div></div>
            <div class="form-row"><label class="input-label">翻译通道（免费机器翻译，不调用大模型）</label><select class="input" id="vt-translator">${vtOptionHtml(info.translators, 0)}</select></div>
            <div class="form-row"><label class="input-label">配音音色（默认多角色自动配音）</label><select class="input" id="vt-voice">${vtOptionHtml(info.voices, '__clone__')}</select><div class="form-hint"><b>默认已选「多角色自动配音」</b>：上传视频后自动分离背景音/人声 → 自动识别不同说话人 → 每个角色学习各自音色 → 用中文克隆语音配音并混回背景音。若手动改成「不配音」，成片只会翻译字幕、保留原视频英文声音。多角色模式支持中/英文源语言与中文/英文目标语言。<br>中文视频配英文时，如果克隆出来的音色说英文带口音，可改选「<b>目标语言母语音色</b>」，由 Edge-TTS 用英文母语发音朗读译文（不克隆原音色）。</div></div>
            <div class="form-row"><label class="input-label">字幕嵌入方式</label><select class="input" id="vt-subtitle">${vtOptionHtml(info.subtitle_types, 1)}</select></div>
          </div>
          <div class="row wrap mt12" style="gap:10px;align-items:center">
            <button class="btn btn-primary" id="vt-submit" data-action="vt-start">开始剪辑并翻译</button>
            <span class="small muted">任务后台排队执行（同一时间 1 个，避免占满 CPU）；完成后下方可播放成片、下载视频和字幕；勾选「只导出剪辑片段」则只输出剪辑后的视频。</span>
          </div>
        </div>
      </div>
      <div class="row-between wrap" style="gap:8px;margin:16px 0 8px">
        <div class="section-title" style="margin:0">剪辑 / 翻译任务 <span class="count" id="vt-job-count">${state.videoJobs.length} 个</span></div>
        <button class="btn btn-sm" data-action="vt-refresh-jobs">刷新任务列表</button>
      </div>
      <div id="vt-jobs" class="vt-jobs">${vtJobsHtml()}</div>
    `;
    vtBindDrop();
  }

  async function startVoiceLearn() {
    const sampleFile = $('#vp-file') && $('#vp-file').files && $('#vp-file').files[0];
    const mainFile = $('#vt-file') && $('#vt-file').files && $('#vt-file').files[0];
    const localPath = ($('#vt-local-path')?.value || '').trim();
    const file = sampleFile || mainFile;
    if (!file && !localPath) {
      toast('请先在「① 选择视频」里选择视频/填写本机路径，或另传一段人声样本', 'err');
      return;
    }
    const trimStart = Math.max(0, parseFloat($('#vt-trim-start')?.value || '0') || 0);
    const useStart = sampleFile ? 0 : trimStart;
    const fallbackName = (sampleFile || mainFile) ? (sampleFile || mainFile).name.replace(/\.[^.]+$/, '') : localPath.split(/[\\/]/).pop().replace(/\.[^.]+$/, '');
    const name = ($('#vp-name')?.value || '').trim() || fallbackName || '当前视频音色';
    const sampleText = ($('#vp-text')?.value || '').trim();
    const language = $('#vp-lang')?.value || 'auto';
    const btn = $('#vp-learn-btn');
    const oldText = btn ? btn.textContent : '';
    if (btn) { btn.disabled = true; btn.textContent = '正在从人声学习音色…'; }
    try {
      let data = null;
      if (file) {
        const qs = new URLSearchParams({
          filename: file.name, name, sample_text: sampleText, language, start_sec: String(useStart),
        });
        const res = await fetch(`/api/voice-profiles/learn?${qs.toString()}`, {
          method: 'POST', headers: { 'Content-Type': 'application/octet-stream' }, body: file,
        });
        try { data = await res.json(); } catch (e) { /* ignore */ }
        if (!res.ok) throw new Error((data && (data.detail || data.error)) || `学习失败 (${res.status})`);
      } else {
        data = await api('/api/voice-profiles/learn-local', {
          method: 'POST', body: { path: localPath, name, sample_text: sampleText, language, start_sec: useStart },
        });
      }
      const p = (data && data.profile) || {};
      await refreshVideoJobs(true);
      vtSyncVoiceUi();
      const sel = $('#vt-voice');
      if (sel && p.id && [...sel.options].some((o) => o.value === `__vp__:${p.id}`)) {
        sel.value = `__vp__:${p.id}`;
      }
      toast(`音色「${p.name || name}」学习完成，已自动设为当前配音音色`, 'ok');
      const n = $('#vp-name'); if (n) n.value = '';
      const t = $('#vp-text'); if (t) t.value = '';
      const f = $('#vp-file'); if (f) f.value = '';
    } catch (err) {
      toast(err.message || String(err), 'err');
    } finally {
      if (btn) { btn.disabled = false; btn.textContent = oldText || '从当前视频学习音色'; }
    }
  }

  async function startVideoTrans() {
    const fileInput = $('#vt-file');
    const file = fileInput && fileInput.files && fileInput.files[0];
    const localPath = ($('#vt-local-path')?.value || '').trim();
    if (!file && !localPath) { toast('请选择视频文件，或填写本机文件完整路径', 'err'); return; }
    const clipOnly = !!$('#vt-clip-only')?.checked;
    const trimStart = Math.max(0, parseFloat($('#vt-trim-start')?.value || '0') || 0);
    const trimEnd = Math.max(0, parseFloat($('#vt-trim-end')?.value || '0') || 0);
    if (trimEnd > 0 && trimEnd <= trimStart) { toast('剪辑结束时间必须大于开始时间', 'err'); return; }
    if (clipOnly && trimStart <= 0 && trimEnd <= 0) { toast('只导出剪辑片段时，请填写开始或结束时间', 'err'); return; }
    const opts = {
      source_lang: $('#vt-source')?.value || 'en',
      target_lang: $('#vt-target')?.value || 'zh-cn',
      model_name: $('#vt-model')?.value || (state.videoEngine && state.videoEngine.default_model) || 'tiny',
      translate_type: $('#vt-translator')?.value || '0',
      voice_role: $('#vt-voice')?.value || '__clone__',
      subtitle_type: $('#vt-subtitle')?.value || '1',
      trim_start: trimStart,
      trim_end: trimEnd,
      clip_only: clipOnly ? 1 : 0,
    };
    if (!clipOnly && opts.source_lang === opts.target_lang) { toast('源语言和目标语言不能相同', 'err'); return; }
    const btn = $('#vt-submit');
    const oldText = btn ? btn.textContent : '';
    if (btn) { btn.disabled = true; btn.textContent = file ? '正在上传并提交…' : '正在提交…'; }
    try {
      if (file) {
        const qs = new URLSearchParams({
          filename: file.name, source_lang: opts.source_lang, target_lang: opts.target_lang,
          model_name: opts.model_name, translate_type: opts.translate_type,
          voice_role: opts.voice_role, subtitle_type: opts.subtitle_type,
          trim_start: String(opts.trim_start), trim_end: String(opts.trim_end), clip_only: String(opts.clip_only),
        });
        const res = await fetch(`/api/video/run?${qs.toString()}`, {
          method: 'POST', headers: { 'Content-Type': 'application/octet-stream' }, body: file,
        });
        let data = null;
        try { data = await res.json(); } catch (e) { /* ignore */ }
        if (!res.ok) throw new Error((data && (data.detail || data.error)) || `上传提交失败 (${res.status})`);
      } else {
        await api('/api/video/run-local', { method: 'POST', body: { path: localPath, ...opts } });
      }
      const hasTrim = opts.trim_start > 0 || opts.trim_end > 0;
      toast(clipOnly ? '剪辑任务已提交，正在后台导出片段' : (hasTrim ? '剪辑并翻译任务已提交，正在后台执行' : '视频翻译任务已提交，正在后台执行'), 'ok');
      if (fileInput) fileInput.value = '';
      vtUpdateFileName();
      const lp = $('#vt-local-path'); if (lp) lp.value = '';
      await refreshVideoJobs(true);
      loadOverview().catch(() => {});
    } catch (err) {
      toast(err.message || String(err), 'err');
    } finally {
      if (btn) { btn.disabled = false; btn.textContent = oldText || '开始剪辑并翻译'; }
    }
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
      case 'cleanup-library': {
        try {
          const r = await api('/api/library/cleanup', { method: 'POST' });
          toast(`已移出 ${r.moved_snapshots || 0} 个 ArchiveBox 镜像（${r.moved_snapshot_files || 0} 个程序/资源文件）；剩余内容文件 ${r.remaining_files ?? '—'} 个`, 'ok');
          await loadOverview();
          await render({ keepScroll: true, silent: true });
        } catch (err) { toast(err.message, 'err'); }
        break;
      }
      case 'cleanup-silent-videos': {
        try {
          const r = await api('/api/library/cleanup-silent-videos', { method: 'POST' });
          const mb = ((r.moved_bytes || 0) / 1024 / 1024).toFixed(1);
          toast(`已移出 ${r.moved_files || 0} 个无声视频（${mb} MB），保留有声视频 ${r.kept_videos || 0} 个；文件在隔离区，没有删除`, 'ok');
          await loadOverview();
          await render({ keepScroll: true, silent: true });
        } catch (err) { toast(err.message, 'err'); }
        break;
      }
      case 'preview-file': await previewFile(el.dataset.path); break;
      case 'ft-select-type': go('filetypes', ftCurrentFilters({ type: el.dataset.type || '' })); break;
      case 'apply-ft-filter': applyFtFilter(); break;
      case 'reset-ft-filter': go('filetypes', {}); break;
      case 'ft-load-more': await loadMoreFileTypes(); break;
      case 'open-file': {
        try { await api('/api/open-file', { method: 'POST', body: { path: el.dataset.path } }); toast('已调用本机默认程序打开文件', 'ok'); } catch (err) { toast(err.message, 'err'); }
        break;
      }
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

      /* videotrans */
      case 'vt-start': await startVideoTrans(); break;
      case 'vt-voice-learn': await startVoiceLearn(); break;
      case 'vt-voice-use': {
        const sel = $('#vt-voice');
        if (sel && [...sel.options].some((o) => o.value === `__vp__:${id}`)) {
          sel.value = `__vp__:${id}`;
          toast('已设为当前配音音色', 'ok');
        } else {
          toast('请先打开「视频剪辑与翻译」页面', 'err');
        }
        break;
      }
      case 'vt-voice-preview': {
        const audioBox = $(`#vp-audio-${id}`);
        const pbtn = document.querySelector(`[data-action="vt-voice-preview"][data-id="${id}"]`);
        const oldText = pbtn ? pbtn.textContent : '';
        if (pbtn) { pbtn.disabled = true; pbtn.textContent = '正在合成…'; }
        if (audioBox) audioBox.innerHTML = '<div class="small muted">正在本地合成试听（CPU 首次约 1 分钟）…</div>';
        try {
          const r = await api(`/api/voice-profiles/${encodeURIComponent(id)}/preview`, { method: 'POST' });
          if (audioBox) audioBox.innerHTML = `<audio controls autoplay src="${esc(r.url || '')}" style="height:28px;max-width:260px"></audio>`;
          toast('试听音色已生成', 'ok');
        } catch (err) {
          if (audioBox) audioBox.innerHTML = `<div class="small" style="color:#ff9aaa">试听生成失败：${esc(err.message || String(err))}</div>`;
          toast(err.message || String(err), 'err');
        } finally {
          if (pbtn) { pbtn.disabled = false; pbtn.textContent = oldText || '试听音色'; }
        }
        break;
      }
      case 'vt-voice-delete': {
        const p = (state.videoInfo?.voice_profiles || []).find((x) => x.id === id);
        confirmModal('删除已学习音色', `将把音色「${p ? p.name : id}」移入 data/voice_profiles/_trash，不会永久删除；已选它的翻译任务也会回退为不配音。`, '确认删除', async () => {
          try {
            await api(`/api/voice-profiles/${encodeURIComponent(id)}`, { method: 'DELETE' });
            toast('已删除音色', 'ok');
            await refreshVideoJobs(true);
            vtSyncVoiceUi();
          } catch (err) { toast(err.message, 'err'); }
        });
        break;
      }
      case 'vt-refresh-jobs': await refreshVideoJobs(false); toast('任务列表已刷新', 'ok'); break;
      case 'vt-refresh-info': await refreshVideoJobs(true); loadOverview().catch(() => {}); toast('引擎状态已刷新', 'ok'); break;
      case 'vt-test-engine': {
        const box = $('#vt-test-result');
        if (box) { box.textContent = '正在检查 pyVideoTrans CLI（约 5–15 秒）…'; box.style.color = 'var(--muted)'; }
        try {
          const r = await api('/api/engines/test', { method: 'POST', body: { engine: 'videotrans' } });
          if (box) { box.textContent = (r.ok ? '✓ 测试通过：' : '✗ 测试失败：') + String(r.detail || ''); box.style.color = r.ok ? 'var(--green)' : 'var(--orange)'; }
          toast(r.ok ? 'pyVideoTrans 引擎测试通过' : 'pyVideoTrans 引擎测试失败', r.ok ? 'ok' : 'err');
        } catch (err) {
          if (box) { box.textContent = '✗ ' + err.message; box.style.color = 'var(--orange)'; }
          toast(err.message, 'err');
        }
        break;
      }
      case 'vt-cancel': {
        try { await api(`/api/video/jobs/${encodeURIComponent(id)}/cancel`, { method: 'POST' }); toast('已请求取消任务', 'ok'); await refreshVideoJobs(false); } catch (err) { toast(err.message, 'err'); }
        break;
      }
      case 'vt-logs': {
        try {
          const j = await api(`/api/video/jobs/${encodeURIComponent(id)}`);
          const logs = (j.logs || []).join('\n') || '（暂无日志）';
          openModal({
            title: `运行日志 · ${j.filename}`,
            body: `<div class="small muted mb8">${esc(j.stage || '')} · ${esc(VT_STATUS[j.status] || j.status)} · ${fmtFull(j.created_at)}</div><div class="log-panel" style="max-height:58vh">${esc(logs)}</div>`,
            foot: `<button class="btn" data-action="reveal" data-path="${esc(j.output_dir || '')}">打开所在位置</button><button class="btn btn-primary" data-action="close-modal">关闭</button>`,
            wide: true,
          });
        } catch (err) { toast(err.message, 'err'); }
        break;
      }
      case 'vt-delete': {
        const j = (state.videoJobs || []).find((x) => x.id === id);
        confirmModal('删除视频翻译记录', `将移除任务「${j ? j.filename : id}」的记录，并把输出文件移入回收目录 data/video_translate/trash（不会永久删除）。`, '确认删除', async () => {
          try { await api(`/api/video/jobs/${encodeURIComponent(id)}`, { method: 'DELETE' }); toast('已移除任务记录，输出已移入回收目录', 'ok'); await refreshVideoJobs(true); } catch (err) { toast(err.message, 'err'); }
        });
        break;
      }
      default: break;
    }
  }

  function mdSafeUrl(u) {
    const v = String(u || '').trim();
    if (!v) return '';
    if (/^https?:\/\//i.test(v) || /^(\/|\.\/|\.\.\/|#|mailto:)/i.test(v)) return v;
    return '';
  }

  function mdInline(raw) {
    // 输入为已 HTML 转义的文本，避免任何 XSS；仅恢复有限的安全内联标签
    const codes = [];
    let s = String(raw || '').replace(/`([^`\n]+)`/g, (m, c) => {
      codes.push(c);
      return `\u0001C${codes.length - 1}\u0001`;
    });
    s = s.replace(/!\[([^\]]*)\]\(([^)\s]+)(?:\s+&quot;[^)]*&quot;)?\)/g, (m, alt, url) => {
      const u = mdSafeUrl(url);
      return u ? `<img src="${u}" alt="${alt}" loading="lazy">` : alt;
    });
    s = s.replace(/\[([^\]]+)\]\(([^)\s]+)(?:\s+&quot;[^)]*&quot;)?\)/g, (m, label, url) => {
      const u = mdSafeUrl(url);
      if (!u) return label;
      return `<a href="${u}" target="_blank" rel="noopener noreferrer">${label}</a>`;
    });
    s = s.replace(/\*\*([^*\n]+)\*\*/g, '<strong>$1</strong>')
         .replace(/__([^_\n]+)__/g, '<strong>$1</strong>')
         .replace(/~~([^~\n]+)~~/g, '<del>$1</del>')
         .replace(/(^|[^*])\*([^*\n]+)\*(?!\*)/g, '$1<em>$2</em>')
         .replace(/(^|[^_])_([^_\n]+)_(?!_)/g, '$1<em>$2</em>');
    // 还原翻译/原文中保留的安全 HTML 语义标签
    s = s.replace(/&lt;(\/?)(u|mark|sup|sub|kbd|ins)\s*&gt;/gi, '<$1$2>')
         .replace(/&lt;br\s*\/?&gt;/gi, '<br>');
    s = s.replace(/\u0001C(\d+)\u0001/g, (m, n) => `<code>${codes[Number(n)] || ''}</code>`);
    return s;
  }

  function renderMarkdown(md) {
    let src = esc(String(md || '')).replace(/\r\n?/g, '\n');
    const blocks = [];
    src = src.replace(/^(?:```|~~~)[^\n]*\n([\s\S]*?)^(?:```|~~~)[ \t]*$/gm, (m, code) => {
      blocks.push(`<pre class="md-code"><code>${code.replace(/\n$/, '')}</code></pre>`);
      return `\u0000B${blocks.length - 1}\u0000`;
    });
    const lines = src.split('\n');
    const isTableSep = (x) => /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)+\|?\s*$/.test(x || '');
    const isBlockStart = (ln, next) => {
      const t = ln.trim();
      return !t || /^\u0000B\d+\u0000$/.test(t) || /^#{1,6}\s+/.test(t) || /^(&gt;\s?)+/.test(t)
        || /^([-*_])(\s*[-*_]){2,}\s*$/.test(t) || /^([-*+]|\d+[.)])\s+/.test(t)
        || (ln.includes('|') && isTableSep(next));
    };
    let out = '', i = 0;
    while (i < lines.length) {
      const ln = lines[i], t = ln.trim();
      if (!t) { i++; continue; }
      let bm = t.match(/^\u0000B(\d+)\u0000$/);
      if (bm) { out += blocks[Number(bm[1])] || ''; i++; continue; }
      let hm = ln.match(/^\s{0,3}(#{1,6})\s+(.*?)(?:\s+#+\s*)?$/);
      if (hm) { const lv = hm[1].length; out += `<h${lv}>${mdInline(hm[2])}</h${lv}>`; i++; continue; }
      if (/^([-*_])(\s*[-*_]){2,}\s*$/.test(t)) { out += '<hr>'; i++; continue; }
      if (/^(&gt;\s?)+/.test(t)) {
        const q = [];
        while (i < lines.length && /^\s*(&gt;\s?)+/.test(lines[i])) { q.push(mdInline(lines[i].replace(/^\s*(?:&gt;\s?)+/, ''))); i++; }
        out += `<blockquote><p>${q.join('<br>')}</p></blockquote>`;
        continue;
      }
      // GFM 表格
      if (ln.includes('|') && isTableSep(lines[i + 1])) {
        const splitRow = (r) => r.trim().replace(/^\|/, '').replace(/\|$/, '').split('|').map((c) => c.trim());
        const head = splitRow(ln);
        i += 2;
        const rows = [];
        while (i < lines.length && lines[i].trim() && lines[i].includes('|')) { rows.push(splitRow(lines[i])); i++; }
        out += '<div class="md-table-wrap"><table><thead><tr>' + head.map((c) => `<th>${mdInline(c)}</th>`).join('') + '</tr></thead><tbody>'
          + rows.map((r) => '<tr>' + head.map((_, k) => `<td>${mdInline(r[k] || '')}</td>`).join('') + '</tr>').join('') + '</tbody></table></div>';
        continue;
      }
      // 有序 / 无序列表
      let lm = ln.match(/^\s*([-*+]|\d+[.)])\s+(.*)$/);
      if (lm) {
        const ordered = /\d/.test(lm[1]);
        const items = [];
        while (i < lines.length) {
          const mm = lines[i].match(/^\s*([-*+]|\d+[.)])\s+(.*)$/);
          if (!mm || /\d/.test(mm[1]) !== ordered) break;
          let item = mm[2];
          const cb = item.match(/^\[([ xX])\]\s+(.*)$/);
          const prefix = cb ? `<input type="checkbox" disabled ${cb[1].toLowerCase() === 'x' ? 'checked' : ''}> ` : '';
          items.push(`<li>${prefix}${mdInline(cb ? cb[2] : item)}</li>`);
          i++;
        }
        out += ordered ? `<ol>${items.join('')}</ol>` : `<ul>${items.join('')}</ul>`;
        continue;
      }
      // 段落：合并到空行或下一个块
      const para = [mdInline(ln)];
      i++;
      while (i < lines.length && !isBlockStart(lines[i], lines[i + 1])) { para.push(mdInline(lines[i])); i++; }
      out += `<p>${para.join('<br>')}</p>`;
    }
    return out;
  }

  async function previewFile(path) {
    openModal({
      title: '文件预览', body: '<div class="empty">加载中…</div>', wide: true,
      foot: `<button class="btn" data-action="close-modal">关闭</button><button class="btn" data-action="reveal" data-path="${esc(path)}">打开所在位置</button><a class="btn btn-primary" href="/api/raw?path=${encodeURIComponent(path)}&download=1" target="_blank" rel="noopener">下载原文件</a>`,
    });
    try {
      const f = await api('/api/file?path=' + encodeURIComponent(path));
      let body = '';
      const lowName = String(f.name || path).toLowerCase();
      if (f.kind === 'text') {
        const meta = `<div class="small muted mb8">${esc(path)} · ${fmtBytes(f.size)}${f.truncated ? ' · 文件较大，仅显示前 200KB' : ''}</div>`;
        if (/\.(md|markdown)$/.test(lowName)) {
          body = meta + `<div class="preview-rich md-body">${renderMarkdown(f.content)}</div>` +
            `<details class="md-raw"><summary>查看 Markdown 原文（保留格式标记）</summary><pre class="preview-text">${esc(f.content)}</pre></details>`;
        } else if (/\.html?$/.test(lowName)) {
          body = meta + `<div class="small muted mb8">按原页面样式渲染（脚本已禁用，安全预览）；可点右上角下载或打开原始页面</div>` +
            `<iframe class="preview-frame" sandbox="allow-same-origin" referrerpolicy="no-referrer" src="${esc(f.raw_url)}" title="HTML 富文本预览"></iframe>`;
        } else {
          body = meta + `<pre class="preview-text">${esc(f.content)}</pre>`;
        }
      }
      else if (f.kind === 'image') body = `<div class="small muted mb8">${esc(path)} · ${fmtBytes(f.size)}</div><img class="preview-img" alt="${esc(f.name)}" src="${esc(f.raw_url)}">`;
      else if (f.kind === 'pdf') body = `<div class="small muted mb8">${esc(path)} · ${fmtBytes(f.size)}</div><iframe class="preview-frame" src="${esc(f.raw_url)}" title="PDF 预览"></iframe>`;
      else if (f.kind === 'video') body = `<div class="small muted mb8">${esc(path)} · ${fmtBytes(f.size)}</div><video class="preview-media" controls src="${esc(f.raw_url)}"></video>`;
      else if (f.kind === 'audio') body = `<div class="small muted mb8">${esc(path)} · ${fmtBytes(f.size)}</div><audio style="width:100%" controls src="${esc(f.raw_url)}"></audio>`;
      else if (f.kind === 'word') body = `<div class="empty"><div class="big">${esc(f.name)}</div><div class="small mb12">${fmtBytes(f.size)} · Word 文档（标题、字体字号颜色、对齐、列表、引用、表格、图片等按原页面版式还原）</div><div style="display:flex;gap:8px;justify-content:center;flex-wrap:wrap"><button class="btn btn-primary" data-action="open-file" data-path="${esc(path)}">用本机 Word 打开</button><a class="btn" href="${esc(f.raw_url)}&download=1" target="_blank" rel="noopener">下载 Word 文件</a></div></div>`;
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
    if (e.target && e.target.id === 'vt-file') { vtUpdateFileName(); return; }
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
      } else if (kind === 'apply-ft-filter') {
        applyFtFilter();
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
      else if (t.dataset.enter === 'apply-ft-filter') applyFtFilter();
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
      } else if (state.view === 'videotrans') {
        const active = (state.videoJobs || []).some((j) => ['queued', 'running'].includes(j.status));
        const playing = $$('#vt-jobs video, #vt-jobs audio').some((v) => !v.paused && !v.ended);
        if (active && !playing && $('#modal-mask').hidden && pollTick % 1 === 0) await refreshVideoJobs(false);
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