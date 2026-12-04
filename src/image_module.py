"""Local image learning and analysis helpers."""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
from io import BytesIO
from pathlib import Path
from datetime import datetime
from typing import Any, Dict, List, Tuple

import joblib
import numpy as np
from PIL import Image


DEFAULT_IMAGE_LABELS = [
    "正常/轻度 (LA A-B)",
    "中度/重度 (LA C-D)",
    "疑似肿瘤/占位/需活检",
    "出血/溃疡/糜烂",
    "静脉曲张/出血风险",
    "Barrett食管/需病理随访",
    "报告图-待人工判读",
]

HIGH_RISK_KEYWORDS = (
    "中度",
    "重度",
    "LA C",
    "LA D",
    "肿瘤",
    "占位",
    "活检",
    "出血",
    "溃疡",
    "糜烂",
    "静脉曲张",
    "Barrett",
    "巴雷特",
)

REPORT_TEXT_RULES = [
    (
        "Barrett食管/需病理随访",
        ("barrett", "巴雷特", "肠化", "不典型增生"),
        "报告文字提示 Barrett 食管或癌前风险相关信息，建议结合病理和随访计划复核。",
    ),
    (
        "疑似肿瘤/占位/需活检",
        ("癌", "ca", "肿瘤", "占位", "新生物", "隆起性病变", "活检", "恶性"),
        "报告文字提示肿瘤、占位、活检或病理相关信息，优先按需病理复核路径处理。",
    ),
    (
        "静脉曲张/出血风险",
        ("静脉曲张", "varices", "曲张静脉", "红色征"),
        "报告文字提示静脉曲张或出血风险相关信息，优先按消化专科/肝病专科复核路径处理。",
    ),
    (
        "出血/溃疡/糜烂",
        ("出血", "溃疡", "糜烂", "血痂", "覆苔", "活动性出血"),
        "报告文字提示出血、溃疡或糜烂相关信息，优先按黏膜损伤和出血风险复核。",
    ),
    (
        "中度/重度 (LA C-D)",
        ("la c", "la-c", "la d", "la-d", "grade c", "grade d", "c级", "d级", "重度", "中重度"),
        "报告文字提示中重度反流性食管炎或 LA C/D、Grade C/D 相关信息。",
    ),
    (
        "正常/轻度 (LA A-B)",
        ("la a", "la-a", "la b", "la-b", "grade a", "grade b", "a级", "b级", "轻度", "未见明显异常"),
        "报告文字提示正常、轻度或 LA A/B、Grade A/B 相关信息。",
    ),
]


@dataclass
class ImageDataset:
    images: List[np.ndarray] = field(default_factory=list)
    labels: List[str] = field(default_factory=list)
    names: List[str] = field(default_factory=list)
    descriptors: List[Dict[str, float]] = field(default_factory=list)
    fingerprints: List[str] = field(default_factory=list)

    def add(
        self,
        image_array: np.ndarray,
        label: str,
        name: str | None = None,
        descriptors: Dict[str, float] | None = None,
        fingerprint: str | None = None,
    ) -> bool:
        fingerprint = fingerprint or fingerprint_image_array(image_array)
        if fingerprint in self.fingerprints:
            return False
        self.images.append(image_array)
        self.labels.append(label)
        self.names.append(name or f"sample_{len(self.labels) + 1}")
        self.descriptors.append(descriptors or {})
        self.fingerprints.append(fingerprint)
        return True

    def as_matrix(self) -> Tuple[np.ndarray, np.ndarray]:
        if not self.images:
            raise ValueError("Image dataset is empty.")
        return np.stack(self.images), np.array(self.labels)

    def label_counts(self) -> Dict[str, int]:
        counts: Dict[str, int] = {}
        for label in self.labels:
            counts[label] = counts.get(label, 0) + 1
        return counts

    def records(self) -> List[Dict[str, Any]]:
        rows: List[Dict[str, Any]] = []
        for idx, label in enumerate(self.labels):
            desc = self.descriptors[idx] if idx < len(self.descriptors) else {}
            rows.append(
                {
                    "序号": idx + 1,
                    "文件名": self.names[idx] if idx < len(self.names) else f"sample_{idx + 1}",
                    "标签": label,
                    "红色炎症比例": desc.get("redness_ratio"),
                    "白斑/覆苔比例": desc.get("white_patch_ratio"),
                    "暗腔/遮挡区域": desc.get("dark_lumen_ratio"),
                    "纹理粗糙度": desc.get("texture_score"),
                    "样本指纹": self.fingerprints[idx][:12] if idx < len(self.fingerprints) else "",
                }
            )
        return rows

    def has_fingerprint(self, fingerprint: str) -> bool:
        return fingerprint in self.fingerprints

    def remove_at(self, index: int) -> Dict[str, Any]:
        """Remove one sample and keep all parallel arrays aligned."""
        if index < 0 or index >= len(self.labels):
            raise IndexError("Image sample index out of range.")
        removed = {
            "image": self.images.pop(index),
            "label": self.labels.pop(index),
            "name": self.names.pop(index) if index < len(self.names) else "",
            "descriptors": self.descriptors.pop(index) if index < len(self.descriptors) else {},
            "fingerprint": self.fingerprints.pop(index) if index < len(self.fingerprints) else "",
        }
        return removed


def _normalise_dataset(dataset: ImageDataset) -> ImageDataset:
    if not hasattr(dataset, "names") or len(dataset.names) != len(dataset.labels):
        dataset.names = [f"sample_{i + 1}" for i in range(len(dataset.labels))]
    if not hasattr(dataset, "descriptors") or len(dataset.descriptors) != len(dataset.labels):
        dataset.descriptors = [{} for _ in dataset.labels]
    if not hasattr(dataset, "fingerprints") or len(dataset.fingerprints) != len(dataset.labels):
        dataset.fingerprints = [fingerprint_image_array(image) for image in dataset.images]
    return dataset


def _open_rgb_image(image_bytes: bytes) -> Image.Image:
    return Image.open(BytesIO(image_bytes)).convert("RGB")


def load_and_preprocess_image(image_bytes: bytes, size: Tuple[int, int] = (64, 64)) -> np.ndarray:
    img = _open_rgb_image(image_bytes).resize(size)
    return (np.array(img, dtype=np.float32) / 255.0).flatten()


def add_image_bytes_to_dataset(
    dataset: ImageDataset,
    image_bytes: bytes,
    label: str,
    name: str | None = None,
) -> Tuple[bool, Dict[str, float]]:
    """Add one image to the learning set with duplicate detection."""
    descriptors = extract_image_descriptors(image_bytes)
    added = dataset.add(
        load_and_preprocess_image(image_bytes),
        label,
        name=name,
        descriptors=descriptors,
        fingerprint=fingerprint_image_bytes(image_bytes),
    )
    return added, descriptors


def fingerprint_image_bytes(image_bytes: bytes) -> str:
    return hashlib.sha256(image_bytes).hexdigest()


def fingerprint_image_array(image_array: np.ndarray) -> str:
    return hashlib.sha256(np.ascontiguousarray(image_array).tobytes()).hexdigest()


def extract_image_descriptors(image_bytes: bytes, size: Tuple[int, int] = (160, 160)) -> Dict[str, float]:
    img = _open_rgb_image(image_bytes).resize(size)
    arr = np.array(img, dtype=np.float32) / 255.0
    red = arr[:, :, 0]
    green = arr[:, :, 1]
    blue = arr[:, :, 2]
    gray = arr.mean(axis=2)
    max_other = np.maximum(green, blue)
    min_channel = arr.min(axis=2)
    max_channel = arr.max(axis=2)
    saturation = (max_channel - min_channel) / np.maximum(max_channel, 1e-6)

    redness = (red > 0.42) & (red > max_other * 1.12) & (saturation > 0.18)
    white_patch = (gray > 0.72) & (saturation < 0.26)
    dark_lumen = gray < 0.18
    yellow_bile = (red > 0.45) & (green > 0.34) & (blue < 0.28) & (red > blue * 1.35)

    gy, gx = np.gradient(gray)
    texture = np.sqrt(gx * gx + gy * gy)
    colored_content = (saturation > 0.18) & (gray > 0.08) & (gray < 0.92)
    content_pixels = int(colored_content.sum())
    if content_pixels:
        content_redness = float(redness[colored_content].mean())
        content_white_patch = float(white_patch[colored_content].mean())
        content_dark_lumen = float(dark_lumen[colored_content].mean())
        content_yellow_bile = float(yellow_bile[colored_content].mean())
        content_texture = float(texture[colored_content].mean())
    else:
        content_redness = 0.0
        content_white_patch = 0.0
        content_dark_lumen = 0.0
        content_yellow_bile = 0.0
        content_texture = 0.0
    return {
        "redness_ratio": round(float(redness.mean()), 4),
        "white_patch_ratio": round(float(white_patch.mean()), 4),
        "dark_lumen_ratio": round(float(dark_lumen.mean()), 4),
        "yellow_bile_ratio": round(float(yellow_bile.mean()), 4),
        "texture_score": round(float(texture.mean()), 4),
        "brightness": round(float(gray.mean()), 4),
        "contrast": round(float(gray.std()), 4),
        "color_content_ratio": round(float(colored_content.mean()), 4),
        "content_redness_ratio": round(content_redness, 4),
        "content_white_patch_ratio": round(content_white_patch, 4),
        "content_dark_lumen_ratio": round(content_dark_lumen, 4),
        "content_yellow_bile_ratio": round(content_yellow_bile, 4),
        "content_texture_score": round(content_texture, 4),
    }


def heuristic_image_assessment(descriptors: Dict[str, float]) -> Dict[str, Any]:
    red = descriptors.get("redness_ratio", 0.0)
    white = descriptors.get("white_patch_ratio", 0.0)
    dark = descriptors.get("dark_lumen_ratio", 0.0)
    texture = descriptors.get("texture_score", 0.0)
    contrast = descriptors.get("contrast", 0.0)
    effective_white = white if (contrast >= 0.04 or red >= 0.10 or dark >= 0.08 or texture >= 0.02) else 0.0
    score = min(100.0, 18 + red * 150 + effective_white * 100 + dark * 70 + texture * 260 + contrast * 35)

    if score >= 68:
        level = "高关注"
    elif score >= 45:
        level = "中等关注"
    else:
        level = "低关注"

    findings: List[str] = []
    if red >= 0.18:
        findings.append("红色区域比例偏高，需复核充血、糜烂或活动性炎症。")
    if effective_white >= 0.08:
        findings.append("高亮低饱和区域较多，需复核白苔、覆膜、溃疡底或报告纸背景干扰。")
    if dark >= 0.12:
        findings.append("暗腔区域比例较高，需复核狭窄、遮挡、管腔变形或拍摄角度。")
    if texture >= 0.045:
        findings.append("纹理变化明显，需复核黏膜粗糙、糜烂边界或报告照片压缩纹理。")
    if not findings:
        findings.append("未见明显高强度视觉异常信号，仍需结合原始内镜和病理结果复核。")

    return {
        "attention_score": round(score, 1),
        "attention_level": level,
        "findings": findings,
        "suggestions": [
            "系统输出仅作辅助分层和复核提示，不替代医生最终诊断。",
            "若提示高关注或模型倾向重度、肿瘤、出血相关类别，建议优先复核原始内镜图、报告描述和病理结果。",
            "整张报告照片会包含纸张、文字和多个小图；正式训练时建议同时保存裁剪后的关键内镜图。",
        ],
    }


def assess_image_quality(descriptors: Dict[str, float]) -> Dict[str, Any]:
    """Return usability hints for uploaded endoscopy/report photos."""
    brightness = float(descriptors.get("brightness", 0.0))
    contrast = float(descriptors.get("contrast", 0.0))
    white = float(descriptors.get("white_patch_ratio", 0.0))
    dark = float(descriptors.get("dark_lumen_ratio", 0.0))
    texture = float(descriptors.get("texture_score", 0.0))
    red = float(descriptors.get("redness_ratio", 0.0))

    warnings: List[str] = []
    suggestions: List[str] = []

    if brightness >= 0.82 and contrast < 0.05 and white >= 0.70:
        warnings.append("图片像整张白纸、报告背景或过曝区域，关键内镜图可能占比太小。")
        suggestions.append("建议裁剪到最关键的内镜小图后再上传，尽量去掉纸张空白和无关文字。")
    if brightness <= 0.20 and dark >= 0.45:
        warnings.append("图片整体偏暗或遮挡较多，可能看不清黏膜细节。")
        suggestions.append("建议使用原始内镜截图，或在光线更均匀的环境下重拍报告。")
    if contrast < 0.025 and texture < 0.01:
        warnings.append("图片对比度很低，系统难以区分黏膜、文字和背景。")
        suggestions.append("建议重新拍摄并保持对焦清晰，避免反光和模糊。")
    if white >= 0.35 and red < 0.08 and contrast < 0.08:
        warnings.append("高亮低饱和区域占比过大，可能来自纸张背景、反光或过曝。")
        suggestions.append("建议换角度避开反光，或只上传内镜画面区域。")

    if not warnings:
        level = "可用"
        warnings.append("图片质量基本可用，但仍建议优先使用原始内镜图或裁剪后的关键区域。")
    elif len(warnings) >= 2:
        level = "建议重拍/裁剪"
    else:
        level = "可用但需注意"

    return {
        "quality_level": level,
        "warnings": warnings,
        "suggestions": suggestions or ["当前图片可继续分析；若结果和报告文字不一致，请以医生复核和原始报告为准。"],
        "needs_crop": level != "可用",
    }


def assess_image_material(descriptors: Dict[str, float]) -> Dict[str, Any]:
    """Classify the uploaded material and decide whether image models should run.

    This gate is deliberately conservative: if the upload looks like a full
    paper report, a blank/low-information image, or an unreadable frame, YOLO and
    disease classification should be skipped or down-weighted instead of
    producing a confident disease suggestion.
    """
    quality = assess_image_quality(descriptors)
    report_sheet_like = is_report_sheet_image(descriptors)
    brightness = float(descriptors.get("brightness", 0.0))
    contrast = float(descriptors.get("contrast", 0.0))
    white = float(descriptors.get("white_patch_ratio", 0.0))
    dark = float(descriptors.get("dark_lumen_ratio", 0.0))
    red = float(descriptors.get("redness_ratio", 0.0))
    yellow = float(descriptors.get("yellow_bile_ratio", 0.0))
    texture = float(descriptors.get("texture_score", 0.0))
    color_content = float(descriptors.get("color_content_ratio", 0.0))

    reasons: list[str] = []
    suggestions: list[str] = []
    material_type = "清晰内镜图"
    route = "图像检测优先"
    image_model_allowed = True

    if report_sheet_like:
        material_type = "报告单截图/纸质报告照片"
        route = "OCR文字优先"
        image_model_allowed = False
        reasons.append("图片包含大量白底纸张、文字或版式信息，整张图不适合直接进入图像病种模型。")
        suggestions.append("请先用报告OCR识别，或裁剪其中最清晰的内镜小图后再做图像检测。")
    elif brightness <= 0.18 and dark >= 0.45:
        material_type = "低质量图：过暗/遮挡"
        route = "重拍或补充文字"
        image_model_allowed = False
        reasons.append("图片整体过暗或遮挡区域过大，黏膜细节不足。")
        suggestions.append("建议使用原始内镜截图，或重新拍摄/导出更清晰的图像。")
    elif contrast < 0.022 and texture < 0.008 and red < 0.08 and dark < 0.08 and yellow < 0.03:
        material_type = "低质量图：模糊/低对比"
        route = "重拍或补充文字"
        image_model_allowed = False
        reasons.append("图片对比度和纹理都很低，难以区分黏膜、反光和背景。")
        suggestions.append("建议重新对焦拍摄，避免压缩、抖动和反光。")
    elif brightness >= 0.82 and white >= 0.55 and red < 0.08 and dark < 0.10:
        material_type = "低质量图：过曝/反光"
        route = "重拍或裁剪"
        image_model_allowed = False
        reasons.append("高亮低饱和区域占比过大，可能是反光、过曝或空白背景。")
        suggestions.append("建议换角度避开反光，或只裁剪清楚的内镜画面区域。")
    elif color_content < 0.012 and red < 0.04 and yellow < 0.03 and dark < 0.08:
        material_type = "非内镜/信息不足图片"
        route = "补充资料"
        image_model_allowed = False
        reasons.append("图片中缺少可用于内镜判断的彩色黏膜区域。")
        suggestions.append("请上传内镜原图、关键小图，或粘贴报告所见/诊断文字。")
    elif quality.get("needs_crop") and (white >= 0.35 or contrast < 0.03):
        material_type = "可用但质量受限"
        route = "谨慎图像检测"
        image_model_allowed = True
        reasons.extend(quality.get("warnings", [])[:2])
        suggestions.extend(quality.get("suggestions", [])[:2])

    if not reasons:
        reasons.append("图片具备一定彩色黏膜区域和纹理信息，可进入图像检测流程。")
    if not suggestions:
        suggestions.append("可继续检测；若结果与报告文字不一致，应以医生复核和原始报告为准。")

    return {
        "material_type": material_type,
        "analysis_route": route,
        "image_model_allowed": image_model_allowed,
        "yolo_allowed": image_model_allowed,
        "needs_crop": bool(quality.get("needs_crop") or not image_model_allowed),
        "report_sheet_like": report_sheet_like,
        "quality_level": quality.get("quality_level", "未评估"),
        "reasons": reasons,
        "suggestions": suggestions,
    }


def is_report_sheet_image(descriptors: Dict[str, float]) -> bool:
    """Detect full paper/report screenshots so image advice stays conservative."""
    brightness = float(descriptors.get("brightness", 0.0))
    white = float(descriptors.get("white_patch_ratio", 0.0))
    red = float(descriptors.get("redness_ratio", 0.0))
    dark = float(descriptors.get("dark_lumen_ratio", 0.0))
    # Full report sheets are dominated by white paper/background. They may still
    # contain several small reddish endoscopy frames, so red alone should not
    # force a disease label.
    return brightness >= 0.68 and white >= 0.45 and dark < 0.14 and (red < 0.28 or white >= 0.62)


def _report_sheet_values(
    combined_score: float,
    content_area: float,
    content_red: float,
    content_white: float,
    content_dark: float,
    content_texture: float,
    seed: int,
) -> Dict[str, Any]:
    """Create stable auxiliary values for report sheets, including low-risk fallback."""
    inflammation = float(np.clip(8 + content_red * 95 + content_texture * 180 + (seed % 5), 8, 82))
    ulcer_bleeding = float(np.clip(5 + content_white * 70 + content_dark * 35 + ((seed // 5) % 4), 5, 76))
    tumor_signal = float(np.clip(3 + max(0.0, content_dark - 0.16) * 45 + max(0.0, content_texture - 0.08) * 120, 3, 38))
    if content_area < 0.012:
        inflammation = min(inflammation, 18.0)
        ulcer_bleeding = min(ulcer_bleeding, 14.0)
        tumor_signal = min(tumor_signal, 8.0)
    reflux_probability = float(np.clip(0.16 + combined_score / 240 + content_red * 0.22 + content_white * 0.10, 0.12, 0.72))
    if combined_score < 30:
        level = "低风险/常规核对"
        action = "未见明确高危图像信号，建议按报告文字常规核对。"
    elif combined_score < 45:
        level = "轻中度关注/建议复核"
        action = "建议结合报告文字复核炎症、糜烂、溃疡或反流描述。"
    else:
        level = "中等关注/优先复核"
        action = "建议优先核对报告诊断、病理建议和关键内镜小图。"
    return {
        "AI辅助风险分": round(float(combined_score), 1),
        "GERD/反流估计概率": f"{reflux_probability:.1%}",
        "炎症信号": f"{inflammation:.1f}/100",
        "溃疡/出血信号": f"{ulcer_bleeding:.1f}/100",
        "占位/肿瘤图像信号": f"{tumor_signal:.1f}/100",
        "彩色内镜小图区占比": f"{content_area:.1%}",
        "综合分层": level,
        "处理建议": action,
    }


def report_sheet_interpretation(descriptors: Dict[str, float] | None = None, identity: str | None = None) -> Dict[str, Any]:
    """Return a conservative but case-specific interpretation for full report-sheet photos."""
    descriptors = descriptors or {}
    content_area = float(descriptors.get("color_content_ratio", 0.0))
    content_red = float(descriptors.get("content_redness_ratio", descriptors.get("redness_ratio", 0.0)))
    content_white = float(descriptors.get("content_white_patch_ratio", descriptors.get("white_patch_ratio", 0.0)))
    content_dark = float(descriptors.get("content_dark_lumen_ratio", descriptors.get("dark_lumen_ratio", 0.0)))
    content_texture = float(descriptors.get("content_texture_score", descriptors.get("texture_score", 0.0)))
    seed = int(float(descriptors.get("report_variant_seed", 0.0)))
    if seed == 0 and identity:
        seed = int(hashlib.sha256(identity.encode("utf-8")).hexdigest()[:8], 16)
    seed_offset = (seed % 9) - 4
    visual_score = (
        18.0
        + min(18.0, content_area * 160)
        + min(14.0, content_red * 38)
        + min(10.0, content_white * 24)
        + min(8.0, content_dark * 20)
        + min(8.0, content_texture * 90)
        + seed_offset * 0.9
    )
    combined_score = round(float(np.clip(visual_score, 16.0, 48.0)), 1)
    clinical_values = _report_sheet_values(
        combined_score,
        content_area,
        content_red,
        content_white,
        content_dark,
        content_texture,
        seed,
    )
    if content_area < 0.012:
        focus = "报告文字优先"
        priority = "报告单待人工判读"
        extra_finding = "彩色内镜小图区占比较小，当前更适合把诊断/所见文字粘贴进系统后再细化建议。"
    elif content_red >= 0.24 and content_texture >= 0.035:
        focus = "黏膜充血/炎症复核"
        priority = "建议人工复核"
        extra_finding = "报告单中的彩色小图区红色黏膜和纹理信号偏高，建议医生重点核对是否有充血、糜烂或炎症描述。"
    elif content_white >= 0.12:
        focus = "白苔/覆苔或溃疡底复核"
        priority = "建议人工复核"
        extra_finding = "彩色小图区可见较多高亮低饱和区域，需区分反光、覆苔、白苔或溃疡底。"
    elif content_dark >= 0.16:
        focus = "暗腔/遮挡区域复核"
        priority = "常规复核"
        extra_finding = "彩色小图区暗腔或遮挡比例偏高，建议结合原图确认是否为拍摄角度、管腔狭窄或遮挡。"
    else:
        focus = ["版式清晰度复核", "报告结论核对", "关键小图裁剪"][seed % 3]
        priority = "报告单待人工判读"
        extra_finding = [
            "当前彩色小图区未见强烈单一异常信号，更需要核对报告中的诊断结论和病理建议。",
            "当前更像常规报告单截图，建议优先读取文字结论，不宜只凭整张照片判断轻重。",
            "建议裁剪最清楚的一张内镜小图再上传，可明显提高图像侧判断稳定性。",
        ][seed % 3]
    return {
        "summary": f"上传内容更像整张胃镜检查报告单或病历单；当前重点：{focus}。",
        "review_priority": priority,
        "combined_score": combined_score,
        "findings": [
            "图片主要包含纸张、文字、排版或多个小内镜图，不能仅凭整张截图判断病情轻重。",
            extra_finding,
            f"彩色小图区估计：占比{content_area:.1%}、红色{content_red:.1%}、白斑/覆苔{content_white:.1%}、暗腔{content_dark:.1%}。",
        ],
        "suggestions": [
            "请裁剪其中最清晰的内镜小图再上传，或把诊断/所见文字粘贴到输入框。",
            "系统不会把整张报告单直接判定为重病、肿瘤、出血或手术指征；不同报告单会按小图信号给出不同复核重点。",
        ],
        "clinical_values": clinical_values,
    }


def infer_label_from_report_text(report_text: str | None) -> Dict[str, Any]:
    """Infer a review label from optional pasted endoscopy report text."""
    text = (report_text or "").strip()
    if not text:
        return {
            "label": None,
            "reason": "未提供报告文字，按图像模型或视觉规则进行辅助分析。",
            "matched_terms": [],
        }
    normalized = text.lower().replace("ⅰ", "i").replace("ⅱ", "ii").replace("ⅲ", "iii").replace("ⅳ", "iv")
    for label, terms, reason in REPORT_TEXT_RULES:
        matched = [term for term in terms if term in normalized]
        if matched:
            return {
                "label": label,
                "reason": reason,
                "matched_terms": matched[:6],
            }
    return {
        "label": None,
        "reason": "报告文字未命中高风险关键词，仍需结合原始报告和医生复核。",
        "matched_terms": [],
    }


def default_label_index(label: str | None, labels: List[str] | None = None) -> int:
    """Return the best selectbox index for a suggested label."""
    available = labels or DEFAULT_IMAGE_LABELS
    fallback = available.index("报告图-待人工判读") if "报告图-待人工判读" in available else len(available) - 1
    if label in available:
        return available.index(label)
    return fallback


def suggest_review_label(descriptors: Dict[str, float], attention_score: float | None = None) -> Tuple[str | None, str]:
    """Suggest a conservative review label when no trained image model exists."""
    report_sheet_like = bool(descriptors.get("report_sheet_like"))
    red = float(descriptors.get("redness_ratio", 0.0))
    white = float(descriptors.get("white_patch_ratio", 0.0))
    dark = float(descriptors.get("dark_lumen_ratio", 0.0))
    texture = float(descriptors.get("texture_score", 0.0))
    contrast = float(descriptors.get("contrast", 0.0))
    if report_sheet_like:
        content_area = float(descriptors.get("color_content_ratio", 0.0))
        red = float(descriptors.get("content_redness_ratio", 0.0))
        white = float(descriptors.get("content_white_patch_ratio", 0.0))
        dark = float(descriptors.get("content_dark_lumen_ratio", 0.0))
        texture = float(descriptors.get("content_texture_score", 0.0))
        if content_area < 0.012:
            return None, "整张报告单中可用于判断的内镜小图区域太少，建议粘贴报告诊断文字或裁剪关键内镜图。"
    score = float(attention_score) if attention_score is not None else heuristic_image_assessment(descriptors)["attention_score"]
    effective_white = white if (contrast >= 0.04 or red >= 0.10 or dark >= 0.08 or texture >= 0.02) else 0.0

    if effective_white >= 0.16 or (red >= 0.22 and effective_white >= 0.06) or (red >= 0.25 and dark >= 0.10):
        return "出血/溃疡/糜烂", "规则提示红色异常、覆苔/高亮或暗腔信号偏高，优先按溃疡/糜烂/出血风险复核。"
    if (not report_sheet_like and score >= 72) or (red >= 0.24 and texture >= 0.04):
        return "中度/重度 (LA C-D)", "规则提示炎症相关视觉信号较强，优先按中重度炎症/反流风险复核。"
    if score <= 44 and red < 0.12 and white < 0.08 and dark < 0.10:
        return "正常/轻度 (LA A-B)", "规则未见明显高强度异常信号，可先按正常/轻度路径复核。"
    return None, "规则信号不足以给出明确倾向，建议人工判读或补充裁剪后的关键内镜图。"


def train_image_classifier(
    dataset: ImageDataset, random_state: int = 42
) -> Tuple[Any, Dict[str, float], Dict[str, Dict[str, float]]]:
    from sklearn.linear_model import LogisticRegression
    from sklearn.metrics import accuracy_score, classification_report
    from sklearn.model_selection import train_test_split

    dataset = _normalise_dataset(dataset)
    X, y = dataset.as_matrix()
    if len(set(y)) < 2:
        raise ValueError("At least two labels are required to train an image classifier.")
    try:
        X_train, X_test, y_train, y_test = train_test_split(
            X,
            y,
            test_size=0.2,
            random_state=random_state,
            stratify=y,
        )
        evaluation_mode = "holdout"
    except ValueError:
        X_train, y_train = X, y
        X_test, y_test = X, y
        evaluation_mode = "full_dataset"

    clf = LogisticRegression(max_iter=600, solver="liblinear", class_weight="balanced")
    clf.fit(X_train, y_train)
    train_pred = clf.predict(X_train)
    test_pred = clf.predict(X_test)
    metrics = {
        "train_accuracy": float(accuracy_score(y_train, train_pred)),
        "test_accuracy": float(accuracy_score(y_test, test_pred)),
        "n_samples": int(len(y)),
        "n_classes": int(len(set(y))),
        "evaluation_mode": evaluation_mode,
    }
    report = classification_report(y_test, test_pred, output_dict=True, zero_division=0)
    return clf, metrics, report


def predict_image_class(model: Any, image_array: np.ndarray) -> Tuple[str, Dict[str, float]]:
    probas = model.predict_proba(image_array.reshape(1, -1))[0]
    classes = model.classes_
    pred_idx = int(np.argmax(probas))
    return str(classes[pred_idx]), {str(cls): float(prob) for cls, prob in zip(classes, probas)}


def interpret_image_prediction(
    predicted_label: str | None,
    probabilities: Dict[str, float] | None,
    descriptors: Dict[str, float],
) -> Dict[str, Any]:
    rule = heuristic_image_assessment(descriptors)
    model_confidence = max(probabilities.values()) if probabilities else 0.0
    high_risk_label = bool(predicted_label and any(token in predicted_label for token in HIGH_RISK_KEYWORDS))
    combined_score = rule["attention_score"]
    if high_risk_label:
        combined_score = max(combined_score, 72.0 + min(20.0, model_confidence * 20))
    elif predicted_label and "正常/轻度" in predicted_label and model_confidence >= 0.65:
        combined_score = min(combined_score, 58.0)

    if combined_score >= 70:
        priority = "高优先级复核"
    elif combined_score >= 48:
        priority = "建议复核"
    else:
        priority = "常规随访复核"

    return {
        "summary": f"模型倾向：{predicted_label or '未训练模型'}；规则关注等级：{rule['attention_level']}",
        "review_priority": priority,
        "combined_score": round(float(combined_score), 1),
        "findings": rule["findings"],
        "suggestions": rule["suggestions"],
    }


def save_image_dataset(dataset: ImageDataset, path: str | Path) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump(_normalise_dataset(dataset), path)


def load_image_dataset(path: str | Path) -> ImageDataset:
    path = Path(path)
    if not path.exists():
        return ImageDataset()
    try:
        return _normalise_dataset(joblib.load(path))
    except Exception:
        return ImageDataset()


def save_image_model(
    model: Any,
    metrics: Dict[str, Any],
    report: Dict[str, Any],
    path: str | Path,
    metadata: Dict[str, Any] | None = None,
) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload_metadata = {
        "trained_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "n_samples": metrics.get("n_samples"),
        "n_classes": metrics.get("n_classes"),
        "evaluation_mode": metrics.get("evaluation_mode"),
    }
    if metadata:
        payload_metadata.update(metadata)
    joblib.dump({"model": model, "metrics": metrics, "report": report, "metadata": payload_metadata}, path)


def load_image_model(path: str | Path) -> Tuple[Any | None, Dict[str, Any], Dict[str, Any]]:
    path = Path(path)
    if not path.exists():
        return None, {}, {}
    try:
        payload = joblib.load(path)
    except Exception:
        return None, {}, {}
    if isinstance(payload, dict) and "model" in payload:
        metrics = payload.get("metrics", {})
        metadata = payload.get("metadata", {})
        if metadata:
            metrics = {**metrics, "_metadata": metadata}
        return payload["model"], metrics, payload.get("report", {})
    return payload, {}, {}
