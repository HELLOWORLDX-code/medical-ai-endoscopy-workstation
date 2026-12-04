"""V24 融合逻辑适配层。

真正的检测与融合实现保留在 scripts/endoscopy_v24_ensemble_runtime.py 中。
本模块只暴露界面展示所需的规则信息，不复制或改写模型逻辑。
"""

from .rule_engine import (
    advice_for_status,
    status_color,
    status_risk_level,
    status_risk_notice,
    status_title,
)

__all__ = [
    "advice_for_status",
    "status_color",
    "status_risk_level",
    "status_risk_notice",
    "status_title",
]
