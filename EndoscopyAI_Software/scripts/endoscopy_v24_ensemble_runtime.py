from pathlib import Path
import argparse
import csv
import json
import time
import cv2
import numpy as np
import torch
from ultralytics import YOLO

BASE = Path.cwd()

MODEL_CURRENT = BASE / "models" / "endoscopy_multiclass_current_best.pt"
MODEL_POLYP_SPECIALIST = BASE / "models" / "endoscopy_polyp_specialist_v23.pt"
MODEL_RESIDUE_SPECIALIST = BASE / "models" / "endoscopy_multiclass_v15_recovered_candidate.pt"

OUT_ROOT = BASE / "outputs" / "v24_ensemble_runtime"

IMG_EXTS = {".jpg", ".jpeg", ".png", ".bmp", ".webp"}

CLASS_NAMES = {
    0: "polyp",
    1: "bleeding",
    2: "ulcer",
    3: "erosion",
    4: "inflammation",
    5: "vascular_lesion",
    6: "tumor_like",
    7: "residue",
    8: "bubble",
    9: "blur",
}

DISCLAIMER = "AI结果仅供医生复核参考，不作为独立诊断结论。"

TH = {
    "current_polyp_high": 0.35,
    "current_polyp_review": 0.20,

    "v23_polyp_high": 0.35,
    "v23_polyp_review": 0.25,

    "current_residue_high": 0.25,
    "v15_residue_high": 0.25,

    "current_residue_review": 0.12,
    "v15_residue_review": 0.12,
}

IOU_FUSE = 0.45

def image_files(path):
    path = Path(path)

    if path.is_file() and path.suffix.lower() in IMG_EXTS:
        return [path]

    if path.is_dir():
        return sorted([
            p for p in path.rglob("*")
            if p.is_file() and p.suffix.lower() in IMG_EXTS
        ])

    return []

def load_model(path, required=False):
    if not path.exists():
        if required:
            raise FileNotFoundError(f"找不到模型: {path}")
        return None

    return YOLO(str(path))

def xywh_to_xyxy(b):
    x, y, w, h = b["x"], b["y"], b["w"], b["h"]
    return [x - w / 2, y - h / 2, x + w / 2, y + h / 2]

def iou(a, b):
    ax1, ay1, ax2, ay2 = xywh_to_xyxy(a)
    bx1, by1, bx2, by2 = xywh_to_xyxy(b)

    ix1 = max(ax1, bx1)
    iy1 = max(ay1, by1)
    ix2 = min(ax2, bx2)
    iy2 = min(ay2, by2)

    iw = max(0, ix2 - ix1)
    ih = max(0, iy2 - iy1)

    inter = iw * ih

    aa = max(0, ax2 - ax1) * max(0, ay2 - ay1)
    bb = max(0, bx2 - bx1) * max(0, by2 - by1)

    return inter / max(aa + bb - inter, 1e-9)

def predict_one(model, model_name, image_path, device, imgsz):
    if model is None:
        return []

    result = model.predict(
        source=str(image_path),
        imgsz=imgsz,
        conf=0.05,
        iou=0.70,
        device=device,
        batch=1,
        verbose=False,
    )[0]

    boxes = []

    if result.boxes is None:
        return boxes

    for b in result.boxes:
        cls_id = int(b.cls.item())
        conf = float(b.conf.item())

        if cls_id not in [0, 7]:
            continue

        x, y, w, h = [float(v) for v in b.xywhn[0].tolist()]

        boxes.append({
            "model": model_name,
            "class_id": cls_id,
            "class_name": CLASS_NAMES.get(cls_id, str(cls_id)),
            "conf": conf,
            "x": x,
            "y": y,
            "w": w,
            "h": h,
        })

    return boxes

def filt(preds, cls_name, conf):
    return [
        b for b in preds
        if b["class_name"] == cls_name and b["conf"] >= conf
    ]

def find_match(box, boxes, used=None):
    if used is None:
        used = set()

    best_iou = 0
    best_idx = None

    for i, b in enumerate(boxes):
        if i in used:
            continue

        ov = iou(box, b)

        if ov > best_iou:
            best_iou = ov
            best_idx = i

    if best_idx is not None and best_iou >= IOU_FUSE:
        return best_idx, best_iou

    return None, 0

def clamp(v, a, b):
    return max(a, min(b, v))

def box_to_pixel(box, w, h):
    x = box["x"]
    y = box["y"]
    bw = box["w"]
    bh = box["h"]

    x1 = int((x - bw / 2) * w)
    y1 = int((y - bh / 2) * h)
    x2 = int((x + bw / 2) * w)
    y2 = int((y + bh / 2) * h)

    x1 = clamp(x1, 0, w - 1)
    y1 = clamp(y1, 0, h - 1)
    x2 = clamp(x2, 0, w - 1)
    y2 = clamp(y2, 0, h - 1)

    if x2 <= x1:
        x2 = min(w - 1, x1 + 1)

    if y2 <= y1:
        y2 = min(h - 1, y1 + 1)

    return x1, y1, x2, y2

def polyp_fp_penalty(img, item):
    h, w = img.shape[:2]
    box = item["box"]

    x1, y1, x2, y2 = box_to_pixel(box, w, h)
    crop = img[y1:y2, x1:x2]

    if crop.size == 0:
        return 4, ["无法读取框内区域"]

    area_ratio = ((x2 - x1) * (y2 - y1)) / max(1, w * h)

    b, g, r = cv2.split(crop)
    b = b.astype(np.int32)
    g = g.astype(np.int32)
    r = r.astype(np.int32)

    hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
    hue = hsv[:, :, 0]
    sat = hsv[:, :, 1]
    val = hsv[:, :, 2]

    green_overlay = (
        (g > 85) &
        (g > r * 1.22) &
        (g > b * 1.22)
    )

    specular = (
        (val > 225) &
        (sat < 90)
    )

    residue_like = (
        (hue >= 8) & (hue <= 45) &
        (sat >= 45) &
        (val >= 35) & (val <= 180)
    )

    black = (b + g + r) < 45

    green_ratio = float(green_overlay.mean())
    specular_ratio = float(specular.mean())
    residue_ratio = float(residue_like.mean())
    black_ratio = float(black.mean())

    edge_touch = (
        x1 <= 3 or y1 <= 3 or x2 >= w - 4 or y2 >= h - 4
    )

    penalty = 0
    reasons = []

    if area_ratio > 0.32:
        penalty += 3
        reasons.append("框面积过大")
    elif area_ratio > 0.18:
        penalty += 2
        reasons.append("框面积偏大")

    if green_ratio > 0.04:
        penalty += 4
        reasons.append("绿色信息块干扰")
    elif green_ratio > 0.015:
        penalty += 2
        reasons.append("少量绿色信息块干扰")

    if specular_ratio > 0.22:
        penalty += 3
        reasons.append("强反光比例过高")
    elif specular_ratio > 0.12:
        penalty += 1
        reasons.append("反光偏多")

    if residue_ratio > 0.25:
        penalty += 3
        reasons.append("残渣/脏污样颜色过多")
    elif residue_ratio > 0.14:
        penalty += 2
        reasons.append("较多残渣样颜色")
    elif residue_ratio > 0.08:
        penalty += 1
        reasons.append("少量残渣样颜色")

    if black_ratio > 0.22:
        penalty += 1
        reasons.append("黑边/视野边缘较多")

    if edge_touch:
        penalty += 1
        reasons.append("框贴近图像边缘")

    if len(item.get("evidence_models", [])) <= 1:
        penalty += 1
        reasons.append("只有单模型支持")

    if not reasons:
        reasons.append("未发现明显反光、残渣、信息块或大框干扰")

    return penalty, reasons

def add_result(out, cls, level, box, models, reason):
    confs = [box.get("conf", 0)]

    item = {
        "class_name": cls,
        "confidence_level": level,
        "final_conf": float(max(confs)),
        "box": box,
        "evidence_models": sorted(list(set(models))),
        "reason": reason,
    }

    if cls == "polyp":
        item["type"] = "lesion_review"
    else:
        item["type"] = "quality_or_obstruction"

    out.append(item)

def fuse_results(img, cur, v23, v15):
    fused = []

    # 1. 息肉：current 主模型 + v23 息肉专家模型融合
    cur_high = filt(cur, "polyp", TH["current_polyp_high"])
    v23_high = filt(v23, "polyp", TH["v23_polyp_high"])

    used_v23 = set()

    for b in cur_high:
        idx, ov = find_match(b, v23_high, used_v23)

        if idx is not None:
            used_v23.add(idx)
            add_result(
                fused,
                "polyp",
                "high",
                b,
                ["current_best", "polyp_specialist_v23"],
                "主模型和V23息肉专用模型均提示疑似息肉区域，建议高优先复核。"
            )
        else:
            add_result(
                fused,
                "polyp",
                "medium",
                b,
                ["current_best"],
                "主模型提示疑似息肉区域，建议中优先复核。"
            )

    for i, b in enumerate(v23_high):
        if i in used_v23:
            continue

        add_result(
            fused,
            "polyp",
            "review_only",
            b,
            ["polyp_specialist_v23"],
            "V23息肉专用模型单独提示疑似区域，作为漏检补充复核。"
        )

    cur_review = [
        b for b in filt(cur, "polyp", TH["current_polyp_review"])
        if b["conf"] < TH["current_polyp_high"]
    ]

    v23_review = [
        b for b in filt(v23, "polyp", TH["v23_polyp_review"])
        if b["conf"] < TH["v23_polyp_high"]
    ]

    used = set()
    for b in cur_review:
        idx, ov = find_match(b, v23_review, used)

        if idx is not None:
            used.add(idx)
            add_result(
                fused,
                "polyp",
                "low_review",
                b,
                ["current_best", "polyp_specialist_v23"],
                "两个模型均有低可信疑似息肉提示，仅建议快速复核。"
            )

    # 2. 残渣：current + v15
    cur_res_high = filt(cur, "residue", TH["current_residue_high"])
    v15_res_high = filt(v15, "residue", TH["v15_residue_high"])

    used_v15 = set()

    for b in cur_res_high:
        idx, ov = find_match(b, v15_res_high, used_v15)

        if idx is not None:
            used_v15.add(idx)
            add_result(
                fused,
                "residue",
                "high",
                b,
                ["current_best", "v15_residue_specialist"],
                "两个模型均提示残渣/泡沫/遮挡，可能影响观察。"
            )
        else:
            add_result(
                fused,
                "residue",
                "high",
                b,
                ["current_best"],
                "主模型提示残渣/泡沫/遮挡，建议复核图像清洁度。"
            )

    for i, b in enumerate(v15_res_high):
        if i in used_v15:
            continue

        add_result(
            fused,
            "residue",
            "high",
            b,
            ["v15_residue_specialist"],
            "残渣副模型提示残渣/泡沫/遮挡，建议复核图像清洁度。"
        )

    cur_res_review = [
        b for b in filt(cur, "residue", TH["current_residue_review"])
        if b["conf"] < TH["current_residue_high"]
    ]

    v15_res_review = [
        b for b in filt(v15, "residue", TH["v15_residue_review"])
        if b["conf"] < TH["v15_residue_high"]
    ]

    used = set()
    for b in cur_res_review:
        idx, ov = find_match(b, v15_res_review, used)

        if idx is not None:
            used.add(idx)
            add_result(
                fused,
                "residue",
                "low_review",
                b,
                ["current_best", "v15_residue_specialist"],
                "两个模型均有低可信残渣/遮挡提示，仅作为清洁度复核。"
            )

    # 3. V20式假阳性过滤：只降级息肉，不直接删除
    for item in fused:
        if item["class_name"] != "polyp":
            continue

        penalty, reasons = polyp_fp_penalty(img, item)
        item["fp_penalty"] = penalty
        item["fp_filter_reasons"] = reasons

        if penalty >= 5:
            item["confidence_level"] = "likely_false_positive"
            item["reason"] = "该区域更像反光、残渣、信息块、正常皱襞或边缘干扰，仅建议低优先扫看。"
        elif penalty >= 3:
            if item["confidence_level"] == "high":
                item["confidence_level"] = "medium"
                item["reason"] += " 已因干扰因素从高优先降为中优先。"
            elif item["confidence_level"] == "medium":
                item["confidence_level"] = "low_review"
                item["reason"] += " 已因干扰因素从中优先降为低优先。"

    fused = sorted(
        fused,
        key=lambda x: (
            1 if x["class_name"] == "polyp" else 0,
            x["final_conf"]
        ),
        reverse=True
    )

    return fused

def case_status(fused):
    if any(x["class_name"] == "polyp" and x["confidence_level"] == "high" for x in fused):
        return "HIGH_PRIORITY_POLYP"
    if any(x["class_name"] == "polyp" and x["confidence_level"] == "medium" for x in fused):
        return "MEDIUM_PRIORITY_POLYP"
    if any(x["class_name"] == "polyp" and x["confidence_level"] in ["review_only", "low_review"] for x in fused):
        return "POLYP_REVIEW"
    if any(x["class_name"] == "polyp" and x["confidence_level"] == "likely_false_positive" for x in fused):
        return "LIKELY_FALSE_POSITIVE"
    if any(x["class_name"] == "residue" and x["confidence_level"] == "high" for x in fused):
        return "RESIDUE_HIGH"
    if any(x["class_name"] == "residue" for x in fused):
        return "CLEANLINESS_REVIEW"
    return "NO_CLEAR_FINDING"

def build_advice(status, fused):
    advice = []

    if status == "HIGH_PRIORITY_POLYP":
        advice.append("发现高优先疑似息肉复核区域，建议医生优先查看。")
    elif status == "MEDIUM_PRIORITY_POLYP":
        advice.append("发现中优先疑似息肉复核区域，建议医生复核。")
    elif status == "POLYP_REVIEW":
        advice.append("存在低可信或单模型疑似息肉提示，仅建议医生快速复核。")
    elif status == "LIKELY_FALSE_POSITIVE":
        advice.append("存在疑似干扰区域，更像反光、残渣、正常皱襞或边缘结构，不建议作为明确息肉结论。")
    elif status == "RESIDUE_HIGH":
        advice.append("发现残渣、泡沫或遮挡提示，可能影响病灶观察。")
    elif status == "CLEANLINESS_REVIEW":
        advice.append("存在低可信清洁度复核提示。")
    else:
        advice.append("当前图片未发现明确息肉或残渣提示，但仍需结合完整内镜检查过程和医生判断。")

    advice.append(DISCLAIMER)
    return advice

def draw_results(image_path, fused, status, out_path):
    img = cv2.imread(str(image_path))

    if img is None:
        return False

    h, w = img.shape[:2]

    cv2.rectangle(img, (5, 5), (min(w - 5, 700), 48), (0, 0, 0), -1)

    title_color = (0, 255, 0)

    if status == "HIGH_PRIORITY_POLYP":
        title_color = (0, 0, 255)
    elif status == "MEDIUM_PRIORITY_POLYP":
        title_color = (0, 128, 255)
    elif status == "POLYP_REVIEW":
        title_color = (255, 0, 255)
    elif status in ["RESIDUE_HIGH", "CLEANLINESS_REVIEW"]:
        title_color = (0, 255, 255)
    elif status == "LIKELY_FALSE_POSITIVE":
        title_color = (160, 160, 160)

    cv2.putText(
        img,
        f"V24: {status}",
        (12, 34),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.85,
        title_color,
        2,
        cv2.LINE_AA,
    )

    for item in fused:
        box = item["box"]
        x1, y1, x2, y2 = box_to_pixel(box, w, h)

        cls = item["class_name"]
        level = item["confidence_level"]
        conf = item["final_conf"]

        if cls == "polyp":
            if level == "high":
                color = (0, 0, 255)
            elif level == "medium":
                color = (0, 128, 255)
            elif level == "likely_false_positive":
                color = (160, 160, 160)
            else:
                color = (255, 0, 255)
        else:
            color = (0, 255, 255)

        label = f"{cls} {level} {conf:.2f}"

        cv2.rectangle(img, (x1, y1), (x2, y2), color, 2)
        cv2.putText(
            img,
            label,
            (x1, max(22, y1 - 8)),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.52,
            color,
            2,
            cv2.LINE_AA,
        )

    out_path.parent.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(out_path), img)
    return True

def write_html(out_dir, rows):
    html = out_dir / "index_v24.html"

    parts = []
    parts.append("<html><head><meta charset='utf-8'><title>V24 Endoscopy Ensemble</title></head><body>")
    parts.append("<h2>V24 内镜息肉/残渣融合检测结果</h2>")
    parts.append("<p>主模型 current_best + V23息肉专用副模型 + V15残渣副模型。AI结果仅供医生复核参考，不作为独立诊断结论。</p>")
    parts.append("<table border='1' cellspacing='0' cellpadding='6'>")
    parts.append("<tr><th>序号</th><th>状态</th><th>最大置信度</th><th>标注图</th><th>建议</th><th>原图</th></tr>")

    for r in rows:
        try:
            rel = Path(r["annotated_image"]).relative_to(out_dir).as_posix()
        except Exception:
            rel = r["annotated_image"]

        parts.append(
            f"<tr><td>{r['index']}</td><td>{r['status']}</td><td>{r['max_conf']}</td>"
            f"<td><a href='{rel}'><img src='{rel}' width='320'></a></td>"
            f"<td>{r['advice']}</td><td>{r['image']}</td></tr>"
        )

    parts.append("</table></body></html>")
    html.write_text("\n".join(parts), encoding="utf-8")

    return html

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", required=True, help="图片或文件夹路径")
    parser.add_argument("--limit", type=int, default=0, help="限制处理张数，0表示不限制")
    parser.add_argument("--cpu", action="store_true")
    parser.add_argument("--imgsz", type=int, default=768)
    args = parser.parse_args()

    input_path = Path(args.input)
    images = image_files(input_path)

    if args.limit and args.limit > 0:
        images = images[:args.limit]

    if not images:
        raise FileNotFoundError(f"没有找到图片: {input_path}")

    if not MODEL_CURRENT.exists():
        raise FileNotFoundError(f"找不到主模型: {MODEL_CURRENT}")

    if not MODEL_POLYP_SPECIALIST.exists():
        raise FileNotFoundError(f"找不到V23息肉副模型: {MODEL_POLYP_SPECIALIST}")

    device = "cpu" if args.cpu else (0 if torch.cuda.is_available() else "cpu")

    run_dir = OUT_ROOT / ("run_" + time.strftime("%Y%m%d_%H%M%S"))
    ann_dir = run_dir / "annotated"
    json_dir = run_dir / "json"

    ann_dir.mkdir(parents=True, exist_ok=True)
    json_dir.mkdir(parents=True, exist_ok=True)

    print("=" * 70)
    print("V24 ENDOSCOPY ENSEMBLE RUNTIME")
    print(f"input: {input_path}")
    print(f"images: {len(images)}")
    print(f"device: {device}")
    print(f"imgsz: {args.imgsz}")
    print(f"out: {run_dir}")
    print("=" * 70)

    model_current = load_model(MODEL_CURRENT, required=True)
    model_v23 = load_model(MODEL_POLYP_SPECIALIST, required=True)
    model_v15 = load_model(MODEL_RESIDUE_SPECIALIST, required=False)

    rows = []
    counts = {}

    for idx, img_path in enumerate(images, 1):
        print(f"[{idx}/{len(images)}] 检测: {img_path}", flush=True)

        img = cv2.imread(str(img_path))
        if img is None:
            continue

        pred_current = predict_one(model_current, "current_best", img_path, device, args.imgsz)
        pred_v23 = predict_one(model_v23, "polyp_specialist_v23", img_path, device, args.imgsz)
        pred_v15 = predict_one(model_v15, "v15_residue_specialist", img_path, device, args.imgsz) if model_v15 else []

        fused = fuse_results(img, pred_current, pred_v23, pred_v15)
        status = case_status(fused)
        advice = build_advice(status, fused)

        counts[status] = counts.get(status, 0) + 1

        out_img = ann_dir / f"{idx:05d}_{status}_{img_path.stem}.jpg"
        out_json = json_dir / f"{idx:05d}_{status}_{img_path.stem}.json"

        draw_ok = draw_results(img_path, fused, status, out_img)

        result = {
            "image": str(img_path),
            "status": status,
            "models": {
                "current_best": str(MODEL_CURRENT),
                "polyp_specialist_v23": str(MODEL_POLYP_SPECIALIST),
                "residue_specialist_v15": str(MODEL_RESIDUE_SPECIALIST),
            },
            "thresholds": TH,
            "raw_predictions": {
                "current_best": pred_current,
                "polyp_specialist_v23": pred_v23,
                "v15_residue_specialist": pred_v15,
            },
            "fused_results": fused,
            "advice": advice,
            "annotated_image": str(out_img),
            "draw_ok": draw_ok,
            "disclaimer": DISCLAIMER,
        }

        out_json.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")

        rows.append({
            "index": idx,
            "image": str(img_path),
            "status": status,
            "max_conf": max([x["final_conf"] for x in fused], default=0.0),
            "fused_count": len(fused),
            "advice": "；".join(advice),
            "annotated_image": str(out_img),
            "json": str(out_json),
            "draw_ok": draw_ok,
        })

    csv_path = run_dir / "summary_v24.csv"

    with csv_path.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(
            f,
            fieldnames=[
                "index",
                "image",
                "status",
                "max_conf",
                "fused_count",
                "advice",
                "annotated_image",
                "json",
                "draw_ok",
            ],
        )
        writer.writeheader()
        writer.writerows(rows)

    html_path = write_html(run_dir, rows)

    summary = {
        "run_dir": str(run_dir),
        "total": len(rows),
        "status_counts": counts,
        "summary_csv": str(csv_path),
        "index_html": str(html_path),
        "note": "V24融合 current_best + V23息肉专用副模型 + V15残渣副模型，不训练、不覆盖模型。",
        "disclaimer": DISCLAIMER,
    }

    summary_path = run_dir / "run_summary_v24.json"
    summary_path.write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")

    print("")
    print("=" * 70)
    print("V24 检测完成")
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    print("=" * 70)

if __name__ == "__main__":
    main()
