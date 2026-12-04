from __future__ import annotations

import argparse
from pathlib import Path

from PIL import Image


WINDOWS_PNG_SIZES = {
    "32x32.png": 32,
    "64x64.png": 64,
    "128x128.png": 128,
    "128x128@2x.png": 256,
    "icon.png": 512,
    "Square30x30Logo.png": 30,
    "Square44x44Logo.png": 44,
    "Square71x71Logo.png": 71,
    "Square89x89Logo.png": 89,
    "Square107x107Logo.png": 107,
    "Square142x142Logo.png": 142,
    "Square150x150Logo.png": 150,
    "Square284x284Logo.png": 284,
    "Square310x310Logo.png": 310,
    "StoreLogo.png": 50,
}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Generate desktop icon assets.")
    parser.add_argument("source", type=Path, help="Square transparent PNG source.")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    desktop_root = Path(__file__).resolve().parents[1]
    project_root = desktop_root.parent
    icon_dir = desktop_root / "src-tauri" / "icons"
    assets_dir = project_root / "assets"
    public_dir = desktop_root / "public"
    preview_path = desktop_root / "design" / "brand" / "medical-ai-workstation-icon-preview.png"

    source = args.source.resolve()
    image = Image.open(source).convert("RGBA")
    if image.width != image.height:
        raise ValueError(f"Icon source must be square, got {image.size}")

    def resized(size: int) -> Image.Image:
        return image.resize((size, size), Image.Resampling.LANCZOS)

    for name, size in WINDOWS_PNG_SIZES.items():
        resized(size).save(icon_dir / name, optimize=True)

    ico_sizes = [(16, 16), (20, 20), (24, 24), (32, 32), (40, 40), (48, 48), (64, 64), (128, 128), (256, 256)]
    resized(256).save(icon_dir / "icon.ico", format="ICO", sizes=ico_sizes)
    resized(1024).save(icon_dir / "icon.icns", format="ICNS")

    resized(512).save(assets_dir / "gerd_icon.png", optimize=True)
    resized(512).save(assets_dir / "gerd_icon_preview.png", optimize=True)
    resized(256).save(assets_dir / "gerd_icon.ico", format="ICO", sizes=ico_sizes)
    resized(256).save(public_dir / "favicon.ico", format="ICO", sizes=ico_sizes)

    preview = Image.new("RGB", (920, 360), "#0B0D10")
    for x, size in ((40, 256), (360, 96), (540, 48), (650, 32)):
        tile = resized(size)
        preview.paste(tile, (x, (360 - size) // 2), tile)
    preview.save(preview_path, optimize=True)

    alpha = image.getchannel("A")
    corners = (
        alpha.getpixel((0, 0)),
        alpha.getpixel((image.width - 1, 0)),
        alpha.getpixel((0, image.height - 1)),
        alpha.getpixel((image.width - 1, image.height - 1)),
    )
    print(
        f"Generated {len(WINDOWS_PNG_SIZES)} PNG assets plus ICO, ICNS, "
        f"favicon, and preview from {source}"
    )
    print(f"Source size={image.size}, alpha={alpha.getextrema()}, corner alpha={corners}")


if __name__ == "__main__":
    main()
