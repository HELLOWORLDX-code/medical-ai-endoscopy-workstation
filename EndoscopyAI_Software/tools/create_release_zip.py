from __future__ import annotations

from pathlib import Path
import sys
import zipfile


def create_release_zip(source: Path, destination: Path) -> None:
    source = source.resolve()
    destination = destination.resolve()
    destination.parent.mkdir(parents=True, exist_ok=True)

    paths = [source, *sorted(source.rglob("*"))]
    with zipfile.ZipFile(
        destination,
        mode="w",
        compression=zipfile.ZIP_DEFLATED,
        compresslevel=6,
        allowZip64=True,
    ) as archive:
        for path in paths:
            relative = path.relative_to(source.parent).as_posix()
            if path.is_dir():
                info = zipfile.ZipInfo(relative.rstrip("/") + "/")
                info.external_attr = 0o40755 << 16
                archive.writestr(info, b"")
            else:
                archive.write(path, relative)


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("Usage: create_release_zip.py SOURCE_FOLDER DESTINATION_ZIP")
    create_release_zip(Path(sys.argv[1]), Path(sys.argv[2]))
