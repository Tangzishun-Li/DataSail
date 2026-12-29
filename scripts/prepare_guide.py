"""从公开图册生成可独立分发的图文指南素材。只在换图、换样表时运行。"""
from __future__ import annotations

import argparse
import re
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
GUIDE = ROOT / "frontend" / "public" / "guide"
TABLES = ("store-orders.csv", "store-orders-issues.csv", "store-orders-zero.csv", "store-orders-next.csv", "store-inventory.csv")


def images() -> list[str]:
    page = (GUIDE / "index.html").read_text(encoding="utf-8")
    return sorted(set(re.findall(r'src="media/([a-z0-9-]+\.webp)"', page)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ffmpeg", default="ffmpeg", help="带 libwebp 的 FFmpeg 路径")
    parser.add_argument("--only", nargs="+", help="只更新所列截图，填图册中的文件名，不含 .png")
    parser.add_argument("--panels", type=Path, help="capture_guide.py 生成的 panels 目录，用于正文中的 CSV 导入步骤和原表定位")
    args = parser.parse_args()
    assets = ROOT / "docs" / "assets"
    target = GUIDE / "media"
    target.mkdir(parents=True, exist_ok=True)
    selected = images()
    if args.only:
        requested = {stem + ".webp" for stem in args.only}
        if unknown := requested.difference(selected):
            parser.error("指南未引用 " + ", ".join(sorted(unknown)))
        selected = sorted(requested)
    with TemporaryDirectory(dir=target) as folder:
        stage = Path(folder)
        for name in selected:
            png = Path(name).with_suffix(".png")
            source = assets / "tour" / png
            if not source.exists():
                source = assets / png
            if not source.resolve(strict=True).is_relative_to(assets):
                raise ValueError(f"截图位于图册之外 {name}")
            if args.panels and png.stem in {"import-sheet", "import-mapping", "import-fix", "import-preview", "error-recovery"}:
                source = (args.panels / png).resolve(strict=True)
                if not source.is_relative_to(args.panels.resolve()):
                    raise ValueError(f"截图位于取景目录之外 {name}")
            subprocess.run([
                args.ffmpeg, "-loglevel", "error", "-i", source,
                "-vf", "scale='min(1728,iw)':-2:flags=lanczos",
                "-c:v", "libwebp", "-quality", "92", "-compression_level", "5",
                "-frames:v", "1", stage / name,
            ], check=True)
        for name in TABLES:
            source = ROOT / "examples" / "quickstart" / name
            if not source.resolve(strict=True).is_relative_to(ROOT / "examples"):
                raise ValueError(f"样表位于示例目录之外 {name}")
            shutil.copyfile(source, stage / name)
        for name in (*selected, *TABLES):
            (stage / name).replace(target / name)
        print(f"指南已同步 {len(selected)} 张截图和 {len(TABLES)} 份示例。")


if __name__ == "__main__":
    main()
