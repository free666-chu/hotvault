# 更新记录

## v1.3.0

跨语言配音有了第三种选择，识别模型默认更准。

- 新增配音音色「目标语言母语音色」`__auto_native__`：中文/英文/日语/韩语分别使用 `zh-CN-XiaoxiaoNeural`、`en-US-AriaNeural`、`ja-JP-NanamiNeural`、`ko-KR-SunHiNeural`，走 Edge-TTS。目标语言不在四种内时提交阶段直接报错提示改选具体音色。
- 语音识别模型默认改为 `small`：`/api/video/info` 返回 `default_model`，前端按它预选，`small` 缺失才回落 `tiny`。
- 选「已学习音色」或「母语音色」时也会先做人声分离（`--is_separate --uvr_model spleeter`），配完把背景音混回去，不再整条替换音轨。
- 新增 `data/settings.json` 的 `audio` 段：`loudness_normalize`、`loudness_target`、`audio_bitrate`，也可用环境变量覆盖。
- 用克隆音色配非中文时，任务日志给出一次改选母语音色的提示。
- 新增 `docs/环境说明.md`、`docs/使用手册.md`、`docs/架构说明.md`、`requirements.lock`、`scripts/setup_env.ps1`。
- 修正 README 目录结构里重复的 `engines/lingua_haru/` 行。

## v1.2.0

从「能抓能翻」扩到「抓得全、翻得保格式、能处理音视频」。

- 正文按原排版导出三份：`正文.md`、`正文.html`、`正文.docx`（高保真还原标题层级、字体字号颜色、对齐行距、链接、列表、引用、代码块、表格合并、内嵌图片、页眉页脚与页码），停用纯文本 `正文.txt`。
- 新增「文件分类」页：按 Word / PDF / 图片 / 视频 / 音频 / 字幕 / 网页 / 文本 / Excel / PPT / 数据清单 / 压缩包 / 其他归类，支持筛选与预览，异常扩展名用文件头兜底识别。
- 接入视频翻译与音色克隆：pyVideoTrans CLI 驱动，支持剪辑 + 翻译 + 多角色自动配音（分离背景音 → 聚类说话人 → 分角色克隆）、ZipVoice 中英零样本克隆、已学习音色。
- 热点源扩到 31 个（8 国内 + 23 海外平台），新增子域名抓取与低价值路径过滤。
- 视频素材入库前校验音轨与响度，无声预览直接跳过；新增「清理无声视频」入口。
- 新增品牌素材（logo、横版标识、README 配图）与素材署名。

## v1.1.0

把翻译从在线换成全离线。

- 文档翻译改用 Argos Translate 1.11.0 + CTranslate2 本地推理，断网可译、零调用费用。
- 新增 `scripts/install_argos_models.py`，幂等补装语向（en/ja/ko/fr/de/ru → 简体中文，另含 zh→en）。
- 自动分类收回本地关键词规则，大模型只保留「手动生成分类标准」一个入口。
- 补齐 `requirements.txt` 与 `.gitignore`。

## v1.0.0

首个可用版本：Scrapling 抓取 + ArchiveBox 归档 + 正文翻译 + 按日期与主题归档的完整流水线，FastAPI + 单页控制台，`start.bat` 一键启动。
