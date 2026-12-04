"""Report generation for the GERD auxiliary assessment software."""
from __future__ import annotations

from datetime import datetime
from typing import Dict, Iterable

from .model import clinical_feature_flags
from .reconstruction import reconstruction_summary


def build_markdown_report(patient_id: str, patient: Dict[str, float], prediction: Dict, top_features=None) -> str:
    flags = clinical_feature_flags(patient)
    recon = reconstruction_summary(patient)
    top_feature_text = ""
    if top_features is not None:
        for _, row in top_features.head(6).iterrows():
            top_feature_text += f"- {row['feature']}: {row['importance']:.4f}\n"
    else:
        top_feature_text = "- 需训练模型后生成。\n"

    flag_text = "\n".join([f"- {item}" for item in flags])
    return f"""# 新疆消化内镜AI辅助评估报告

**患者编号**：{patient_id}  
**生成时间**：{datetime.now().strftime('%Y-%m-%d %H:%M')}  
**系统定位**：面向新疆医疗机构的结构化检查数据三维重建与风险评估，输出用于医生复核、科研验证和基层推广。

## 1. 模型预测结果

- GERD 风险概率：**{prediction['probability']:.1%}**
- 风险分层：**{prediction['risk_level']}**
- 模型置信度：**{prediction['confidence']}**
- 二分类提示：**{'倾向 GERD 阳性' if prediction['prediction'] == 1 else '倾向 GERD 阴性'}**

## 2. 结构重建摘要

- 平均管腔半径：{recon['mean_radius_cm']} cm
- 远端最大半径：{recon['max_distal_radius_cm']} cm
- 平均炎症/反流信号：{recon['mean_inflammation_signal']}
- 远端信号峰值：{recon['distal_inflammation_peak']}
- 蠕动综合指数：{recon['motility_mean']}

## 3. 主要异常信号

{flag_text}

## 4. 模型全局重要特征（示例）

{top_feature_text}
## 5. 建议的临床工作流

1. 由医生核对病史、症状量表、内镜、pH-阻抗监测、测压等原始检查结果。
2. 将系统输出作为风险分层和病例讨论辅助，不作为单独诊断结论。
3. 若用于真实研究，需要以中国人群和新疆本地脱敏数据为主，完成伦理审批、训练/验证集划分、外部验证、偏倚评估和版本追踪；国外公开数据仅作为补充参考。

## 免责声明

本报告由演示系统基于合成数据或用户导入数据生成，不构成医疗诊断、治疗建议或医疗器械合规声明；正式应用需完成中国人群和新疆本地临床验证。
"""
