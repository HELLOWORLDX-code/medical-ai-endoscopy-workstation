from __future__ import annotations

import argparse
import json
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont


def font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for candidate in (
        Path("C:/Windows/Fonts/msyh.ttc"),
        Path("C:/Windows/Fonts/simhei.ttf"),
        Path("C:/Windows/Fonts/simsun.ttc"),
    ):
        if candidate.exists():
            return ImageFont.truetype(str(candidate), size)
    return ImageFont.load_default()


def render_report(case: dict[str, str], output: Path) -> None:
    image = Image.new("RGB", (1240, 1754), "white")
    draw = ImageDraw.Draw(image)
    title_font = font(42)
    section_font = font(29)
    body_font = font(27)
    small_font = font(22)
    draw.rectangle((0, 0, 1240, 120), fill="#0f5967")
    draw.text((55, 34), "消化内镜检查报告单", font=title_font, fill="white")
    draw.text((900, 48), "脱敏合成测试样本", font=small_font, fill="#c9eef2")
    y = 165
    for line in case["text"].splitlines():
        label, _, value = line.partition("：")
        if label in {"检查所见", "诊断意见", "原始建议"}:
            y += 18
            draw.text((58, y), label, font=section_font, fill="#0f5967")
            y += 48
            wrapped = []
            current = ""
            for character in value:
                if draw.textlength(current + character, font=body_font) > 1080:
                    wrapped.append(current)
                    current = character
                else:
                    current += character
            if current:
                wrapped.append(current)
            for row in wrapped:
                draw.text((58, y), row, font=body_font, fill="#17202a")
                y += 48
            draw.line((58, y + 8, 1182, y + 8), fill="#d7dee5", width=2)
            y += 18
        else:
            draw.text((58, y), f"{label}：", font=small_font, fill="#64748b")
            draw.text((225, y), value, font=body_font, fill="#17202a")
            y += 52
    draw.rounded_rectangle((58, 1530, 1182, 1650), radius=8, fill="#fff8e7", outline="#e5a82f", width=2)
    draw.text((82, 1552), "测试说明", font=small_font, fill="#925b00")
    draw.text((82, 1594), "本报告姓名、编号、日期、机构和内容均为虚构，仅用于软件功能测试。", font=small_font, fill="#925b00")
    output.parent.mkdir(parents=True, exist_ok=True)
    image.save(output, quality=96)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--cases", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    cases = json.loads(args.cases.read_text(encoding="utf-8"))
    for case in cases:
        render_report(case, args.output / f"{case['id']}-{case['title']}.png")
    print(f"generated={len(cases)} output={args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
