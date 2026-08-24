# 一次性修复 test_orgs_api.py 的 PNG_MAGIC 行（X3 卡收尾后可删）
from pathlib import Path

p = Path(__file__).resolve().parent / "tests" / "test_orgs_api.py"
lines = p.read_text(encoding="utf-8").split("\n")
idx = next(i for i, l in enumerate(lines) if l.startswith("PNG_MAGIC"))
png_magic = 'PNG_MAGIC = b"' + chr(0x89) + "PNG" + chr(13) + chr(10) + chr(26) + chr(10) + '"'
lines[idx] = png_magic
del lines[idx + 1]
p.write_text("\n".join(lines), encoding="utf-8")
print("fixed PNG_MAGIC at line", idx + 1)
