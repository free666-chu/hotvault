# HotVault · 热点采集归档翻译台

把 **Scrapling 0.5.4**（页面抓取）、**ArchiveBox 0.9.77**（WARC / HTML 快照归档）、**Argos Translate 1.11.0**（本地离线机器翻译，CTranslate2 推理）三个引擎整合成一套本地运行的自动化系统：自定义网站与热点源 → 定时抓取热点及各类附件 → 按日期与热点分文件夹归档（原版 / 翻译版） → 用离线翻译器自动翻译成简体中文并保持原格式 → 用本地关键词规则自动分类（可自定义分类条件；大模型仅保留为手动生成分类标准的可选项，采集与翻译过程不调用大模型）。

控制台是一个深色科技风的单页 Web 应用，所有卡片、列表项、按钮均可点击跳转，运行在 `http://127.0.0.1:18765`。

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

抓取用的浏览器内核单独装一次：

```powershell
.\.venv\Scripts\playwright.exe install chromium
```

### 2. 放置引擎与离线语言包

仓库只带自研源码，第三方引擎和离线模型放在本仓库的 **Releases 附件**里，下载后解压到项目根目录即可（`engines/` 会和 `app.py` 同级）：

| 组件 | 放在哪 | 说明 |
| --- | --- | --- |
| Scrapling 0.5.4 | `.venv`（pip） | 页面抓取，`requirements.txt` 已包含 |
| ArchiveBox 0.9.77 | `.venv`（pip） | WARC / 快照归档，另需 `abx-dl` 命令可用 |
| Argos 离线语言包 | `engines/argos/` | 翻译核心。Release 附件 `hotvault-engines-argos.zip` 解压即得，含 `en→zh`、`zh→en`、`ja→en`、`ko→en`、`fr→en`、`de→en`、`ru→en` |
| LinguaHaru 7.4.2 | `engines/lingua_haru/` | 旧版翻译引擎与 BabelDOC 资源，当前流水线不再调用，按需取用 |

不想下大附件时，也可以只补装需要的语向：

```powershell
.\.venv\Scripts\python.exe scripts\install_argos_models.py en->zh ja->en zh->en
```

脚本会从 Argos 官方源按需下载并幂等安装到 `engines/argos/packages`。

### 3. （可选）填大模型 Key

翻译和自动分类都在本地完成，不需要任何 Key。只有想手动用大模型「生成分类标准」时，才把 `data/settings.example.json` 复制成 `data/settings.json` 并填 `llm.api_key`。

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
| 1 | 自定义爬取网站、名称、数量 | 「站点采集」页：`＋ 新增站点` 填写名称、网址、抓取方式（自动 / HTTP 直连 / 隐身浏览器）、抓取数量上限（页数）、分类提示、是否翻译 / 下载附件 / 启用；顶部可设置「本次抓取网站数量」、勾选站点后批量抓取。热点源同样支持自定义名称、地址、解析类型、每次抓取条数（1–50）。 |
| 2 | 自动翻译成简体中文并保持原格式 | 采集完成后自动进入翻译阶段：**离线翻译器 Argos Translate（本地 CTranslate2 推理，不调用大模型/不联网）** 处理 Word / Excel / PPT / PDF / HTML / SRT / VTT / ASS / SSA / LRC / TXT / Markdown / CSV / TSV / JSON / EPUB / ODT，保持文件名、目录结构与排版：Word 保留段落/表格/页眉页脚/加粗样式，Excel 保留工作表/单元格样式/公式，PPT 保留幻灯片/文本框/表格/备注，PDF 按原文本块位置回填中文（保留页面尺寸、图片、矢量布局），HTML 保留标签/样式/链接，字幕保留时间轴与样式标签；原文已是简体中文时直接原样复制到翻译版，不重复翻译；繁体中文用 OpenCC 转简体；图片、音视频原样复制。 |
| 3 | 抓取文本、视频、音频、PDF、Word、Excel、图片、字幕 | `hv/extractor.py` 解析页面正文（`正文.md` / `正文.txt` / `网页.html`），并收集 `<img>`、图片链接、`<video>/<audio>/<source>`、`<track>` 字幕及所有指向 PDF / Word / Excel / PPT / 字幕 / 音视频的附件链接；图片下载到 `原版/图片`，其余文档、音视频、字幕等下载到 `原版/附件`（按类型记录在 `下载清单.json`，内容库中按类型显示徽标）；「分类标准 → 全局抓取标准」可勾选目标资源类型。 |
| 4 | 定时爬取各大网站热点及相关附件 | 「热点与定时」页：内置 8 个热点源（微博热搜、知乎热榜、百度热搜、B 站热门、今日头条热榜、IT之家 RSS、36氪 RSS、少数派 RSS），可新增自定义热点源；定时任务由 APScheduler 按 Cron 规则执行（如每天 08:00、每 2 小时），支持启停、立即执行、编辑、删除。每条热点抓取页面正文与附件，并生成 ArchiveBox WARC 快照。 |
| 5 | 自动整理为按日期命名的文件夹 | 所有产出统一归档到 `output/YYYY-MM-DD/`，同一天的所有主题都放在当天日期文件夹下。 |
| 6 | 每个热点独立文件夹，分「原版」「翻译版」 | `output/YYYY-MM-DD/<热点主题名>/` 下固定包含 `原版/` 与 `翻译版/` 两个目录，另有 `meta.json`（分类、标签、摘要、来源等）与 `翻译结果.json`（逐文件翻译报告）。 |
| 7 | 自动分类、自定义分类条件、可选大模型创建爬取标准 | 「分类标准」页：默认 12 个分类及其关键词、排除词、资源类型、最少字数可增删改；**采集时的自动分类只走本地关键词匹配规则**（`hv/classifier.py::keyword_classify`，输出 `classification.by = "keyword"`，不发任何网络/大模型请求），支持对已有主题「重新分类」。输入一句话需求后点击「让大模型生成分类标准」是**手动可选**功能（需先在系统设置填 API Key），生成方案可预览、确认后应用保存；不点击就不会调用大模型。 |
| 8 | 「我的电脑」页面灵活、按钮全部可跳转 | 控制台默认首页 `#/computer`：Hero 快捷按钮、5 张统计卡、4 张磁盘与引擎卡、快捷入口 6 项、今日主题列表、最近任务、目录快捷方式全部可点击；侧边导航与顶部搜索栏（回车搜索跳转内容库）常驻，任何卡片 / 列表项 / 文件行 / 按钮都绑定 `data-action` 统一事件委托跳转或打开弹窗。 |

---

## 三、目录结构

```
HotVault/
├─ app.py                 FastAPI 后端（全部 API + 静态站点 + 启动自开浏览器）
├─ start.bat              Windows 一键启动脚本（控制台 http://127.0.0.1:18765）
├─ requirements.txt       依赖清单（后端 / 抓取 / 下载 / 离线翻译 / 文档解析）
├─ LICENSE                MIT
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
│  ├─ downloader.py       附件与音视频下载（curl_cffi + yt-dlp + ffmpeg + cookies.txt）
│  ├─ archiver.py         ArchiveBox 快照（abx-dl: wget + title + htmltotext + hashes + favicon）
│  ├─ offline_mt.py       离线机器翻译核心（Argos 模型 + CTranslate2 直接推理、分句、语言检测、繁转简）
│  ├─ translator.py       多格式离线翻译（保持原格式）、简体中文检测、无文本文件复制
│  ├─ classifier.py       本地关键词自动分类（采集用）、手动可选的「生成分类标准」
│  ├─ hot.py              热点源解析（微博 / 知乎 / 百度 / B 站 / 头条 / RSS / JSON / HTML）
│  ├─ scheduler.py        APScheduler 定时任务管理
│  └─ pipeline.py         采集 → 归档 → 离线翻译 → 本地关键词分类 任务流水线
├─ engines/               第三方引擎与离线模型（Release 附件提供，不入仓库）
│  ├─ argos/              Argos 离线语言包（packages/）与下载缓存（downloads/）
│  └─ lingua_haru/        LinguaHaru 7.4.2（旧引擎 + BabelDOC 资源，当前流水线不再调用）
│  └─ lingua_haru/        LinguaHaru 7.4.2（保留的旧引擎与 BabelDOC 资源，当前流水线不再调用）
├─ scripts/
│  ├─ install_argos_models.py   幂等安装/补装 Argos 离线语言包
│  └─ fetch_babeldoc_assets.py  旧 BabelDOC 资源拉取脚本（保留备用）
├─ data/                  配置与运行数据（settings.json / sites.json / hot_sources.json / schedules.json / tasks.json / archivebox/ / cookies/）
├─ output/                内容库：output/YYYY-MM-DD/主题名/{原版,翻译版,...}
└─ .venv/                 本机虚拟环境（自建，不入仓库）
```

---

## 四、归档目录长什么样

```
output/2026-12-28/某个热点主题/
├─ 原版/
│  ├─ 网页.html            页面 HTML
│  ├─ 正文.md / 正文.txt   抽取出的正文
│  ├─ 页面信息.json        标题、来源、URL、抓取时间、字数
│  ├─ 下载清单.json        下载资源清单与状态（含类型：图片 / 视频 / 音频 / PDF / Word / Excel / 字幕…）
│  ├─ 图片/                页面图片（含图片直链）
│  ├─ 附件/                文档（PDF / Word / Excel / PPT）、音视频、字幕等附件
│  └─ ArchiveBox/          WARC、快照 HTML、资源、哈希、文本等
├─ 翻译版/
│  ├─ 网页.html            保持原结构的简体中文版
│  ├─ 正文.md / 正文.txt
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
- **HTML 整页翻译**：小于 600 KB 且去脚本样式后可见文本不超过 12000 字符的页面整页翻译并保持标签结构；只改可见文本和 title/alt/meta description 等属性，跳过 script/style/code/pre；更大的页面翻译正文文本，完整内容保留在 `原版/网页.html`。
- **PDF**：用 PyMuPDF 提取每页文本块 → 删除原文字层（不破坏图片和矢量图形）→ 在原始文本块位置用内置中文字体回填译文，自动缩放字号以适配原文本框，保留页面尺寸、图片与整体版式，输出 `翻译版/附件/<原名>.pdf`（状态 `translated`）。无文本层的扫描件原样复制并标注；不调用大模型，也不依赖 babeldoc。
- **Word / Excel / PPT**：Word 直接改写 `w:t` 文本节点（保留样式、加粗、表格、页眉页脚、图片）；Excel 用 openpyxl 改写字符串单元格（保留工作表、样式、公式）；PPT 用 python-pptx 改写文本框/表格/备注（保留幻灯片结构）。
- **字幕 / 歌词**：SRT / VTT / ASS / SSA / LRC 保留序号、时间轴、样式标签与 `{\...}` 覆盖标签，只翻译文本。
- **其他格式**：Markdown 保留标题/列表/代码块/表格/链接；CSV/TSV 保留行列与分隔符；JSON 保留键名与层级；EPUB / ODT 保留打包结构与样式；TXT 按行保留。
- **图片 / 视频 / 音频**：无文本可翻译，原样复制到翻译版。
- **正文与大小限制**：`正文.md` 正文超过 8000 字时截断并注明完整内容见 `原版/网页.html`；单文件超过 40 MB（可在设置调整）只复制原文。

---

## 五、内置站点、热点源与定时任务

- **默认站点（4 个，可增删改）**：IT之家、少数派、36氪、澎湃新闻，默认每个站点最多抓取 3 页。
- **内置热点源（8 个）**：微博热搜、知乎热榜、百度热搜、哔哩哔哩热门、今日头条热榜、IT之家 RSS、36氪 RSS、少数派 RSS，默认每次各抓 5 条。
- **默认定时任务（2 个，默认暂停）**：`每日热点早报`（每天 08:00）、`每2小时热点追踪`（每 2 小时），在「热点与定时」页打开开关即启用。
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
| 内容库 | `GET /api/library`、`GET /api/topic/{date}/{topic}`、`POST /api/topic/{date}/{topic}/translate`、`POST /api/topic/{date}/{topic}/reclassify`、`GET /api/file`、`GET /api/raw` |
| 打开 | `POST /api/reveal`、`POST /api/open-url` |
| 设置 | `GET/PUT /api/settings`、`POST /api/settings/test-llm`、`POST /api/settings/test-translate` |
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
