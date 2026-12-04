from __future__ import annotations

import json
import math
import textwrap
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont


ROOT = Path(__file__).resolve().parents[1]
IMAGE_MANIFEST = ROOT / "workstation-desktop" / "src" / "data" / "image-3d-demo-cases.json"
OUTPUT_ROOT = ROOT / "competition_demo_assets" / "预生成报告"
REPORT_IMAGE_ROOT = OUTPUT_ROOT / "报告图片"
REPORT_PDF_ROOT = OUTPUT_ROOT / "报告PDF"
STRUCTURED_ROOT = OUTPUT_ROOT / "结构化数据"
FONT_REGULAR = Path("C:/Windows/Fonts/msyh.ttc")
FONT_BOLD = Path("C:/Windows/Fonts/msyhbd.ttc")


VIDEO_CASES = [
    ("44c8c58b-e226-4f10-adf4-b8f91b71c476", "结肠镜检查", "盲肠解剖标志", 0,
     "连续视频对应盲肠观察场景，可用于复核回盲瓣、阑尾开口等解剖标志。",
     "当前官方类别未标注明确息肉病灶，不能据此替代完整退镜观察结论。"),
    ("b3ae21d4-fcf2-4006-9506-b3d56205947a", "胃镜检查", "幽门观察场景", 0,
     "连续视频对应幽门观察场景，并伴有陈旧血性液体或血红素相关线索。",
     "需复核是否存在新鲜出血、持续渗血、血凝块及可定位的黏膜破损。"),
    ("16963978-a8e4-4769-a5de-b7585c7323a5", "胃镜检查", "胃内倒镜观察", 0,
     "连续视频对应胃内倒镜视角，可用于观察贲门、胃底和近端胃体。",
     "官方类别仅描述观察视角，未提供明确病灶诊断。"),
    ("7940116d-cb1c-4f77-8ebc-248f5995d236", "胃镜检查", "食管胃结合部Z线", 0,
     "连续视频对应食管胃结合部Z线观察场景。",
     "需由医生结合黏膜边界和连续视频判断是否存在反流性改变或其他异常。"),
    ("d6d48664-0d4f-48a1-a88f-c58e167f5212", "结肠镜检查", "单发绒毛状息肉", 1,
     "官方视频标签提示单发绒毛状息肉相关目标。",
     "具体肠段、毫米尺寸、完整切除情况及病理性质未由当前素材提供。"),
    ("d711a386-407f-4200-a355-f14fd3f0af83", "结肠镜检查", "双息肉", 2,
     "官方视频标签提示两个息肉相关目标，应在完整视频中分别定位和记录。",
     "两个病灶的毫米尺寸、形态分型和病理性质未由当前素材提供。"),
    ("ced5f4a7-a68a-4133-be88-2f1f6dd1ea1b", "结肠镜检查", "多发息肉", 4,
     "官方视频标签提示四个息肉相关目标，应建立逐病灶复核清单。",
     "各病灶肠段、毫米尺寸、形态分型和病理性质未由当前素材提供。"),
]


def fonts() -> dict[str, ImageFont.FreeTypeFont]:
    regular = str(FONT_REGULAR if FONT_REGULAR.exists() else FONT_BOLD)
    bold = str(FONT_BOLD if FONT_BOLD.exists() else FONT_REGULAR)
    return {
        "title": ImageFont.truetype(bold, 52),
        "heading": ImageFont.truetype(bold, 31),
        "body": ImageFont.truetype(regular, 26),
        "small": ImageFont.truetype(regular, 21),
        "label": ImageFont.truetype(bold, 23),
    }


def relative_location(center_x: float, center_y: float) -> str:
    horizontal = "左侧" if center_x < 0.4 else "右侧" if center_x > 0.6 else "中央"
    vertical = "上方" if center_y < 0.4 else "下方" if center_y > 0.6 else "中部"
    return f"当前视野{vertical}{horizontal}"


def morphology(scene: dict) -> str:
    aspect = float(scene["aspectRatio"])
    circularity = float(scene["circularity"])
    solidity = float(scene["solidity"])
    if solidity < 0.82:
        return "轮廓不规则、局部呈分叶样"
    if aspect >= 1.35:
        return "长椭圆形隆起"
    if aspect <= 0.65:
        return "纵向椭圆形隆起"
    if circularity >= 0.78:
        return "近圆形或卵圆形隆起"
    return "息肉样局灶隆起"


def visual_extent(area_ratio: float) -> str:
    if area_ratio >= 0.25:
        return "病灶在当前二维视野中占比较大"
    if area_ratio >= 0.08:
        return "病灶在当前二维视野中占比中等"
    return "病灶在当前二维视野中占比较小"


def image_recommendations(location: str, shape: str, area_ratio: float) -> list[str]:
    area_percent = f"{area_ratio * 100:.1f}%"
    if area_ratio >= 0.20:
        scale_advice = (
            f"该候选在当前二维视野中占比{area_percent}，建议优先核对完整边界、基底及近景取景放大影响；"
            "该比例不能换算为毫米尺寸。"
        )
    elif area_ratio <= 0.05:
        scale_advice = (
            f"该候选在当前二维视野中占比{area_percent}，建议结合相邻帧或不同视角确认其持续存在，"
            "并排除反光、泡沫和局部皱襞。"
        )
    else:
        scale_advice = (
            f"该候选在当前二维视野中占比{area_percent}，建议核对相邻帧中的形态稳定性；"
            "该比例不代表实际直径。"
        )
    priority_advice = (
        "本例进入优先复核队列；如原始检查含白光、NBI/染色或多角度图像，应并列对照后再记录病灶性质。"
        if area_ratio >= 0.25
        else "本例按常规优先级复核；若候选在相邻帧中消失或随视角改变，应考虑假性隆起并记录排除依据。"
    )
    return [
        f"重点复核{location}的{shape}：确认隆起边界、表面结构及与周围皱襞的连续关系。",
        scale_advice,
        priority_advice,
        "如医生确认存在病灶，请补录实际解剖部位、可靠标尺测量、处理情况及可获得的病理结果。",
    ]


def video_recommendations(label: str, lesion_count: int, finding: str) -> list[str]:
    if lesion_count:
        return [
            f"{finding}请在完整视频时间轴中为{lesion_count}处候选分别建立关键帧和定位记录，避免把同一病灶的重复视角重复计数。",
            "逐一核对候选在连续帧中的持续性、表面结构、基底和与皱襞的关系，并补录实际肠段及可靠毫米测量。",
            "如有NBI/染色、切除前后画面或病理资料，应与对应病灶一一关联；当前官方类别本身不代表病理诊断或完整切除。",
        ]
    if "血" in finding:
        return [
            f"{finding}建议逐帧确认液体颜色变化、是否存在新鲜渗血、血凝块及可定位的黏膜破损。",
            "复核冲洗或吸引前后画面，区分陈旧血性液体、食物残渣和活动性出血；记录可疑来源及对应时间点。",
            "若完整视频提示持续活动性出血或患者存在呕血、黑便、循环不稳等情况，应按临床急症流程及时处置。",
        ]
    if "Z线" in label:
        return [
            f"{finding}复核时应确认膈肌裂孔、胃黏膜皱襞近端和鳞柱交界的位置关系，并记录观察是否充分。",
            "结合连续进退镜画面核对Z线形态及黏膜连续性；单一类别标签不能直接判定反流性改变或Barrett食管。",
            "如见异常黏膜，应由医生补录范围、表面/血管形态及必要取材位置。",
        ]
    if "倒镜" in label:
        return [
            f"{finding}复核倒镜建立、旋转扫查和退镜过程，确认贲门、胃底及近端胃体均有连续可读画面。",
            "重点排查倒镜盲区、过近取景、黏液遮挡和反光；对可疑区域保留正镜与倒镜对照关键帧。",
            "当前资料仅描述观察视角，不据此推断病灶阴性；完整检查结论仍由医生形成。",
        ]
    if "盲肠" in label:
        return [
            f"{finding}建议在连续视频中确认回盲瓣、阑尾开口和盲肠皱襞等解剖标志，并记录到达证据。",
            "核对盲肠各壁及回盲瓣周围是否完成清晰扫查，记录残渣、泡沫或快速镜头造成的观察盲区。",
            "到达盲肠不等于完整阴性检查，仍需结合全程退镜观察和医生复核结论。",
        ]
    return [
        f"{finding}请按视频时间轴逐段核对观察范围、画面连续性和图像质量。",
        "对任何可疑区域保留前后连续关键帧，并由医生补录部位、形态和处置记录。",
        "官方类别仅用于资料复核导航，不替代完整内镜观察结论。",
    ]


def image_case(case: dict, index: int) -> dict:
    scene = case["scene"]
    location = relative_location(float(scene["centerX"]), float(scene["centerY"]))
    shape = morphology(scene)
    extent = visual_extent(float(scene["areaRatio"]))
    finding = (
        f"当前单帧在{location}可见一处{shape}；专家分割掩膜与该区域对应。"
        f"{extent}，掩膜面积约占当前二维视野的{float(scene['areaRatio']) * 100:.1f}%。"
        "单张图像没有可靠毫米标尺，不能由像素比例直接换算真实直径。"
    )
    diagnosis = "息肉样病变（专家标注资料案例，性质待医生结合完整内镜与必要病理确认）"
    evidence = [
        f"专家掩膜定位：{location}",
        f"轮廓特征：{shape}",
        f"二维视野面积占比：{float(scene['areaRatio']) * 100:.1f}%（非毫米尺寸）",
        "来源：Kvasir-SEG/HyperKvasir公开脱敏素材，专家像素级标注",
    ]
    recommendations = image_recommendations(location, shape, float(scene["areaRatio"]))
    return {
        "schema_version": 1,
        "case_id": f"DEMO-IMG-{index:03d}",
        "match_token": case["matchToken"],
        "media_kind": "image",
        "title": f"专家标注息肉图像病例 {index:02d}",
        "patient_display": f"去标识病例 {index:03d}",
        "exam_id": f"DEMO-IMG-{index:03d}-{case['matchToken'][:8].upper()}",
        "exam_type": "结肠镜图像复核",
        "exam_date": "资料日期未提供",
        "source_file": case["imageFile"],
        "source_dataset": case["sourceDataset"],
        "finding": finding,
        "diagnosis": diagnosis,
        "evidence": evidence,
        "recommendations": recommendations,
        "information_gaps": [
            "当前单图未提供具体解剖肠段与可校准的毫米标尺。",
            "未提供与该候选一一对应的处理记录及病理结果。",
        ],
        "review_priority": "较高" if float(scene["areaRatio"]) >= 0.25 else "常规",
        "lesion_count": 1,
        "lesion_location": location,
        "lesion_morphology": shape,
        "lesion_size": "无法从单帧可靠测量",
        "three_d_mode": "专家掩膜驱动的相对曲面示意",
        "three_d_case_id": case["id"],
        "notice": "AI结果仅供医生复核参考，不作为独立诊断结论。",
    }


def video_case(definition: tuple, index: int) -> dict:
    token, exam_type, label, lesion_count, finding, limitation = definition
    recommendations = video_recommendations(label, lesion_count, finding)
    return {
        "schema_version": 1,
        "case_id": f"DEMO-VID-{index:03d}",
        "match_token": token,
        "media_kind": "video",
        "title": f"{label}视频病例",
        "patient_display": f"去标识病例 V{index:02d}",
        "exam_id": f"DEMO-VID-{index:03d}-{token[:8].upper()}",
        "exam_type": exam_type,
        "exam_date": "资料日期未提供",
        "source_file": f"{token}.mp4",
        "source_dataset": "HyperKvasir",
        "finding": finding,
        "diagnosis": f"{label}（官方类别对应的辅助复核方向，待医生确认）",
        "evidence": [f"官方类别：{label}", f"官方标签病灶计数：{lesion_count}", "资料与3D场景通过同一UUID关联"],
        "recommendations": recommendations,
        "information_gaps": [limitation],
        "review_priority": "较高" if "血" in finding else "常规",
        "lesion_count": lesion_count,
        "lesion_location": "需结合完整视频确认" if lesion_count else "未记录明确病灶",
        "lesion_morphology": label if lesion_count else "未记录明确病灶",
        "lesion_size": "未提供",
        "three_d_mode": "官方类别对应的高清解剖示意",
        "three_d_case_id": token,
        "notice": "AI结果仅供医生复核参考，不作为独立诊断结论。",
    }


def wrapped_lines(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.FreeTypeFont, width: int) -> list[str]:
    result: list[str] = []
    for paragraph in text.splitlines() or [""]:
        current = ""
        for char in paragraph:
            candidate = current + char
            if draw.textlength(candidate, font=font) <= width:
                current = candidate
            else:
                if current:
                    result.append(current)
                current = char
        result.append(current)
    return result


def draw_block(
    draw: ImageDraw.ImageDraw,
    y: int,
    heading: str,
    paragraphs: list[str],
    font_set: dict,
    *,
    accent: str = "#0891B2",
) -> int:
    draw.rounded_rectangle((90, y, 1510, y + 55), radius=8, fill="#ECFEFF")
    draw.rectangle((90, y, 99, y + 55), fill=accent)
    draw.text((120, y + 8), heading, fill="#0F172A", font=font_set["heading"])
    y += 76
    for paragraph in paragraphs:
        for line in wrapped_lines(draw, paragraph, font_set["body"], 1350):
            draw.text((120, y), line, fill="#1E293B", font=font_set["body"])
            y += 40
        y += 11
    return y + 8


def render_report(case: dict) -> None:
    font_set = fonts()
    image = Image.new("RGB", (1600, 2200), "#FFFFFF")
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 0, 1600, 190), fill="#0B1F2A")
    draw.text((90, 48), "消化内镜 AI 辅助复核报告", fill="#F8FAFC", font=font_set["title"])
    draw.text((92, 120), "病例资料 · 公开脱敏素材 · 待医生复核", fill="#67E8F9", font=font_set["small"])
    draw.rounded_rectangle((1180, 54, 1508, 130), radius=8, outline="#F59E0B", width=2)
    draw.text((1240, 75), "非正式医学文书", fill="#FBBF24", font=font_set["label"])

    y = 235
    meta = [
        ("病例标识", case["patient_display"]),
        ("检查编号", case["exam_id"]),
        ("检查类型", case["exam_type"]),
        ("资料类型", "内镜图片" if case["media_kind"] == "image" else "连续内镜视频"),
    ]
    for column, (label, value) in enumerate(meta):
        left = 90 + (column % 2) * 720
        top = y + (column // 2) * 90
        draw.text((left, top), label, fill="#64748B", font=font_set["small"])
        draw.text((left, top + 30), value, fill="#0F172A", font=font_set["label"])
    y += 205

    y = draw_block(draw, y, "检查所见（AI预填，待医生核对）", [case["finding"]], font_set)
    y = draw_block(draw, y, "初步分析方向", [case["diagnosis"], f"复核优先级：{case['review_priority']}"], font_set)
    y = draw_block(draw, y, "可追溯依据", [f"• {item}" for item in case["evidence"]], font_set)
    y = draw_block(draw, y, "建议医生复核事项", [f"• {item}" for item in case["recommendations"]], font_set)
    y = draw_block(draw, y, "当前信息缺口", [f"• {item}" for item in case["information_gaps"]], font_set, accent="#F59E0B")

    draw.rounded_rectangle((90, 1960, 1510, 2080), radius=8, fill="#FFF7ED", outline="#FDBA74", width=2)
    draw.text((120, 1982), case["notice"], fill="#9A3412", font=font_set["label"])
    draw.text((120, 2025), "本报告为自动整理的资料草稿，不用于患者自行用药、手术决策或替代医生签署。", fill="#9A3412", font=font_set["small"])
    draw.line((90, 2135, 1510, 2135), fill="#CBD5E1", width=2)
    draw.text((90, 2160), f"病例包：{case['case_id']}    3D模式：{case['three_d_mode']}", fill="#64748B", font=font_set["small"])

    stem = f"{case['case_id']}_{case['match_token']}"
    image_path = REPORT_IMAGE_ROOT / f"{stem}_内镜AI辅助复核报告.png"
    pdf_path = REPORT_PDF_ROOT / f"{stem}_内镜AI辅助复核报告.pdf"
    image.save(image_path, format="PNG", optimize=True)
    image.save(pdf_path, format="PDF", resolution=150)
    (STRUCTURED_ROOT / f"{stem}.json").write_text(
        json.dumps(case, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    case["report_image"] = image_path.name
    case["report_pdf"] = pdf_path.name


def main() -> None:
    for path in (REPORT_IMAGE_ROOT, REPORT_PDF_ROOT, STRUCTURED_ROOT):
        path.mkdir(parents=True, exist_ok=True)

    image_cases = [
        case for case in json.loads(IMAGE_MANIFEST.read_text(encoding="utf-8"))
        if str(case.get("id", "")).startswith("kvasir-seg-")
    ]
    cases = [image_case(case, index) for index, case in enumerate(image_cases, start=1)]
    cases.extend(video_case(definition, index) for index, definition in enumerate(VIDEO_CASES, start=1))
    for case in cases:
        render_report(case)

    (OUTPUT_ROOT / "competition-case-reports.json").write_text(
        json.dumps(cases, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    (OUTPUT_ROOT / "使用说明.txt").write_text(
        f"本目录包含{len(cases)}个病例资料的高清报告图片、PDF与结构化JSON。\n"
        "文件名中的UUID或匹配标识与对应图片/视频、3D场景和四页签预填数据一致。\n"
        "所有患者标识均为资料编号；未由公开素材提供的毫米尺寸、病理和临床信息不会被虚构。\n"
        "AI结果仅供医生复核参考，不作为独立诊断结论。\n",
        encoding="utf-8",
    )
    print(json.dumps({
        "cases": len(cases),
        "images": len(image_cases),
        "videos": len(VIDEO_CASES),
        "output": str(OUTPUT_ROOT),
    }, ensure_ascii=False))


if __name__ == "__main__":
    main()
