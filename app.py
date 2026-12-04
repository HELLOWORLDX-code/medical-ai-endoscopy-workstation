from __future__ import annotations

import hashlib
from io import StringIO
from pathlib import Path

import pandas as pd
import streamlit as st

from src.clinical_advice import build_image_clinical_advice
from src.data import FEATURE_COLUMNS, TARGET_COLUMN, SyntheticConfig, make_synthetic_patients, validate_patient_table
from src.dataset_quality_audit import audit_doctor_confirmed_dataset, build_dataset_audit_report
from src.image_module import (
    DEFAULT_IMAGE_LABELS,
    ImageDataset,
    add_image_bytes_to_dataset,
    assess_image_material,
    assess_image_quality,
    default_label_index,
    extract_image_descriptors,
    heuristic_image_assessment,
    infer_label_from_report_text,
    interpret_image_prediction,
    is_report_sheet_image,
    load_and_preprocess_image,
    load_image_dataset,
    load_image_model,
    predict_image_class,
    report_sheet_interpretation,
    save_image_dataset,
    save_image_model,
    suggest_review_label,
    train_image_classifier,
)
from src.fusion_engine import fuse_analysis_signals
from src.io_utils import read_csv_robust
from src.image_report import build_image_analysis_report, build_printable_html_report
from src.multiclass_detector import classify_endoscopy_image, model_path as multiclass_model_path
from src.ocr_report import OCR_NOTICE, analyze_report_text, ocr_report_file
from src.scene_advice import build_scene_advice
from src.batch_validation import build_validation_report, evaluate_folder, folder_summaries, quality_gate_audit, summarize_rows
from src.batch_validation import multiclass_class_metrics
from src.model_validation_dashboard import (
    default_multiclass_eval_path,
    default_quality_eval_path,
    default_scene_advice_eval_path,
    load_multiclass_eval_metrics,
    load_quality_eval_metrics,
    load_scene_advice_eval_metrics,
    multiclass_eval_command,
    quality_eval_command,
    scene_advice_eval_command,
    summarize_multiclass_eval,
    summarize_quality_eval,
    summarize_scene_advice_eval,
)
from src.model_handoff import assess_default_handoffs
from src.preflight import summarize_runtime_components
from src.quality_detector import classify_image_quality
from src.review_feedback import append_feedback, build_feedback_row, feedback_path, load_feedback_rows
from src.security import deidentify_table, detect_identifier_columns
from src.training_samples import (
    STANDARD_LABEL_OPTIONS,
    append_training_sample,
    audit_training_sample_queue,
    build_training_queue_audit_report,
    default_training_label_for_feedback,
    map_review_label_to_standard,
    should_auto_save_training_sample,
    standard_label_option_index,
    summarize_training_samples,
)
from src.training_dataset_builder import default_doctor_dataset_root, prepare_doctor_confirmed_dataset
from src.v24_ensemble_detector import (
    detect_v24_ensemble,
    detector_readiness as v24_detector_readiness,
    model_paths as v24_model_paths,
    v25_report_package_path,
)
from src.yolo_detector import DETECT_MODES, detect_endoscopy_lesions, model_path as yolo_model_path


APP_TITLE = "新疆消化内镜AI辅助诊疗工作站"
APP_ROOT = Path(__file__).parent
APP_ICON = APP_ROOT / "assets" / "gerd_icon.png"
IMAGE_DATASET_PATH = APP_ROOT / "runtime" / "image_learning_dataset.joblib"
IMAGE_MODEL_PATH = APP_ROOT / "models" / "image_classifier.joblib"
DOCTOR_FEEDBACK_PATH = feedback_path(APP_ROOT)
BASE_PATIENT_COUNT = 128
REFERENCE_IMAGE_SAMPLES = [
    (APP_ROOT / "demo_data" / "reference_images" / "image-1.png", "中度/重度 (LA C-D)", "报告提示反流性食管炎 Grade D"),
    (APP_ROOT / "demo_data" / "reference_images" / "image-2.png", "出血/溃疡/糜烂", "报告提示吻合口溃疡并活动性出血"),
    (APP_ROOT / "demo_data" / "reference_images" / "image-3.png", "疑似肿瘤/占位/需活检", "报告提示食管上段 Ca 进展期隆起性"),
    (APP_ROOT / "demo_data" / "reference_images" / "image-4.png", "疑似肿瘤/占位/需活检", "报告提示咽部肿物、食管 Ca"),
    (APP_ROOT / "demo_data" / "reference_images" / "image-5.png", "疑似肿瘤/占位/需活检", "报告提示食管乳头状瘤可能，建议择期切除"),
]

FEATURE_LABELS = {
    "age": "年龄",
    "bmi": "BMI",
    "heartburn_score": "烧心评分",
    "regurgitation_score": "反流评分",
    "chest_pain_score": "胸痛评分",
    "cough_score": "咳嗽/咽喉评分",
    "ppi_response": "PPI反应",
    "de_meester_score": "DeMeester评分",
    "acid_exposure_time": "酸暴露时间%",
    "reflux_episodes": "反流次数",
    "les_pressure": "LES压力",
    "hiatal_hernia_cm": "裂孔疝cm",
    "esophagitis_grade": "食管炎分级",
    "mucosal_break_area": "黏膜破损面积",
    "motility_index": "蠕动指数",
    "bolus_clearance_time": "食团清除时间",
    "mucosal_impedance": "黏膜阻抗",
    "proximal_reflux_ratio": "近端反流比例",
    "sleep_reflux_index": "夜间反流指数",
}


def cached_runtime_summary() -> dict:
    return summarize_runtime_components(APP_ROOT)


def cached_model_handoff_summary() -> list[dict]:
    return assess_default_handoffs(APP_ROOT)


st.set_page_config(page_title=APP_TITLE, page_icon=str(APP_ICON), layout="wide")
st.markdown(
    """
<style>
html, body, .stApp { font-size:17px; }
.stApp { background: linear-gradient(135deg,#061820,#0b2730 48%,#07141b); color:#eefcfb; }
[data-testid="stHeader"] { background: transparent; }
[data-testid="stSidebar"] { background: rgba(5,18,25,.98); border-right:1px solid rgba(160,239,232,.2); min-width:19rem; }
[data-testid="stSidebar"] [data-testid="stMarkdownContainer"] p,
[data-testid="stSidebar"] label { font-size:1.12rem; }
[data-testid="stSidebar"] [role="radiogroup"] label {
    min-height:58px; padding:14px 14px; margin:9px 0; border-radius:12px;
    background:rgba(255,255,255,.055); border:1px solid rgba(160,239,232,.12);
}
[data-testid="stSidebar"] [role="radiogroup"] label:hover { background:rgba(33,212,194,.14); border-color:rgba(33,212,194,.45); }
.block-container { max-width: 1680px; padding: 1.1rem 2.2rem 2.4rem; }
.hero { border:1px solid rgba(160,239,232,.2); border-radius:14px; padding:18px 24px; margin-bottom:16px;
        background:linear-gradient(90deg,rgba(16,83,95,.92),rgba(7,37,49,.86)); box-shadow:0 18px 50px rgba(0,0,0,.28); }
.hero h1 { margin:0 0 8px 0; font-size:2.05rem; line-height:1.2; }
.hero p { margin:0; color:#c7eeec; font-size:1.04rem; line-height:1.65; }
.panel { border:1px solid rgba(160,239,232,.2); border-radius:10px; padding:20px; background:rgba(255,255,255,.075); margin-bottom:16px; }
.section-title { font-size:1.34rem; font-weight:820; margin-bottom:10px; color:#f2ffff; }
.caption-line { color:#b5dfe0; font-size:1.08rem; margin-bottom:14px; line-height:1.6; }
.warning-box { background:rgba(255,200,87,.12); border-left:4px solid #ffc857; padding:1rem; border-radius:10px; font-size:1.02rem; }
.flag-list { border-left:3px solid #21d4c2; padding-left:12px; }
.workflow-strip { display:grid; grid-template-columns:repeat(3,1fr); gap:12px; margin:4px 0 16px; }
.workflow-step { background:rgba(33,212,194,.10); border:1px solid rgba(33,212,194,.22); border-radius:10px; padding:12px 14px; color:#dffdfb; font-weight:700; }
.mode-card { background:rgba(255,255,255,.09); border:1px solid rgba(160,239,232,.22); border-radius:10px; padding:16px 18px; margin:0 0 16px; }
.quick-grid { display:grid; grid-template-columns:repeat(3,1fr); gap:14px; margin:0 0 16px; }
.quick-card { border:1px solid rgba(160,239,232,.2); border-radius:10px; background:rgba(255,255,255,.075); padding:16px; min-height:132px; }
.quick-card h3 { margin:0 0 8px; font-size:1.12rem; color:#ffffff; }
.quick-card p { margin:0; color:#c7eeec; line-height:1.55; }
.step-badge { display:inline-block; min-width:30px; height:30px; line-height:30px; text-align:center; border-radius:999px; background:#21d4c2; color:#062027; font-weight:900; margin-right:8px; }
.plain-help { background:rgba(255,255,255,.06); border:1px dashed rgba(160,239,232,.28); border-radius:10px; padding:12px 14px; color:#dff7f6; line-height:1.65; }
.result-note { background:rgba(20,184,166,.16); border:1px solid rgba(20,184,166,.38); border-radius:10px; padding:12px 14px; margin:12px 0; color:#eafffd; }
.stButton>button, .stDownloadButton>button {
    min-height:58px !important; padding:0.9rem 1.15rem !important; border-radius:12px !important;
    font-size:1.12rem !important; font-weight:820 !important;
}
[data-testid="stMetric"] { background:rgba(255,255,255,.055); border:1px solid rgba(160,239,232,.12); border-radius:10px; padding:12px 14px; }
[data-testid="stMetricLabel"] p { font-size:1rem !important; color:#bfe7e6 !important; }
[data-testid="stMetricValue"] { font-size:1.55rem !important; }
[data-testid="stDataFrame"] { font-size:1rem; }
.stTextArea textarea, .stTextInput input, .stNumberInput input, .stSelectbox div[data-baseweb="select"] { font-size:1.1rem; min-height:50px; }
[data-testid="stFileUploader"] { font-size:1.08rem; }
[data-testid="stFileUploader"] section { min-height:108px; border-width:2px; }
@media (max-width: 1100px) {
    .block-container { padding-left:1rem; padding-right:1rem; }
    html, body, .stApp { font-size:16px; }
    .quick-grid, .workflow-strip { grid-template-columns:1fr; }
}
</style>
""",
    unsafe_allow_html=True,
)


def section(title: str, subtitle: str | None = None) -> None:
    st.markdown(f'<div class="section-title">{title}</div>', unsafe_allow_html=True)
    if subtitle:
        st.markdown(f'<div class="caption-line">{subtitle}</div>', unsafe_allow_html=True)


def _as_dict(value) -> dict:
    return value if isinstance(value, dict) else {}


def _as_list(value) -> list:
    if value is None:
        return []
    if isinstance(value, list):
        return value
    if isinstance(value, tuple):
        return list(value)
    return [value]


def safe_analyze_report_text(text) -> dict:
    try:
        result = analyze_report_text(text)
        if isinstance(result, dict):
            return result
        raise TypeError("报告分析结果格式异常")
    except Exception as exc:
        message = f"报告文字分析暂不可用：{exc}"
        result = {
            "text": "" if text is None else str(text),
            "fields": {
                "姓名": "",
                "年龄": "",
                "检查项目": "",
                "检查所见": "",
                "诊断意见": "",
                "原始建议": "",
            },
            "risk_level": "无法分层",
            "matches": [],
            "scene": {
                "id": "analysis_error",
                "name": "报告分析暂不可用",
                "confidence": "低",
                "why": "系统没有完成可靠的报告文字分析，不能据此判断病情轻重。",
            },
            "advice_sections": {
                "evidence": [message],
                "attention": ["请检查 OCR 原文是否完整，或直接粘贴“检查所见、诊断意见、建议”后重新分析。"],
                "medication": ["报告分析失败时不建议给出药物方向；已有处方应以医生意见为准。"],
                "procedure": ["报告分析失败时不能判断是否需要活检、内镜处理或手术。"],
                "followup": ["如有呕血、黑便、贫血、吞咽困难、体重下降等报警信号，应及时就医。"],
            },
            "suggestions": ["请补充清晰报告文字后重新分析。"],
            "notice": OCR_NOTICE,
            "rules_version": "",
        }
        result["structured_report"] = (
            "# 报告OCR识别与结构化建议\n\n"
            "- 主要场景：报告分析暂不可用\n"
            "- 风险等级：无法分层\n\n"
            "## 证据\n"
            f"- {message}\n\n"
            "## 建议\n"
            "- 请补充清晰报告文字后重新分析。\n\n"
            f"> {OCR_NOTICE}"
        )
        return result


def safe_report_text(value, fallback_title: str = "报告OCR识别与结构化建议") -> str:
    if isinstance(value, str) and value.strip():
        return value
    if value is None:
        return f"# {fallback_title}\n\n暂无可下载报告内容，请重新分析报告文字。\n\n> {OCR_NOTICE}"
    return str(value)


def clean_risk_level(probability: float) -> str:
    if probability < 0.35:
        return "低风险"
    if probability < 0.65:
        return "中风险"
    return "高风险"


def clean_confidence(probability: float) -> str:
    if 0.42 <= probability <= 0.58:
        return "较低"
    if 0.30 <= probability <= 0.75:
        return "中等"
    return "较高"


def clinical_flags(patient: dict[str, float]) -> list[str]:
    flags: list[str] = []
    if patient.get("de_meester_score", 0) >= 14.7:
        flags.append("DeMeester评分升高")
    if patient.get("acid_exposure_time", 0) >= 6:
        flags.append("酸暴露时间偏高")
    if patient.get("reflux_episodes", 0) >= 80:
        flags.append("反流次数较多")
    if patient.get("les_pressure", 99) <= 10:
        flags.append("LES压力偏低")
    if patient.get("hiatal_hernia_cm", 0) >= 2:
        flags.append("疑似存在食管裂孔疝因素")
    if patient.get("esophagitis_grade", 0) >= 2:
        flags.append("内镜炎症分级较高")
    if patient.get("mucosal_impedance", 9999) <= 1600:
        flags.append("黏膜阻抗降低")
    if patient.get("sleep_reflux_index", 0) >= 0.5:
        flags.append("夜间反流指数偏高")
    return flags or ["暂无明显单项高危信号，仍需结合病史、检查和医生判断。"]


def build_clean_report(patient_id: str, patient: dict[str, float], prediction: dict, feature_importance: pd.DataFrame) -> str:
    from src.reconstruction import reconstruction_summary

    prob = float(prediction["probability"])
    recon = reconstruction_summary(patient)
    flags = "\n".join(f"- {item}" for item in clinical_flags(patient))
    top = "\n".join(
        f"- {row['feature']}: {row['importance']:.4f}" for _, row in feature_importance.head(6).iterrows()
    )
    return f"""# GERD 3D 智能辅助评估报告

**病例编号**：{patient_id}

## 1. 风险输出

- GERD风险概率：**{prob:.1%}**
- 风险分层：**{clean_risk_level(prob)}**
- 模型置信度：**{clean_confidence(prob)}**

## 2. 主要异常信号

{flags}

## 3. 三维重建摘要

- 平均管腔半径：{recon['mean_radius_cm']} cm
- 远端最大半径：{recon['max_distal_radius_cm']} cm
- 平均炎症/反流信号：{recon['mean_inflammation_signal']}
- 远端信号峰值：{recon['distal_inflammation_peak']}
- 蠕动综合指数：{recon['motility_mean']}

## 4. 模型重要特征

{top}

## 5. 复核建议

- 本报告用于医生复核和科研演示，不替代最终临床诊断。
- 高风险或关键异常信号较多时，建议结合胃镜、pH-阻抗、测压和病理结果综合判断。
- 真实应用前需完成数据脱敏、伦理审批、临床验证和模型版本追踪。
"""


def auto_train_image_model_if_ready(dataset: ImageDataset, seed: int) -> tuple[bool, dict]:
    """Train and persist the image model when the learning set is ready."""
    if len(set(dataset.labels)) < 2:
        return False, {}
    trained, metrics, report = train_image_classifier(dataset, random_state=seed)
    save_image_model(trained, metrics, report, IMAGE_MODEL_PATH)
    st.session_state["image_model"] = trained
    st.session_state["image_metrics"] = metrics
    st.session_state["image_report"] = report
    return True, metrics


def render_uploaded_image(raw: bytes, caption: str = "", preview_width: int | None = None) -> None:
    """Show an uploaded image without letting preview failures interrupt analysis."""
    try:
        if preview_width:
            st.image(raw, caption=caption or None, width=preview_width)
        else:
            try:
                st.image(raw, caption=caption or None, use_container_width=True)
            except TypeError:
                st.image(raw, caption=caption or None)
    except Exception:
        st.caption("图片预览暂时不可用，但系统会继续尝试分析。")


def skipped_yolo_result(image_name: str, mode_name: str, reason: str) -> dict[str, object]:
    return {
        "available": False,
        "reason": reason,
        "image": image_name,
        "mode": mode_name,
        "device": "未运行",
        "findings": [],
        "message": "因图片质量或材料类型门控，已跳过YOLO检测。",
    }


def skipped_multiclass_result(image_name: str, reason: str) -> dict[str, object]:
    structured_advice = build_scene_advice("low_quality", confidence=0.0, source="quality_gate", extra_evidence=[reason])
    return {
        "available": False,
        "reason": reason,
        "image": image_name,
        "label_id": "quality_gate_skipped",
        "label": "图片质量/材料类型不足，已跳过图像分类",
        "confidence": 0.0,
        "risk_level": "无法分层",
        "review_priority": "需补充资料",
        "suggestion": structured_advice["summary"],
        "structured_advice": structured_advice,
        "top_predictions": [],
    }


def render_structured_advice_box(structured_advice: dict[str, object] | None, *, expanded: bool = True) -> None:
    structured_advice = structured_advice or {}
    if not structured_advice:
        return
    with st.expander("查看结构化医生复核建议", expanded=expanded):
        st.markdown(f"**场景摘要：** {structured_advice.get('summary', '建议结合医生意见复核。')}")
        advice_cols = st.columns(3)
        with advice_cols[0]:
            st.markdown("**注意事项**")
            for item in list(structured_advice.get("attention", []) or [])[:3]:
                st.markdown(f"- {item}")
        with advice_cols[1]:
            st.markdown("**用药沟通**")
            for item in list(structured_advice.get("medication_discussion", []) or [])[:3]:
                st.markdown(f"- {item}")
        with advice_cols[2]:
            st.markdown("**内镜/手术沟通**")
            for item in list(structured_advice.get("procedure_or_surgery", []) or [])[:3]:
                st.markdown(f"- {item}")
        if structured_advice.get("follow_up"):
            st.markdown("**复查随访**")
            for item in list(structured_advice.get("follow_up", []) or [])[:3]:
                st.markdown(f"- {item}")


def analyze_uploaded_image_safely(raw: bytes, file_name: str, report_text: str | None, model):
    """Analyze an uploaded image and return a user-safe result tuple."""
    try:
        descriptors = extract_image_descriptors(raw)
    except Exception:
        return None, "这张图片暂时无法解析。请换成 JPG/PNG 截图，或把报告结论文字粘贴到输入框后再试。"

    quality = assess_image_quality(descriptors)
    material_gate = assess_image_material(descriptors)
    quality_model_result = classify_image_quality(
        raw,
        file_name,
        descriptors=descriptors,
        material_gate=material_gate,
    )
    if quality_model_result.get("available") and not quality_model_result.get("image_model_allowed", True):
        material_gate = {
            **material_gate,
            "material_type": quality_model_result.get("label", material_gate.get("material_type", "未评估")),
            "analysis_route": quality_model_result.get("analysis_route", material_gate.get("analysis_route", "未评估")),
            "image_model_allowed": False,
            "yolo_allowed": False,
            "needs_crop": True,
            "reasons": list(
                dict.fromkeys(
                    list(quality_model_result.get("evidence", []))
                    + list(material_gate.get("reasons", []))
                )
            ),
            "suggestions": list(
                dict.fromkeys(
                    list(quality_model_result.get("suggestions", []))
                    + list(material_gate.get("suggestions", []))
                )
            ),
        }
    quality["material_gate"] = material_gate
    quality["quality_model"] = quality_model_result
    quality["material_type"] = material_gate["material_type"]
    quality["analysis_route"] = material_gate["analysis_route"]
    if material_gate["needs_crop"]:
        quality["needs_crop"] = True
        quality["warnings"] = list(dict.fromkeys(material_gate["reasons"] + quality.get("warnings", [])))
        quality["suggestions"] = list(dict.fromkeys(material_gate["suggestions"] + quality.get("suggestions", [])))
    text_for_rules = "\n".join(part for part in [file_name, report_text or ""] if part)
    text_assessment = infer_label_from_report_text(text_for_rules)
    pred_label = None
    probas: dict[str, float] = {}
    soft_warnings: list[str] = []
    report_sheet = bool(material_gate.get("report_sheet_like") or is_report_sheet_image(descriptors))
    if report_sheet:
        report_seed = int(hashlib.sha256(raw).hexdigest()[:8], 16)
        descriptors = {**descriptors, "report_sheet_like": 1.0, "report_variant_seed": report_seed}

    if model is not None and not report_sheet and material_gate["image_model_allowed"]:
        try:
            pred_label, probas = predict_image_class(model, load_and_preprocess_image(raw))
        except Exception:
            soft_warnings.append("当前图像模型版本与图片处理流程不完全匹配，已自动改用规则分析。")

    rule = heuristic_image_assessment(descriptors)
    rule_label, rule_reason = suggest_review_label(descriptors, rule["attention_score"])
    if report_sheet and not text_assessment["label"]:
        if not rule_label:
            rule_label = DEFAULT_IMAGE_LABELS[-1]
            rule_reason = "检测到这更像整张胃镜检查报告单/纸质报告截图，且可识别的内镜小图区证据不足。系统已按“报告图待人工判读”处理，建议优先裁剪关键内镜小图，或粘贴诊断文字后再分析。"
        else:
            rule_reason = "检测到整张报告单，同时从其中彩色内镜小图区提取到可用视觉信号：" + rule_reason
        quality["needs_crop"] = True
        quality["quality_level"] = "报告单截图，建议裁剪关键内镜图或粘贴诊断文字"
        quality["warnings"] = [
            "图片包含大量白底纸张、文字或版式信息，系统已尽量只参考其中彩色内镜小图区。"
        ] + quality.get("warnings", [])[:1]
        quality["suggestions"] = [
            "请裁剪报告下方或中间的内镜小图后上传；如果只有报告单，请把“诊断/所见/建议”文字粘贴到输入框。",
            "系统不会把整张报告单强行判成肿瘤、出血或手术指征，最终仍以医生和原始报告为准。",
        ]

    review_label = text_assessment["label"] or pred_label or rule_label
    if report_sheet and not text_assessment["label"] and review_label == DEFAULT_IMAGE_LABELS[-1]:
        interpretation = report_sheet_interpretation(descriptors, file_name)
    else:
        interpretation = interpret_image_prediction(review_label, probas, descriptors)
    clinical_advice = build_image_clinical_advice(review_label, descriptors, interpretation)
    return {
        "descriptors": descriptors,
        "quality": quality,
        "text_assessment": text_assessment,
        "pred_label": pred_label,
        "probas": probas,
        "rule": rule,
        "rule_reason": rule_reason,
        "review_label": review_label,
        "interpretation": interpretation,
        "clinical_advice": clinical_advice,
        "soft_warnings": soft_warnings,
        "report_sheet": report_sheet,
    }, None


@st.cache_data(show_spinner=False)
def get_demo_data(n: int, seed: int) -> pd.DataFrame:
    return make_synthetic_patients(SyntheticConfig(n_patients=n, random_state=seed))


@st.cache_resource(show_spinner=False)
def get_bundle(n: int, seed: int):
    from src.model import train_model

    return train_model(get_demo_data(n, seed), random_state=seed)


@st.cache_resource(show_spinner=False)
def train_model_cached(patient_csv: str, seed: int):
    from src.model import train_model

    table = pd.read_csv(StringIO(patient_csv))
    return train_model(table, random_state=seed)


def patient_library_payload(df: pd.DataFrame) -> str:
    return df.to_csv(index=False)


def build_case_sheet_text(row: pd.Series) -> str:
    """Create a de-identified case-sheet summary for one structured case."""
    grade = int(float(row.get("esophagitis_grade", 0)))
    hernia = float(row.get("hiatal_hernia_cm", 0))
    acid = float(row.get("acid_exposure_time", 0))
    demeester = float(row.get("de_meester_score", 0))
    impedance = float(row.get("mucosal_impedance", 0))
    reflux = int(float(row.get("reflux_episodes", 0)))
    conclusion = "未见明确重度反流证据"
    if grade >= 3 or demeester >= 45 or acid >= 10:
        conclusion = "反流相关异常较明显，建议消化专科复核"
    elif grade >= 1 or demeester >= 20 or acid >= 6:
        conclusion = "提示轻中度反流风险，建议结合症状随访"
    if hernia >= 2:
        conclusion += "；合并裂孔疝因素"
    if impedance <= 1600:
        conclusion += "；黏膜阻抗偏低"
    return (
        f"电子胃镜/GERD评估单：{row.get('patient_id', '')}｜"
        f"年龄{int(float(row.get('age', 0)))}岁，BMI {float(row.get('bmi', 0)):.1f}｜"
        f"DeMeester {demeester:.1f}，酸暴露{acid:.1f}%，反流{reflux}次｜"
        f"食管炎{grade}级，裂孔疝{hernia:.1f}cm，黏膜阻抗{impedance:.0f}Ω｜"
        f"{conclusion}"
    )


def attach_case_sheets(df: pd.DataFrame, source: str = "基础病例", start_index: int = 1) -> pd.DataFrame:
    """Ensure every case has a de-identified case-sheet number and summary."""
    out = df.copy()
    if "patient_id" not in out.columns:
        out.insert(0, "patient_id", [f"XJ-IMPORT-{i + 1:04d}" for i in range(len(out))])
    out["case_sheet_no"] = [f"BLD-{start_index + i:05d}" for i in range(len(out))]
    out["case_source"] = source
    out["case_sheet_summary"] = out.apply(build_case_sheet_text, axis=1)
    return out


def patient_editor(default_row: pd.Series) -> dict[str, object]:
    specs = {
        "age": (18, 90, 1),
        "bmi": (14.0, 45.0, 0.1),
        "heartburn_score": (0.0, 10.0, 0.1),
        "regurgitation_score": (0.0, 10.0, 0.1),
        "chest_pain_score": (0.0, 10.0, 0.1),
        "cough_score": (0.0, 10.0, 0.1),
        "ppi_response": (0.0, 1.0, 0.01),
        "de_meester_score": (0.0, 100.0, 0.1),
        "acid_exposure_time": (0.0, 30.0, 0.1),
        "reflux_episodes": (0, 250, 1),
        "les_pressure": (0.0, 45.0, 0.1),
        "hiatal_hernia_cm": (0.0, 8.0, 0.1),
        "esophagitis_grade": (0, 4, 1),
        "mucosal_break_area": (0.0, 100.0, 0.1),
        "motility_index": (0.0, 1.0, 0.01),
        "bolus_clearance_time": (0.0, 45.0, 0.1),
        "mucosal_impedance": (300, 4500, 1),
        "proximal_reflux_ratio": (0.0, 1.0, 0.01),
        "sleep_reflux_index": (0.0, 1.0, 0.01),
    }
    groups = {
        "基础信息": ["age", "bmi", "ppi_response"],
        "症状量表": ["heartburn_score", "regurgitation_score", "chest_pain_score", "cough_score"],
        "pH-阻抗/测压": ["de_meester_score", "acid_exposure_time", "reflux_episodes", "les_pressure", "motility_index", "bolus_clearance_time"],
        "内镜/结构": ["hiatal_hernia_cm", "esophagitis_grade", "mucosal_break_area", "mucosal_impedance", "proximal_reflux_ratio", "sleep_reflux_index"],
    }
    patient: dict[str, object] = {
        "patient_id": str(default_row.get("patient_id", "")),
        "case_sheet_no": str(default_row.get("case_sheet_no", "")),
    }
    for title, features in groups.items():
        with st.expander(title, expanded=title in {"基础信息", "pH-阻抗/测压"}):
            cols = st.columns(3)
            for idx, feature in enumerate(features):
                lo, hi, step = specs[feature]
                with cols[idx % 3]:
                    value = default_row[feature]
                    if isinstance(lo, int) and isinstance(hi, int) and isinstance(step, int):
                        patient[feature] = float(st.number_input(FEATURE_LABELS[feature], lo, hi, int(value), step, key=f"pe_{feature}"))
                    else:
                        patient[feature] = float(st.number_input(FEATURE_LABELS[feature], float(lo), float(hi), float(value), float(step), key=f"pe_{feature}"))
    return patient


with st.sidebar:
    if APP_ICON.exists():
        st.image(str(APP_ICON), width=88)
    st.markdown("### 新疆消化内镜AI")
    page = st.radio(
        "模块导航",
        ["工作台总览", "三维重建与风险评估", "内镜图像学习与分析", "批量验证与复核闭环", "真实数据接入", "报告中心", "质控与部署"],
        index=2,
        label_visibility="collapsed",
    )
    st.divider()
    random_state = st.number_input("数据批次编号", min_value=1, max_value=9999, value=42)
    st.caption("新手优先点“内镜图像学习与分析”：上传报告单或图片，生成医生复核报告。")
    st.caption("面向新疆地州医院、县域医共体和兵团医疗机构的AI辅助复核系统，不替代医生诊断。")


if (
    "patient_library_df" not in st.session_state
    or st.session_state.get("patient_library_seed") != int(random_state)
):
    base_df = get_demo_data(BASE_PATIENT_COUNT, int(random_state))
    st.session_state["patient_library_df"] = attach_case_sheets(base_df, "基础病例库", 1)
    st.session_state["patient_library_seed"] = int(random_state)
    st.session_state["imported_upload_hashes"] = set()

df = st.session_state["patient_library_df"]
st.session_state.setdefault("imported_upload_hashes", set())
st.session_state.setdefault("imported_report_hashes", set())
df_payload = patient_library_payload(df)


def current_bundle():
    return train_model_cached(df_payload, int(random_state))


st.sidebar.metric("已导入病例", f"{len(df):,}")
st.sidebar.caption("内置基础病例 128 条；导入 CSV 后病例库会累计增加。")

st.markdown(
    f"""
<div class="hero">
  <h1>{APP_TITLE}</h1>
  <p>面向新疆“人工智能+医疗健康”应用场景，集成中国人群结构化病例分析、食管三维重建、胃镜报告图解析、学习库训练和报告导出。</p>
</div>
""",
    unsafe_allow_html=True,
)


if page == "工作台总览":
    import plotly.express as px

    bundle = current_bundle()
    positive_rate = float(df[TARGET_COLUMN].mean())
    st.markdown(
        """
<div class="quick-grid">
  <div class="quick-card">
    <h3>第一次使用：先点“内镜图像学习与分析”</h3>
    <p>上传报告单照片/PDF或内镜图片，点击开始检测，页面会直接生成完整格式的AI辅助复核报告。</p>
  </div>
  <div class="quick-card">
    <h3>有一批测试图片：点“批量验证与复核闭环”</h3>
    <p>选择测试文件夹，一键生成检出率、未检出样本和质控报告，适合比赛展示。</p>
  </div>
  <div class="quick-card">
    <h3>有CSV病例数据：点“真实数据接入”</h3>
    <p>导入脱敏结构化病例，系统会做风险预测并累计到病例库。</p>
  </div>
</div>
<div class="plain-help">
  最简单用法：如果你拿到的是胃镜报告单，先上传到“报告OCR识别与结构化建议”；如果你拿到的是内镜图片，直接上传到“上传图片，生成分析和建议”。结果看页面里的“本次AI医生复核报告”。
</div>
""",
        unsafe_allow_html=True,
    )
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("当前病例库", f"{len(df):,}")
    c2.metric("阳性占比", f"{positive_rate:.1%}")
    c3.metric("ROC-AUC", f"{bundle.metrics['roc_auc']:.3f}")
    c4.metric("Accuracy", f"{bundle.metrics['accuracy']:.3f}")

    left, right = st.columns([1, 1.15])
    with left:
        st.markdown('<div class="panel">', unsafe_allow_html=True)
        section("模型重要特征", "用于解释当前病例库模型依赖的主要结构化指标；基础病例为脱敏模拟数据，可继续导入真实脱敏数据")
        imp = bundle.feature_importance.head(12).sort_values("importance")
        fig = px.bar(imp, x="importance", y="feature", orientation="h", color="importance", color_continuous_scale="Teal")
        fig.update_layout(template="plotly_dark", paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)", height=430)
        st.plotly_chart(fig, use_container_width=True)
        st.markdown("</div>", unsafe_allow_html=True)
    with right:
        st.markdown('<div class="panel">', unsafe_allow_html=True)
        section("优先复核病例", "按DeMeester评分和酸暴露时间筛选，适配新疆基层消化专科复核流程")
        review_cols = ["patient_id", "case_sheet_no", "case_source", "de_meester_score", "acid_exposure_time", "reflux_episodes", "les_pressure", "hiatal_hernia_cm"]
        st.dataframe(df.sort_values(["de_meester_score", "acid_exposure_time"], ascending=False)[review_cols].head(20), use_container_width=True, hide_index=True)
        st.markdown("</div>", unsafe_allow_html=True)

elif page == "三维重建与风险评估":
    from src.model import predict_patient
    from src.reconstruction import make_3d_figure, reconstruction_summary

    bundle = current_bundle()
    left, right = st.columns([1.05, 1.2])
    with left:
        st.markdown('<div class="panel">', unsafe_allow_html=True)
        section("病例输入", "从已导入病例库选择病例，或直接调整检查参数")
        selected_id = st.selectbox("病例编号", df["patient_id"].tolist(), index=0)
        default_row = df.loc[df["patient_id"] == selected_id].iloc[0]
        st.caption(f"对应病历单：{default_row.get('case_sheet_no', '未生成')}")
        st.info(str(default_row.get("case_sheet_summary", "暂无病历单摘要。")))
        patient = patient_editor(default_row)
        st.markdown("</div>", unsafe_allow_html=True)
    with right:
        pred = predict_patient(bundle, patient)
        prob = float(pred["probability"])
        recon = reconstruction_summary(patient)
        st.markdown('<div class="panel">', unsafe_allow_html=True)
        section("风险输出", "概率、分层、三维重建摘要和复核信号")
        c1, c2, c3 = st.columns(3)
        c1.metric("GERD风险概率", f"{prob:.1%}")
        c2.metric("风险分层", clean_risk_level(prob))
        c3.metric("模型置信度", clean_confidence(prob))
        c4, c5, c6 = st.columns(3)
        c4.metric("远端最大半径", f"{recon['max_distal_radius_cm']} cm")
        c5.metric("远端信号峰值", recon["distal_inflammation_peak"])
        c6.metric("蠕动指数", recon["motility_mean"])
        st.markdown('<div class="flag-list">' + "<br>".join(f"- {x}" for x in clinical_flags(patient)) + "</div>", unsafe_allow_html=True)
        st.markdown("</div>", unsafe_allow_html=True)

    st.markdown('<div class="panel">', unsafe_allow_html=True)
    section("食管三维重建视图")
    st.plotly_chart(make_3d_figure(patient), use_container_width=True)
    st.markdown("</div>", unsafe_allow_html=True)

elif page == "内镜图像学习与分析":
    if "image_dataset" not in st.session_state:
        st.session_state["image_dataset"] = load_image_dataset(IMAGE_DATASET_PATH)
    if "image_model" not in st.session_state:
        st.session_state["image_model"] = None
        st.session_state["image_metrics"] = {}
        st.session_state["image_report"] = {}
        st.session_state["image_model_loaded"] = False

    dataset: ImageDataset = st.session_state["image_dataset"]
    model = st.session_state["image_model"]
    st.caption(
        f"当前学习库 {len(dataset.labels)} 张，标签 {len(set(dataset.labels))} 类；"
        f"图像模型：{'已训练' if model is not None else ('未训练' if st.session_state.get('image_model_loaded') else '按需加载')}。"
        "普通使用不用管这些数字，直接按下面步骤上传即可。"
    )

    st.markdown(
        """
<div class="workflow-strip">
  <div class="workflow-step"><span class="step-badge">1</span>先判断材料类型</div>
  <div class="workflow-step"><span class="step-badge">2</span>上传或粘贴文字</div>
  <div class="workflow-step"><span class="step-badge">3</span>直接阅读医生复核报告</div>
</div>
""",
        unsafe_allow_html=True,
    )
    st.markdown('<div class="mode-card">', unsafe_allow_html=True)
    material_type = st.radio(
        "先选一个：你现在手里是什么？",
        ["胃镜报告单照片/PDF", "单张内镜图片", "只有报告文字"],
        horizontal=True,
        index=0,
        help="选择后看下面提示。这个选择只是帮助你理解流程，不会限制功能。",
    )
    if material_type == "胃镜报告单照片/PDF":
        st.info("推荐流程：先在下面“第一步：报告单OCR识别”上传报告单；如果OCR不完整，手动改原文；再下载OCR结构化建议报告。")
    elif material_type == "单张内镜图片":
        st.info("推荐流程：直接到“第二步：内镜图片检测”上传图片，点击开始检测。系统会显示带框结果和完整格式的AI辅助复核报告。")
    else:
        st.info("推荐流程：把文字粘贴到“第一步”的原文框，点击“重新分析OCR原文”，不用上传文件也能生成结构化建议。")
    st.markdown("</div>", unsafe_allow_html=True)

    main = st.container()
    with st.expander("高级功能：学习库、批量导入、模型训练（普通用户平时不用点）", expanded=False):
        st.markdown('<div class="panel">', unsafe_allow_html=True)
        section("学习进度", "系统会自动跳过重复图片")
        st.info("平时只需要用右侧的一键学习。这里保留批量导入和明细，方便集中整理样本。")
        if dataset.labels:
            st.dataframe(pd.DataFrame([{"标签": k, "数量": v} for k, v in dataset.label_counts().items()]), use_container_width=True, hide_index=True)
            with st.expander("查看学习样本明细"):
                st.dataframe(pd.DataFrame(dataset.records()), use_container_width=True, hide_index=True)
            with st.expander("高级：纠正误标样本"):
                records = dataset.records()
                options = [
                    f"{row['序号']}. {row['文件名']} | {row['标签']} | {row['样本指纹']}"
                    for row in records
                ]
                selected_sample = st.selectbox("选择要删除的样本", options, key="delete_learning_sample")
                st.caption("删除后系统会自动保存学习库；如果剩余样本仍满足至少两个标签，会自动重新训练模型。")
                if st.button("删除这个误标样本", type="secondary"):
                    selected_index = options.index(selected_sample)
                    removed = dataset.remove_at(selected_index)
                    save_image_dataset(dataset, IMAGE_DATASET_PATH)
                    st.warning(f"已删除样本：{removed['name']}（{removed['label']}）。")
                    trained, metrics = auto_train_image_model_if_ready(dataset, random_state)
                    if trained:
                        st.info(f"已根据剩余样本重新训练模型：样本 {metrics['n_samples']}，类别 {metrics['n_classes']}。")
                    else:
                        if IMAGE_MODEL_PATH.exists():
                            IMAGE_MODEL_PATH.unlink()
                        st.session_state["image_model"] = None
                        st.session_state["image_metrics"] = {}
                        st.session_state["image_report"] = {}
                        st.info("剩余标签不足两个，已保留学习库，暂不训练图像模型。")
        else:
            st.caption("还没有学习样本。可以先导入内置参考图，或在右侧上传图片后保存为学习样本。")

        with st.expander("高级：批量导入参考图/学习样本"):
            st.markdown("内置参考图能让系统先有一个基础学习库；你也可以一次上传多张已确认标签的图。")
            ref_available = [(p, label, note) for p, label, note in REFERENCE_IMAGE_SAMPLES if p.exists()]
            if ref_available:
                st.dataframe(pd.DataFrame([{"文件": p.name, "建议标签": label, "依据": note} for p, label, note in ref_available]), use_container_width=True, hide_index=True)
                if st.button("导入内置参考图"):
                    added = 0
                    for path, label, _ in ref_available:
                        raw = path.read_bytes()
                        item_added, _ = add_image_bytes_to_dataset(dataset, raw, label, path.name)
                        if item_added:
                            added += 1
                    save_image_dataset(dataset, IMAGE_DATASET_PATH)
                    st.success(f"新增 {added} 张，跳过 {len(ref_available) - added} 张重复图。")
                    trained, metrics = auto_train_image_model_if_ready(dataset, random_state)
                    if trained:
                        st.info(f"学习库已自动训练并保存模型：样本 {metrics['n_samples']}，类别 {metrics['n_classes']}。")

            files = st.file_uploader("批量添加学习样本", type=["png", "jpg", "jpeg"], accept_multiple_files=True)
            pending = []
            default_batch_label_index = len(DEFAULT_IMAGE_LABELS) - 1
            for idx, file in enumerate(files or []):
                raw = file.getvalue()
                try:
                    desc = extract_image_descriptors(raw)
                except Exception:
                    st.warning(f"{file.name} 暂时无法解析，已跳过这张图片。")
                    continue
                col_img, col_meta = st.columns([0.9, 1.1])
                with col_img:
                    render_uploaded_image(raw, preview_width=180)
                with col_meta:
                    label = st.selectbox(f"标签 - {file.name}", DEFAULT_IMAGE_LABELS, index=default_batch_label_index, key=f"label_{idx}_{file.name}")
                    st.caption(f"红色 {desc['redness_ratio']:.1%} · 白斑/覆苔 {desc['white_patch_ratio']:.1%} · 暗腔 {desc['dark_lumen_ratio']:.1%}")
                pending.append((file.name, raw, label))
            if pending and st.button("保存批量样本"):
                added = skipped = 0
                for name, raw, label in pending:
                    item_added, _ = add_image_bytes_to_dataset(dataset, raw, label, name)
                    if item_added:
                        added += 1
                    else:
                        skipped += 1
                save_image_dataset(dataset, IMAGE_DATASET_PATH)
                st.success(f"保存 {added} 张，跳过 {skipped} 张重复图片。")
                trained, metrics = auto_train_image_model_if_ready(dataset, random_state)
                if trained:
                    st.info(f"训练完成：已基于医生确认样本更新本地图像模型，样本 {metrics['n_samples']}，类别 {metrics['n_classes']}。")

        with st.expander("高级：手动训练模型"):
            if len(set(dataset.labels)) >= 2:
                if st.button("训练并保存图像模型"):
                    trained, metrics = auto_train_image_model_if_ready(dataset, random_state)
                    if trained:
                        st.success("图像模型训练完成并已保存。")
            else:
                st.info("当前标签不足两个，仍可做规则解析和报告生成。")
            if st.session_state.get("image_metrics"):
                metrics = st.session_state["image_metrics"]
                st.caption(f"训练准确率 {metrics.get('train_accuracy', 0):.1%} · 评估准确率 {metrics.get('test_accuracy', 0):.1%} · 样本数 {metrics.get('n_samples', 0)}")
        st.markdown("</div>", unsafe_allow_html=True)

    with main:
        st.markdown('<div class="panel">', unsafe_allow_html=True)
        section("第一步：报告单OCR识别（有报告单时先用这里）", "适合上传胃镜报告照片/PDF，或直接粘贴“检查所见、诊断意见、建议”文字")
        st.markdown(
            '<div class="plain-help">看不懂怎么用？如果你上传的是整张检查报告单，就先点这里识别文字；识别不准时，直接在原文框里改，系统会重新按疾病场景给建议。</div>',
            unsafe_allow_html=True,
        )
        ocr_file = st.file_uploader("上传报告单图片或PDF", type=["png", "jpg", "jpeg", "pdf"], key="ocr_report_upload")
        if "ocr_text_editor" not in st.session_state:
            st.session_state["ocr_text_editor"] = ""
        if ocr_file:
            ocr_raw = ocr_file.getvalue()
            ocr_file_key = hashlib.sha256(ocr_raw).hexdigest()
            if st.session_state.get("ocr_file_key") != ocr_file_key:
                st.session_state["ocr_file_key"] = ocr_file_key
                st.session_state["ocr_status"] = {"available": False, "text": "", "warnings": ["已选择新文件，点击“开始OCR识别”。"], "notice": OCR_NOTICE}
                st.session_state["ocr_analysis"] = None
            c_ocr1, c_ocr2 = st.columns([0.32, 0.68])
            with c_ocr1:
                if st.button("开始识别报告文字", type="primary", use_container_width=True):
                    with st.spinner("正在使用PaddleOCR识别报告文字..."):
                        result = ocr_report_file(ocr_raw, ocr_file.name)
                    st.session_state["ocr_status"] = result
                    st.session_state["ocr_text_editor"] = result.get("text", "")
                    st.session_state["ocr_analysis"] = safe_analyze_report_text(result.get("text", ""))
            with c_ocr2:
                st.caption("识别结果会自动填到下方原文框；如果识别错字，直接修改后点“重新分析”。")
        else:
            st.caption("没有文件也没关系，可以直接在下方粘贴报告文字。")

        ocr_status = _as_dict(st.session_state.get("ocr_status"))
        for warning in _as_list(ocr_status.get("warnings"))[:3]:
            st.info(warning)
        edited_ocr_text = st.text_area(
            "报告文字区：OCR原文 / 手动粘贴报告文字",
            key="ocr_text_editor",
            height=170,
            placeholder="可粘贴：检查所见、诊断意见、建议、病理/活检等报告文字。",
        )
        analyze_col, notice_col = st.columns([0.32, 0.68])
        with analyze_col:
            if st.button("根据上方文字重新分析", type="secondary", use_container_width=True):
                st.session_state["ocr_analysis"] = safe_analyze_report_text(edited_ocr_text)
        with notice_col:
            st.caption(OCR_NOTICE)

        ocr_analysis = _as_dict(st.session_state.get("ocr_analysis"))
        if ocr_analysis:
            scene = _as_dict(ocr_analysis.get("scene"))
            advice_sections = _as_dict(ocr_analysis.get("advice_sections"))
            fields = _as_dict(ocr_analysis.get("fields"))
            matches = [item for item in _as_list(ocr_analysis.get("matches")) if isinstance(item, dict)]
            risk_level = ocr_analysis.get("risk_level", "无法分层")
            notice = ocr_analysis.get("notice", OCR_NOTICE)
            r1, r2, r3, r4 = st.columns(4)
            r1.metric("OCR规则风险", risk_level)
            r2.metric("主要场景", scene.get("name", "未识别"))
            r3.metric("判断可信度", scene.get("confidence", "低"))
            r4.metric("命中规则", len(matches))
            if risk_level == "无法分层":
                st.warning("OCR未获得足够有效文字。请裁剪报告文字区，或直接粘贴“检查所见、诊断意见、建议”后重新分析。")
            else:
                st.markdown(
                    f'<div class="result-note">判断依据：{scene.get("why", "按报告文字和规则进行辅助分层。")}</div>',
                    unsafe_allow_html=True,
                )
            st.markdown("**结构化字段**")
            st.dataframe(
                pd.DataFrame([{"字段": key, "内容": value or "未提取"} for key, value in fields.items()]),
                use_container_width=True,
                hide_index=True,
            )
            if matches:
                st.markdown("**命中规则**")
                st.dataframe(
                    pd.DataFrame(
                        [
                            {
                                "规则": item.get("name", ""),
                                "风险等级": item.get("risk_level", "常规复核"),
                                "命中关键词": "、".join(str(term) for term in _as_list(item.get("matched_keywords"))),
                            }
                            for item in matches
                        ]
                    ),
                    use_container_width=True,
                    hide_index=True,
                )
            else:
                st.info("未命中明确高风险关键词，系统会根据结构化字段走疾病场景或常规复核路径。")
            st.markdown("**判断证据**")
            for item in _as_list(advice_sections.get("evidence")):
                st.markdown(f"- {item}")
            advice_tabs = st.tabs(["注意什么", "用药沟通", "内镜/手术", "复查随访"])
            with advice_tabs[0]:
                for item in _as_list(advice_sections.get("attention")):
                    st.markdown(f"- {item}")
            with advice_tabs[1]:
                for item in _as_list(advice_sections.get("medication")):
                    st.markdown(f"- {item}")
            with advice_tabs[2]:
                for item in _as_list(advice_sections.get("procedure")):
                    st.markdown(f"- {item}")
            with advice_tabs[3]:
                for item in _as_list(advice_sections.get("followup")):
                    st.markdown(f"- {item}")
            st.download_button(
                "下载OCR结构化建议报告",
                safe_report_text(ocr_analysis.get("structured_report")).encode("utf-8-sig"),
                file_name="ocr_structured_advice_report.md",
                mime="text/markdown",
                type="primary",
            )
            st.warning(notice)
        st.markdown("</div>", unsafe_allow_html=True)

        st.markdown('<div class="panel analysis-panel">', unsafe_allow_html=True)
        section("第二步：V24三模型内镜图片分析并生成医生复核报告", "适合上传清晰内镜图片、息肉图片或报告单里的关键小图；检测后报告会直接显示在页面上")
        st.markdown(
            '<div class="plain-help">最简单做法：上传图片 -> 点击“开始分析” -> 直接看带框图、分析等级和医生复核建议。如果你有诊断文字，也粘贴到下面，报告会更具体。</div>',
            unsafe_allow_html=True,
        )
        analysis_file = st.file_uploader("上传内镜图片或报告单截图", type=["png", "jpg", "jpeg"], key="analysis_image")
        report_text = st.text_area(
            "可选但推荐：粘贴报告结论/诊断文字",
            placeholder="例如：反流性食管炎 LA-D；食管下段溃疡；Barrett食管；建议活检……",
            height=90,
        )
        yolo_mode = "V24三模型融合"
        v24_ready = v24_detector_readiness()
        if v24_ready.get("available"):
            st.caption("当前检测引擎：V24三模型融合（主模型 + 息肉专用副模型 + 残渣/遮挡副模型），模型只会加载一次。")
        else:
            st.warning("V24三模型融合暂不可用：" + str(v24_ready.get("reason", "请检查模型文件和依赖组件。")))
        with st.expander("查看V24模型文件路径", expanded=False):
            for model_name, path in v24_model_paths().items():
                st.markdown(f"- {model_name}：`{path}`")
        st.caption(f"多病种分类模型路径：{multiclass_model_path()}")
        if analysis_file:
            raw = analysis_file.getvalue()
            image_hash = hashlib.sha256(raw).hexdigest()
            text_hash = hashlib.sha256((report_text or "").encode("utf-8")).hexdigest()
            analysis_cache_key = f"{image_hash}:{text_hash}:v24"
            render_uploaded_image(raw, caption=analysis_file.name)
            action_start, action_hint = st.columns([0.42, 0.58])
            with action_start:
                if st.button("开始分析", type="primary", use_container_width=True):
                    st.session_state["active_image_analysis_key"] = analysis_cache_key
            with action_hint:
                st.caption("点击后才会运行V24融合模型；完整报告会直接显示在页面下方。")
            if st.session_state.get("active_image_analysis_key") != analysis_cache_key:
                st.info("图片已就绪。点击“开始分析”后，系统会运行V24三模型融合检测并生成完整医生复核报告。")
                st.markdown("</div>", unsafe_allow_html=True)
                st.stop()
            if not st.session_state.get("image_model_loaded"):
                model, metrics, report = load_image_model(IMAGE_MODEL_PATH)
                st.session_state["image_model"] = model
                st.session_state["image_metrics"] = metrics
                st.session_state["image_report"] = report
                st.session_state["image_model_loaded"] = True
            model = st.session_state["image_model"]
            analysis, analysis_error = analyze_uploaded_image_safely(
                raw,
                analysis_file.name,
                report_text,
                model,
            )
            if analysis_error:
                st.caption(analysis_error)
                descriptors = {
                    "redness_ratio": 0.0,
                    "white_patch_ratio": 0.0,
                    "dark_lumen_ratio": 0.0,
                    "yellow_bile_ratio": 0.0,
                    "texture_score": 0.0,
                    "brightness": 0.0,
                    "contrast": 0.0,
                }
                quality = {
                    "quality_level": "无法解析",
                    "warnings": ["图片文件可能损坏、格式不兼容或不是标准 JPG/PNG。"],
                    "suggestions": ["请重新截图或另存为 JPG/PNG 后再上传；也可以先粘贴报告诊断文字。"],
                    "needs_crop": True,
                    "material_type": "无法解析",
                    "analysis_route": "补充资料",
                    "material_gate": {
                        "material_type": "无法解析",
                        "analysis_route": "补充资料",
                        "image_model_allowed": False,
                        "yolo_allowed": False,
                        "needs_crop": True,
                        "reasons": ["图片无法解析，不能进入图像模型。"],
                        "suggestions": ["请重新截图或另存为 JPG/PNG 后再上传。"],
                    },
                }
                text_assessment = infer_label_from_report_text(report_text)
                pred_label = None
                probas: dict[str, float] = {}
                rule = heuristic_image_assessment(descriptors)
                rule_reason = "图片暂时无法解析，已保守转为人工复核提示。"
                review_label = text_assessment["label"] or DEFAULT_IMAGE_LABELS[-1]
                interpretation = interpret_image_prediction(review_label, probas, descriptors)
                clinical_advice = build_image_clinical_advice(review_label, descriptors, interpretation)
            else:
                descriptors = analysis["descriptors"]
                quality = analysis["quality"]
                text_assessment = analysis["text_assessment"]
                pred_label = analysis["pred_label"]
                probas = analysis["probas"]
                rule = analysis["rule"]
                rule_reason = analysis["rule_reason"]
                review_label = analysis["review_label"]
                interpretation = analysis["interpretation"]
                clinical_advice = analysis["clinical_advice"]
                for message in analysis["soft_warnings"]:
                    st.info(message)
            material_gate = quality.get("material_gate", {})
            image_model_allowed = bool(material_gate.get("image_model_allowed", not quality.get("needs_crop")))
            gate_reason = "；".join(str(item) for item in material_gate.get("reasons", [])[:2]) or "图片质量或材料类型不足。"
            if not image_model_allowed:
                yolo_detection = skipped_yolo_result(analysis_file.name, yolo_mode, "质量门控已跳过：" + gate_reason)
                multiclass_result = skipped_multiclass_result(analysis_file.name, "质量门控已跳过：" + gate_reason)
            else:
                yolo_cache_key = f"{image_hash}:v24"
                if st.session_state.get("last_yolo_detection_key") != yolo_cache_key:
                    with st.spinner("正在进行V24三模型融合分析，模型首次加载会稍慢..."):
                        st.session_state["last_yolo_detection"] = detect_v24_ensemble(
                            raw,
                            analysis_file.name,
                        )
                    st.session_state["last_yolo_detection_key"] = yolo_cache_key
                yolo_detection = st.session_state.get("last_yolo_detection", {})
                multiclass_cache_key = image_hash
                if st.session_state.get("last_multiclass_key") != multiclass_cache_key:
                    st.session_state["last_multiclass_result"] = classify_endoscopy_image(raw, analysis_file.name)
                    st.session_state["last_multiclass_key"] = multiclass_cache_key
                multiclass_result = st.session_state.get("last_multiclass_result", {})
            structured_text_analysis = safe_analyze_report_text(report_text) if (report_text or "").strip() else None
            fusion_result = fuse_analysis_signals(
                structured_text_analysis=structured_text_analysis,
                multiclass_result=multiclass_result,
                yolo_detection=yolo_detection,
                quality=quality,
                text_assessment=text_assessment,
            )

            st.markdown("**综合复核结论**")
            fc1, fc2, fc3, fc4 = st.columns(4)
            fc1.metric("综合场景", fusion_result.get("final_scene", "未生成"))
            fc2.metric("风险等级", fusion_result.get("risk_level", "常规复核"))
            fc3.metric("复核优先级", fusion_result.get("review_priority", "常规复核"))
            fc4.metric("主要依据", fusion_result.get("primary_basis", "未说明"))
            st.caption("图文一致性：" + str(fusion_result.get("concordance_status", "未评估")))
            if fusion_result.get("conflicts"):
                st.warning("；".join(fusion_result["conflicts"]))
            if fusion_result.get("limitations"):
                st.info("限制提示：" + "；".join(fusion_result["limitations"][:2]))
            with st.expander("查看综合结论依据"):
                source_status = fusion_result.get("source_status", {})
                if isinstance(source_status, dict) and source_status:
                    st.markdown("**来源状态**")
                    st.dataframe(
                        pd.DataFrame([{"信号来源": key, "状态": value} for key, value in source_status.items()]),
                        use_container_width=True,
                        hide_index=True,
                    )
                for item in fusion_result.get("evidence", []):
                    st.markdown(f"- {item}")
                if fusion_result.get("recommendations"):
                    st.markdown("**下一步建议**")
                    for item in fusion_result["recommendations"]:
                        st.markdown(f"- {item}")
            st.markdown("**材料类型与质量门控**")
            material_gate = quality.get("material_gate", {})
            g1, g2, g3 = st.columns(3)
            g1.metric("材料类型", material_gate.get("material_type", quality.get("material_type", "未评估")))
            g2.metric("推荐流程", material_gate.get("analysis_route", quality.get("analysis_route", "未评估")))
            g3.metric("图像模型", "允许运行" if material_gate.get("image_model_allowed", True) else "已跳过")
            if not material_gate.get("image_model_allowed", True):
                st.warning("已先拦截图像模型：" + "；".join(material_gate.get("reasons", [])[:2]))
            else:
                st.caption("门控提示：" + "；".join(material_gate.get("reasons", [])[:2]))
            quality_model_result = quality.get("quality_model", {})
            if isinstance(quality_model_result, dict) and quality_model_result:
                st.caption(
                    "图片质量模型："
                    + str(quality_model_result.get("label", "未识别"))
                    + "｜"
                    + ("启发式兜底" if quality_model_result.get("used_fallback") else "模型推理")
                    + f"｜可信度 {float(quality_model_result.get('confidence', 0.0)) * 100:.1f}%"
                )
            st.markdown("**图像疾病分类结果**")
            if multiclass_result.get("available"):
                mc1, mc2, mc3, mc4 = st.columns(4)
                mc1.metric("疾病场景", multiclass_result.get("label", "未识别"))
                mc2.metric("风险等级", multiclass_result.get("risk_level", "常规复核"))
                mc3.metric("可信度", f"{float(multiclass_result.get('confidence', 0.0)) * 100:.1f}%")
                mc4.metric("复核优先级", multiclass_result.get("review_priority", "常规复核"))
                st.caption(multiclass_result.get("suggestion", "建议结合医生意见复核。"))
                render_structured_advice_box(multiclass_result.get("structured_advice"), expanded=True)
                if multiclass_result.get("is_pilot_model"):
                    st.warning(
                        "当前多病种分类模型为试验版，只覆盖："
                        + "、".join(multiclass_result.get("trained_labels", []))
                        + "。未训练类别不能据此排除，仍需结合OCR报告和医生复核。"
                    )
                if multiclass_result.get("top_predictions"):
                    with st.expander("查看多病种分类Top预测"):
                        st.dataframe(
                            pd.DataFrame(
                                [
                                    {
                                        "类别": item.get("label", ""),
                                        "可信度": f"{float(item.get('confidence', 0.0)) * 100:.1f}%",
                                    }
                                    for item in multiclass_result["top_predictions"]
                                ]
                            ),
                            use_container_width=True,
                            hide_index=True,
                        )
            else:
                skipped_by_quality = multiclass_result.get("label_id") == "quality_gate_skipped"
                if skipped_by_quality:
                    st.warning(
                        "图像病种分类已被质量/材料门控跳过。当前不建议硬判疾病轻重；请优先使用OCR报告文字或上传清晰内镜图。"
                        f"原因：{multiclass_result.get('reason', '质量门控已跳过')}"
                    )
                else:
                    st.info(
                        "多病种图像分类模型待训练。当前仍可使用V24三模型融合检测、OCR报告解析和规则建议。"
                        f"原因：{multiclass_result.get('reason', '未找到 models/endoscopy_multiclass.pt')}"
                    )
                render_structured_advice_box(multiclass_result.get("structured_advice"), expanded=True)
            st.markdown("**V24三模型融合检测**")
            if yolo_detection.get("available"):
                findings = yolo_detection.get("findings", [])
                if yolo_detection.get("result_image"):
                    st.image(yolo_detection["result_image"], caption="V24带框融合检测结果", use_container_width=True)
                yc1, yc2, yc3, yc4 = st.columns(4)
                yc1.metric("分析引擎", yolo_detection.get("engine", "V24三模型融合"))
                yc2.metric("分析等级", yolo_detection.get("status_label", "未生成"))
                yc3.metric("复核优先级", yolo_detection.get("analysis_level", "常规复核"))
                yc4.metric("运行设备", yolo_detection.get("device", "cpu"))
                st.caption(yolo_detection.get("summary", "AI结果仅供医生复核参考。"))
                if yolo_detection.get("advice"):
                    st.markdown("**V24医生复核建议**")
                    for item in yolo_detection.get("advice", [])[:4]:
                        st.markdown(f"- {item}")
                if findings:
                    st.dataframe(
                        pd.DataFrame(
                            [
                                {
                                    "标签": item.get("label", "疑似息肉"),
                                    "可信度": f"{float(item.get('confidence', 0.0)) * 100:.1f}%",
                                    "复核等级": item.get("risk_level", "待复核"),
                                    "模型依据": "、".join(str(x) for x in item.get("evidence_models", [])),
                                    "提示原因": item.get("reason", ""),
                                    "干扰过滤": "、".join(str(x) for x in item.get("fp_filter_reasons", [])),
                                    "位置box": item.get("box", []),
                                }
                                for item in findings
                            ]
                        ),
                        use_container_width=True,
                        hide_index=True,
                    )
                else:
                    st.info(yolo_detection.get("message", "未发现明显疑似息肉或残渣/遮挡区域，建议结合医生复核。"))
                with st.expander("V24输出文件"):
                    st.markdown(f"- 带框结果图：`{yolo_detection.get('result_image', '')}`")
                    st.markdown(f"- JSON检测结果：`{yolo_detection.get('json', '')}`")
                    st.markdown(f"- CSV汇总：`{yolo_detection.get('csv', '')}`")
                    st.markdown(f"- HTML报告：`{yolo_detection.get('html', '')}`")
                    st.markdown(f"- Markdown检测报告：`{yolo_detection.get('report', '')}`")
            else:
                st.info(
                    "V24三模型融合检测暂不可用，当前继续使用规则分析和报告文字解析。"
                    f"原因：{yolo_detection.get('reason', '未返回具体原因')}"
                )
            if quality["needs_crop"]:
                if analysis_error or (analysis and analysis.get("report_sheet")):
                    st.caption("图片质量提示：" + "；".join(quality["warnings"][:2]))
                else:
                    st.info("图片质量提示：" + "；".join(quality["warnings"][:2]))
            else:
                st.caption("图片质量：" + quality["quality_level"])
            if analysis_error or (analysis and analysis.get("report_sheet")):
                st.caption(clinical_advice["urgency"])
            else:
                st.warning(clinical_advice["urgency"])
            st.markdown(
                '<div class="result-note">已生成本次AI辅助分析报告。下方会直接显示完整医生复核报告，并提供下载按钮。</div>',
                unsafe_allow_html=True,
            )
            k1, k2, k3 = st.columns(3)
            display_label = review_label or "待人工判读"
            if interpretation.get("clinical_values") and review_label == DEFAULT_IMAGE_LABELS[-1]:
                display_label = str(interpretation["clinical_values"].get("综合分层", display_label))
            k1.metric("优先级", interpretation["review_priority"])
            k2.metric("关注分", f"{interpretation['combined_score']:.1f}/100")
            k3.metric("复核倾向", display_label)
            if interpretation.get("clinical_values"):
                st.markdown("**AI辅助数值**")
                st.dataframe(
                    pd.DataFrame(
                        [{"项目": key, "结果": value} for key, value in interpretation["clinical_values"].items()]
                    ),
                    use_container_width=True,
                    hide_index=True,
                )
            if text_assessment["label"]:
                st.caption("复核倾向来自报告文字：" + text_assessment["reason"])
            elif pred_label:
                st.caption("复核倾向来自已训练图像模型。")
            else:
                st.caption(rule_reason)

            st.markdown("**主要发现**")
            for item in interpretation["findings"][:3]:
                st.markdown(f"- {item}")

            advice_tabs = st.tabs(["注意什么", "吃药沟通", "要不要手术/内镜", "危险信号"])
            with advice_tabs[0]:
                for item in clinical_advice["attention"]:
                    st.markdown(f"- {item}")
                st.markdown("**饮食生活**")
                for item in clinical_advice["diet_lifestyle"]:
                    st.markdown(f"- {item}")
            with advice_tabs[1]:
                for item in clinical_advice["medication_discussion"]:
                    st.markdown(f"- {item}")
            with advice_tabs[2]:
                for item in clinical_advice["procedure_or_surgery"]:
                    st.markdown(f"- {item}")
            with advice_tabs[3]:
                for item in clinical_advice["red_flags"]:
                    st.markdown(f"- {item}")
            st.caption(clinical_advice["disclaimer"])

            with st.expander("查看详细图像指标和模型概率"):
                st.markdown("**报告文字解析**")
                st.markdown(f"- {text_assessment['reason']}")
                if text_assessment["matched_terms"]:
                    st.markdown("- 命中关键词：" + "、".join(text_assessment["matched_terms"]))
                st.markdown("**图片质量建议**")
                for item in quality["suggestions"]:
                    st.markdown(f"- {item}")
                st.dataframe(
                    pd.DataFrame(
                        [
                            {"指标": "红色炎症/充血比例", "数值": f"{descriptors['redness_ratio']:.1%}"},
                            {"指标": "白斑/覆苔/高亮区域", "数值": f"{descriptors['white_patch_ratio']:.1%}"},
                            {"指标": "暗腔/遮挡区域", "数值": f"{descriptors['dark_lumen_ratio']:.1%}"},
                            {"指标": "黄染/胆汁样区域", "数值": f"{descriptors['yellow_bile_ratio']:.1%}"},
                            {"指标": "纹理粗糙度", "数值": f"{descriptors['texture_score']:.4f}"},
                        ]
                    ),
                    use_container_width=True,
                    hide_index=True,
                )
                if probas:
                    st.json(probas)

            try:
                report = build_image_analysis_report(
                    analysis_file.name,
                    descriptors,
                    rule,
                    interpretation,
                    clinical_advice,
                    predicted_label=review_label,
                    probabilities=probas,
                    quality=quality,
                    text_assessment=text_assessment,
                    yolo_detection=yolo_detection,
                    structured_text_analysis=structured_text_analysis,
                    multiclass_result=multiclass_result,
                    fusion_result=fusion_result,
                )
            except Exception:
                report = (
                    "# 新疆消化内镜AI医生复核报告\n\n"
                    "本次图片已完成基础解析，但详细报告生成时遇到兼容问题。\n\n"
                    f"- 文件名：{analysis_file.name}\n"
                    f"- 复核优先级：{interpretation.get('review_priority', '常规复核')}\n"
                    f"- 关注分：{float(interpretation.get('combined_score', 25.0)):.1f}/100\n"
                    f"- 复核倾向：{display_label}\n\n"
                    "建议：请结合原始报告文字和医生意见复核；如图片不清晰，可裁剪关键内镜小图后再次上传。"
                )
                st.warning("详细报告生成时遇到小问题，已自动生成基础版报告。")
            printable_report = build_printable_html_report(report)

            st.markdown("### 本次AI医生复核报告")
            st.markdown(
                '<div class="result-note">下面是本次检测生成的完整报告。第一次看报告，先看“结论摘要”和“医生复核建议总览”，再看“V24三模型融合检测”和“是否需要手术或内镜处理”。</div>',
                unsafe_allow_html=True,
            )
            st.markdown(report)
            report_download_col1, report_download_col2 = st.columns(2)
            with report_download_col1:
                st.download_button(
                    "下载医学复核报告 Markdown",
                    report.encode("utf-8-sig"),
                    file_name=f"{Path(analysis_file.name).stem}_medical_review_report.md",
                    mime="text/markdown",
                    type="primary",
                    key=f"download_md_report_{analysis_file.name}",
                )
            with report_download_col2:
                st.download_button(
                    "下载可打印医学报告 HTML",
                    printable_report.encode("utf-8-sig"),
                    file_name=f"{Path(analysis_file.name).stem}_medical_review_report.html",
                    mime="text/html",
                    type="secondary",
                    key=f"download_html_report_{analysis_file.name}",
                )

            st.markdown("### 医生复核闭环")
            review_col1, review_col2, review_col3 = st.columns([0.34, 0.33, 0.33])
            with review_col1:
                feedback_status = st.selectbox(
                    "复核结论",
                    ["AI正确", "漏检", "误报", "标签修改", "待进一步复核"],
                    key=f"feedback_status_{analysis_file.name}",
                )
            with review_col2:
                label_default = default_training_label_for_feedback(review_label, feedback_status)
                corrected_label = st.selectbox(
                    "医生确认标准10类标签",
                    STANDARD_LABEL_OPTIONS,
                    index=standard_label_option_index(label_default),
                    key=f"corrected_label_{analysis_file.name}_{feedback_status}",
                )
            with review_col3:
                st.metric("复核记录数", len(load_feedback_rows(DOCTOR_FEEDBACK_PATH, limit=5000)))
                st.caption(f"训练样本库 {summarize_training_samples(APP_ROOT)['sample_count']} 张")
            doctor_note = st.text_area(
                "医生复核意见/备注",
                key=f"doctor_note_{analysis_file.name}",
                height=80,
                placeholder="例如：AI框选正确；该图实际为反光误报；漏检小息肉位于右下方；建议加入训练集……",
            )
            if st.button("保存医生复核并进入学习闭环", type="secondary", key=f"save_feedback_{analysis_file.name}"):
                ai_result = f"{display_label}｜YOLO疑似区域 {len(yolo_detection.get('findings', []))}"
                training_row = {}
                training_saved = False
                legacy_learning_saved = False
                should_save_training_sample = should_auto_save_training_sample(feedback_status)
                if should_save_training_sample:
                    try:
                        training_row = append_training_sample(
                            root=APP_ROOT,
                            image_bytes=raw,
                            image_name=analysis_file.name,
                            source_label=corrected_label,
                            feedback_status=feedback_status,
                            doctor_note=doctor_note,
                            quality=quality,
                            report_text=report_text,
                            yolo_detection=yolo_detection,
                            multiclass_result=multiclass_result,
                            fusion_result=fusion_result,
                        )
                        training_saved = True
                    except Exception:
                        training_saved = False
                    try:
                        standard_label = map_review_label_to_standard(corrected_label)["standard_label"]
                        add_image_bytes_to_dataset(dataset, raw, standard_label, analysis_file.name)
                        save_image_dataset(dataset, IMAGE_DATASET_PATH)
                        legacy_learning_saved = True
                    except Exception:
                        legacy_learning_saved = False
                feedback_row = build_feedback_row(
                    image_name=analysis_file.name,
                    image_hash=image_hash,
                    ai_result=ai_result,
                    feedback_status=feedback_status,
                    corrected_label=corrected_label,
                    doctor_note=doctor_note,
                    yolo_detection=yolo_detection,
                    standard_label=str(training_row.get("standard_label", "")),
                    training_sample_saved=training_saved,
                    training_sample_path=str(training_row.get("relative_image_path", "")),
                )
                append_feedback(feedback_row, DOCTOR_FEEDBACK_PATH)
                if should_save_training_sample:
                    if not training_saved:
                        st.warning("复核记录已保存，但图片暂时未能加入标准训练样本库。")
                    elif not legacy_learning_saved:
                        st.success("医生复核已保存，并已写入标准多病种训练样本清单；旧学习库本次未更新。")
                    else:
                        st.success("医生复核已保存，并已写入学习样本库和多病种训练样本清单。")
                else:
                    st.success("医生复核已保存。")

            with st.expander("保存医生确认样本（可选）"):
                st.caption("拿到医生或报告确认后，选一个标签保存。系统会自动去重；类别和样本量足够时，可触发本地重新训练。")
                feedback_label = st.selectbox(
                    "确认标准10类标签",
                    STANDARD_LABEL_OPTIONS,
                    index=standard_label_option_index(review_label),
                    key=f"feedback_label_{analysis_file.name}",
                )
                if st.button("保存为医生确认样本并尝试重新训练", type="secondary"):
                    training_row = {}
                    training_saved = False
                    legacy_added = False
                    try:
                        training_row = append_training_sample(
                            root=APP_ROOT,
                            image_bytes=raw,
                            image_name=analysis_file.name,
                            source_label=feedback_label,
                            feedback_status="医生确认样本",
                            doctor_note="手动保存为医生确认样本",
                            quality=quality,
                            report_text=report_text,
                            yolo_detection=yolo_detection,
                            multiclass_result=multiclass_result,
                            fusion_result=fusion_result,
                        )
                        training_saved = True
                    except Exception:
                        training_saved = False
                    try:
                        standard_label = map_review_label_to_standard(feedback_label)["standard_label"]
                        legacy_added, _ = add_image_bytes_to_dataset(dataset, raw, standard_label, analysis_file.name)
                        save_image_dataset(dataset, IMAGE_DATASET_PATH)
                    except Exception:
                        legacy_added = False
                    append_feedback(
                        build_feedback_row(
                            image_name=analysis_file.name,
                            image_hash=image_hash,
                            ai_result=f"{display_label}｜手动医生确认样本",
                            feedback_status="医生确认样本",
                            corrected_label=feedback_label,
                            doctor_note="手动保存为医生确认样本",
                            yolo_detection=yolo_detection,
                            standard_label=str(training_row.get("standard_label", "")),
                            training_sample_saved=training_saved,
                            training_sample_path=str(training_row.get("relative_image_path", "")),
                        ),
                        DOCTOR_FEEDBACK_PATH,
                    )
                    if not training_saved:
                        st.warning("这张图片暂时不能保存为标准训练样本。请换成清晰的 JPG/PNG 内镜截图后再保存。")
                    else:
                        if legacy_added:
                            st.success("已保存为标准训练样本，并同步进入旧学习库。")
                            try:
                                trained, metrics = auto_train_image_model_if_ready(dataset, random_state)
                            except Exception:
                                st.warning("样本已保存，但本地重新训练暂时失败。后续可在右侧学习管理里手动训练。")
                            else:
                                if trained:
                                    st.info(f"已基于医生确认样本更新本地图像模型：样本 {metrics['n_samples']}，类别 {metrics['n_classes']}。")
                        else:
                            st.success("已保存为标准训练样本；旧学习库未新增，可能是重复样本或旧库写入失败。")

        else:
            st.info("上传类似你提供的胃镜报告照片后，这里会直接生成分析和建议。")
        st.markdown("</div>", unsafe_allow_html=True)

elif page == "批量验证与复核闭环":
    st.markdown(
        '<div class="warning-box">批量验证用于快速查看模型在本地测试图片上的检出情况；结果仅供医生复核和模型质控参考，不作为独立诊断结论。</div>',
        unsafe_allow_html=True,
    )
    left, right = st.columns([0.95, 1.35])
    with left:
        st.markdown('<div class="panel">', unsafe_allow_html=True)
        section("批量验证")
        st.caption("把测试图片文件夹路径粘贴进来，每行一个。系统会自动扫描 JPG/PNG/BMP/TIF 图片并调用当前 YOLO 模型检测。")
        folder_text = st.text_area(
            "测试图片目录",
            value="",
            height=150,
            placeholder="示例：D:\\内镜测试图片\\PolypDB\n示例：E:\\新疆本地脱敏验证集\\test_images",
        )
        b1, b2 = st.columns(2)
        with b1:
            batch_mode = st.selectbox("检测模式", list(DETECT_MODES.keys()), index=1)
        with b2:
            batch_limit = st.number_input("每个目录最多检测", min_value=1, max_value=300, value=20, step=5)
        if st.button("开始批量验证", type="primary", use_container_width=True):
            folders = [line.strip().strip('"') for line in folder_text.splitlines() if line.strip()]
            if not folders:
                st.warning("请先填写至少一个测试图片目录。")
            else:
                rows: list[dict[str, object]] = []
                progress = st.progress(0, text="准备批量验证...")
                for idx, folder in enumerate(folders, start=1):
                    progress.progress((idx - 1) / len(folders), text=f"正在检测：{folder}")
                    rows.extend(evaluate_folder(folder, batch_mode, int(batch_limit)))
                progress.progress(1.0, text="批量验证完成")
                st.session_state["batch_validation_rows"] = rows
                st.session_state["batch_validation_mode"] = batch_mode
                st.session_state["batch_validation_limit"] = int(batch_limit)
                st.success(f"已完成 {len(folders)} 个目录的批量验证。")
        st.markdown("</div>", unsafe_allow_html=True)

        st.markdown('<div class="panel">', unsafe_allow_html=True)
        section("复核闭环")
        st.caption("这里显示医生在单张图片分析页保存的复核记录。AI正确、漏检、误报、标签修改都会保留，后续可作为学习库和重新训练依据。")
        feedback_rows = load_feedback_rows(DOCTOR_FEEDBACK_PATH, limit=5000)
        training_summary = summarize_training_samples(APP_ROOT)
        training_queue_audit = audit_training_sample_queue(APP_ROOT)
        doctor_dataset_root = default_doctor_dataset_root(APP_ROOT)
        fb1, fb2, fb3, fb4 = st.columns(4)
        fb1.metric("累计复核记录", len(feedback_rows))
        fb2.metric("标准训练样本", training_summary["sample_count"])
        fb3.metric("图文冲突样本", training_queue_audit.get("conflict_count", 0))
        fb4.metric("需确认标签", training_queue_audit.get("mapping_review_count", 0))
        if training_summary["label_counts"]:
            with st.expander("查看标准训练样本标签分布", expanded=False):
                st.dataframe(
                    pd.DataFrame(
                        [
                            {"标准标签": label, "样本数": count}
                            for label, count in sorted(training_summary["label_counts"].items())
                        ]
                    ),
                    use_container_width=True,
                    hide_index=True,
                )
                st.caption(f"训练样本清单：{training_summary['manifest']}")
        with st.expander("学习队列审计：哪些样本能进入再训练", expanded=False):
            st.info(training_queue_audit.get("readiness", "未评估"))
            q1, q2, q3, q4 = st.columns(4)
            q1.metric("可训练清晰图", training_queue_audit.get("trainable_image_count", 0))
            q2.metric("质量门控拦截", training_queue_audit.get("quality_blocked_count", 0))
            q3.metric("带报告文字", training_queue_audit.get("report_text_count", 0))
            q4.metric("YOLO阳性", training_queue_audit.get("yolo_positive_count", 0))
            for item in training_queue_audit.get("recommendations", [])[:5]:
                st.markdown(f"- {item}")
            concordance_counts = training_queue_audit.get("concordance_counts", {})
            if concordance_counts:
                st.markdown("**图文一致性分布**")
                st.dataframe(
                    pd.DataFrame([{"一致性状态": key, "样本数": value} for key, value in concordance_counts.items()]),
                    use_container_width=True,
                    hide_index=True,
                )
            conflict_rows = training_queue_audit.get("conflict_rows", [])
            if conflict_rows:
                st.markdown("**图文冲突样本（训练前应优先复核）**")
                conflict_df = pd.DataFrame(conflict_rows)
                display_cols = [
                    col
                    for col in ["image_name", "standard_label", "feedback_status", "fusion_concordance_status", "fusion_final_scene"]
                    if col in conflict_df.columns
                ]
                st.dataframe(conflict_df[display_cols], use_container_width=True, hide_index=True)
            st.download_button(
                "下载学习队列审计报告",
                build_training_queue_audit_report(training_queue_audit).encode("utf-8-sig"),
                file_name="doctor_review_learning_queue_audit.md",
                mime="text/markdown",
                type="secondary",
                use_container_width=True,
            )
        with st.expander("准备多病种微调数据集", expanded=False):
            st.caption("将医生确认样本整理成 train/val/test 目录，供多病种分类模型微调使用。默认保存在 runtime 下，不会随安装包发布。")
            st.code(str(doctor_dataset_root), language="text")
            if st.button(
                "一键整理医生确认训练集",
                type="secondary",
                use_container_width=True,
                disabled=training_summary["sample_count"] == 0,
            ):
                try:
                    prepared = prepare_doctor_confirmed_dataset(root=APP_ROOT)
                except Exception as exc:
                    st.warning(f"训练集准备失败：{exc}")
                else:
                    st.session_state["doctor_dataset_summary"] = prepared
                    st.session_state["doctor_dataset_audit"] = audit_doctor_confirmed_dataset(prepared["output_root"])
                    st.success(f"已整理 {prepared['total_samples']} 张医生确认样本，可用于后续微调。")
            prepared = st.session_state.get("doctor_dataset_summary")
            if prepared:
                ds1, ds2 = st.columns(2)
                ds1.metric("已整理样本", prepared.get("total_samples", 0))
                ds2.metric("跳过样本", prepared.get("skipped_count", 0))
                label_counts = prepared.get("label_counts", {})
                if label_counts:
                    st.dataframe(
                        pd.DataFrame(
                            [
                                {"标准标签": label, "训练集样本数": count}
                                for label, count in sorted(label_counts.items())
                            ]
                        ),
                        use_container_width=True,
                        hide_index=True,
                    )
                st.caption("训练命令示例：")
                st.code(
                    f'.venv\\Scripts\\python.exe tools\\train_multiclass_model.py --data "{prepared.get("output_root", doctor_dataset_root)}" --scope-note "doctor_confirmed_local_xinjiang_review"',
                    language="powershell",
                )
                audit_result = st.session_state.get("doctor_dataset_audit")
                if audit_result:
                    st.markdown("#### 训练前数据质控")
                    st.info(audit_result.get("summary", ""))
                    a1, a2, a3 = st.columns(3)
                    a1.metric("质控状态", audit_result.get("status", "未审计"))
                    a2.metric("训练集总样本", audit_result.get("total_samples", 0))
                    a3.metric("缺失类别", len(audit_result.get("missing_labels", [])))
                    b1, b2, b3 = st.columns(3)
                    b1.metric("字段完整度", f"{float(audit_result.get('metadata_completeness_rate', 0.0)) * 100:.1f}%")
                    b2.metric("字段完整样本", audit_result.get("metadata_complete_rows", 0))
                    b3.metric("字段缺失样本", max(0, int(audit_result.get("metadata_total_rows", 0)) - int(audit_result.get("metadata_complete_rows", 0))))
                    field_coverage = audit_result.get("metadata_field_coverage", [])
                    if field_coverage:
                        with st.expander("查看病例字段覆盖情况", expanded=False):
                            st.dataframe(
                                pd.DataFrame(
                                    [
                                        {
                                            "字段": item.get("name", item.get("key", "")),
                                            "是否必需": "是" if item.get("required") else "否",
                                            "覆盖率": f"{float(item.get('rate', 0.0)) * 100:.1f}%",
                                            "已填": item.get("present", 0),
                                            "缺失": item.get("missing", 0),
                                        }
                                        for item in field_coverage
                                    ]
                                ),
                                use_container_width=True,
                                hide_index=True,
                            )
                    st.download_button(
                        "下载训练前数据标准验收报告",
                        build_dataset_audit_report(audit_result).encode("utf-8-sig"),
                        file_name="endoscopy_multiclass_dataset_audit_report.md",
                        mime="text/markdown",
                        type="secondary",
                    )
                    priority = audit_result.get("collection_priority", [])
                    if priority:
                        st.dataframe(
                            pd.DataFrame(
                                [
                                    {
                                        "优先级": idx + 1,
                                        "标准标签": item["label"],
                                        "中文名称": item["name"],
                                        "当前样本": item["current"],
                                        "建议补齐": item["need"],
                                        "高风险类": "是" if item["high_risk"] else "否",
                                    }
                                    for idx, item in enumerate(priority[:10])
                                ]
                            ),
                            use_container_width=True,
                            hide_index=True,
                        )
                    if audit_result.get("duplicate_leakage"):
                        st.warning("发现同一图片跨训练/验证/测试集重复，请先清理后再训练。")
                    st.code(
                        f'.venv\\Scripts\\python.exe tools\\audit_doctor_dataset.py --data "{prepared.get("output_root", doctor_dataset_root)}"',
                        language="powershell",
                    )
        if feedback_rows:
            feedback_df = pd.DataFrame(feedback_rows)
            st.dataframe(feedback_df.tail(30), use_container_width=True, hide_index=True)
            st.download_button(
                "下载医生复核记录CSV",
                feedback_df.to_csv(index=False).encode("utf-8-sig"),
                file_name="doctor_review_feedback.csv",
                mime="text/csv",
                use_container_width=True,
            )
        else:
            st.info("还没有医生复核记录。先到“内镜图像学习与分析”页面上传图片并保存复核结论。")
        st.markdown("</div>", unsafe_allow_html=True)

    with right:
        st.markdown('<div class="panel">', unsafe_allow_html=True)
        section("验证结果")
        rows = st.session_state.get("batch_validation_rows", [])
        if rows:
            summary = summarize_rows(rows)
            m1, m2, m3, m4, m5 = st.columns(5)
            m1.metric("扫描图片", summary.get("scanned_image_count", summary["image_count"]))
            m2.metric("完成检测", summary["image_count"])
            m3.metric("检出图片", summary["detected_image_count"])
            m4.metric("检出率", f"{summary['detected_rate'] * 100:.1f}%")
            m5.metric("组件不可用/降级", summary.get("degraded_image_count", 0))
            q1, q2, q3 = st.columns(3)
            q1.metric("质量门控跳过", summary.get("quality_skipped_count", 0))
            q2.metric("多病种可评估", summary.get("multiclass_evaluable_count", 0))
            q3.metric("多病种准确率", f"{summary.get('multiclass_accuracy', 0.0) * 100:.1f}%")
            if summary.get("degraded_image_count", 0):
                reasons = [
                    str(row.get("reason", ""))
                    for row in rows
                    if row.get("status") in {"降级", "检测组件不可用"} and row.get("reason")
                ]
                if reasons:
                    st.warning("部分图片未运行 YOLO 检测：" + reasons[0])
            st.metric("平均最高可信度", f"{summary['avg_max_confidence'] * 100:.1f}%")
            risk_counts = summary["risk_counts"]
            r1, r2, r3 = st.columns(3)
            r1.metric("低可信疑似", risk_counts.get("低可信疑似", 0))
            r2.metric("中可信疑似", risk_counts.get("中可信疑似", 0))
            r3.metric("高可信疑似", risk_counts.get("高可信疑似", 0))
            quality_audit = quality_gate_audit(rows)
            a1, a2, a3 = st.columns(3)
            a1.metric("可跑图像模型", quality_audit.get("image_model_allowed_count", 0))
            a2.metric("需OCR/裁剪/重拍", len(quality_audit.get("needs_retake_rows", [])))
            a3.metric("门控跳过比例", f"{quality_audit.get('skip_rate', 0.0) * 100:.1f}%")
            with st.expander("质量门控审计：哪些样本不能硬判", expanded=quality_audit.get("gate_skipped_count", 0) > 0):
                for item in quality_audit.get("recommendations", [])[:3]:
                    st.info(item)
                route_counts = quality_audit.get("route_counts", {})
                if route_counts:
                    st.dataframe(
                        pd.DataFrame([{"推荐流程": key, "数量": value} for key, value in route_counts.items()]),
                        use_container_width=True,
                        hide_index=True,
                    )
                top_reasons = quality_audit.get("top_gate_reasons", [])
                if top_reasons:
                    st.markdown("**主要拦截原因**")
                    st.dataframe(pd.DataFrame(top_reasons[:10]), use_container_width=True, hide_index=True)
                needs_rows = quality_audit.get("needs_retake_rows", [])
                if needs_rows:
                    st.markdown("**建议先OCR、裁剪或重拍的样本**")
                    needs_df = pd.DataFrame(needs_rows[:50]).rename(
                        columns={
                            "folder_name": "目录",
                            "image_name": "图片",
                            "status": "状态",
                            "material_type": "材料类型",
                            "analysis_route": "推荐流程",
                            "reason": "原因",
                        }
                    )
                    show_cols = ["目录", "图片", "状态", "材料类型", "推荐流程", "原因"]
                    st.dataframe(needs_df[show_cols], use_container_width=True, hide_index=True)
            material_counts = summary.get("material_counts", {})
            if material_counts:
                with st.expander("材料类型与质量门控分布", expanded=False):
                    st.dataframe(
                        pd.DataFrame([{"材料类型": key, "数量": value} for key, value in material_counts.items()]),
                        use_container_width=True,
                        hide_index=True,
                    )

            result_df = pd.DataFrame(rows)
            view_df = result_df.copy()
            if "image" in view_df.columns:
                view_df["图片"] = view_df["image"].apply(lambda value: Path(str(value)).name if value else "")
            if "folder" in view_df.columns:
                view_df["目录"] = view_df["folder"].apply(lambda value: Path(str(value)).name if value else "")
            rename_map = {
                "status": "状态",
                "findings": "疑似区域数",
                "max_confidence": "最高可信度",
                "risk_summary": "可信等级分布",
                "reason": "提示",
                "material_type": "材料类型",
                "analysis_route": "推荐流程",
                "multiclass_label": "多病种预测",
                "multiclass_confidence": "分类可信度",
                "multiclass_correct": "分类是否正确",
            }
            view_df = view_df.rename(columns=rename_map)
            display_cols = [
                "目录",
                "图片",
                "材料类型",
                "推荐流程",
                "状态",
                "疑似区域数",
                "最高可信度",
                "多病种预测",
                "分类可信度",
                "分类是否正确",
                "可信等级分布",
                "提示",
            ]
            existing_cols = [col for col in display_cols if col in view_df.columns]
            st.dataframe(view_df[existing_cols], use_container_width=True, hide_index=True)
            class_metrics = multiclass_class_metrics(rows)
            if class_metrics:
                with st.expander("多病种逐类检出率/误判率", expanded=True):
                    st.dataframe(
                        pd.DataFrame(
                            [
                                {
                                    "类别": item["label"],
                                    "样本数": item["support"],
                                    "Precision": f"{item['precision'] * 100:.1f}%",
                                    "Recall/检出率": f"{item['recall'] * 100:.1f}%",
                                    "F1": f"{item['f1'] * 100:.1f}%",
                                    "误报数": item["false_positive"],
                                    "漏检数": item["false_negative"],
                                    "误判率": f"{item['error_rate'] * 100:.1f}%",
                                }
                                for item in class_metrics
                            ]
                        ),
                        use_container_width=True,
                        hide_index=True,
                    )
            st.download_button(
                "下载批量验证结果CSV",
                result_df.to_csv(index=False).encode("utf-8-sig"),
                file_name="batch_validation_results.csv",
                mime="text/csv",
                type="secondary",
            )
            validation_report = build_validation_report(
                rows,
                mode=st.session_state.get("batch_validation_mode", "默认模式"),
                limit=st.session_state.get("batch_validation_limit"),
            )
            st.download_button(
                "下载批量验证质控报告",
                validation_report.encode("utf-8-sig"),
                file_name="batch_validation_quality_report.md",
                mime="text/markdown",
                type="primary",
            )

            missed_df = result_df[
                (result_df["status"] == "完成") & (result_df["findings"].astype(int) == 0)
            ] if {"status", "findings"}.issubset(result_df.columns) else pd.DataFrame()
            with st.expander("未检出/需要重点复核样本", expanded=True):
                if missed_df.empty:
                    st.success("本轮有效图片均有疑似区域检出。")
                else:
                    missed_view = missed_df.copy()
                    missed_view["图片"] = missed_view["image"].apply(lambda value: Path(str(value)).name if value else "")
                    missed_view["目录"] = missed_view["folder"].apply(lambda value: Path(str(value)).name if value else "")
                    missed_view = missed_view.rename(columns={"max_confidence": "最高可信度", "reason": "提示"})
                    st.dataframe(missed_view[["目录", "图片", "最高可信度", "提示"]], use_container_width=True, hide_index=True)
                    st.caption("未检出不等于正常，建议医生优先复核这些样本；确认漏检后可回到单图页面保存为“漏检”学习样本。")

            with st.expander("各目录统计"):
                folder_rows = []
                for one_summary in folder_summaries(rows):
                    folder_rows.append(
                        {
                            "目录": one_summary["folder_name"],
                            "扫描图片": one_summary.get("scanned_image_count", one_summary["image_count"]),
                            "有效图片": one_summary["image_count"],
                            "检出图片": one_summary["detected_image_count"],
                            "组件不可用/降级": one_summary.get("degraded_image_count", 0),
                            "检出率": f"{one_summary['detected_rate'] * 100:.1f}%",
                            "平均最高可信度": f"{one_summary['avg_max_confidence'] * 100:.1f}%",
                        }
                    )
                st.dataframe(pd.DataFrame(folder_rows), use_container_width=True, hide_index=True)
        else:
            st.info("左侧选择测试目录后点击“开始批量验证”，这里会显示检出率、可信度分布和需要复核的样本。")
        st.markdown("</div>", unsafe_allow_html=True)

elif page == "真实数据接入":
    st.markdown('<div class="warning-box">上传前请确认数据已完成脱敏，并符合所在机构的数据使用、伦理审批和隐私管理要求。</div>', unsafe_allow_html=True)
    left, right = st.columns([1, 1.35])
    with left:
        st.markdown('<div class="panel">', unsafe_allow_html=True)
        section("字段要求")
        field_rows = [{"字段名": col, "含义": FEATURE_LABELS.get(col, col)} for col in FEATURE_COLUMNS]
        field_rows.append({"字段名": TARGET_COLUMN, "含义": "GERD标签，训练时需要；仅预测时可不填"})
        st.dataframe(pd.DataFrame(field_rows), use_container_width=True, hide_index=True)
        template_df = pd.DataFrame(columns=FEATURE_COLUMNS + [TARGET_COLUMN])
        sample_df = df[["patient_id"] + FEATURE_COLUMNS + [TARGET_COLUMN]].head(20)
        c_tpl, c_sample = st.columns(2)
        with c_tpl:
            st.download_button(
                "下载空白CSV模板",
                template_df.to_csv(index=False).encode("utf-8-sig"),
                file_name="gerd_patient_template.csv",
                mime="text/csv",
            )
        with c_sample:
            st.download_button(
                "下载基础病例CSV样例",
                sample_df.to_csv(index=False).encode("utf-8-sig"),
                file_name="gerd_patient_base_sample.csv",
                mime="text/csv",
            )
        uploaded = st.file_uploader("选择CSV数据文件", type=["csv"])
        st.markdown("</div>", unsafe_allow_html=True)
    with right:
        st.markdown('<div class="panel">', unsafe_allow_html=True)
        section("接入结果")
        if uploaded:
            try:
                real_df = read_csv_robust(uploaded.getvalue())
            except Exception as exc:
                st.error(f"无法读取CSV文件：{exc}")
            else:
                identifiers = detect_identifier_columns(real_df)
                if identifiers:
                    st.warning("检测到疑似身份字段，预览和导出前已移除：" + ", ".join(identifiers))
                    real_df = deidentify_table(real_df)
                ok, missing = validate_patient_table(real_df, require_target=False)
                if not ok:
                    st.error("缺少必要字段：" + ", ".join(missing))
                else:
                    from src.model import predict_patient  # noqa: F401

                    bundle = current_bundle()
                    st.success("数据结构校验通过。")
                    st.dataframe(real_df.head(30), use_container_width=True, hide_index=True)
                    proba = bundle.pipeline.predict_proba(real_df[FEATURE_COLUMNS])[:, 1]
                    out = real_df.copy()
                    out["gerd_probability"] = proba
                    out["risk_level_pred"] = [clean_risk_level(float(p)) for p in proba]
                    st.dataframe(out.head(50), use_container_width=True, hide_index=True)
                    import_ready = out.copy()
                    if TARGET_COLUMN not in import_ready.columns:
                        import_ready[TARGET_COLUMN] = (proba >= 0.5).astype(int)
                    start_no = len(st.session_state["patient_library_df"]) + 1
                    import_ready["patient_id"] = [f"XJ-IMPORT-{start_no + i:04d}" for i in range(len(import_ready))]
                    import_ready = attach_case_sheets(import_ready, "CSV导入", start_no)
                    upload_hash = hashlib.sha256(uploaded.getvalue()).hexdigest()
                    already_imported = upload_hash in st.session_state.get("imported_upload_hashes", set())
                    st.info(f"本次文件可导入 {len(import_ready)} 条病例。确认导入后，左侧病例库数量会增加。")
                    if already_imported:
                        st.caption("这个文件本轮已经导入过，已防止重复增加。")
                    elif st.button("确认导入到病例库", type="primary"):
                        st.session_state["patient_library_df"] = pd.concat(
                            [st.session_state["patient_library_df"], import_ready],
                            ignore_index=True,
                        )
                        st.session_state["imported_upload_hashes"].add(upload_hash)
                        st.success(f"已导入 {len(import_ready)} 条病例。当前病例库共 {len(st.session_state['patient_library_df'])} 条。")
                        st.rerun()
                    st.download_button("导出预测结果", out.to_csv(index=False).encode("utf-8-sig"), file_name="gerd_prediction_results.csv", mime="text/csv")
        else:
            st.info("请选择CSV文件后开始校验。")
        st.markdown("</div>", unsafe_allow_html=True)

elif page == "报告中心":
    from src.model import predict_patient

    bundle = current_bundle()
    left, right = st.columns([0.9, 1.35])
    with left:
        st.markdown('<div class="panel">', unsafe_allow_html=True)
        section("报告设置")
        selected_id = st.selectbox("病例编号", df["patient_id"].tolist(), index=1)
        row = df.loc[df["patient_id"] == selected_id].iloc[0]
        st.caption(f"对应病历单：{row.get('case_sheet_no', '未生成')}")
        st.info(str(row.get("case_sheet_summary", "暂无病历单摘要。")))
        patient = {c: float(row[c]) for c in FEATURE_COLUMNS}
        patient["patient_id"] = str(row.get("patient_id", selected_id))
        patient["case_sheet_no"] = str(row.get("case_sheet_no", ""))
        pred = predict_patient(bundle, patient)
        report = (
            f"**对应病历单**：{row.get('case_sheet_no', '未生成')}  \n"
            f"**病历单摘要**：{row.get('case_sheet_summary', '暂无')}  \n\n"
            + build_clean_report(selected_id, patient, pred, bundle.feature_importance)
        )
        st.download_button("下载评估报告", report.encode("utf-8-sig"), file_name=f"{selected_id}_GERD_report.md", mime="text/markdown")
        st.markdown("</div>", unsafe_allow_html=True)
    with right:
        st.markdown('<div class="panel">', unsafe_allow_html=True)
        section("报告预览")
        st.markdown(report)
        st.markdown("</div>", unsafe_allow_html=True)

elif page == "质控与部署":
    runtime_summary = cached_runtime_summary()
    st.markdown('<div class="panel">', unsafe_allow_html=True)
    section("核心AI组件预检", "用于确认这台 Windows 电脑是否真的具备 YOLO 检测、报告OCR、PDF解析和规则建议能力")
    if runtime_summary["ok"]:
        st.success("核心AI组件已就绪：可进行 YOLO 疑似息肉检测、报告OCR/PDF解析和规则建议。")
    else:
        missing_names = "、".join(row["名称"] for row in runtime_summary["missing_core"])
        st.warning(f"核心AI组件未完全就绪：缺少 {missing_names}。请重新运行图形化一键安装包，或查看 runtime\\launcher.log。")
    status_df = pd.DataFrame(
        [
            {
                "类型": row["类型"],
                "名称": row["名称"],
                "用途": row["用途"],
                "状态": row["状态"],
                "修复建议": row["修复建议"],
            }
            for row in runtime_summary["rows"]
        ]
    )
    st.dataframe(status_df, use_container_width=True, hide_index=True)
    multiclass_status_row = next((row for row in runtime_summary["rows"] if row["id"] == "multiclass_model"), None)
    readiness = (multiclass_status_row or {}).get("readiness") if multiclass_status_row else None
    if readiness:
        st.markdown("### 多病种模型准入评估")
        r1, r2, r3 = st.columns(3)
        r1.metric("准入状态", readiness.get("status", "待评估"))
        accuracy = readiness.get("accuracy")
        r2.metric("总体准确率", f"{float(accuracy) * 100:.1f}%" if accuracy is not None else "缺失")
        r3.metric("标签覆盖", f"{len(readiness.get('labels', []))}/{len(readiness.get('required_labels', []))}类")
        st.info(readiness.get("summary", "请补充模型评估指标。"))
        gate_rows = readiness.get("gates", [])
        if gate_rows:
            st.dataframe(
                pd.DataFrame(
                    [
                        {
                            "项目": row.get("项目"),
                            "是否通过": row.get("是否通过"),
                            "当前值": row.get("当前值"),
                            "要求": row.get("要求"),
                        }
                        for row in gate_rows
                    ]
                ),
                use_container_width=True,
                hide_index=True,
            )
        if readiness.get("missing_labels") or readiness.get("low_support_labels") or readiness.get("high_risk_low_recall_labels"):
            with st.expander("查看还需要补强的类别", expanded=False):
                st.write("缺失标签：", "、".join(readiness.get("missing_labels", [])) or "无")
                st.write("样本不足：", "、".join(readiness.get("low_support_labels", [])) or "无")
                st.write("高风险召回不足：", "、".join(readiness.get("high_risk_low_recall_labels", [])) or "无")
    st.markdown("### 多病种模型离线验收报告")
    eval_metrics_path = default_multiclass_eval_path(APP_ROOT)
    eval_summary = summarize_multiclass_eval(load_multiclass_eval_metrics(eval_metrics_path))
    if eval_summary["available"]:
        if eval_summary.get("acceptance_passed"):
            st.success(eval_summary["summary"])
        else:
            st.warning(eval_summary["summary"])
        e1, e2, e3, e4 = st.columns(4)
        e1.metric("验收结论", eval_summary.get("decision", "未生成"))
        e2.metric("推理覆盖率", eval_summary.get("inference_coverage", "0.0%"))
        e3.metric("准确率", eval_summary.get("accuracy", "0.0%"))
        e4.metric("正式10类合同", "通过" if eval_summary.get("formal_label_contract") else "未通过")
        if eval_summary.get("failure_reasons"):
            with st.expander("验收失败原因", expanded=True):
                for reason in eval_summary["failure_reasons"]:
                    st.markdown(f"- {reason}")
        if eval_summary.get("per_class_rows"):
            with st.expander("逐类检出/漏检/不可用样本", expanded=True):
                st.dataframe(pd.DataFrame(eval_summary["per_class_rows"]), use_container_width=True, hide_index=True)
        st.caption(f"验收指标文件：{eval_metrics_path}")
    else:
        st.info(eval_summary["summary"])
        st.code(multiclass_eval_command(), language="powershell")
    st.caption("多病种分类模型如果显示“待训练/试验版/缺少评估证据”，表示接口已接好，但还需要医生确认数据和验证结果后才能作为正式识别能力展示。")

    st.markdown("### 图片质量/材料类型模型离线验收报告")
    quality_eval_path = default_quality_eval_path(APP_ROOT)
    quality_eval_summary = summarize_quality_eval(load_quality_eval_metrics(quality_eval_path))
    if quality_eval_summary["available"]:
        if quality_eval_summary.get("acceptance_passed"):
            st.success(quality_eval_summary["summary"])
        else:
            st.warning(quality_eval_summary["summary"])
        q1, q2, q3, q4 = st.columns(4)
        q1.metric("验收结论", quality_eval_summary.get("decision", "未生成"))
        q2.metric("推理覆盖率", quality_eval_summary.get("inference_coverage", "0.0%"))
        q3.metric("准确率", quality_eval_summary.get("accuracy", "0.0%"))
        reject_recall = quality_eval_summary.get("rejection_recall_min")
        q4.metric("拒识类最小召回", f"{float(reject_recall) * 100:.1f}%" if reject_recall is not None else "缺失")
        st.caption(
            "质量模型重点看拒识类召回率：报告单、低质量图、非内镜图要尽量拦住，避免误进入YOLO或病种分类。"
        )
        if quality_eval_summary.get("failure_reasons"):
            with st.expander("质量验收失败原因", expanded=True):
                for reason in quality_eval_summary["failure_reasons"]:
                    st.markdown(f"- {reason}")
        if quality_eval_summary.get("per_class_rows"):
            with st.expander("逐类质量门控指标", expanded=True):
                st.dataframe(pd.DataFrame(quality_eval_summary["per_class_rows"]), use_container_width=True, hide_index=True)
        st.caption(f"验收指标文件：{quality_eval_path}")
    else:
        st.info(quality_eval_summary["summary"])
        st.code(quality_eval_command(), language="powershell")

    st.markdown("### 建议模板安全与差异化验收")
    advice_eval_path = default_scene_advice_eval_path(APP_ROOT)
    advice_eval_summary = summarize_scene_advice_eval(load_scene_advice_eval_metrics(advice_eval_path))
    if advice_eval_summary["available"]:
        if advice_eval_summary.get("acceptance_passed"):
            st.success(advice_eval_summary["summary"])
        else:
            st.warning(advice_eval_summary["summary"])
        a1, a2, a3, a4 = st.columns(4)
        a1.metric("验收结论", advice_eval_summary.get("decision", "未生成"))
        a2.metric("建议场景", advice_eval_summary.get("total_scenes", 0))
        a3.metric("唯一建议签名", advice_eval_summary.get("unique_signature_count", 0))
        a4.metric("失败场景", advice_eval_summary.get("failed_scenes", 0))
        if advice_eval_summary.get("failure_reasons"):
            with st.expander("建议模板失败原因", expanded=True):
                for reason in advice_eval_summary["failure_reasons"]:
                    st.markdown(f"- {reason}")
        failed_rows = [
            {
                "来源": row.get("source", ""),
                "场景ID": row.get("id", ""),
                "风险": row.get("risk_level", ""),
                "问题": "；".join(row.get("findings", [])),
            }
            for row in advice_eval_summary.get("rows", [])
            if not row.get("passed", False)
        ]
        if failed_rows:
            st.dataframe(pd.DataFrame(failed_rows), use_container_width=True, hide_index=True)
        st.caption(f"验收指标文件：{advice_eval_path}")
    else:
        st.info(advice_eval_summary["summary"])
        st.code(scene_advice_eval_command(), language="powershell")

    st.markdown("### 新模型交接检查")
    handoff_results = cached_model_handoff_summary()
    handoff_rows = []
    for item in handoff_results:
        blocking = [finding for finding in item.get("findings", []) if finding.get("severity") == "error"]
        handoff_rows.append(
            {
                "模型": item.get("name", ""),
                "目标路径": item.get("target_relative_path", ""),
                "交接结论": item.get("status", ""),
                "文件大小": f"{float(item.get('checkpoint_size_mb', 0.0)):.2f} MB",
                "阻断问题": len(blocking),
                "下一步": item.get("next_steps", [""])[0] if item.get("next_steps") else "",
            }
        )
    st.dataframe(pd.DataFrame(handoff_rows), use_container_width=True, hide_index=True)
    with st.expander("怎么接入你后续训练好的模型", expanded=False):
        st.markdown(
            """
1. 新 YOLO 权重放到 `models/endoscopy_lesion.pt`，不要写死电脑绝对路径。
2. 多病种分类模型必须同时提供 `models/endoscopy_multiclass.pt` 和 `models/endoscopy_multiclass.metrics.json`。
3. 质量门控模型必须同时提供 `models/endoscopy_quality.pt` 和 `models/endoscopy_quality.metrics.json`。
4. 每次替换模型后先运行下面检查，再重新打包。
"""
        )
        st.code(
            "\n".join(
                [
                    r"python tools\check_model_handoff.py --kind yolo",
                    r"python tools\check_yolo_model_ready.py",
                    r"python tools\check_model_handoff.py --kind multiclass",
                    r"python tools\check_model_handoff.py --kind quality",
                    r"python tools\release_payload_audit.py",
                ]
            ),
            language="powershell",
        )
        for item in handoff_results:
            st.markdown(f"**{item.get('name', '')}：{item.get('status', '')}**")
            findings = item.get("findings", [])
            if findings:
                for finding in findings[:5]:
                    st.markdown(f"- {finding.get('severity', '')}｜{finding.get('problem', '')}：{finding.get('detail', '')}")
            else:
                st.markdown("- 未发现阻断问题。")
    st.markdown("</div>", unsafe_allow_html=True)

    a, b = st.columns(2)
    with a:
        st.markdown('<div class="panel">', unsafe_allow_html=True)
        section("数据接入质控")
        st.markdown(
            """
- 建立数据字典：字段名称、单位、取值范围和缺失值规则。
- 上传前完成脱敏：移除姓名、电话、身份证、住院号、门诊号、地址等直接标识。
- 优先使用中国人群和新疆本地脱敏数据进行训练、验证和外部测试；公开国外数据仅可作为补充预训练或方法验证。
- 保留地州医院、县域医院、兵团医疗机构等不同来源的训练、验证和外部测试集划分记录。
- 真实应用前需完成伦理审批、机构数据使用协议和数据出疆/共享合规审查。
"""
        )
        st.markdown("</div>", unsafe_allow_html=True)
    with b:
        st.markdown('<div class="panel">', unsafe_allow_html=True)
        section("上线前复核")
        st.markdown(
            """
- 保存模型版本、训练数据版本、阈值、性能指标和适用人群，明确“中国人群/新疆本地验证”范围。
- 输出必须保留关键依据，便于医生独立复核。
- 系统定位为辅助诊断，不替代医生最终结论。
- 后续可扩展新疆多中心验证、基层远程会诊、分割模型和视频分析模块。
"""
        )
        st.markdown("</div>", unsafe_allow_html=True)
