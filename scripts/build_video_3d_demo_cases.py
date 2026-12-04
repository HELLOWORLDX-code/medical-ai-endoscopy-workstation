from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LIBRARY_PATH = ROOT / "workstation-desktop" / "src" / "data" / "competition-case-library.json"
DEMO_CASES_PATH = ROOT / "workstation-desktop" / "src" / "data" / "image-3d-demo-cases.json"
PUBLIC_IMAGE_ROOT = ROOT / "workstation-desktop" / "public" / "image-3d-demo" / "images"


def main() -> None:
    library = json.loads(LIBRARY_PATH.read_text(encoding="utf-8"))
    existing = json.loads(DEMO_CASES_PATH.read_text(encoding="utf-8"))
    existing_by_id = {str(item.get("id", "")): item for item in existing}
    image_cases = [
        item for item in existing if not str(item.get("id", "")).startswith("video-demo-")
    ]
    video_cases = []

    for case in library["cases"]:
        if case["media"]["kind"] != "video":
            continue
        token = case["match_token"]
        image_file = f"video_keyframe_{token}.jpg"
        if not (PUBLIC_IMAGE_ROOT / image_file).is_file():
            raise RuntimeError(f"缺少视频代表帧：{image_file}")
        case_id = f"video-demo-{case['case_id'].lower()}"
        previous_scene = existing_by_id.get(case_id, {}).get("scene", {})

        # These public videos have category labels but no frame-level masks or
        # geometric truth. Use the representative frame as lumen texture only.
        # Never manufacture a lesion position, mask, depth, or protrusion.
        video_cases.append(
            {
                "id": case_id,
                "title": f"{case['display_name']}代表帧空间预览",
                "matchToken": token,
                "imageFile": image_file,
                "imageUrl": f"/image-3d-demo/images/{image_file}",
                "maskUrl": "",
                "sourceDataset": case["media"]["source_dataset"],
                "sourceLicense": case["media"]["source_license"],
                "sourceFile": case["media"]["file_name"],
                "scene": {
                    "centerX": 0.5,
                    "centerY": 0.5,
                    "areaRatio": 0.0,
                    "aspectRatio": float(previous_scene.get("aspectRatio", 16 / 9)),
                    "circularity": 0.0,
                    "solidity": 0.0,
                    "lesionDepth": 0.0,
                    "wallCurvature": 0.42,
                    "bendX": 0.0,
                    "bendY": 0.0,
                    "warmth": 0.06,
                    "brightness": float(previous_scene.get("brightness", 0.45)),
                },
            }
        )

    DEMO_CASES_PATH.write_text(
        json.dumps(image_cases + video_cases, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"已写入 {len(image_cases)} 个单图场景和 {len(video_cases)} 个视频代表帧场景。")


if __name__ == "__main__":
    main()
