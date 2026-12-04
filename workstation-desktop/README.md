# 医学 AI 肠道工作站桌面端

> **历史迁移记录，不是当前版本的能力说明。** 下文保留早期迁移阶段的记录，其中“视频逐帧 AI 暂未接入”“三维入口未实现”等描述已过时。当前开源快照已包含视频随播后台分析、病例资料归档、AI 助手和三维示意；准确的能力边界、安装及启动方式请以[项目根目录 README](../README.md)、[模型卡](../MODEL_CARD.md)和实际源码为准。三维示意不等同于经过几何验证的真实尺度重建。

这是旧版 `EndoscopyAI_Software/` 之外的新 React + Tauri 工作站迁移目录。它不替换旧 PyQt 应用；模型权重、旧 SQLite、OCR 文件和既有安装器均继续保留。

## 当前能力

- 深色五区医学工作站布局
- 本地 SQLite 病例、筛选、折叠和拖拽调宽；浏览器原型才显示明确标识的模拟资料
- 等比影像查看、缩放、拖动、标注切换和全屏
- AI 原始发现与医生复核分区
- 图片/报告为静态资料模式；真实视频读取元数据、关键帧和本地播放，并支持病例绑定的医生关键帧复核，不伪装整段视频 AI
- Tauri Windows 外壳、受限原生文件选择器和原生拖入；文件授权必须通过 Tauri asset scope 校验
- 由 Tauri 生成临时令牌并代理本机 FastAPI；前端不保存后端令牌
- 用户明确点击后才会启动本机图像任务；支持任务进度、取消、失败提示和实际病灶坐标覆盖
- 批量图像分析支持一次选择最多 200 张内镜图片，按顺序串行复用现有三模型；单张失败不阻塞后续图片，可取消剩余任务并将任一完成结果载入中央阅片区。批量结果默认不绑定或写入患者病例
- 本机 FastAPI 的病例、异步图像/OCR、草稿复核、图文确认、历史报告与 SQLite 保存适配层
- PDF/DOCX 正式复核报告生成、预览、完整性校验和下载
- `onedir` 本地后端严格资源白名单与 Tauri 资源目录约定
- 可选云端文书辅助：支持 DeepSeek、通义千问、智谱 GLM，以及单位审核后的 OpenAI 兼容服务。密钥仅保存在当前进程内存，每次外发前完整预览并单独确认脱敏；默认不发送影像、PDF、OCR 原文、患者字段或本地模型结果。返回的原始建议稿先独立写入本机 SQLite，并绑定当前病例和最新 AI 运行；医生引用决定另行追加审计，复核保存时还会验证引用原文仍在复核依据中。
- 三维重建能力当前明确返回“未实现”，界面不展示虚假入口

## 暂未接入

视频逐帧 AI、真实三维重建和正式生产签名安装包仍在后续阶段。创建视频病例时，短期视频会话与视频来源哈希会原子绑定到新病例；保存关键帧前再次核对病例与视频来源，阻止跨病例写入。当前关键帧复核只保存视频来源哈希、帧号、时间戳、缩略图哈希和医生记录，不保存视频路径、视频字节或缩略图字节；“训练候选”仅为人工筛选标记，不会自动训练或替换模型。用户导入的图片不会展示模拟病灶或虚构建议。

当前开发机已完成 React 生产构建、Tauri 真实窗口、本地 sidecar、三模型、OCR、报告、视频关键帧、Playwright 三分辨率及内部 NSIS 安装验证，并保留哈希绑定证据。仍缺少独立清洁 Windows 上的 MSI、离线 WebView2、自定义安装目录、四档缩放、两种卸载路径和生产代码签名验收，因此不能把当前目录称为正式发布版。

## 清洁环境启动

```powershell
npm ci
npx playwright install chromium
npm run tauri -- dev
```

默认开发模式不会启动 Python 后端。仅在干净、可信的开发环境中，按 [本地后端启动与打包约定](../docs/tauri_local_backend_launcher.md) 显式启用源码后端。普通用户使用完整安装包，不需要 Python。

首次准备 Tauri 打包前，在已安装 Node.js、Rust、Microsoft C++ Build Tools 与 WebView2 Runtime 的清洁 Windows 环境执行：

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\generate_tauri_icons.ps1
```

该命令只生成应用图标，不加载模型或病例资料。Tauri 文件选择能力使用官方 `@tauri-apps/plugin-dialog`；安装依赖后才会启用。

发布前必须先在清洁环境生成并人工复核 `package-lock.json`、`src-tauri/Cargo.lock`、Python 专用运行锁和二进制 wheel 哈希清单。缺少任一锁或审批记录时，生产构建会主动失败。

推荐的可审计构建顺序：

```powershell
npm run locks:prepare
# 由独立复核人审查 lock-approval、所有锁文件和 Python wheel 哈希
npm run release:build
```

`release:build` 只允许已审批的 64 位 Python 3.10、Node/npm 与 Rust/Cargo 版本，使用独立虚拟环境并从已审批 wheelhouse 离线安装。新 sidecar 的专用依赖锁不包含 PyQt；PyQt、Qt DLL 和 Streamlit 也不得进入新的 Tauri 后端资源。

完整生产构建由 Tauri 的构建前门禁自动完成白名单 `onedir` 后端和 React 前端。后端可以单独检查，但不得绕过受保护发布脚本直接生成正式安装包：

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\build_local_backend.ps1 -Python <已验证的Python路径>
npm run contracts:cloud-ai
npm run contracts:batch-analysis
npm run contracts:medical-scope
npm run ui:audit:local
npm run release:build
```

请只在清洁 Windows 验收环境执行正式发布命令。当前开发机上的未签名 NSIS、独立 API 预览 EXE 和截图仅用于内部验收，不得替代生产签名与清洁机证据。

视觉审查命令见 [phase1_visual_acceptance.md](../docs/phase1_visual_acceptance.md)。

在安装依赖前可先运行不启动应用的源码检查：

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\verify_phase1_source.ps1
powershell -ExecutionPolicy Bypass -File .\scripts\verify_phase2_source.ps1
powershell -ExecutionPolicy Bypass -File .\scripts\verify_powershell_compat.ps1
```

真实导入、模型推理、病例保存和 Windows 安装验收见 [phase2_clean_windows_acceptance.md](../docs/phase2_clean_windows_acceptance.md)。
