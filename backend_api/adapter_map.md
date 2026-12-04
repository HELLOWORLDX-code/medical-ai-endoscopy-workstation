# 本地后端适配边界

本文件冻结新桌面端与旧 Python 业务层之间的第一版适配边界。它不改变模型、规则、SQLite 模式或现有 PyQt 行为。

已从保留项目的历史输出中去标识化出字段形状样本：`fixtures/legacy_image_result_observed.json` 与 `fixtures/legacy_ocr_failure_observed.json`。样本用于适配器回归，不作为医学性能证明或阈值依据。

## 不可改动的现有入口

| 新 API | 旧模块入口 | 当前默认行为 | 适配要求 |
| --- | --- | --- | --- |
| `POST /analysis/image/jobs` | `core.inference_engine.analyze_image` | `use_gpu=True`，`imgsz=768`，三模型融合，写标注图/JSON/HTML | 已接入异步任务。原样调用，不重新实现 V24 融合；任务完成后转换成 `ImageAnalysisResponse`。 |
| 批量图像分析 | `core.inference_engine.analyze_folder` | 按文件夹生成汇总 CSV/HTML | 第二阶段增加任务队列和 SSE/轮询进度，保留原回调语义。 |
| `POST /analysis/report-ocr/jobs` | `core.ocr_engine.analyze_report` | 图片/PDF OCR、规则解析、JSON 落盘 | 已接入异步任务。OCR 失败必须返回结构化错误或低置信状态，不得生成通用诊断。 |
| 人工校正 OCR | `core.ocr_engine.reanalyze_text` | 仅用用户提交的文字重新规则解析 | 前端编辑原文后调用，不重新 OCR。 |
| OCR 状态 | `core.ocr_engine.ocr_runtime_status` | 检查 PaddleOCR 运行环境 | 仅用于健康与能力状态，不能在健康检查里加载 OCR。 |
| 病例和媒体 | `core.exam_store.ExamStore` | SQLite、哈希、审计、媒体绑定 | 已接入 `POST/GET /cases`；只通过公共方法创建/读取；不让前端直接打开 SQLite。 |
| AI 运行记录 | `ExamStore.register_media_and_record_ai_run` | 绑定原图、结果、版本与哈希 | 保存前先校验源文件和结果文件哈希。 |
| 医生复核 | `ExamStore.create_review` / `create_review_revision` | AI 与医生记录分开、可修订 | 已接入 `PUT /cases/{exam_id}/review` 的草稿保存；AI 原始输出永不覆盖；医生修改生成独立修订。 |
| 报告 | `ExamStore.create_report` / `sign_report` + `core.report_generator` | 正式报告、签名与历史版本 | 第三阶段才开放导出，必须写入免责声明与版本信息。 |
| V25 历史报告包 | `core.review_manager.v25_paths` / `load_review_source` | 仅展示已有医生复核资料 | 只读展示，不参与新图片推理。 |

## 已冻结的图像结果字段

`analyze_image` 当前输出至少包含：`status`、`presentation_status`、`status_title`、`review_priority`、`risk_level`、`risk_notice`、`findings`、`fused_results`、`advice`、`annotated_image`、`json_path`、`report_path`、`device`、`imgsz`、`runtime_fingerprint`、`quality`、`disclaimer`、`error`。

适配器只能做字段重命名、归一化和错误转换；不能根据前端需要重算置信度、风险或建议。

## 已冻结的 OCR 结果字段

`analyze_report` 与 `reanalyze_text` 输出规则解析结果，并附加：`source`、`ocr_success`、`manual_corrected`、`error`、`error_code`、`error_stage`、`error_details`、`json_path`、`disclaimer`。

前端必须同时显示 OCR 原文、解析字段、命中规则、建议和错误状态。用户未确认的 OCR 文字不写入正式报告。

## API 错误约定

- `401 INVALID_LOCAL_TOKEN`：本机 sidecar 令牌无效，不能提示用户重新输入病例资料。
- `422 INVALID_LOCAL_FILE` / `UNSUPPORTED_MEDIA`：文件路径或类型无效，前端给出重新选择提示。
- `422 INVALID_REQUEST`：非文件类请求参数无效，例如复核决定或报告格式不在允许范围内。
- `503 MODEL_NOT_READY` / `OCR_NOT_READY`：组件未准备好，显示状态、日志位置和重试按钮。
- `499 ANALYSIS_CANCELLED`：用户取消，不视为异常，不覆盖既有结果。
- `501 OPERATION_NOT_AVAILABLE`：阶段一占位契约；界面必须写清未接入真实业务。
- `500 STORAGE_UNAVAILABLE`：本地目录或 SQLite 写入失败，显示错误编号，不能假装已保存。

## 已接入的第二阶段能力

1. `POST /api/v1/cases` 创建检查级本地病例。必须显式提交检查号和患者标识；若同一检查号的身份信息不一致，保留业务层会拒绝覆盖。
2. `POST /api/v1/media/grants` 为已选择的图片/PDF 签发 15 分钟进程内授权；后续图片/OCR 任务只接受授权 ID，不再次接收任意路径。
3. `POST /api/v1/analysis/image/jobs` 和 `POST /api/v1/analysis/report-ocr/jobs` 返回可轮询的本地任务；给出 `exam_id` 时，成功结果必须同时绑定到现有病例。数据库写入失败会使任务失败，不能把未保存结果显示成已归档。OCR 来源绑定与结果写入使用同一 SQLite 事务。
4. 新资料的 SHA-256 若已属于另一检查，会以 `SOURCE_ALREADY_BOUND` 被阻断；来源检查和新媒体/OCR插入在同一 `BEGIN IMMEDIATE` SQLite 写事务中完成，避免并发的“先查后写”绕过。当前阶段不提供静默转移或复制。资料转移必须以后续带审计的专用流程实现。
5. `GET /api/v1/cases` 与 `GET /api/v1/cases/{exam_id}` 从 SQLite 读取病例、原始 AI 运行、OCR 来源和当前 AI 运行对应的医生复核。患者标识仅以掩码显示；失败或未完成的 AI/OCR 记录不会伪装成成功结果。
6. 检查详情按 SQLite 插入顺序读取同秒内的运行记录；不能根据随机 UUID 推测“最新”。
7. `PUT /api/v1/cases/{exam_id}/review` 只创建未签署的医生复核草稿/修订。它要求明确的 AI 运行 ID、医生、结论和复核依据，不能自动签署或生成正式诊断。

兼容性的 `POST /analysis/image` 和 `POST /analysis/report-ocr` 路径仍明确返回 `501`；新前端必须使用异步任务路径，不能把旧占位接口当作真实分析。

## 本地边界

FastAPI 进程仅绑定 `127.0.0.1`，每次启动由 Tauri sidecar 传入新的 `WORKSTATION_API_TOKEN`。令牌不写磁盘、不显示在 UI、不进入报告或日志。健康检查不要求令牌，但不得加载模型、OCR 或数据库。当前代码已验证令牌、路径类型/大小和短时文件授权；Tauri sidecar 的进程启动与令牌保留在 Rust 层仍是下一步，当前 HTTP JSON 路径不能被误称为“已由桌面壳证明的选择来源”。

## 错误码传递

传输层稳定错误码定义在 `ApiErrorCode`；保留 SQLite 的拒绝原因（例如 `EXAM_INFO_MISMATCH`、`AI_RUN_MISMATCH`、`SOURCE_ALREADY_BOUND`）会作为字符串原样返回，不会因为枚举不完整被转换为 500。前端必须把未知字符串视为可展示的本地业务拒绝，并保留错误编号供日志定位。

## 阶段二接入门槛

1. 用脱敏样本记录当前旧入口的输入输出哈希与关键字段，建立契约回归样本。
2. 适配器调用后的 `status`、`findings`、`advice`、标注图路径和免责声明必须与旧入口一致。
3. 模型加载必须进程级缓存，取消任务不得杀死已有模型缓存。
4. 所有文件访问都来自 Tauri 用户选择或应用私有数据目录，拒绝网络 URL 和任意脚本路径。仅验证绝对路径不是授权证明；真实适配器必须校验文件存在、常规文件、允许类型、大小与 Tauri 授权来源。

## 已新增的延迟加载桥接层

`backend_api/legacy_bridge.py` 已封装旧入口的延迟导入、模型状态读取、OCR 状态读取及结果字段归一化。导入桥接层本身不触发 YOLO、PaddleOCR 或 SQLite；只有第二阶段真实 API 调用时才会加载对应旧模块。`backend_api/media_grants.py` 定义了进程内短时文件授权，供 Tauri 文件选择器接入后限制可读路径。
