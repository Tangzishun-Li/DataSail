"""Build the Windows x64 package from the locked backend and compiled Web app."""
import argparse
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import tomllib
import zipfile

if __package__:
    from .prepare_guide import TABLES
else:
    from prepare_guide import TABLES

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
WEB = ROOT / "frontend"
RELEASE = ROOT / "dist" / "release"
VERSION = tomllib.loads((BACKEND / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]


def run(*args, cwd=ROOT):
    subprocess.run(args, cwd=cwd, check=True)


def copy_python(destination: Path):
    cache = ROOT / ".build.local" / "portable-runtime"
    run("uv", "python", "install", "3.12", "--install-dir", cache, "--no-bin", "--no-registry")
    source = cache / "cpython-3.12-windows-x86_64-none"
    destination.mkdir()
    for filename in (
        "python.exe", "python3.dll", "python312.dll", "vcruntime140.dll",
        "vcruntime140_1.dll", "LICENSE.txt",
    ):
        shutil.copy2(source / filename, destination)
    for folder in ("DLLs", "Lib"):
        shutil.copytree(
            source / folder, destination / folder,
            ignore=shutil.ignore_patterns("site-packages", "ensurepip", "__pycache__", "*.pyc"),
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--use-built-web", action="store_true", help="Reuse an existing frontend/dist")
    parser.add_argument("--output-dir", type=Path, default=RELEASE,
                        help="Write to a separate folder to keep previous packages intact")
    args = parser.parse_args()
    if sys.platform != "win32" or sys.maxsize < 2**32:
        parser.error("Run on 64-bit Windows with uv, Python 3.12+ and npm")
    if not args.use_built_web:
        run("npm.cmd", "ci", cwd=WEB)
        run("npm.cmd", "run", "build", cwd=WEB)
    if not (WEB / "dist" / "index.html").is_file():
        parser.error("Missing frontend/dist/index.html")

    release = args.output_dir.resolve()
    release.mkdir(parents=True, exist_ok=True)
    name = f"DataSail-{VERSION}-windows-x64-portable"
    with TemporaryDirectory(dir=release) as tmp:
        base = Path(tmp)
        stage = base / "DataSail"
        stage.mkdir()
        python = stage / "python"
        copy_python(python)
        requirements = base / "requirements.txt"
        run("uv", "export", "--locked", "--no-dev", "--no-emit-project", "--quiet",
            "--output-file", requirements, cwd=BACKEND)
        run("uv", "pip", "install", "--python", python / "python.exe",
            "--target", python / "Lib" / "site-packages", "--no-deps", "--require-hashes",
            "--only-binary", ":all:", "--link-mode", "copy", "-r", requirements)

        # Copy application source only. Never package a working database, credentials or logs.
        for path in (BACKEND / "app").rglob("*.py"):
            target = stage / "backend" / path.relative_to(BACKEND)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, target)
        shutil.copytree(WEB / "dist", stage / "frontend" / "dist")
        shutil.copy2(ROOT / "LICENSE", stage)
        for file in TABLES:
            shutil.copy2(ROOT / "examples" / "quickstart" / file, stage)
        for file in ("launch.py", "Run-DataSail.cmd", "使用说明.txt"):
            shutil.copy2(ROOT / "scripts" / "portable" / file, stage)
        run(python / "python.exe", "-I", "-B", "launch.py", "--help", cwd=stage)

        archive = Path(shutil.make_archive(str(base / name), "zip", base, stage.name))
        with zipfile.ZipFile(archive) as package:
            bad = package.testzip()
            if bad:
                raise RuntimeError(f"Corrupt ZIP member: {bad}")
        output = release / archive.name
        archive.replace(output)
        print(f"Built {output} ({output.stat().st_size / 1024**2:.1f} MiB)")


if __name__ == "__main__":
    main()
