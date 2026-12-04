# Tauri 本地后端启动与打包约定

新版工作站由 Tauri 生成一次性的本机令牌与实例随机值，并启动一个仅监听 `127.0.0.1` 的 FastAPI 子进程。后端自行绑定临时回环端口，再通过启动文件报告端口和自身 PID；启动文件不保存随机值或令牌。React 页面不保存、读取或传递令牌；它只能调用 Tauri 白名单中的本地命令。

Tauri 在转发令牌前执行三段校验：启动文件中的 PID 必须等于它创建的子进程 PID；Windows `GetExtendedTcpTable` 必须确认该 PID 正在监听启动文件中的 IPv4 回环端口；无令牌健康检查返回的实例随机值必须匹配当前启动会话。令牌请求使用原始回环 TCP 连接：只有该**同一条已建立连接**被 Windows 端口表确认属于已启动后端进程时，令牌才会写入连接。这避免了“先检查端口、再由其他进程抢占端口”的时间窗口。任一步失败，令牌都不会离开 Tauri 进程。

## 允许的前端接口

- 服务状态与健康检查。
- 创建/读取病例。
- 用户选择文件后的媒体授权。
- 图像分析、报告 OCR 分析、任务查询和取消。
- 当前病例的医生复核草稿保存。

Tauri 会拒绝任意 URL、查询串、路径跳转和未列入白名单的接口。病例数据、图像、PDF、模型和 OCR 结果默认不离开电脑。

## 后端资源

发布前在干净 Windows 构建环境执行：

```powershell
cd workstation-desktop
powershell -ExecutionPolicy Bypass -File .\scripts\build_local_backend.ps1 -Python <已验证的Python路径>
npm run tauri build
```

第一个脚本只生成 `onedir` 本地服务目录：

`src-tauri/resources/backend/medical-ai-local-backend/`

该目录中的全部文件递归作为 Tauri 资源打进 MSI/NSIS。脚本拒绝覆盖已有后端包，防止误删可用构建物。

启动器将该资源目录中的 `EndoscopyAI_Software/` 同时传给
`ENDOSCOPY_AI_LEGACY_ROOT` 与 `ENDOSCOPY_AI_APP_ROOT`。前者用于延迟导入旧业务模块，后者只覆盖打包后业务层寻找模型、OCR、规则和 V24 脚本的路径；旧 PyQt 没有这些环境变量，行为不变。运行输出、日志与新病例数据库写入 Tauri 应用数据目录，不写回旧版安装目录。任务日志以 JSON 行记录任务号、类型、随机请求号和绑定病例号，用于本机排障；日志不记录图片路径、OCR 原文、患者姓名或访问令牌。

## 开发调试

开发模式默认不启动 Python。只有在干净、可信开发环境中明确设置下列环境变量后，Tauri 才会通过 `python -m backend_api.run` 启动源代码后端：

```powershell
$env:WORKSTATION_BACKEND_SOURCE_MODE = "1"
$env:WORKSTATION_BACKEND_PYTHON = "C:\\path\\to\\python.exe"
npm run tauri -- dev
```

这不是普通用户的运行方式，也不应在未完成安全检查的电脑上执行。模型仍保持惰性加载：服务健康检查不会导入 YOLO 或 PaddleOCR。
