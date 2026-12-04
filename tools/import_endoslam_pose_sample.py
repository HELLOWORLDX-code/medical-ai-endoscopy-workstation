"""Import a small public EndoSLAM pose-only sample for research validation.

This downloader intentionally fetches only pose rows.  It does not fetch or
process patient data, cannot create a dense reconstruction, and records that
the source coordinate unit is not clinically validated in this workstation.
"""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen


DATASET_ID = "introvoyz041/EndoSLAM"
MIRROR_URL = "https://datasets-server.huggingface.co/rows"
ORIGINAL_URL = "https://data.mendeley.com/datasets/cd2rtzm23r/1"


def fetch_pose_rows(offset: int, length: int) -> list[list[float]]:
    if offset < 0 or not 1 <= length <= 100:
        raise ValueError("length 必须位于 1 到 100，offset 不得为负数。")
    query = urlencode({"dataset": DATASET_ID, "config": "default", "split": "test", "offset": offset, "length": length})
    request = Request(f"{MIRROR_URL}?{query}", headers={"User-Agent": "EndoscopyAI-ResearchImporter/1.0"})
    with urlopen(request, timeout=20) as response:  # noqa: S310 - fixed public research endpoint
        payload = json.loads(response.read().decode("utf-8"))
    rows = payload.get("rows") if isinstance(payload, dict) else None
    if not isinstance(rows, list) or not rows:
        raise ValueError("公开姿态镜像未返回可用行。")
    values: list[list[float]] = []
    for row in rows:
        raw = row.get("row", {}).get("text") if isinstance(row, dict) else None
        try:
            matrix = [float(item) for item in str(raw).split()]
        except ValueError as exc:
            raise ValueError("公开姿态行包含无法解析的数值。") from exc
        if len(matrix) != 12 or not all(math.isfinite(item) for item in matrix):
            raise ValueError("公开姿态行不是有效的 3×4 位姿矩阵。")
        values.append(matrix)
    return values


def to_research_record(matrices: list[list[float]], offset: int) -> dict[str, object]:
    poses = []
    for index, matrix in enumerate(matrices):
        poses.append({
            "source_row": offset + index,
            "matrix_3x4": [matrix[0:4], matrix[4:8], matrix[8:12]],
            "translation_source_units": [matrix[3], matrix[7], matrix[11]],
        })
    return {
        "schema_version": 1,
        "dataset_id": "EndoSLAM_pose_only_public_mirror",
        "original_dataset_url": ORIGINAL_URL,
        "mirror_dataset_id": DATASET_ID,
        "mirror_endpoint": MIRROR_URL,
        "license_notice": "原始 EndoSLAM 数据集页面标注 CC BY 4.0；导入时必须保留来源与作者署名。",
        "purpose": "仅用于内镜深度/位姿研究管线的姿态格式和轨迹评估预演。",
        "not_included": ["paired_video_frames", "pixel_depth", "surface_ground_truth", "patient_data"],
        "coordinate_unit": "source_unit_unconfirmed_not_for_mm_measurement",
        "clinical_scope": "research_only_not_for_patient_claims",
        "poses": poses,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="导入少量公开 EndoSLAM 位姿真值行（研究用途）")
    parser.add_argument("--offset", type=int, default=0, help="公开镜像行偏移，默认 0")
    parser.add_argument("--length", type=int, default=100, help="导入行数，1-100，默认 100")
    parser.add_argument("--output", type=Path, required=True, help="本地 JSON 输出路径")
    args = parser.parse_args()
    try:
        matrices = fetch_pose_rows(args.offset, args.length)
        record = to_research_record(matrices, args.offset)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
    except (OSError, ValueError, TimeoutError) as exc:
        print(json.dumps({"imported": False, "message": str(exc)}, ensure_ascii=False))
        return 2
    print(json.dumps({"imported": True, "pose_count": len(matrices), "output": str(args.output), "clinical_scope": record["clinical_scope"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
