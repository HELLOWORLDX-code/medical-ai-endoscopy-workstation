"""Prepare a small pilot dataset for the multi-class image classifier.

This script copies images from the local public/test folders into the
``datasets/endoscopy_multiclass`` ImageFolder layout. It does not modify the
source datasets.

The default mapping is intentionally conservative:
* PolypDB / PolypGen images -> ``polyp``
* bbps-2-3 clean colonoscopy frames -> ``normal``
* bbps-0-1 poor-prep frames -> ``low_quality``

These labels are enough to make the software load and evaluate a first pilot
classifier, but they are not a full 10-class disease model.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import random
import shutil
from pathlib import Path

from PIL import Image


ROOT = Path(__file__).resolve().parents[1]
DESKTOP = Path.home() / "Desktop"
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".bmp", ".tif", ".tiff"}
DEFAULT_SOURCES = {
    "polyp": [
        DESKTOP / "PolypDB",
        DESKTOP / "polypgen-DatasetNinja (1)" / "ds" / "img",
    ],
    "normal": [DESKTOP / "bbps-2-3"],
    "low_quality": [DESKTOP / "bbps-0-1"],
}


def iter_images(root: Path, label: str):
    if not root.exists():
        return
    for path in root.rglob("*"):
        if not path.is_file() or path.suffix.lower() not in IMAGE_EXTS:
            continue
        text = str(path).lower()
        if "__macosx" in text or "\\masks\\" in text or "/masks/" in text:
            continue
        if label == "polyp" and "polypdb" in text and "\\images\\" not in text and "/images/" not in text:
            continue
        yield path


def valid_image(path: Path) -> bool:
    try:
        with Image.open(path) as img:
            img.verify()
        return True
    except Exception:
        return False


def short_hash(path: Path) -> str:
    h = hashlib.sha1()
    h.update(str(path).encode("utf-8", errors="ignore"))
    try:
        h.update(path.read_bytes()[:1024 * 1024])
    except Exception:
        pass
    return h.hexdigest()[:12]


def source_name(path: Path) -> str:
    text = str(path).lower()
    if "polypgen" in text:
        return "polypgen_datasetninja_public"
    if "polypdb" in text:
        return "polypdb_public"
    if "bbps-0-1" in text:
        return "bbps_0_1_public_quality_poor"
    if "bbps-2-3" in text:
        return "bbps_2_3_public_quality_adequate"
    return "local_public_source"


def split_name(index: int, train_count: int, val_count: int) -> str:
    if index < train_count:
        return "train"
    if index < train_count + val_count:
        return "val"
    return "test"


def copy_class(label: str, sources: list[Path], out_root: Path, per_class: int, seed: int) -> list[dict[str, str]]:
    rng = random.Random(seed + sum(ord(ch) for ch in label))
    candidates: list[Path] = []
    seen: set[str] = set()
    for source in sources:
        for image_path in iter_images(source, label):
            if not valid_image(image_path):
                continue
            digest = short_hash(image_path)
            if digest in seen:
                continue
            seen.add(digest)
            candidates.append(image_path)
    rng.shuffle(candidates)
    selected = candidates[:per_class]
    if len(selected) < 3:
        raise RuntimeError(f"{label} 可用图片不足：{len(selected)}")

    train_count = max(1, int(len(selected) * 0.7))
    val_count = max(1, int(len(selected) * 0.15))
    rows: list[dict[str, str]] = []
    for idx, src in enumerate(selected):
        split = split_name(idx, train_count, val_count)
        target_dir = out_root / split / label
        target_dir.mkdir(parents=True, exist_ok=True)
        target_name = f"{label}_{idx:04d}_{short_hash(src)}{src.suffix.lower()}"
        target = target_dir / target_name
        shutil.copy2(src, target)
        rows.append(
            {
                "split": split,
                "label": label,
                "source": source_name(src),
                "source_hash": short_hash(src),
                "target": str(target.relative_to(out_root)),
                "note": "pilot_public_dataset_not_doctor_confirmed",
            }
        )
    return rows


def reset_output(out_root: Path) -> None:
    for split in ("train", "val", "test"):
        split_dir = out_root / split
        split_dir.mkdir(parents=True, exist_ok=True)
        for label_dir in split_dir.iterdir():
            if label_dir.is_dir():
                shutil.rmtree(label_dir)
        keep = split_dir / ".gitkeep"
        keep.write_text("", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="Prepare pilot multiclass dataset.")
    parser.add_argument("--output", default=str(ROOT / "datasets" / "endoscopy_multiclass"))
    parser.add_argument("--per-class", type=int, default=180)
    parser.add_argument("--seed", type=int, default=2026)
    parser.add_argument("--keep-existing", action="store_true", help="Do not clear existing class folders first.")
    args = parser.parse_args()

    out_root = Path(args.output)
    if not args.keep_existing:
        reset_output(out_root)

    all_rows: list[dict[str, str]] = []
    for label, sources in DEFAULT_SOURCES.items():
        rows = copy_class(label, sources, out_root, args.per_class, args.seed)
        all_rows.extend(rows)
        print(f"{label}: copied={len(rows)}")

    manifest = out_root / "pilot_manifest.csv"
    with manifest.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=["split", "label", "source", "source_hash", "target", "note"])
        writer.writeheader()
        writer.writerows(all_rows)

    card = out_root / "PILOT_MODEL_CARD.md"
    card.write_text(
        "\n".join(
            [
                "# 多病种分类试验版数据说明",
                "",
                "本数据集由本地公开/测试图片目录整理而来，仅用于训练第一版可加载的试验模型。",
                "",
                "- `polyp`：来自 PolypDB / PolypGen，表示息肉/隆起病变相关图片。",
                "- `normal`：来自 bbps-2-3，表示清洁度较好的内镜画面；不是医生确认的胃镜正常诊断。",
                "- `low_quality`：来自 bbps-0-1，表示清洁度差/质量差内镜画面。",
                "",
                "限制：该试验数据不能覆盖胃炎、糜烂、溃疡、出血、肿瘤、Barrett、静脉曲张等完整疾病谱。",
                "正式比赛或临床验证仍需中国人群/新疆本地脱敏数据和医生确认标签。",
            ]
        ),
        encoding="utf-8",
    )
    print(f"manifest={manifest}")
    print(f"model_card={card}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
