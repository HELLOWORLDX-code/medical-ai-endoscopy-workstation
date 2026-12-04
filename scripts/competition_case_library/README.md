# 统一比赛演示病例包数据层

本目录只负责将主流程已经生成的36例比赛演示资料规范化为前端病例库，不调用模型、不重复生成报告，也不修改媒体文件。

## 数据原则

- 每个原始图片或视频只对应一个稳定的 `case_id`。
- 公开数据集标签、专家掩膜、文件哈希和非量纲派生值分别记录来源。
- “AI发现”中的预填内容是演示基线，不冒充本地模型已经运行。
- 单图和视频三维内容均为相对空间示意，不具有真实毫米尺度、病灶深度或手术定位能力。
- 未由来源支持的患者信息、检查日期、精确部位、毫米尺寸、病理、用药剂量和确诊结论统一写为“未提供”或“待确认”。
- AI原始结果与医生复核结果分开保存，预填内容不能替代医生确认。

## 生成

```powershell
node scripts/competition_case_library/generate_frontend_case_library.mjs
```

## 校验

```powershell
node scripts/competition_case_library/validate_frontend_case_library.mjs
```

生成文件：

- `workstation-desktop/src/data/competition-case-library.json`
