# HotVault · 热点采集归档翻译台

把 **Scrapling 0.5.4**（页面抓取）、**ArchiveBox 0.9.77**（WARC / HTML 快照归档）、**LinguaHaru 7.4.2**（多格式文档翻译）三个引擎整合成一套本地运行的自动化系统：自定义网站与热点源 → 定时抓取热点及各类附件 → 按日期与热点分文件夹归档（原版 / 翻译版） → 自动翻译成简体中文并保持原格式 → 接入大模型自动分类、生成摘要与抓取标准。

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

Scrapling 用隐身浏览器抓取时需要浏览器内核：

```powershell
.\.venv\Scripts\playwright.exe install chromium
```

### 2. 放置三个引擎

仓库只带自研源码，三个引擎是第三方组件：

| 引擎 | 放在哪 | 说明 |
| --- | --- | --- |
| Scrapling 0.5.4 | `.venv`（pip 安装） | 页面抓取，`requirements.txt` 已包含 |
| ArchiveBox 0.9.77 | `.venv`（pip 安装） | WARC / 快照归档，另需 `abx-dl` 命令可用 |
| LinguaHaru 7.4.2 | `engines/lingua_haru/` | 多格式翻译主引擎，把发布包解压到该目录（目录里应有 `version.json`） |

PDF 版式翻译依赖 `engines/lingua_haru/models/babeldoc`（字体、CMAP、版面模型，约 550 MB）。这个目录缺失或损坏时执行：

```powershell
.\.venv\Scripts\python.exe scripts\fetch_babeldoc_assets.py
```

会从 ModelScope 重新拉取，国内可直连。

### 3. 填大模型 Key

把 `data/settings.example.json` 复制为 `data/settings.json`，填上自己的 `llm.api_key`（DeepSeek 或任意 OpenAI 兼容接口的 Key + Base URL）。不填也能启动，只是「AI 分类」会降级成关键词匹配。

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
| 2 | 自动翻译成简体中文并保持原格式 | 采集完成后自动进入翻译阶段：LinguaHaru 处理 Word / Excel / PPT / PDF / HTML / SRT / VTT / ASS / SSA / LRC / TXT / Markdown，保持文件名、目录结构、表格公式、字幕时间轴、HTML 标签与链接；原文已是简体中文时直接原样复制到翻译版，不重复调用模型；图片、音视频等无文本文件原样复制。 |
| 3 | 抓取文本、视频、音频、PDF、Word、Excel、图片、字幕 | `hv/extractor.py` 解析页面正文（`正文.md` / `正文.txt` / `网页.html`），并收集 `<img>`、图片链接、`<video>/<audio>/<source>`、`<track>` 字幕及所有指向 PDF / Word / Excel / PPT / 字幕 / 音视频的附件链接；图片下载到 `原版/图片`，其余文档、音视频、字幕等下载到 `原版/附件`（按类型记录在 `下载清单.json`，内容库中按类型显示徽标）；「AI 分类标准 → 全局抓取标准」可勾选目标资源类型。 |
| 4 | 定时爬取各大网站热点及相关附件 | 「热点与定时」页：内置 8 个热点源（微博热搜、知乎热榜、百度热搜、B 站热门、今日头条热榜、IT之家 RSS、36氪 RSS、少数派 RSS），可新增自定义热点源；定时任务由 APScheduler 按 Cron 规则执行（如每天 08:00、每 2 小时），支持启停、立即执行、编辑、删除。每条热点抓取页面正文与附件，并生成 ArchiveBox WARC 快照。 |
| 5 | 自动整理为按日期命名的文件夹 | 所有产出统一归档到 `output/YYYY-MM-DD/`，同一天的所有主题都放在当天日期文件夹下。 |
| 6 | 每个热点独立文件夹，分「原版」「翻译版」 | `output/YYYY-MM-DD/<热点主题名>/` 下固定包含 `原版/` 与 `翻译版/` 两个目录，另有 `meta.json`（分类、标签、摘要、来源等）与 `翻译结果.json`（逐文件翻译报告）。 |
| 7 | 自动分类、自定义分类条件、接入大模型创建爬取标准 | 「AI 分类标准」页：默认 12 个分类及其关键词、排除词、资源类型、最少字数可增删改；输入一句话需求（如「我关注 AI 大模型、芯片与消费电子，过滤广告，要图片与视频，正文至少 150 字」），调用已接入的大模型生成分类方案与全局抓取标准，预览确认后应用保存。采集时按分类标准调用大模型分类、打标签、写摘要（失败自动降级关键词匹配），支持对已有主题「重新分类」。 |
| 8 | 「我的电脑」页面灵活、按钮全部可跳转 | 控制台默认首页 `#/computer`：Hero 快捷按钮、5 张统计卡、4 张磁盘与引擎卡、快捷入口 6 项、今日主题列表、最近任务、目录快捷方式全部可点击；侧边导航与顶部搜索栏（回车搜索跳转内容库）常驻，任何卡片 / 列表项 / 文件行 / 按钮都绑定 `data-action` 统一事件委托跳转或打开弹窗。 |

---

## 三、目录结构

```
HotVault/
├─ app.py                 FastAPI 后端（全部 API + 静态站点 + 启动自开浏览器）
├─ start.bat              Windows 一键启动脚本（控制台 http://127.0.0.1:18765）
├─ requirements.txt       依赖清单（后端 / 抓取 / 下载 / 翻译）
├─ LICENSE                MIT
├─ web/
│  ├─ index.html          单页控制台外壳
│  ├─ style.css           深色科技风样式（响应式）
│  └─ app.js              Hash 路由与全部交互逻辑
├─ hv/                    核心业务模块
│  ├─ paths.py            目录常量
│  ├─ store.py            JSON 数据读写与默认站点 / 热点源 / 分类 / 标准
│  ├─ llm.py              OpenAI 兼容大模型调用（DeepSeek）、JSON 解析与重试
│  ├─ scraper.py          Scrapling 抓取（HTTP 优先，自动降级隐身浏览器 / 媒体嗅探）
│  ├─ extractor.py        正文抽取、图片 / 音视频 / 字幕 / 附件链接发现
│  ├─ downloader.py       附件与音视频下载（curl_cffi + yt-dlp + ffmpeg + cookies.txt）
│  ├─ archiver.py         ArchiveBox 快照（abx-dl: wget + title + htmltotext + hashes + favicon）
│  ├─ translator.py       LinguaHaru 调用、简体中文检测、无文本文件复制、报告生成
│  ├─ classifier.py       关键词 / 大模型分类、一句话生成分类标准
│  ├─ hot.py              热点源解析（微博 / 知乎 / 百度 / B 站 / 头条 / RSS / JSON / HTML）
│  ├─ scheduler.py        APScheduler 定时任务管理
│  └─ pipeline.py         采集 → 归档 → 翻译 → 分类 任务流水线与任务存储
├─ engines/               第三方引擎（自行放置，不入仓库）
│  ├─ scrapling/          Scrapling 0.5.4
│  ├─ archivebox/         ArchiveBox 0.9.77
│  └─ lingua_haru/        LinguaHaru 7.4.2（models/babeldoc 为 BabelDOC 字体与版面模型缓存）
├─ scripts/
│  └─ fetch_babeldoc_assets.py  缓存丢失时从 ModelScope 重新拉取 BabelDOC 资源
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

关于翻译：

- **简体中文原文自动跳过**：`.md / .txt / .html / .htm / .srt / .vtt / .ass / .ssa / .lrc` 检测为已是简体中文后直接复制到翻译版，标记 `status=copied`，不浪费模型调用。
- **HTML 整页翻译**：小于 600 KB 且去脚本样式后可见文本不超过 12000 字符的页面整页翻译并保持标签结构；更大的页面翻译正文文本，完整内容保留在 `原版/网页.html`。
- **PDF**：由 LinguaHaru 的 PDF 版式翻译插件 `babeldoc 0.8.2` 处理，走原版式翻译：识别段落 / 表格 / 图片位置，调用大模型翻译后把简体中文嵌回原页面并内嵌中文字体（Source Han Serif 等），输出 `翻译版/附件/<原名>.pdf`，页面尺寸、排版和图像保持与原文件一致（状态 `translated`）。仅当插件不可用或该 PDF 解析失败时，才降级为 pypdf 提取文本 + 大模型翻译，生成 `翻译版/附件/<原名>_中文译文.txt` 并复制原 PDF（状态 `partial`）。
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

## 七、大模型与设置

- 「系统设置」页可配置：大模型 API Key / Base URL / 模型名称（`deepseek-flash` 或 `deepseek-v4-pro`）、LinguaHaru 翻译模型 / 目标语言 / 单文件大小上限 / 是否翻译整页 HTML、爬虫抓取方式 / 超时 / 默认站点数 / 默认页数 / 附件大小上限 / 每页图片数 / 浏览器动态加载额外等待 / Cookie 文件路径 / 读取本机浏览器 Cookie / 是否启用 ArchiveBox 快照、是否下载附件。
- 测试按钮：大模型「测试连接」、翻译引擎「测试翻译引擎」、四大引擎状态卡片各自「测试」，均会真实调用对应引擎。
- API Key 只保存在本机 `data/settings.json`，前端只显示脱敏提示（如 `sk-••••abcd`）；保存时会同步写入 LinguaHaru 的 DPAPI 加密存储。
- 大模型 JSON 输出带自动重试：首次结果被截断或解析失败时会以提高后的输出上限重试一次。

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

1. **PDF 版式翻译**：装上 `babeldoc` 并备好 `engines/lingua_haru/models/babeldoc` 缓存后，PDF 会走原版式翻译：识别段落、表格、图片位置，翻译后把简体中文嵌回原页面并内嵌中文字体。首次加载版面模型内存占用约 1 GB，超长 PDF 会更慢。缓存丢失时用 `scripts\fetch_babeldoc_assets.py` 重新拉取。
2. **下载限制**：DRM 加密视频（如 Widevine / PlayReady / FairPlay）受版权保护，HotVault 不提供绕过；需要登录 / 付费 / 验证码的资源必须提供你自己有权访问的 Cookie；地区限制与站点封禁不会伪造来源规避。浏览器嗅探与 `yt-dlp` 已覆盖 HLS / DASH、临时签名链接、复杂 JS 播放器、常见反爬指纹；极少数强反爬站点仍可能失败，失败原因会写入 `下载清单.json`。
3. **ArchiveBox 运行方式**：Windows 下不使用 `archivebox add` 的前台 supervisord，而是调用 `abx-dl dl --plugins=wget,title,htmltotext,hashes,favicon` 生成一次性快照（WARC + HTML + 资源 + 文本 + 哈希）。
4. **今日头条热榜**：接口响应较慢，预览约 40 秒，抓取时需耐心等待。
5. **中文内容自动跳过翻译**：避免把简体中文再送一遍大模型；若需强制重翻，可修改 `meta.json` 或在内容库删除 `翻译版` 后点击「重新翻译」。
6. **端口**：默认 `18765`，如被占用可用环境变量 `HOTVAULT_PORT` 覆盖；`start.bat` 已固定为 `18765`。
7. **隐私**：`data/settings.json` 存 API Key，`data/cookies/` 存登录 Cookie，`data/archivebox` 与 `output/` 存采集结果。这些路径都写进 `.gitignore` 了，提交前用 `git status` 确认没有被跟踪。
8. 运行日志在 `data/work/server.log`，任务日志可在「任务中心」实时查看；运行中任务每 2 秒自动刷新进度。
