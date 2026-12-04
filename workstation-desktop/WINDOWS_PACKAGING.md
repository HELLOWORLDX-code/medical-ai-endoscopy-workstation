# Windows 打包与安装策略

## 面向普通用户的唯一推荐包

对外只发布 Tauri 生成的 NSIS `*-setup.exe`。MSI 继续生成，但只作为医院或单位集中部署的备用格式，不与普通用户安装包并列展示。

NSIS 安装程序固定为简体中文、当前用户安装，不要求管理员权限；允许用户修改安装目录，自动创建开始菜单和桌面快捷方式。WebView2 使用离线安装模式，因此安装过程不依赖目标电脑联网，也不要求用户预装 Python、Node.js 或 Rust。

## 数据与卸载

程序文件位于用户选择的安装目录。病例 SQLite、报告、日志和工作数据位于 Tauri 应用数据目录，与程序目录分开。升级安装不得删除这些数据。

采用 Tauri 官方 NSIS 卸载页面的数据复选框：

- 不勾选“删除应用数据”：卸载程序后保留病例和医生复核资料。
- 明确勾选“删除应用数据”：删除该应用标识下的本地应用数据。

不得使用自定义脚本扫描或模糊匹配用户目录，也不得删除旧 PyQt 版本的数据目录。

## 构建顺序

1. 在隔离、干净且允许联网的 Windows 10/11 x64 构建机运行 `npm run locks:prepare`，生成 `package-lock.json`、`Cargo.lock`、只含二进制 wheel 的 Python wheelhouse、wheel 哈希清单和待审查记录。
2. 由另一名复核人审查 npm/Cargo 锁、两份 Python 锁和 wheel 清单，将 `acceptance/lock-approval.json` 的状态改为 `approved`，填写复核人和时间；任何文件、工具版本或 wheel 哈希变化都会使构建失败。
3. 使用同一份未改动源码运行 `npm run release:build` 生成内部候选；正式发布改用 `scripts\run_clean_windows_smoke.ps1`，并通过参数或环境变量提供 Windows SDK `signtool.exe`、构建账户证书库中的代码签名证书指纹和 HTTPS RFC 3161 时间戳服务。脚本创建独立 64 位 Python 3.10 环境，以 `--no-index` 从已审批 wheelhouse 安装依赖，执行 `npm ci`、打包 onedir 后端并构建 NSIS/MSI。
4. 构建完成后脚本自动运行 `release:manifest`，将锁文件、源码、后端、生成的 NSIS 脚本和两个安装包绑定为同一构建编号。
5. 构建期间必须通过 `contracts:cloud-ai` 和 `test_external_ai_audit_contract`；清洁机验收还会生成云端可选服务证据，证明云端能力默认未配置、密钥不持久化、媒体不自动外发、每次发送都需确认，并验证建议稿、医生引用和正式复核引用是三份可追溯记录。
6. 执行实机验收并运行 `npm run release:verify`；缺少任一实机证据时拒绝发布。

不得在包含旧后端资源或旧 Python 构建环境的目录重复构建。每个发布候选必须使用一份新的源码副本，防止旧模型、旧 sidecar 或缓存进入安装包。
生产包只能通过 `npm run release:build` 启动；直接执行 `npm run tauri -- build` 会被构建前门禁拒绝。正式脚本还会拒绝已有 `.build/isolated-release`、后端资源目录和 `target/release` 的源码副本。

干净构建机必须安装审批记录中完全一致的 Python 3.10 补丁版本、pip、Node/npm、Rust/rustc/Cargo，并安装支持 Tauri 2 的 Microsoft C++ Build Tools、Windows 10/11 SDK 和 `x86_64-pc-windows-msvc` 目标。正式构建会拒绝与生成锁时不同的工具版本。用户级 pip 配置不会参与正式 Python 安装；正式发布仍应由受控 CI 或专用构建账户执行，避免代理、证书和编译环境漂移。

`requirements-tauri-backend-win-py310.txt` 是新 Tauri sidecar 的专用精确锁，不包含 PyQt。旧 PyQt 依赖锁仍原样保留供旧版回退。当前锁中两个 OpenCV 发行包仍需在清洁环境通过 `pip check`、PaddleOCR 和 V24 实测确认后才能决定是否收敛，不能凭名称直接删除。

## 必须进行的实机安装测试

- 断网安装，确认 WebView2 和程序均可完成部署。
- 安装到包含中文和空格的自定义目录。
- 确认桌面快捷方式指向实际安装后的 Tauri EXE。
- 在无 Python、Node.js、Rust、CUDA 的普通用户电脑上启动。
- 分别验证“保留应用数据”和“删除应用数据”两条卸载路径。
- 卸载后确认旧 PyQt 目录、模型备份和其他应用数据未被触碰。
- 未配置 API Key 时确认所有本地图像、OCR、报告和病例流程均可离线使用；配置任一受支持云端服务时，只允许发送逐次确认的脱敏文字。

通过上述证据门禁，只证明 Windows 安装链路通过，不代表医学模型准确率已经通过临床验证。

本地 JSON、日志和哈希只能形成可复查证据，不能提供第三方不可抵赖性。正式对外发行必须在受控构建机使用可信机构颁发的 Windows 代码签名证书签署 EXE/MSI，并附带 RFC 3161 时间戳；最终证据门禁会重新验证两个安装器的签名、签名人和时间戳身份。未签名候选包只能用于内部验收，不得标记为正式发行版。证书私钥和密码不得写入源码或参数文件。
本地 clean-release 会话门禁用于阻止误调用、旧缓存和旧会话复用，不构成对拥有源码写权限人员的防篡改边界。正式发行必须由限制写权限的 CI 账号执行，并将锁审批、候选清单和构建日志保存到不可由构建者改写的外部制品库；否则人工修改环境变量或 JSON 无法由同机脚本可靠识别。
# Unique release candidate gate

The release candidate manifest uses schema version 2 and is the sole authority for Windows deliverables. Before distribution, run `scripts\verify_unique_release_candidate.ps1`; it defaults to the official `acceptance\release-candidate.json`. External manifests require the explicit fixture-only switch and are always rejected for the production channel.

The verifier binds the complete packaged backend tree and compares both source and packaged identities for the three reviewed models plus `medical_rules.json`, `endoscopy_rules.json`, and `threshold_config.json`. The manifest, all bound tree entries, and the delivery tree must contain no symbolic link, junction, or other reparse point.

The official delivery directory is `release\windows-installer` under `workstation-desktop`, never the workspace root or Tauri build-output tree. The clean-build script copies only the manifest-designated NSIS installer through a same-volume staging directory, atomically publishes the directory, and verifies it after publication; an existing delivery directory fails closed. The delivery directory must recursively contain only the manifest-designated top-level NSIS filename and SHA-256. Extra, renamed, modified, or nested `.exe`/`.msi` packages fail closed. Modification times, evidence dates, manifest generation time, and copy order never establish which package is current. See `..\docs\UNIQUE_RELEASE_CANDIDATE.md` for the full operator contract and fixture test.
