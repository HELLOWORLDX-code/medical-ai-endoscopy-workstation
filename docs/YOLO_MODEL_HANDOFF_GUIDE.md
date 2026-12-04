# YOLO模型交接与上线说明

本说明用于你把新训练好的内镜息肉 YOLO 模型交给软件接入时使用。这里不重新训练、不修改权重，只负责放置、检查、验收和重新打包。

## 1. 固定模型位置

软件默认读取相对路径：

```text
models/endoscopy_lesion.pt
```

不要在代码里写死 `C:\Users\...` 这种个人电脑绝对路径。安装包、桌面快捷方式和普通用户电脑都依赖这个相对路径。

## 2. 替换新模型前先备份

在项目目录打开 PowerShell：

```powershell
Copy-Item .\models\endoscopy_lesion.pt .\models\endoscopy_lesion.pt.bak_$(Get-Date -Format yyyyMMdd_HHmmss)
```

然后把新训练好的权重复制为：

```text
models/endoscopy_lesion.pt
```

## 3. 快速检查 YOLO 是否能跑

只检查 YOLO 模型、图片推理和输出文件：

```powershell
.\.venv\Scripts\python.exe tools\check_yolo_model_ready.py --image demo_data\reference_images\image-1.png --mode 默认模式
```

通过后会生成：

```text
outputs/yolo_model_check/时间/yolo_model_check.json
outputs/yolo_detections/图片名_时间/带框结果图
outputs/yolo_detections/图片名_时间/JSON检测结果
outputs/yolo_detections/图片名_时间/文本报告
```

检查重点：

- `passed` 必须是 `true`
- `readiness.available` 必须是 `true`
- `result_image`、`json`、`report` 三个文件必须都存在
- 没有检测到息肉不一定是失败，但模型必须能正常推理并输出报告

## 4. 完整核心链路验收

如果要同时验收 YOLO、OCR规则建议、多病种模型可用状态：

```powershell
.\.venv\Scripts\python.exe tools\smoke_test_core_ai.py
```

输出目录：

```text
outputs/acceptance_smoke/时间/
```

注意：多病种分类模型没有正式通过时，完整烟测可能不会给“正式通过”。这不是 YOLO 权重坏了，而是系统在拦截未验收的多病种模型。

## 5. 批量验证建议

新 YOLO 模型至少要用独立测试集验证：

```powershell
.\.venv\Scripts\python.exe tools\evaluate_local_image_dirs.py --data 你的测试图片目录
```

建议测试集至少包含：

- 息肉阳性图片
- 正常图片
- 模糊/反光/过暗图片
- 报告单截图
- 非内镜图片
- 不同医院、不同设备、不同清晰度图片

重点看：

- 漏检样本
- 误报样本
- 低可信/中可信/高可信分布
- 正常图片是否被乱框
- 报告单截图是否被误当内镜图

## 6. 不能上线的情况

出现下面任一情况，不建议打正式安装包：

- `tools/check_yolo_model_ready.py` 不通过
- 模型文件不在 `models/endoscopy_lesion.pt`
- 模型只能在训练电脑绝对路径下运行
- 正常图片大量误报为息肉
- 息肉阳性图片大量漏检
- 输出结果没有带框图、JSON或文本报告
- UI里没有安全提示“AI结果仅供医生复核参考，不作为独立诊断结论。”

## 7. 重新打包

模型验收通过后，重新生成安装包：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File tools\Build-SelfExtractingVbs.ps1
powershell -NoProfile -ExecutionPolicy Bypass -File tools\Build-SelfExtractingCmd.ps1
.\.venv\Scripts\python.exe tools\release_payload_audit.py
```

然后把最新生成的安装包复制成中文入口名：

```powershell
Copy-Item release\最新GUI安装包.vbs release\新疆消化内镜AI工作站_OCR结构化建议_YOLO_图形化一键安装包_最新版.vbs -Force
Copy-Item release\最新CMD安装包.cmd release\新疆消化内镜AI工作站_OCR结构化建议_YOLO_备用CMD一键安装包_最新版.cmd -Force
```

实际文件名会带时间戳，以 release 目录里最新的 `Xinjiang_Endoscopy_AI_Workstation_GUI_Setup_*.vbs` 和 `Xinjiang_Endoscopy_AI_Workstation_OneClick_Setup_*.cmd` 为准。

## 8. 对外展示口径

推荐说法：

```text
本系统内镜图像模块可对疑似息肉区域进行AI标注，输出可信度和医生复核建议。AI结果仅供医生复核参考，不作为独立诊断结论。
```

不推荐说法：

```text
本系统能自动诊断是否患癌、是否需要手术、应该吃什么药。
```

原因：YOLO 只负责疑似区域定位，不能单独承担诊断、用药和手术决策。
