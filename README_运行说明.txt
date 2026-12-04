医学 AI 肠道工作站 - 运行说明

此文件仅提供入口索引。请以根目录 README.md 为当前运行说明。

1. 开发人员按 README.md 安装 Python、Node.js、Rust 与 Windows 构建依赖。
2. 使用 tools/restore_models.py 恢复并验证运行参数。
3. 在 workstation-desktop/ 安装 npm 依赖。
4. 从项目根目录执行 scripts/start_source.ps1。

普通用户可以从 GitHub Release 获取完整 Windows 便携包，完整解压后运行。
病例库和 API 密钥不随项目分发，云端服务需要使用者自行配置。
旧 PyQt / Streamlit 入口仅供研究和历史追溯，不能据此判断当前桌面端能力。

过去的安全事件记录不能当作当前验收结论。本次工程验证及未验证事项见
docs/OPEN_SOURCE_VALIDATION.md。此快照不提供临床有效性或医疗器械注册证明。

AI结果仅供医生复核参考，不作为独立诊断结论。
