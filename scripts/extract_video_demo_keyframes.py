from __future__ import annotations

import json
from pathlib import Path

import cv2
import numpy as np


ROOT = Path(__file__).resolve().parents[1]
LIBRARY_PATH = ROOT / "workstation-desktop" / "src" / "data" / "competition-case-library.json"
VIDEO_ROOT = ROOT / "competition_demo_assets" / "videos_webview"
OUTPUT_ROOT = ROOT / "workstation-desktop" / "public" / "image-3d-demo" / "images"
CONTACT_ROOT = ROOT / "competition_demo_assets" / "video_3d_demo" / "keyframe_contact_sheets"
CURATED_FRACTIONS = {
    "ced5f4a7-a68a-4133-be88-2f1f6dd1ea1b": 0.31,
    "d6d48664-0d4f-48a1-a88f-c58e167f5212": 0.77,
    "d711a386-407f-4200-a355-f14fd3f0af83": 0.39,
}


def representative_frame(video_path: Path, token: str):
    capture = cv2.VideoCapture(str(video_path))
    if not capture.isOpened():
        raise RuntimeError(f"无法打开视频：{video_path}")
    frame_count = max(1, int(capture.get(cv2.CAP_PROP_FRAME_COUNT)))
    curated_fraction = CURATED_FRACTIONS.get(token)
    candidate_indexes = [int(frame_count * curated_fraction)] if curated_fraction is not None else [
        int(frame_count * 0.5),
        int(frame_count * 0.35),
        int(frame_count * 0.65),
        int(frame_count * 0.2),
        int(frame_count * 0.8),
    ]
    best_frame = None
    best_score = -1.0
    for index in candidate_indexes:
        capture.set(cv2.CAP_PROP_POS_FRAMES, min(frame_count - 1, index))
        ok, frame = capture.read()
        if not ok or frame is None:
            continue
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        sharpness = float(cv2.Laplacian(gray, cv2.CV_64F).var())
        dark_ratio = float((gray < 18).mean())
        bright_ratio = float((gray > 245).mean())
        score = sharpness - 180.0 * dark_ratio - 110.0 * bright_ratio
        if score > best_score:
            best_score = score
            best_frame = frame
    capture.release()
    if best_frame is None:
        raise RuntimeError(f"视频中没有可读取帧：{video_path}")
    return best_frame


def write_contact_sheet(video_path: Path, target: Path) -> None:
    capture = cv2.VideoCapture(str(video_path))
    if not capture.isOpened():
        raise RuntimeError(f"无法打开视频：{video_path}")
    frame_count = max(1, int(capture.get(cv2.CAP_PROP_FRAME_COUNT)))
    tiles = []
    for index, fraction in enumerate(np.linspace(0.08, 0.92, 12), start=1):
        capture.set(cv2.CAP_PROP_POS_FRAMES, min(frame_count - 1, int(frame_count * fraction)))
        ok, frame = capture.read()
        if not ok or frame is None:
            continue
        frame = cv2.resize(frame, (320, 240), interpolation=cv2.INTER_AREA)
        cv2.rectangle(frame, (0, 0), (80, 28), (8, 12, 18), -1)
        cv2.putText(frame, f"{index:02d}", (10, 21), cv2.FONT_HERSHEY_SIMPLEX, 0.62, (255, 255, 255), 2, cv2.LINE_AA)
        tiles.append(frame)
    capture.release()
    if not tiles:
        return
    while len(tiles) < 12:
        tiles.append(np.zeros_like(tiles[0]))
    rows = [cv2.hconcat(tiles[offset:offset + 4]) for offset in range(0, 12, 4)]
    target.parent.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(target), cv2.vconcat(rows), [cv2.IMWRITE_JPEG_QUALITY, 92])


def main() -> None:
    library = json.loads(LIBRARY_PATH.read_text(encoding="utf-8"))
    OUTPUT_ROOT.mkdir(parents=True, exist_ok=True)
    CONTACT_ROOT.mkdir(parents=True, exist_ok=True)
    created = 0
    for case in library["cases"]:
        media = case["media"]
        if media["kind"] != "video":
            continue
        token = case["match_token"]
        source = VIDEO_ROOT / media["file_name"]
        target = OUTPUT_ROOT / f"video_keyframe_{token}.jpg"
        frame = representative_frame(source, token)
        if not cv2.imwrite(str(target), frame, [cv2.IMWRITE_JPEG_QUALITY, 94]):
            raise RuntimeError(f"无法写入代表帧：{target}")
        write_contact_sheet(source, CONTACT_ROOT / f"{token}.jpg")
        created += 1
    print(f"已生成 {created} 个视频病例代表帧：{OUTPUT_ROOT}")


if __name__ == "__main__":
    main()
