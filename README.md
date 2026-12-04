# 医学 AI 肠道工作站

Medical AI Endoscopy Workstation：面向消化内镜图片、视频、检查报告与医生复核流程的 Windows 桌面研究项目。

本仓库公开当前保留的完整应用源码、规则、测试、构建脚本及可分发的模型附件。主界面使用 React、TypeScript 和 Tauri，本机服务使用 FastAPI、SQLite、Ultralytics 三模型推理及 PaddleOCR。

维护与发布账号：[HELLOWORLDX-code](https://github.com/HELLOWORLDX-code)。架构、模型职责、AI 接口、预置内容及边界见 [项目说明](docs/PROJECT_GUIDE.md)；素材范围见 [数据与许可](docs/DATA_AND_LICENSES.md)，隐私要求见 [SECURITY.md](SECURITY.md)。

## 功能

- 先创建病例，再向同一病例导入多张图片、视频或 PDF/图片报告。
- 图片使用 V24 三模型融合；视频使用同一推理模块后台采样分析，逐步回传时间片与标注框。
- 报告 OCR、结构化信息整理、医生复核草稿及独立报告阅读和导出。
- 独立 AI 医学助手，支持通用医学问答、脱敏病例摘要和本地资料的文本解析；云端功能需要用户自己的 API Key。
- 图像与视频阅片、相对空间点云和三维腔道示意；单张图与预置场景不代表真实几何重建。
- 病例本地保存、素材归档、历史调用、归档隐藏及复核版本记录。

AI 输出是待复核候选。模型置信度不等于患病概率；没有标尺、病理或几何真值时，软件不能给出经过验证的毫米尺寸、病理类型或完整患者肠道网格。此源码快照未提供临床验证或医疗器械注册证明。

## 仓库结构

| 路径 | 内容 |
| --- | --- |
| `workstation-desktop/` | 当前 React / Tauri 桌面应用及构建脚本 |
| `backend_api/` | 本地 API、任务队列、OCR、报告和视频分析 |
| `EndoscopyAI_Software/` | 被当前服务复用的既有推理、数据保护及复核模块；同时保留旧 PyQt 界面 |
| `src/`, `app.py` | 较早的 Streamlit 实验入口、特征模型和规则模块 |
| `rules/`, `models/` | 医学规则、模型配置、SHA-256 与模型恢复清单 |
| `scripts/`, `tools/`, `tests/`, `docs/` | 数据整理、研究接入、测试、开发和发布说明 |
| `third_party/` | 上游依赖许可证和素材来源说明 |

旧实验入口包含合成数据、简单规则和学习缓存流程，不能与当前三模型检测能力或真实临床验证混为一谈。36 例预置案例、报告文本和示意模型在代码中有独立来源标识，不是每次点击都产生的新云端推理。

公开版本不附带授权口径不明确的原始内镜示例图、掩膜及视频代表帧。请自行获取并导入有权使用的资料；本机原软件不因开源清理而被修改。

## 获取模型

历史保留目录有 200 个文件：2 个逐样本学习缓存不公开；其余 198 个归档文件中，195 个为参数/估计器，另 3 个是全零的历史隔离占位文件，已单独标记且恢复工具不会载入。它们包含多个时期的检查点和上游预训练参数，**不是 198 个同时运行的识别模型，也不是 198 个可用模型**。

[下载 Release 附件](https://github.com/HELLOWORLDX-code/medical-ai-endoscopy-workstation/releases)

Windows 用户可直接下载[完整 Windows 便携版](https://github.com/HELLOWORLDX-code/medical-ai-endoscopy-workstation/releases/download/open-source-20261204-privacy-reviewed/medical-ai-workstation-windows-portable.zip)，完整解压后运行 `medical-ai-workstation.exe`。需要 WebView2 Runtime，不包含患者资料或 API Key。

历史模型等大附件另提供 32 MiB 分块传输，文件名为 `原ZIP名.part0001` 等。下面的恢复工具会自动下载、校验分块并合并为完整 ZIP，不需要手动拼接。完整 ZIP 下载不便时，Windows 用户也可下载本仓库源码 ZIP、完整解压后执行：

```powershell
powershell -ExecutionPolicy Bypass -File tools/download_windows.ps1
# 或已安装 Python 时：
python tools/download_release.py --windows
```

工具只下载并校验文件，不会自动运行下载的软件或模型。便携版需要 WebView2 Runtime，解压完整目录后运行。

日常运行只需要 `models-runtime.zip`。完整研究归档使用 `models-complete-01-of-07.zip` 至 `models-complete-07-of-07.zip`。附件的完整性和文件归属见 `models/manifest.json`、`models/release-assets.json` 和 Release 的 `SHA256SUMS.txt`。

```powershell
# Python 3.10+；下载所需运行权重并逐个校验 SHA-256
python tools/restore_models.py --download

# 或使用已经下载的附件
python tools/restore_models.py --archive C:\path\to\models-runtime.zip
```

模型按原相对路径恢复到 `EndoscopyAI_Software/models/`、`EndoscopyAI_Software/ocr_models/` 和旧入口的 `models/`。完整历史模型不会替换当前临床阈值或切换当前模型。

## 开发运行

主要支持 Windows 10/11 x64。准备 Python 3.10 x64、Node.js 20+、Rust、Visual Studio C++ Build Tools 和 WebView2 Runtime。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r EndoscopyAI_Software/requirements.txt -r backend_api/requirements.txt
.\.venv\Scripts\python.exe tools/restore_models.py --download

cd workstation-desktop
npm ci
cd ..
powershell -ExecutionPolicy Bypass -File scripts/start_source.ps1
```

`start_source.ps1` 显式启用源代码本地后端，工作站会启动仅监听本机的 FastAPI 服务。病例库和日志由应用创建，不随本仓库分发。云端 AI 需要在软件设置中填入自己的服务信息；仓库不提供任何人的 API Key。

后端的最低合同依赖见 `backend_api/requirements.txt`；完整推理/OCR 依赖见 `EndoscopyAI_Software/requirements.txt`。现存的 `requirements-lock-win-py310.txt` 是原开发环境快照，包含旧 PyQt 等依赖，不等于适用于所有机器的统一安装方案。

## 验证与构建

```powershell
cd workstation-desktop
npm run build
npm run contracts:case-workflow
npm run contracts:input-focus
npm run contracts:case-state

..\.venv\Scripts\python.exe scripts/run_clinical_unittest.py backend_api.tests.test_task_cancellation_contract backend_api.tests.test_media_grant_contract backend_api.tests.test_video_contract

# 构建桌面 EXE；运行前确认 C++ / Rust 工具链已就绪
npm run desktop:build:internal -- -BuildPython ..\.venv\Scripts\python.exe
```

保留的正式安装发布脚本仍执行独立的依赖和发布门禁。以前下载的 wheelhouse、清洁机证据和旧安装包已按本地清理要求删除；开源快照不伪造它们。第一次建立自己的发布流水线时应重新生成和审核这些资料。见 `docs/OPEN_SOURCE_SCOPE.md`。

## 数据和许可证

原始训练图片、视频和完整训练目录已在 2026-10-23 的本地清理中删除，不能从本仓库恢复，也不能声称现有文件足以完整复现历次训练。现存代码、模型配置和历史权重已尽量保留。

项目原创源码采用 **GNU AGPL-3.0**，见 [LICENSE](LICENSE)。上游库、OCR 权重和公开数据素材保持各自许可证和使用条款，见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) 与 [MODEL_CARD.md](MODEL_CARD.md)。仓库中附属数据素材不因软件采用 AGPL 而被重新授权。

不发布患者身份信息、病例数据库、私人报告、医生学习样本缓存、密钥、Windows 凭据或机器运行日志。
