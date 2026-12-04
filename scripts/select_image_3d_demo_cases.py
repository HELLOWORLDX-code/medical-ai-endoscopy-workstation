from __future__ import annotations

import json
import math
import shutil
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont


ROOT = Path(__file__).resolve().parents[1]
SOURCE_ROOT = ROOT / "competition_demo_assets" / "image_3d_source" / "extracted" / "segmented-images"
OUTPUT_ROOT = ROOT / "competition_demo_assets" / "单图3D演示案例"
PUBLIC_ROOT = ROOT / "workstation-desktop" / "public" / "image-3d-demo"
MANIFEST_PATH = ROOT / "workstation-desktop" / "src" / "data" / "image-3d-demo-cases.json"
SELECTED_CASE_COUNT = 29


def largest_contour(mask: np.ndarray) -> np.ndarray | None:
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    return max(contours, key=cv2.contourArea) if contours else None


def analyze(image_path: Path, mask_path: Path) -> dict | None:
    image = cv2.imread(str(image_path), cv2.IMREAD_COLOR)
    mask = cv2.imread(str(mask_path), cv2.IMREAD_GRAYSCALE)
    if image is None or mask is None:
        return None
    mask = cv2.resize(mask, (image.shape[1], image.shape[0]), interpolation=cv2.INTER_NEAREST)
    binary = np.where(mask >= 128, 255, 0).astype(np.uint8)
    contour = largest_contour(binary)
    if contour is None:
        return None
    height, width = binary.shape
    frame_area = float(width * height)
    area = float(cv2.contourArea(contour))
    area_ratio = area / frame_area
    if not 0.012 <= area_ratio <= 0.46:
        return None
    x, y, box_width, box_height = cv2.boundingRect(contour)
    moments = cv2.moments(contour)
    center_x = (moments["m10"] / moments["m00"]) / width if moments["m00"] else (x + box_width / 2) / width
    center_y = (moments["m01"] / moments["m00"]) / height if moments["m00"] else (y + box_height / 2) / height
    perimeter = float(cv2.arcLength(contour, True))
    circularity = 4 * math.pi * area / (perimeter * perimeter) if perimeter else 0.0
    hull_area = float(cv2.contourArea(cv2.convexHull(contour)))
    solidity = area / hull_area if hull_area else 0.0
    aspect_ratio = box_width / max(1.0, float(box_height))
    hsv = cv2.cvtColor(image, cv2.COLOR_BGR2HSV)
    visible = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY) > 8
    mean_hsv = hsv[visible].mean(axis=0) if np.any(visible) else hsv.reshape(-1, 3).mean(axis=0)
    mean_luma = float(cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)[visible].mean()) if np.any(visible) else 0.0
    edge_density = float(cv2.Canny(cv2.cvtColor(image, cv2.COLOR_BGR2GRAY), 60, 150)[visible].mean() / 255.0)
    border_distance = min(center_x, 1 - center_x, center_y, 1 - center_y)
    if border_distance < 0.07:
        return None
    return {
        "source": image_path.name,
        "width": width,
        "height": height,
        "area_ratio": area_ratio,
        "center_x": center_x,
        "center_y": center_y,
        "aspect_ratio": aspect_ratio,
        "circularity": circularity,
        "solidity": solidity,
        "mean_hue": float(mean_hsv[0] / 179.0),
        "mean_saturation": float(mean_hsv[1] / 255.0),
        "mean_luma": mean_luma / 255.0,
        "edge_density": edge_density,
    }


def normalized_features(records: list[dict]) -> np.ndarray:
    feature_names = [
        "area_ratio",
        "center_x",
        "center_y",
        "aspect_ratio",
        "circularity",
        "solidity",
        "mean_hue",
        "mean_saturation",
        "mean_luma",
        "edge_density",
    ]
    matrix = np.array([[record[name] for name in feature_names] for record in records], dtype=np.float64)
    lower = np.percentile(matrix, 5, axis=0)
    upper = np.percentile(matrix, 95, axis=0)
    return np.clip((matrix - lower) / np.maximum(upper - lower, 1e-6), 0, 1)


def select_diverse(records: list[dict], count: int) -> list[dict]:
    features = normalized_features(records)
    start = int(np.argmax(np.linalg.norm(features - 0.5, axis=1)))
    chosen = [start]
    distances = np.linalg.norm(features - features[start], axis=1)
    while len(chosen) < count:
        next_index = int(np.argmax(distances))
        chosen.append(next_index)
        distances = np.minimum(distances, np.linalg.norm(features - features[next_index], axis=1))
    return [records[index] for index in chosen]


def copy_cases(selected: list[dict]) -> list[dict]:
    for target in (OUTPUT_ROOT / "图片", OUTPUT_ROOT / "专家掩膜", PUBLIC_ROOT / "images", PUBLIC_ROOT / "masks"):
        target.mkdir(parents=True, exist_ok=True)
    cases = []
    for index, record in enumerate(selected, start=1):
        stem = f"单图3D案例_{index:02d}_{Path(record['source']).stem}"
        image_name = f"{stem}.jpg"
        mask_name = f"{stem}_mask.jpg"
        source_image = SOURCE_ROOT / "images" / record["source"]
        source_mask = SOURCE_ROOT / "masks" / record["source"]
        for target in (OUTPUT_ROOT / "图片" / image_name, PUBLIC_ROOT / "images" / image_name):
            shutil.copy2(source_image, target)
        for target in (OUTPUT_ROOT / "专家掩膜" / mask_name, PUBLIC_ROOT / "masks" / mask_name):
            shutil.copy2(source_mask, target)
        lesion_depth = float(np.clip(0.16 + math.sqrt(record["area_ratio"]) * 0.95, 0.22, 0.78))
        curvature = float(np.clip(0.28 + record["edge_density"] * 0.75, 0.3, 0.66))
        bend_x = float((record["center_x"] - 0.5) * 0.48)
        bend_y = float((0.5 - record["center_y"]) * 0.34)
        cases.append({
            "id": f"kvasir-seg-{index:02d}",
            "title": f"息肉形态三维示意 {index:02d}",
            "matchToken": Path(record["source"]).stem.lower(),
            "imageFile": image_name,
            "imageUrl": f"/image-3d-demo/images/{image_name}",
            "maskUrl": f"/image-3d-demo/masks/{mask_name}",
            "sourceDataset": "HyperKvasir segmented images / Kvasir-SEG",
            "sourceLicense": "CC BY 4.0；仅用于本项目比赛演示、研究和教育",
            "sourceFile": record["source"],
            "scene": {
                "centerX": round(record["center_x"], 5),
                "centerY": round(record["center_y"], 5),
                "areaRatio": round(record["area_ratio"], 6),
                "aspectRatio": round(record["aspect_ratio"], 5),
                "circularity": round(record["circularity"], 5),
                "solidity": round(record["solidity"], 5),
                "lesionDepth": round(lesion_depth, 5),
                "wallCurvature": round(curvature, 5),
                "bendX": round(bend_x, 5),
                "bendY": round(bend_y, 5),
                "warmth": round(record["mean_hue"], 5),
                "brightness": round(record["mean_luma"], 5),
            },
        })
    return cases


def make_contact_sheet(cases: list[dict]) -> None:
    tile_width, tile_height = 360, 250
    columns = 3
    rows = math.ceil(len(cases) / columns)
    sheet = Image.new("RGB", (tile_width * columns, tile_height * rows), "#0b0d10")
    draw = ImageDraw.Draw(sheet)
    font = ImageFont.load_default()
    for index, case in enumerate(cases):
        image = Image.open(OUTPUT_ROOT / "图片" / case["imageFile"]).convert("RGB")
        image.thumbnail((tile_width - 20, tile_height - 45), Image.Resampling.LANCZOS)
        left = (index % columns) * tile_width + (tile_width - image.width) // 2
        top = (index // columns) * tile_height + 8
        sheet.paste(image, (left, top))
        draw.text(((index % columns) * tile_width + 12, (index // columns + 1) * tile_height - 28), case["title"], fill="#f1f5f9", font=font)
    sheet.save(OUTPUT_ROOT / f"{len(cases)}例预览.jpg", quality=92)


def main() -> None:
    image_dir = SOURCE_ROOT / "images"
    mask_dir = SOURCE_ROOT / "masks"
    records = []
    for image_path in sorted(image_dir.glob("*.jpg")):
        mask_path = mask_dir / image_path.name
        if not mask_path.exists():
            continue
        record = analyze(image_path, mask_path)
        if record:
            records.append(record)
    if len(records) < SELECTED_CASE_COUNT:
        raise RuntimeError(f"Only {len(records)} usable image-mask pairs were found.")
    cases = copy_cases(select_diverse(records, SELECTED_CASE_COUNT))
    MANIFEST_PATH.parent.mkdir(parents=True, exist_ok=True)
    MANIFEST_PATH.write_text(json.dumps(cases, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    make_contact_sheet(cases)
    attribution = (
        "单图3D演示资料来源：HyperKvasir segmented images / Kvasir-SEG。\n"
        "许可：CC BY 4.0；本项目仅用于比赛演示、研究与教育。\n"
        "每张图片均保留对应专家分割掩膜。三维结果是基于单图纹理和掩膜的相对表面示意，"
        "不是患者真实三维重建，不提供毫米尺寸、病灶深度或手术定位。\n"
    )
    (OUTPUT_ROOT / "资料来源与使用说明.txt").write_text(attribution, encoding="utf-8")
    print(json.dumps({"usable": len(records), "selected": len(cases), "output": str(OUTPUT_ROOT)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
