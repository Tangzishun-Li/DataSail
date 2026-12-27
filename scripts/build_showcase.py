"""从已挑选的公开素材打包静态介绍页和图册，不访问本机运行目录。"""
from __future__ import annotations

import argparse
import hashlib
import re
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[1]
PUBLIC = "https://github.com/Tangzishun-Li/DataSail/blob/main/"
TABLES = ("store-orders.csv", "store-orders-next.csv")
MEDIA = re.compile(r"assets/(?:tour/)?[a-z0-9-]+\.(?:png|mp4|webm|gif)")


def archive(path: Path, entries: dict[str, Path | str]) -> str:
    with ZipFile(path, "w", ZIP_DEFLATED) as package:
        for target, source in sorted(entries.items()):
            if isinstance(source, str):
                package.writestr(target, source)
            else:
                if not source.resolve(strict=True).is_relative_to(ROOT):
                    raise ValueError(f"素材位于项目外部 {source.name}")
                package.write(source, target)
    with ZipFile(path) as package:
        invalid = package.testzip()
        if invalid:
            raise RuntimeError(f"无法完整读取 {invalid}")
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=ROOT / ".build.local" / "showcase-packs")
    target = parser.parse_args().output_dir.resolve()
    target.mkdir(parents=True, exist_ok=True)
    web = ROOT / "website"
    docs = ROOT / "docs"
    page = (web / "index.html").read_text(encoding="utf-8")
    gallery = (docs / "showcase.md").read_text(encoding="utf-8")
    public_assets = set(MEDIA.findall(page))
    gallery_assets = public_assets | set(MEDIA.findall(gallery))

    site: dict[str, Path | str] = {
        "index.html": page.replace("../docs/assets/", "assets/").replace("../examples/quickstart/", ""),
        "site.css": web / "site.css",
        "site.js": web / "site.js",
        "LICENSE": ROOT / "LICENSE",
    }
    site.update({name: docs / name for name in public_assets})
    # 保留图册与示例的相对路径。源码链接指向公开仓库。
    guide = gallery.replace("(../README.md", f"({PUBLIC}README.md").replace("(../scripts/", f"({PUBLIC}scripts/")
    media: dict[str, Path | str] = {"docs/showcase.md": guide, "LICENSE": ROOT / "LICENSE"}
    media.update({"docs/" + name: docs / name for name in gallery_assets})
    for name in TABLES:
        source = ROOT / "examples" / "quickstart" / name
        site[name] = source
        media["examples/quickstart/" + name] = source

    with TemporaryDirectory(dir=target) as folder:
        sums = []
        for name, entries in (("DataSail-Showcase.zip", site), ("DataSail-Media.zip", media)):
            tmp = Path(folder) / name
            digest = archive(tmp, entries)
            tmp.replace(target / name)
            sums.append(f"{digest}  {name}")
            print(f"{name} · {len(entries)} files")
        (target / "SHA256SUMS-showcase.txt").write_text("\n".join(sums) + "\n", encoding="ascii")


if __name__ == "__main__":
    main()
