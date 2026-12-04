# 内镜AI模型接入与验收流程

本流程用于后续接入新的 YOLO 病灶检测模型、多病种分类模型和图片质量模型。原则是：模型可以先试验，但正式进入软件结论前必须有可审计证据。

## 1. 不直接接入裸模型

不能只把 `.pt` 文件放进 `models` 就宣传“正式可用”。正式模型至少需要：

- 模型文件；
- 指标文件；
- 训练标签列表；
- 混淆矩阵；
- 每类 precision、recall、specificity、F1、support；
- 高风险类别召回率；
- 低质量图片拒识能力；
- `checkpoint_sha256`；
- `multiclass_model_id` 或对应模型 ID；
- 医生确认或本地验证范围说明。

## 2. 多病种分类模型训练

数据目录必须严格等于 10 类：

```text
normal
gastritis
erosion
ulcer
bleeding
polyp
tumor_suspected
barrett_reflux
varices
low_quality
```

多一个实验类或少一个正式类，训练脚本会直接停止。

推荐命令：

```powershell
.\.venv\Scripts\python.exe tools\train_multiclass_model.py --data runtime\doctor_confirmed_datasets\endoscopy_multiclass --scope-note doctor_confirmed_xinjiang_validation_v1
```

训练脚本会生成：

- `models/endoscopy_multiclass.pt`
- `models/endoscopy_multiclass.metrics.json`

## 3. 离线评估

新模型训练后，先跑测试集评估：

```powershell
.\.venv\Scripts\python.exe tools\evaluate_multiclass_model.py --data runtime\doctor_confirmed_datasets\endoscopy_multiclass\test --scope-note doctor_confirmed_xinjiang_external_validation_v1 --strict
```

输出文件：

- `outputs/multiclass_eval.csv`：逐图预测结果；
- `outputs/multiclass_eval.metrics.json`：机器可审计指标；
- `outputs/multiclass_eval_report.md`：中文验收报告。

验收报告会明确显示：

- 图片总数；
- 推理可用率；
- 测试集标签是否完整；
- 各类别召回率；
- 高风险类别漏检情况；
- 低质量图片拒识情况；
- 重点失败样本。

## 4. 正式准入门槛

软件当前内置门槛：

- 只能包含规定 10 类标签；
- 每类医生确认样本不少于 300 张；
- 总体准确率不低于 0.85；
- 每类召回率不低于 0.80；
- 出血、疑似肿瘤、静脉曲张召回率不低于 0.90；
- `low_quality` 召回率不低于 0.85；
- 不允许缺少 `checkpoint_sha256`；
- 不允许模型文件与指标文件哈希不匹配；
- 不允许 checkpoint 内嵌 metrics 与 sidecar metrics 不一致。

未通过时，软件只能作为试验版或方法验证，不能给正式病种结论。

## 5. 打包前审计

打包或交付前必须运行：

```powershell
.\.venv\Scripts\python.exe tools\release_payload_audit.py
```

审计必须显示：

```text
"passed": true
```

如果审计失败，不能交付安装包。

## 6. YOLO 模型接入原则

YOLO 权重可继续训练，但接入时同样要保留：

- 模型版本；
- 默认阈值；
- 验证集检出率；
- 漏检样本；
- 误报样本；
- 高风险样本表现；
- 带框结果图和 JSON 输出。

YOLO 只负责定位疑似区域，不单独决定“吃什么药、要不要手术”。最终建议仍由图像分类、OCR报告、规则库和医生复核共同决定。

## 7. 医学安全边界

AI 输出只能写：

- 疑似发现；
- 可信度；
- 风险分层；
- 建议医生复核方向；
- 可与医生讨论的检查/治疗方向；
- 危险信号提示。

不能把 AI 输出写成独立诊断或直接处方。

固定免责声明：

```text
AI结果仅供医生复核参考，不作为独立诊断结论。
```
