# 新模型交接与上线检查清单

本清单用于你后续训练好 YOLO、多病种分类模型或图片质量模型后，把模型安全接入软件。所有 AI 结果仍仅供医生复核参考，不作为独立诊断结论。

## YOLO 检测模型

1. 把新权重复制为 `models/endoscopy_lesion.pt`。
2. 运行：

```powershell
python tools\check_model_handoff.py --kind yolo
python tools\check_yolo_model_ready.py
```

3. 只有真实图片推理能生成带框结果图、JSON 和文本报告后，才重新打包。

## 多病种分类模型

必须成对提供：

- `models/endoscopy_multiclass.pt`
- `models/endoscopy_multiclass.metrics.json`

指标文件至少要证明：

- 覆盖正式 10 类标签；
- 每类医生确认样本量达标；
- 总体准确率达标；
- 每类召回率达标；
- 出血、疑似肿瘤、静脉曲张等高风险类召回率达标；
- 低质量/非内镜/报告单截图能被拒识；
- `checkpoint_sha256` 与 `.pt` 文件一致。

运行：

```powershell
python tools\check_model_handoff.py --kind multiclass
python tools\evaluate_multiclass_model.py --data runtime\doctor_confirmed_datasets\endoscopy_multiclass\test --scope-note doctor_confirmed_xinjiang_external_validation_v1 --strict
```

## 图片质量模型

必须成对提供：

- `models/endoscopy_quality.pt`
- `models/endoscopy_quality.metrics.json`

质量模型至少覆盖：

- 清晰内镜图；
- 报告单截图/纸质报告照片；
- 低质量图：模糊、过暗、强反光；
- 非内镜/信息不足图片。

运行：

```powershell
python tools\check_model_handoff.py --kind quality
python tools\evaluate_quality_model.py --data datasets\endoscopy_quality\test --scope-note doctor_confirmed_xinjiang_quality_validation_v1
```

## 打包前最后一步

每次替换模型后必须运行：

```powershell
python tools\release_payload_audit.py
```

通过后再生成安装包。这样可以确认模型、指标、规则、检查工具都进入安装包，并且没有把 runtime 真实病例数据打包出去。
