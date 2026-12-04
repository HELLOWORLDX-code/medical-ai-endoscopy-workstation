from __future__ import annotations

import csv
import json
import os
import shutil
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
MANIFEST_PATH = ROOT / "workstation-desktop" / "src" / "data" / "competition-case-library.json"
OUTPUT_ROOT = ROOT / "competition_demo_assets" / "病例资料库"


def link_or_copy(source: Path, target: Path) -> None:
    if not source.exists():
        raise FileNotFoundError(source)
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        target.unlink()
    try:
        os.link(source, target)
    except OSError:
        shutil.copy2(source, target)


def main() -> None:
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    OUTPUT_ROOT.mkdir(parents=True, exist_ok=True)
    index_rows = []

    for case in manifest["cases"]:
        case_id = case["case_id"]
        folder = OUTPUT_ROOT / f"{case_id}_{case['display_name']}"
        for obsolete_name in (
            "01_原始资料/原始图片.jpg",
            "01_原始资料/原始图片.png",
            "01_原始资料/原始视频.mp4",
            "02_高清报告/AI辅助复核报告.png",
            "02_高清报告/AI辅助复核报告.pdf",
        ):
            obsolete = folder / obsolete_name
            if obsolete.exists():
                obsolete.unlink()
        media = case["media"]
        report = case["tabs"]["report_draft"]
        source_media = ROOT / Path(media["relative_path"])
        report_image = ROOT / Path(report["report_image"]["relative_path"])
        report_pdf = ROOT / Path(report["report_pdf"]["relative_path"])

        link_or_copy(source_media, folder / "01_原始资料" / source_media.name)
        if media.get("expert_mask"):
            expert_mask = ROOT / Path(media["expert_mask"]["relative_path"])
            link_or_copy(expert_mask, folder / "01_原始资料" / f"专家标注掩膜{expert_mask.suffix.lower()}")
        link_or_copy(report_image, folder / "02_高清报告" / report_image.name)
        link_or_copy(report_pdf, folder / "02_高清报告" / report_pdf.name)

        case_json = folder / "03_结构化数据" / "完整病例包.json"
        case_json.parent.mkdir(parents=True, exist_ok=True)
        case_json.write_text(json.dumps(case, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

        instructions = [
            f"病例编号：{case_id}",
            f"病例名称：{case['display_name']}",
            f"匹配标识：{case['match_token']}",
            f"资料类型：{'内镜图片' if media['kind'] == 'image' else '连续内镜视频'}",
            "",
            "推荐资料顺序：",
            "1. 导入 01_原始资料 中的图片或视频。",
            "2. 软件会按不可变标识载入同病例的 AI 发现、医生复核草稿、病例信息和报告草稿。",
            "3. 打开“内腔示意/空间地图”查看同病例的研究估算三维场景。",
            "4. 也可单独导入 02_高清报告 中的 PNG 或 PDF，软件会关联回本病例。",
            "",
            "医学边界：",
            case["spatial_preview"]["notice"],
            case["disclaimer"],
            "资料预填不是医生最终结论；医生姓名、毫米尺寸、病理结果和药物剂量没有来源时保持未提供。",
        ]
        (folder / "使用说明.txt").write_text("\n".join(instructions) + "\n", encoding="utf-8")
        index_rows.append({
            "病例编号": case_id,
            "病例名称": case["display_name"],
            "资料类型": "图片" if media["kind"] == "image" else "视频",
            "原始文件": media["file_name"],
            "匹配标识": case["match_token"],
            "AI复核方向": case["tabs"]["ai_findings"]["candidate_assessment"],
            "3D模式": case["spatial_preview"]["mode_label"],
            "报告PNG": report["report_image"]["file_name"],
            "报告PDF": report["report_pdf"]["file_name"],
        })

    with (OUTPUT_ROOT / "病例目录.csv").open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(index_rows[0]))
        writer.writeheader()
        writer.writerows(index_rows)

    readme = [
        "医学 AI 肠道工作站病例资料库",
        f"共 {len(index_rows)} 个完整病例：29 个专家掩膜图片病例，7 个官方类别视频病例。",
        "每个病例均包含原始资料、高清 PNG/PDF 报告、完整结构化病例包和使用说明。",
        "文件通过病例编号、UUID、完整文件名和 SHA-256 绑定，不以相似文件名猜测匹配。",
        "",
        "重要：AI结果仅供医生复核参考，不作为独立诊断结论。",
        "三维为研究估算或非计量相对场景，不代表患者真实几何、毫米尺度、病灶深度或手术定位。",
    ]
    (OUTPUT_ROOT / "README_使用说明.txt").write_text("\n".join(readme) + "\n", encoding="utf-8")
    print(f"已整理 {len(index_rows)} 个完整病例资料：{OUTPUT_ROOT}")


if __name__ == "__main__":
    main()
