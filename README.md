<p align="center">
  <img src="https://cdn.jsdelivr.net/gh/free666-chu/hotvault@main/assets/branding/banner.jpg" alt="HotVault · 热点采集归档翻译台" width="100%">
</p>

<h1 align="center">HotVault · 热点采集归档翻译台</h1>

<p align="center"><b>抓下来 → 存下来 → 翻成本地中文，一条流水线跑完；不联网也能翻。</b></p>

<p align="center">
  <a href="https://github.com/free666-chu/hotvault/releases/latest"><img src="https://img.shields.io/github/v/release/free666-chu/hotvault?style=flat-square&color=3acbf7" alt="release"></a>
  <a href="https://github.com/free666-chu/hotvault/blob/main/LICENSE"><img src="https://img.shields.io/github/license/free666-chu/hotvault?style=flat-square&color=f2ae4e" alt="license"></a>
  <img src="https://img.shields.io/badge/python-3.11%2B-3acbf7?style=flat-square" alt="python">
  <img src="https://img.shields.io/badge/platform-Windows%2010%20%2F%2011-4b5563?style=flat-square" alt="platform">
  <a href="https://github.com/free666-chu/hotvault/commits/main"><img src="https://img.shields.io/github/last-commit/free666-chu/hotvault?style=flat-square&color=4b5563" alt="last commit"></a>
</p>

把 **Scrapling 0.5.4**（页面抓取）、**ArchiveBox 0.9.77**（WARC / HTML 快照归档）、**Argos Translate 1.11.0**（本地离线机器翻译，CTranslate2 推理）三个引擎整合成一套本地运行的自动化系统：自定义网站与热点源 → 定时抓取热点及各类附件 → 按日期与热点分文件夹归档（原版 / 翻译版） → **抓取正文时同步保留标题、加粗、斜体、下划线、链接、列表、引用、代码、表格、图片等原始排版（Markdown + 独立富文本 HTML），离线翻译成简体中文时按原格式回填** → 用本地关键词规则自动分类（可自定义分类条件；大模型仅保留为手动生成分类标准的可选项，采集与翻译过程不调用大模型）。

控制台是一个深色科技风的单页 Web 应用，所有卡片、列表项、按钮均可点击跳转，运行在 `http://127.0.0.1:18765`。

<p align="center"><b>三件事：把页面抓全 → 原样存成档案 → 全离线译成中文</b></p>

| 采集：一次抓到底 | 归档：能翻得回来 | 内容库：翻完还能找 |
| --- | --- | --- |
| <img src="https://cdn.jsdelivr.net/gh/free666-chu/hotvault@main/assets/readme/01-collect.jpg" width="330" alt="采集示意"> | <img src="https://cdn.jsdelivr.net/gh/free666-chu/hotvault@main/assets/readme/02-archive.jpg" width="330" alt="归档示意"> | <img src="https://cdn.jsdelivr.net/gh/free666-chu/hotvault@main/assets/readme/03-library.jpg" width="330" alt="内容库示意"> |
| 站点、热点、附件一起收，正文连排版一起带走 | 每天一个文件夹，WARC 快照 + 正文双份留底 | 按日期和主题排好，中文版直接读、直接检索 |

<p align="center"><sub>上图为氛围示意图（服务器机房与图书馆实景），非软件截图。</sub></p>

**文档**：[使用手册](docs/使用手册.md) · [环境说明](docs/环境说明.md) · [架构说明](docs/架构说明.md) · [更新记录](CHANGELOG.md)

---

## 一、快速启动

### 1. 准备 Python 环境

Windows 10/11 + Python 3.11 以上（建议 3.12）。

```powershell
cd HotVault
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -U pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

不想手敲就用脚本，它会检查 Python 版本、建 `.venv`、装依赖、装 Chromium，最后把还缺的东西列出来：

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\setup_env.ps1
# 想严格复现依赖： powershell -ExecutionPolicy Bypass -File .\scripts\setup_env.ps1 -UseLock
```

走手动路线的话，浏览器内核还需要单独装一次：

```powershell
.\.venv\Scripts\playwright.exe install chromium
```

### 2. 放置引擎与离线模型

仓库只带自研源码，第三方引擎、离线语言包和视频翻译引擎都在本仓库的 **Releases 附件**里。下载后解压到项目根目录（`engines/` 会和 `app.py` 同级）：

| 组件 | 放在哪 | 说明 |
| --- | --- | --- |
| Scrapling 0.5.4 | `.venv`（pip） | 页面抓取，`requirements.txt` 已包含 |
| ArchiveBox 0.9.77 | `.venv`（pip） | WARC / 快照归档，另需 `abx-dl` 命令可用 |
| Argos 离线语言包 | `engines/argos/` | 翻译核心，附件 `hotvault-engines-argos.zip` 解压即得，含 `en→zh`、`zh→en`、`ja→en`、`ko→en`、`fr→en`、`de→en`、`ru→en` |
| pyVideoTrans 4.21 | `engines/pyvideotrans/` | 视频翻译与 ZipVoice 音色克隆，附件 `hotvault-engines-pyvideotrans.zip`（已剔除 3 GB 的 `.venv`） |
| LinguaHaru 7.4.2 | `engines/lingua_haru/` | 旧版翻译引擎，当前流水线不再调用，按需取用 |

不想下大附件时，也可以只补装需要的语向：

```powershell
.\.venv\Scripts\python.exe scripts\install_argos_models.py en->zh ja->en zh->en
```

**视频翻译引擎**有自己独立的 Python 3.10 环境，解压后单独建一次：

```powershell
cd engines\pyvideotrans
py -3.10 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

### 3. （可选）填大模型 Key

翻译、分类、配音都在本地完成，不需要任何 Key。只有想手动用大模型「生成分类标准」时，才把 `data/settings.example.json` 复制成 `data/settings.json` 并填 `llm.api_key`。

### 4. 启动

双击项目根目录的 `start.bat`，它会用 `.venv` 里的解释器运行 `app.py`，并自动打开浏览器访问 `http://127.0.0.1:18765`。

手动启动：

```powershell
.\.venv\Scripts\python.exe app.py
```

可选环境变量：

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `HOTVAULT_PORT` | `18765` | 控制台端口 |
| `HOTVAULT_OPEN` | `1` | 设为 `0` 时启动后不自动打开浏览器 |

---

## 二、功能与需求对照

| # | 需求 | 实现位置与使用方式 |
| --- | --- | --- |
| 1 | 自定义爬取网站、名称、数量 | 「站点采集」页：`＋ 新增站点` 填写名称、网址、抓取方式（自动 / HTTP 直连 / 隐身浏览器）、抓取数量上限（页数）、分类提示、**是否同时抓取子域名（默认开启）** / 翻译 / 下载附件 / 启用；顶部可设置「本次抓取网站数量」、勾选站点后批量抓取。热点源同样支持自定义名称、地址、解析类型、每次抓取条数（1–50）。开启子域名后，同一主域名下的 `blog.`、`news.`、`m.`、`it.` 等子域名内容页会自动纳入候选；首页没有子域名链接时，会轻量探测 `www / m / blog / news / docs / en` 常见子域名，并至少为子域名内容页保留 1 个抓取名额。登录、注册、隐私条款、联系、创作者、Labs、标签页、搜索页等低价值路径会被过滤；站点抓取的页面默认开启「跳过无有效正文页面」（导航页 / 页脚页 / 脚本壳页直接跳过并计入日志，不算失败）。 |
| 2 | 自动翻译成简体中文并保持原格式 | 采集完成后自动进入翻译阶段：**离线翻译器 Argos Translate（本地 CTranslate2 推理，不调用大模型/不联网）** 处理 Word / Excel / PPT / PDF / HTML / SRT / VTT / ASS / SSA / LRC / TXT / Markdown / CSV / TSV / JSON / EPUB / ODT，保持文件名、目录结构与排版：Word 保留段落/表格/页眉页脚/加粗样式，Excel 保留工作表/单元格样式/公式，PPT 保留幻灯片/文本框/表格/备注，PDF 按原文本块位置回填中文（保留页面尺寸、图片、矢量布局），HTML 按整块句子翻译并原样保留所有标签/样式/链接（行内加粗、斜体、下划线、表格、代码块不会被打散），Markdown 用占位符保护标记后整句翻译并还原 `**加粗**`/`*斜体*`/`<u>下划线</u>`/链接/图片/列表/表格/代码块，字幕保留时间轴与样式标签；原文已是简体中文时直接原样复制到翻译版，不重复翻译；繁体中文用 OpenCC 转简体；图片、音视频原样复制。 |
| 3 | 抓取文本、视频、音频、PDF、Word、Excel、图片、字幕 | `hv/extractor.py` 解析页面正文并**同步抽取原始排版**：生成 `正文.md`（带标题层级、加粗、斜体、下划线、链接、图片、列表、引用、代码块、表格的 Markdown）、`正文.html`（内嵌原页面样式、可直接按原排版阅读的富文本正文）、`正文.docx`（**Word 文档，按原页面场景还原版式：标题层级、字体字号颜色、对齐、行距、首行缩进、加粗/斜体/下划线/删除线、真实超链接、列表、引用块、代码块、表格合并单元格、内嵌图片与图注、分隔线、页眉页脚与页码**；不再生成 `正文.txt`）与 `网页.html`；同时收集 `<img>`、图片链接、`<video>/<audio>/<source>`、`<track>` 字幕及所有指向 PDF / Word / Excel / PPT / 字幕 / 音视频的附件链接；图片下载到 `原版/图片`，其余文档、音视频、字幕等下载到 `原版/附件`（按类型记录在 `下载清单.json`，内容库中按类型显示徽标）；**视频下载后会校验音轨与响度，无音轨/完全静音的预览动效直接跳过并记为 `skipped`，不进入内容库**。Steam 商店页不再下载 HTML 里的无声 `<video>` 预览素材，改为通过官方 `appdetails` 接口获取带声音的游戏预告片（HLS/DASH，720p 上限）；已有无声视频可在内容库或文件分类页点「清理无声视频」移到 `data/archivebox/silent_videos_quarantine/`（不永久删除），并同步更新原版下载清单。「分类标准 → 全局抓取标准」可勾选目标资源类型。正文抽取带质量评分：先清理 `nav/footer/aside/header`、脚本、按钮、视频播放器提示与常见导航/侧栏容器，再按正文长度、链接密度、样板文字比例、标点与语义层级选主内容；有效文章正常抽取（`quality.level = ok`），视频页优先提取 JSON-LD / 播放器元数据中的频道、发布时间、时长与简介（`video`），只有导航/页脚/脚本壳的页面退化为 meta 描述的「页面摘要」（`summary`）或标记无有效正文（`low`，保留原网页快照），不再把页脚菜单当成正文。 |
| 4 | 定时爬取各大网站热点及相关附件 | 「热点与定时」页：内置 8 个国内热点源，并已配置 23 个海外娱乐/文档/社区平台热点源（Roblox、PlayStation Network、Steam、Twitch、Kick、YouTube Gaming、Discord、TikTok、Instagram Reels、YouTube Shorts、YouTube、Netflix、Vimeo、Dailymotion、Scribd、SlideShare、Issuu、Wattpad、Medium、Substack、Reddit、Quora、Stack Exchange）；其中 Roblox / Steam / Netflix / Dailymotion / Wattpad / Issuu / Stack Exchange 使用专用解析器，其余受官方接口反爬限制的平台使用 Bing News RSS 热点信号源。4 组定时任务（游戏 / 视频 / 文档阅读 / 讨论社区）默认启用，每天 08:00–08:30 与 20:00–20:30 分组执行。每条热点抓取页面正文与附件；ArchiveBox 快照默认关闭，开启后写入 `data/archivebox/topic_snapshots/`，不进入内容库，避免 JS/CSS/字体等程序文件污染检索。 |
| 5 | 自动整理为按日期命名的文件夹 | 所有产出统一归档到 `output/YYYY-MM-DD/`，同一天的所有主题都放在当天日期文件夹下。 |
| 6 | 每个热点独立文件夹，分「原版」「翻译版」 | `output/YYYY-MM-DD/<热点主题名>/` 下固定包含 `原版/` 与 `翻译版/` 两个目录，另有 `meta.json`（分类、标签、摘要、来源等）与 `翻译结果.json`（逐文件翻译报告）。 |
| 7 | 自动分类、自定义分类条件、可选大模型创建爬取标准 | 「分类标准」页：默认 12 个分类及其关键词、排除词、资源类型、最少字数可增删改；**采集时的自动分类只走本地关键词匹配规则**（`hv/classifier.py::keyword_classify`，输出 `classification.by = "keyword"`，不发任何网络/大模型请求），支持对已有主题「重新分类」。输入一句话需求后点击「让大模型生成分类标准」是**手动可选**功能（需先在系统设置填 API Key），生成方案可预览、确认后应用保存；不点击就不会调用大模型。 |
| 8 | 「我的电脑」页面灵活、按钮全部可跳转 | 控制台默认首页 `#/computer`：Hero 快捷按钮、5 张统计卡、4 张磁盘与引擎卡、快捷入口 6 项、今日主题列表、最近任务、目录快捷方式全部可点击；侧边导航与顶部搜索栏（回车搜索跳转内容库）常驻，任何卡片 / 列表项 / 文件行 / 按钮都绑定 `data-action` 统一事件委托跳转或打开弹窗。 |
| 9 | 爬取内容按文件类型分类 | 侧边栏「文件分类」页（`#/filetypes`）：自动扫描 `output/` 下所有主题的 `原版` / `翻译版` 内容文件，按 **Word 文档、PDF 文档、图片、视频、音频、字幕、网页、文本 / 文章、Excel 表格、PPT 演示文稿、数据 / 清单、压缩包、其他文件** 归类，展示每类数量、体积与原版/翻译版拆分；可点击类型卡片筛选，并按关键词、原版/翻译版、日期过滤，文件支持预览、下载、跳回所属主题、打开所在位置。自动排除 `_docx_img_cache`、`~$` 临时文件、ArchiveBox 镜像及 js/css/字体等程序文件；异常扩展名图片（如百度带查询串的 `.com&app=...`、`.jpg@1200w`）通过文件头字节兜底归入「图片」。 |

---

## 三、目录结构

```
HotVault/
├─ app.py                 FastAPI 后端（全部 API + 静态站点 + 启动自开浏览器）
├─ start.bat              Windows 一键启动脚本（控制台 http://127.0.0.1:18765）
├─ requirements.txt       依赖清单（后端 / 抓取 / 下载 / 离线翻译 / 文档解析 / Word 导出）
├─ requirements.lock      完整依赖快照（pip freeze，227 项，已剔除本机路径）
├─ CHANGELOG.md           版本更新记录（v1.0.0 → v1.3.0）
├─ LICENSE                MIT
├─ docs/
│  ├─ 使用手册.md          从装环境到日常使用的完整操作手册
│  ├─ 环境说明.md          三层环境、体积预算、系统依赖、附件落点、环境变量
│  └─ 架构说明.md          进程结构、数据流、模块职责、存储、并发与扩展点
├─ web/
│  ├─ index.html          单页控制台外壳
│  ├─ style.css           深色科技风样式（响应式）
│  └─ app.js              Hash 路由与全部交互逻辑
├─ hv/                    核心业务模块
│  ├─ paths.py            目录常量
│  ├─ store.py            JSON 数据读写与默认站点 / 热点源 / 分类 / 标准
│  ├─ llm.py              OpenAI 兼容大模型调用（仅手动「生成分类标准」可选使用）
│  ├─ scraper.py          Scrapling 抓取（HTTP 优先，自动降级隐身浏览器 / 媒体嗅探）
│  ├─ extractor.py        正文抽取、图片 / 音视频 / 字幕 / 附件链接发现
│  ├─ docx_writer.py      Word 高保真导出（CSS 解析、标题/段落/列表/引用/代码/表格/图片/页眉页脚页码）
│  ├─ downloader.py       附件与音视频下载（curl_cffi + yt-dlp + ffmpeg + cookies.txt）
│  ├─ archiver.py         ArchiveBox 快照（abx-dl: wget + title + htmltotext + hashes + favicon）
│  ├─ offline_mt.py       离线机器翻译核心（Argos 模型 + CTranslate2 直接推理、分句、语言检测、繁转简）
│  ├─ video_translate.py  视频翻译模块（调用 engines/pyvideotrans CLI、任务队列、进度日志、成片与字幕管理）
│  ├─ file_classifier.py  按文件类型分类扫描（统计、筛选、异常扩展名文件头识别）
│  ├─ translator.py       多格式离线翻译（保持原格式）、简体中文检测、无文本文件复制
│  ├─ classifier.py       本地关键词自动分类（采集用）、手动可选的「生成分类标准」
│  ├─ hot.py              热点源解析（微博 / 知乎 / 百度 / B 站 / 头条 / RSS / JSON / HTML）
│  ├─ scheduler.py        APScheduler 定时任务管理
│  └─ pipeline.py         采集 → 归档 → 离线翻译 → 本地关键词分类 任务流水线
├─ engines/               第三方引擎与离线模型（Release 附件提供，不入仓库）
│  ├─ argos/              Argos 离线语言包（packages/）与下载缓存（downloads/）
│  ├─ pyvideotrans/       pyVideoTrans 4.21 源码、模型缓存与独立 .venv（视频翻译 / 音色克隆）
│  └─ lingua_haru/        LinguaHaru 7.4.2（保留的旧引擎与 BabelDOC 资源，当前流水线不再调用）
├─ scripts/
│  ├─ setup_env.ps1             一键检查 Python、建环境、装依赖与 Chromium
│  ├─ install_argos_models.py   幂等安装/补装 Argos 离线语言包
│  └─ fetch_babeldoc_assets.py  旧 BabelDOC 资源拉取脚本（保留备用）
├─ data/                  配置与运行数据（settings.json / sites.json / hot_sources.json / schedules.json / tasks.json / archivebox/ / cookies/）
├─ data/archivebox/topic_snapshots/  ArchiveBox 快照（在 output 之外，不计入内容库文件数）
├─ output/                内容库：output/YYYY-MM-DD/主题名/{原版,翻译版,...}（自动过滤 js/css/字体等程序文件）
└─ .venv/                 本机虚拟环境（自建，不入仓库）
```

---

## 四、归档目录长什么样

```
output/2026-12-28/某个热点主题/
├─ 原版/
│  ├─ 网页.html            页面 HTML
│  ├─ 正文.md              带格式正文（标题/加粗/斜体/下划线/链接/图片/列表/引用/代码/表格）
│  ├─ 正文.html            富文本正文（内嵌原页面样式，独立可读）
│  ├─ 正文.docx            Word 正文（高保真还原原页面版式，旧 正文.txt 已停用并隔离归档）
│  ├─ 页面信息.json        标题、来源、URL、抓取时间、字数
│  ├─ 下载清单.json        下载资源清单与状态（含类型：图片 / 视频 / 音频 / PDF / Word / Excel / 字幕…）
│  ├─ 图片/                页面图片（含图片直链）
│  └─ 附件/                文档（PDF / Word / Excel / PPT）、音视频、字幕等附件
├─ 翻译版/                  （ArchiveBox 快照若启用会写到 data/archivebox/topic_snapshots/<date>/<topic>/ArchiveBox，不放入此处）
│  ├─ 网页.html            保持原结构的简体中文版
│  ├─ 正文.md              原格式保留的简体中文 Markdown
│  ├─ 正文.html            原格式保留的简体中文富文本正文
│  ├─ 正文.docx            简体中文 Word 正文（保留原页面版式与配图）
│  ├─ 图片/ 附件/ ...      无文本文件原样复制；可翻译文档输出简体中文版
├─ meta.json               标题、分类、标签、摘要、来源、计数、翻译状态
└─ 翻译结果.json           每个文件的翻译状态（translated / copied / partial / failed）与说明
```

关于离线翻译（不调用大模型）：

- **翻译器**：`hv/offline_mt.py` 直接读取 `engines/argos/packages` 里的 Argos Translate 模型，用 `ctranslate2.Translator` 在本地 CPU 推理；自带语言检测、分句、繁体→简体（OpenCC）与内存缓存。默认已安装 `en、ja、ko、fr、de、ru → 简体中文` 的语言路线（`en→zh` 直译，其余经 `→en→zh` 转换），不依赖 DeepSeek、不需要 API Key、不联网、不调用任何大模型 API。需要补装其他语种可运行：
  ```powershell
  .\.venv\Scripts\python.exe scripts\install_argos_models.py es->en it->en
  ```
- **简体中文原文自动跳过**：所有支持格式在翻译前都会检测原文是否已是简体中文，是则直接原样复制到翻译版，标记 `status=copied`，不浪费算力。
- **HTML 整页 / 富文本正文翻译**：小于 600 KB 且去脚本样式后可见文本不超过 12000 字符的页面整页翻译；`正文.html` 与整页 HTML 都改为**按块级元素整句翻译**——先把块内所有标签（如 `<strong>`、`<em>`、`<a>`、`<u>`、`<table>`、`<code>`、`<img>`）替换成 `{Z0}` 占位符，整句交给 Argos 翻译后再逐个还原，避免英文被行内标签切碎造成错译，同时完整保留原页面的 style/class、链接、图片、表格、代码块与加粗/斜体/下划线；只改可见文本和 title/alt/meta description 等属性，跳过 script/style/code/pre。预览时 `.md` 按格式化排版展示，`.html` 用禁脚本的沙箱 iframe 按原页面样式渲染。
- **PDF**：用 PyMuPDF 提取每页文本块 → 删除原文字层（不破坏图片和矢量图形）→ 在原始文本块位置用内置中文字体回填译文，自动缩放字号以适配原文本框，保留页面尺寸、图片与整体版式，输出 `翻译版/附件/<原名>.pdf`（状态 `translated`）。无文本层的扫描件原样复制并标注；不调用大模型，也不依赖 babeldoc。
- **Word / Excel / PPT**：Word 直接改写 `w:t` 文本节点（保留样式、加粗、表格、页眉页脚、图片）；Excel 用 openpyxl 改写字符串单元格（保留工作表、样式、公式）；PPT 用 python-pptx 改写文本框/表格/备注（保留幻灯片结构）。
- **字幕 / 歌词**：SRT / VTT / ASS / SSA / LRC 保留序号、时间轴、样式标签与 `{\...}` 覆盖标签，只翻译文本。
- **其他格式**：Markdown 用 `{Z0}` 占位符保护行内标记后整句翻译再还原，保留标题/加粗/斜体/下划线/删除线/列表/引用/代码块/表格/链接/图片；CSV/TSV 保留行列与分隔符；JSON 保留键名与层级；EPUB / ODT 保留打包结构与样式；TXT 按行保留。
- **图片 / 视频 / 音频**：无文本可翻译，原样复制到翻译版。
- **正文与大小限制**：`正文.md` 正文超过 8000 字时截断并注明完整内容见 `原版/网页.html`；`正文.html` 保留完整抽取的富文本正文；单文件超过 40 MB（可在设置调整）只复制原文。

---

## 五、内置站点、热点源与定时任务

- **默认站点（4 个，可增删改）**：IT之家、少数派、36氪、澎湃新闻，默认每个站点最多抓取 3 页；IT之家已用真实任务验证过。
- **已配置的 13 个站点全部有专属爬取策略**（`hv/site_profiles.py`，站点卡片会显示绿色「专属解析」徽章与策略说明；不依赖大模型）：

| 站点 | 专属爬取方式 | 产出 |
|---|---|---|
| IT之家 / 少数派 / BBC / NPR / Al Jazeera | 官方 RSS 发现最新文章 → 抓原页正文与图片；原页被拦或正文低质时自动回退为官方 RSS 摘要 | 正文或 `feed` 官方摘要 |
| 36氪 | 官方热榜接口发现 50 条热门文章 → HTTP 正文阅读通道（r.jina.ai，纯网页转 Markdown，不调用大模型）取全文与图片 → 再下载图片附件；正文通道失败时保留热榜摘要 | 完整正文 + 配图 |
| 澎湃新闻 / The Guardian | 首页与栏目链接发现 → 页面正文抽取（含音频/图片附件） | 完整正文 + 附件 |
| YouTube | `yt-dlp` 搜索热门视频或解析频道/播放列表/单视频 → 视频页标题、频道、发布时间、简介 + 视频文件 | `video` 视频元数据 |
| TikTok | 公开数据接口取热门视频与图文帖子（不登录）；视频直接下载 mp4 并附封面，图文帖子只下载图片、不把背景音乐误当视频 | `video` 文案+作者+互动数据+媒体 |
| X / 推特 | X 首页有登录墙 → 抓美国趋势榜（Trends24）的话题、排名、讨论量与搜索链接，结果缓存 24 小时；再为每个趋势话题匹配 Bing News RSS 的真实新闻报道，逐篇抓取新闻正文、图片与译文（不再生成只有排名和链接的空白趋势卡）；趋势页与缓存都失败才回退 Bing News 最新 X 资讯 | `ok` 新闻正文 / `feed` 相关报道聚合 |
| Sky News | 官方 8 个栏目 RSS（home/world/us/uk/business/technology/politics/entertainment/sports），原页 403，直接保存官方标题/摘要/发布时间/配图 | `feed` 官方摘要 |
| Instagram | 官方页与镜像接口均有登录墙/限流 → 回退 Bing News RSS 的 Instagram 相关报道，逐条抓原文正文；配置 cookies.txt 后优先尝试抓帖子链接 | 相关报道正文 |

- **内容质量等级**：`ok`（正文）、`video`（视频元数据/文案）、`feed`（官方 RSS 摘要、Bing 资讯或榜单条目 + 相关报道聚合）、`trend`（仅榜单数据，现已尽量避免）在内容库「有效」筛选中都算有效；`summary` / `low` / `fallback` 仍视为低质。
- **榜单热点的有效信息兜底**：微博热搜等只拿到榜单标题的热点，会自动按标题检索 Bing News RSS，把 4–6 条相关报道的标题、发布时间、摘要、原文链接与配图聚合进正文和 Word 文档，不再留下只有标题、排名、链接的空白卡片。
- **空壳页兜底（不再往内容库写空页面）**：热点条目遇到登录墙、反爬或 JavaScript 空壳时，优先改用官方摘要卡（`feed`），没有摘要则保存榜单条目卡（标题、来源、热度、链接，`trend`）；MSN 文章页通过 `assets.msn.com/content/view/v2/Detail/{locale}/{id}` 官方内容接口提取完整正文与配图。历史遗留的空壳主题已移到 `data/archivebox/low_quality_quarantine/`（未删除，清单见 `manifest_2026-12-28.json`）。
- **内置热点源（8 个国内 + 23 个海外平台）**：国内：微博热搜、知乎热榜、百度热搜、哔哩哔哩热门、今日头条热榜、IT之家 RSS、36氪 RSS、少数派 RSS；海外：Roblox、PlayStation Network、Steam、Twitch、Kick、YouTube Gaming、Discord、TikTok、Instagram Reels、YouTube Shorts、YouTube、Netflix、Vimeo、Dailymotion、Scribd、SlideShare、Issuu、Wattpad、Medium、Substack、Reddit、Quora、Stack Exchange。海外平台每个源默认抓 3 条。
- **默认定时任务（6 个）**：`每日热点早报`、`每2小时热点追踪` 默认暂停；4 个海外平台分组定时任务默认启用：游戏平台（08:00 / 20:00）、视频平台（08:10 / 20:10）、文档阅读平台（08:20 / 20:20）、讨论社区（08:30 / 20:30）。
- **默认分类（12 个）**：科技、财经、社会、娱乐、体育、教育、健康、国际、汽车、游戏、生活、其他（兜底）。


---

## 六、下载受限网站：已接入的开源方案（GitHub 调研落地）

针对常见的 7 类下载失败原因，HotVault 已把 GitHub 上成熟的开源组件接到下载链路里（依赖见 `requirements.txt`，或按第 2 步说明放置）：

| 下载失败原因 | HotVault 现在的处理方式 | 开源组件 / 来源 |
| --- | --- | --- |
| 需要登录、付费、验证码或特定 Cookie | 在设置页填写 `cookies.txt` 路径（默认自动读取 `data/cookies/cookies.txt`），抓页面、`curl_cffi` 下载、`yt-dlp` 下载统一复用；也可选择「读取本机浏览器 Cookie」（Edge / Chrome / Firefox / Brave）让 `yt-dlp` 直接使用已登录会话。验证码需先在浏览器手动完成后导出 Cookie。 | [yt-dlp](https://github.com/yt-dlp/yt-dlp)（`cookiefile` / `cookiesfrombrowser`）、[curl_cffi](https://github.com/lexiforest/curl_cffi) |
| 视频有 DRM 加密、防下载或版权限制 | 不提供、也不集成任何 DRM 绕过方案；`yt-dlp` 检测到 DRM 后直接返回「受 DRM 加密保护（版权限制），无法下载」，正文、图片、字幕和其他非 DRM 附件仍正常归档。 | [yt-dlp](https://github.com/yt-dlp/yt-dlp) |
| 内容由复杂 JavaScript 动态加载，等待时间不足 | 隐身浏览器打开页面后等待「浏览器动态加载额外等待（毫秒）」，支持 `page_action` 自动尝试播放页面里的 `<video>/<audio>`，从网络响应、`performance` 资源记录和 DOM `currentSrc` 三路嗅探 `.m3u8/.mpd/.mp4/.webm/.mp3/.m4a` 等媒体地址，再交给下载器。 | Scrapling 0.5.4 StealthyFetcher（已内置） |
| 网站有反爬、封禁、限流或地区限制 | 普通附件走 `curl_cffi` 的 Chrome TLS 指纹伪装；视频走 `yt-dlp` 的 `impersonate=chrome`；页面抓取可切换隐身浏览器模式。遇到地区限制会给出明确错误提示，不伪造来源。 | [curl_cffi](https://github.com/lexiforest/curl_cffi)、[yt-dlp](https://github.com/yt-dlp/yt-dlp) |
| 视频地址是临时签名链接，过期后无法下载 | 由 `yt-dlp` 直接解析页面重新获取最新流地址；HLS / DASH 分片用 `yt-dlp` + 内置 `ffmpeg` 下载并合并，不再拿着旧直链硬下。 | [yt-dlp](https://github.com/yt-dlp/yt-dlp)、imageio-ffmpeg |
| 某些资源只允许浏览器播放，不允许直接保存 | 页面识别到视频页、iframe 播放器、`og:video` 或页面含播放器特征时，自动用隐身浏览器嗅探真实媒体流（包括 `blob:` 播放器背后请求的 m3u8/mp4），再交给 `yt-dlp` 下载。 | Scrapling 0.5.4 + [yt-dlp](https://github.com/yt-dlp/yt-dlp) |

### 怎么使用 Cookie（解决登录 / 付费 / 验证码）

1. 在 Chrome / Edge 安装开源扩展「Get cookies.txt LOCALLY」，打开目标网站并登录，完成可能弹出的验证码。
2. 在目标网站页面点击扩展 → Export → 选择 Netscape 格式，保存为 `HotVault\data\cookies\cookies.txt`。
3. 不用改代码：系统会自动读取；也可以在「系统设置 → 爬虫与采集设置」里填写其他 Cookie 文件路径，或选择「读取本机浏览器 Cookie」（读 Chrome / Edge 前请先关闭浏览器）。
4. 详细说明见 `data\cookies\README.txt`。

### 下载链路怎么选引擎

- `.m3u8 / .mpd / .ism` 或视频页链接 → 先用 `yt-dlp`（HLS / DASH / 临时签名 / 数千站点），`ffmpeg` 自动合并音视频。
- 普通文件（PDF / Word / Excel / 图片等）→ 先用 `curl_cffi` 伪装 Chrome TLS 指纹下载，失败再退回 `requests`。
- 视频 / 音频直链直下失败（403、返回登录网页、链接过期）→ 自动改用 `yt-dlp` 重新解析并下载。
- 每个成功下载的资源都会在 `原版/下载清单.json` 里记录 `engine`（`curl_cffi` / `yt-dlp` / `requests`），失败项记录具体原因，方便排查。

---

## 七、离线翻译、可选大模型与设置

- 「系统设置」页可配置：大模型 API Key / Base URL / 模型名称（**仅手动生成分类标准时可选使用**）、离线翻译目标语言说明（简体中文）/ 单文件大小上限 / 是否启用自动翻译 / 是否翻译整页 HTML、爬虫抓取方式 / 超时 / 默认站点数 / 默认页数 / 附件大小上限 / 每页图片数 / 浏览器动态加载额外等待 / Cookie 文件路径 / 读取本机浏览器 Cookie / 是否启用 ArchiveBox 快照、是否下载附件。
- **采集自动分类不调用 AI**：`hv/classifier.py::classify()` 固定走本地 `keyword_classify`，按你在「分类标准」页维护的关键词、排除词、提示分类和最少字数打分，输出标签与摘要（`by=keyword`、`reason=关键词匹配（未调用大模型）`）；不会读取也不会请求大模型。
- **翻译不调用 AI**：`hv/translator.py` 只依赖 `hv/offline_mt.py` 的本地 Argos 模型，`engines/argos/packages` 就绪即可翻译，无需 API Key。
- **大模型仅剩一个手动可选入口**：「分类标准」页的「让大模型生成分类标准」按钮，只有你点击时才向配置的模型发送请求，用于把一句需求转换成分类与关键词方案；生成后仍需预览确认才会保存。不点击不会产生任何大模型请求。
- 测试按钮：大模型「测试连接」（可选）、离线翻译「测试翻译引擎」、引擎状态卡片各自「测试」，均会真实调用对应引擎；离线翻译测试不需要网络。
- API Key 只保存在本机 `data/settings.json`，前端只显示脱敏提示（如 `sk-••••abcd`）；当前翻译流程不再把 Key 同步给任何翻译引擎。
- **视频配音的音频工程参数**写在 `data/settings.json` 的 `audio` 段（也可以直接用环境变量覆盖）：`loudness_normalize`（默认 `true`，成片统一响度）、`loudness_target`（默认 `-16` LUFS）、`audio_bitrate`（默认 `192k`）。改完重启后端生效，不用重装引擎。

---

## 八、主要 API（`http://127.0.0.1:18765`）

| 分类 | 接口 |
| --- | --- |
| 概览 | `GET /api/overview`、`GET /api/engines`、`POST /api/engines/test` |
| 站点 | `GET/POST /api/sites`、`PUT/DELETE /api/sites/{id}`、`POST /api/sites/{id}/run`、`POST /api/sites/run` |
| 任务 | `GET /api/tasks`、`GET /api/tasks/{id}`、`POST /api/tasks/{id}/cancel`、`POST /api/tasks/clear` |
| 热点 | `GET/POST /api/hot/sources`、`PUT/DELETE /api/hot/sources/{id}`、`POST /api/hot/sources/{id}/preview`、`POST /api/hot/sources/{id}/run`、`POST /api/hot/run` |
| 定时 | `GET/POST /api/schedules`、`PUT/DELETE /api/schedules/{id}`、`POST /api/schedules/{id}/toggle`、`POST /api/schedules/{id}/run` |
| 分类 | `GET/POST /api/categories`、`PUT/DELETE /api/categories/{id}`、`PUT /api/categories/standard`、`POST /api/categories/generate`、`POST /api/categories/apply` |
| 内容库 | `GET /api/library`、`POST /api/library/cleanup`、`POST /api/library/cleanup-silent-videos`、`GET /api/file-types`（文件类型统计 + `type` / `variant` / `date` / `q` / `limit` / `offset` 筛选）、`GET /api/topic/{date}/{topic}`、`POST /api/topic/{date}/{topic}/translate`、`POST /api/topic/{date}/{topic}/reclassify`、`GET /api/file`、`GET /api/raw` |
| 打开 | `POST /api/reveal`、`POST /api/open-url` |
| 设置 | `GET/PUT /api/settings`、`POST /api/settings/test-llm`、`POST /api/settings/test-translate` |
| 视频剪辑与翻译 / 音色学习 | `GET /api/video/info`、`GET /api/video/jobs`、`GET /api/video/jobs/{id}`、`POST /api/video/run`（二进制上传 + 查询参数选语言/模型/通道/配音/字幕及 `trim_start` / `trim_end` / `clip_only`）、`POST /api/video/run-local`、`POST /api/video/jobs/{id}/cancel`、`DELETE /api/video/jobs/{id}`、静态成片 `/vt-media/{id}/...`；`GET /api/voice-profiles`、`POST /api/voice-profiles/learn`（二进制上传人声/视频，支持 `start_sec`，自动转写参考文字并学习音色）、`POST /api/voice-profiles/learn-local`、`POST /api/voice-profiles/{id}/preview`、`DELETE /api/voice-profiles/{id}`、试听 `/voice-media/{id}/preview.wav` |
| 归档 | `GET /api/archivebox/info`、`POST /api/archivebox/test` |

---

## 九、已知限制与注意事项

1. **离线机器翻译质量**：Argos Translate 是本地神经机器翻译模型，不是大语言模型，语句可能偏直译、专有名词或长难句不如在线大模型自然；但它完全不调用 AI/大模型 API，断网可用、零费用。当前已装语言路线为 `en / ja / ko / fr / de / ru → 简体中文`（另含 `zh→en` 辅助）；如需西语/意语/葡语等，可用 `scripts\install_argos_models.py <src>->en ...` 补装。
2. **PDF 版式翻译**：当前走 PyMuPDF 文本块级回填（删原文字层 + 原位插入中文字体、自动缩字号），保留页面尺寸、图片与矢量布局，不依赖 babeldoc 也不调用大模型；对扫描件/纯图片 PDF（无文本层）会原样复制并标注。极复杂多栏、表格或艺术排版 PDF 可能出现局部换行/字号变化；旧 `engines/lingua_haru` 与 babeldoc 资源仍在项目中但流水线已不使用。
3. **下载限制**：DRM 加密视频（如 Widevine / PlayReady / FairPlay）受版权保护，HotVault 不提供绕过；需要登录 / 付费 / 验证码的资源必须提供你自己有权访问的 Cookie；地区限制与站点封禁不会伪造来源规避。浏览器嗅探与 `yt-dlp` 已覆盖 HLS / DASH、临时签名链接、复杂 JS 播放器、常见反爬指纹；极少数强反爬站点仍可能失败，失败原因会写入 `下载清单.json`。
4. **ArchiveBox 运行方式**：Windows 下不使用 `archivebox add` 的前台 supervisord，而是调用 `abx-dl dl --plugins=wget,title,htmltotext,hashes,favicon` 生成一次性快照（WARC + HTML + 资源 + 文本 + 哈希）。
5. **今日头条热榜**：接口响应较慢，预览约 40 秒，抓取时需耐心等待。
6. **中文内容自动跳过翻译**：避免把简体中文再翻译一遍；若需强制重翻，可修改 `meta.json` 或在内容库删除 `翻译版` 后点击「重新翻译」。
7. **端口**：默认 `18765`，如被占用可用环境变量 `HOTVAULT_PORT` 覆盖；`start.bat` 已固定为 `18765`。
8. **隐私**：`data/settings.json` 存 API Key（仅手动生成分类标准时用到）、`data/cookies/` 存登录 Cookie、`data/archivebox` 与 `output/` 存采集结果。这些路径都在 `.gitignore` 里，提交前用 `git status` 确认没有被跟踪。
9. 运行日志在 `data/work/server.log`，任务日志可在「任务中心」实时查看；运行中任务每 2 秒自动刷新进度。
10. **纯 JavaScript 动态渲染页面（如 YouTube 首页、频道壳页）**：HTTP 直连拿到的是脚本骨架，真正内容由浏览器端渲染；现在不会再误把页脚菜单当正文，而是回退为页面摘要（`quality.level = summary`），站点任务默认跳过这类无有效正文页面。想抓到动态渲染的正文，可在站点编辑里把「抓取方式」改为 `browser`（隐身浏览器）并适当增加设置里的动态加载等待时间，或直接填写具体文章 / 视频详情页的网址。
11. **子域名范围**：默认抓取同一主域名下的子域名页面；首页暴露的子域名链接会直接纳入，没有暴露时只探测 `www / m / blog / news / docs / en` 这几个常见子域名，不做全网子域名枚举 / 证书透明日志爆破。`localhost`、IP 地址与 `.local` 内网地址不会触发子域名探测，仅按链接范围匹配。已有站点数据无需手动迁移，缺失 `include_subdomains` 字段时按开启处理，可在站点卡片上随时开关。
12. **视频翻译（pyVideoTrans）**：任务数据在 `data/video_translate/`（上传缓存、`jobs.json`、成片输出 `outputs/<任务号>/`、被删除任务移入 `trash/`），不会混入内容库日期目录。任务开始前用 `ffprobe` 检查是否有音轨、用 `ffmpeg volumedetect` 判断是否静音：无音轨/全静音直接失败并说明原因；有声音但 Whisper VAD 检测不到人声（日志出现「没有识别到任何说话声」/`duration_after_vad=0.0s`）时，任务标记为完成并注明「未检测到说话声，已保留原视频」，把原视频原样复制到输出目录，不再报笼统的退出码 1。faster-whisper 识别模型首次使用时自动从 `HF_ENDPOINT=https://hf-mirror.com` 下载到 `engines/pyvideotrans/models/`（tiny 约 75MB，建议先用 tiny/base 测试）；无 NVIDIA GPU 时只走 CPU，自动跳过 CUDA。Google / Microsoft 免费翻译通道和 Edge-TTS 需要联网；若只需要离线流程，可只把视频翻译当作字幕生成/识别工具使用，或后续在 `engines/pyvideotrans` 补装本地 M2M100 翻译模型（当前页面只暴露不调用大模型的免费机器翻译通道）。
13. **视频剪辑 + 音色学习 + 翻译配音（一体化）**：侧边栏「视频剪辑与翻译」页把剪辑、音色学习、翻译配音合成同一个工作区：① 选视频/音频（上传或本机路径）→ ② 填「开始时间 / 结束时间（秒）」用 ffmpeg 剪辑，勾选「只导出剪辑片段（不翻译）」则只输出 `*_clip.mp4`；不勾选则把剪辑后的片段作为翻译输入（临时文件在 `data/video_translate/edit_tmp/<任务号>/`，任务结束自动清理）→ ③「从当前视频学习音色」直接从当前视频（或另传 3–10 秒人声样本）从开始时间起截 10 秒提取人声，自动转写参考文字并学习为音色，学完自动设为当前配音音色；已学习音色旁有「设为配音音色 / 试听音色 / 删除」→ ④ 选配音音色后点「开始剪辑并翻译」。已下载并启用 pyVideoTrans 内置 **ZipVoice 中英零样本音色克隆**模型（`engines/pyvideotrans/models/zipvoice/`，ONNX int8，约 195 MB，纯 CPU 可跑，无需训练）；音色档案存 `data/voice_profiles/<id>/` 并同步到 `engines/pyvideotrans/f5-tts/<id>.wav` 与 `videotrans/params.json` 的 `f5tts_role`。配音音色下拉框内置「多角色自动配音（分离背景音 → 识别说话人 → 每个角色克隆各自音色）」`__clone__` 和「已学习音色 · 名称」`__vp__:<id>`，选择后 `_build_cmd` 自动使用 `--tts_type 10`（`--voice_role clone` 或 `<id>.wav`）；试听合成 `/voice-media/<id>/preview.wav`，删除移入 `data/voice_profiles/_trash/`。当前 ZipVoice 克隆配音只支持中文 / 英文音色与目标语言（「多角色自动配音」还要求源视频是中文/英文；其他语言请用 Edge-TTS 或先学习一段中文/英文参考音色）。

14. **自动多角色配音流水线（视频 → 分离背景音 → 分流说话人 → 分角色克隆配音）**：在「视频剪辑与翻译」页导入视频后，把④「配音音色」选为「多角色自动配音」再提交即可，系统会按以下顺序自动执行并把中间产物与最终成片保存在 `data/video_translate/outputs/<任务号>/`：
    - **提取视频/音频 + 分离人声与背景音**：`--is_separate --uvr_model spleeter` 调用本地 ONNX Spleeter 模型（`engines/pyvideotrans/models/onnx/vocals.fp16.onnx`、`accompaniment.fp16.onnx`）分离出 `vocal.wav`（人声）与 `instrument.wav`（背景音乐/环境音）。
    - **自动检测不同说话人**：`--enable_diariz --nums_diariz 0 --speaker_model built` 使用本地 ONNX 声纹分段模型 `seg_model.onnx` + 中文/英文说话人嵌入模型 `3dspeaker_..._16k.onnx` / `nemo_en_titanet_small.onnx` 自动聚类说话人；识别到的每个角色会分配一个缺省参考音频（优先 3–10 秒整句，其次 2–10 秒，最后取最长一句 0.8–12 秒），如果某角色有参考音频则其全部台词都固定使用该角色音色（不再逐句换声），确保同一角色全程一致。导出 `speaker_roles.json`（每个角色的 `reference_wav`、`reference_text`、台词句数、总时长）、`speaker_lines.json`（每句对应的角色）与 `speakers/spkX.wav`，任务卡片会用音频播放器列出每个已学习角色。
    - **按角色翻译并克隆各自音色配音**：识别时已把说话人标签写入字幕断句；翻译后 ZipVoice 按每句所属角色使用该角色参考音色合成对应语言；为保证中文/英文都可用，首次运行时用本地 `espeak-ng`（`phonemizer-fork` + `espeakng-loader`）把英文目标文本/英文参考文本转成 IPA 音素并追加到临时词典再交给 ZipVoice。
    - **混回背景音并合成成片**：配音完成后按 `embed_bgm` 把 `instrument.wav` 以 0.8 倍音量重新混入，生成硬字幕 MP4；任务结束阶段显示「多角色配音完成（识别到 N 个角色）」。
    - **已调优的本地配置**：`engines/pyvideotrans/videotrans/cfg.json` 中 `min_speech_duration_ms=500`、`min_silence_duration_ms=350`（避免短句被 VAD 吞掉）、`beam_size=1`/`best_of=1`（faster-whisper tiny 在 `beam_size=5` 时可能提前截断后半段语音）。当前说话人分流按语音聚类，不依赖人工声纹档案；模型支持中文/英文，其他语言建议回退 Edge-TTS。

15. **跨语言配音的三种音色怎么选**：①「多角色自动配音」`__clone__`——保留原片每个人自己的音色，适合中文片子译中文、英文片子译中文；②「已学习音色 · 名称」`__vp__:<id>`——统一用你自己学的那把嗓子；③「目标语言母语音色」`__auto_native__`——不克隆原音色，直接用目标语言的母语发音（中文 `zh-CN-XiaoxiaoNeural`、英文 `en-US-AriaNeural`、日语 `ja-JP-NanamiNeural`、韩语 `ko-KR-SunHiNeural`，走 Edge-TTS，需联网）。中文视频配英文时，克隆音色说外语通常偏慢、带口音，成片往往要把语音提速并延长片尾，这时候换成母语音色最省事；其他目标语言请直接选具体的 Edge-TTS 音色。
16. **默认语音识别模型改为 `small`（前提是本机已就绪）**：`tiny` 对快速中文口语的识别错误率明显更高，错字幕会连带把翻译和配音拖成又长又乱；`/api/video/info` 现在返回 `default_model`，前端按它预选。只在 `small` 模型缺失时才回落到 `tiny`，首次使用仍需联网从 `HF_ENDPOINT=https://hf-mirror.com` 拉取模型。
17. **选已学习音色或母语音色时也会做人声分离**：`--is_separate --uvr_model spleeter` 先把人声与背景音拆开，配音完再把背景音混回去（人声说话时侧链自动下压 BGM），避免整条音轨被替换后原片的环境音、音乐全丢。

---

## 十、素材与致谢

- Logo、横版标识、README 头图为本项目自制（生成后本地排版合成），随仓库以 MIT 协议提供。
- 示意图片来自 Wikimedia Commons，仅作氛围说明：

| 用于 | 作者 | 许可 | 原图 |
| --- | --- | --- | --- |
| 采集 | NASA | Public domain | [A NASA computer server farm](https://commons.wikimedia.org/wiki/File:A_NASA_computer_server_farm_-a.jpg) |
| 归档 | The National Archives (UK) | CC BY 3.0 | [Server room at The National Archives](https://commons.wikimedia.org/wiki/File:A_view_of_the_server_room_at_The_National_Archives.jpg) |
| 内容库 | Correogsk | CC BY-SA 3.0 | [Biblioteca Vasconcelos interior](https://commons.wikimedia.org/wiki/File:Biblioteca_Vasconcelos_(im%C3%A1genes_de_los_espacios_interiores)_15.jpg) |

- 依赖的三个引擎 Scrapling、ArchiveBox、Argos Translate 及 pyVideoTrans 均遵循各自开源协议，本项目只做整合与调度。
