#!/usr/bin/env python3
"""H5 主题前置：把 tsx 散落硬编码色值收敛为语义 token（roadmap #6 前置依赖）。

只处理 `(text|bg|border)-[#hex(/NN)?]` 形态的 className 任意值；
from-/to-/via- 渐变色与 /NN 低透明度装饰 tint（sky/pink/teal 等）保留字面量（双主题均可用）。
"""
import re
import sys
from pathlib import Path

ROOT = Path('/Users/litz/codespace/DataSail/.worktrees/t_f847fe18/frontend/src')

BG = {
    '151517': 'bg0', '161618': 'bg0', '1a1a1e': 'bg1', '1b1b20': 'bg1',
    '1c1c1f': 'bg1', '1e1e22': 'bg1', '1f1f23': 'bg1', '232327': 'bg2',
    '26262b': 'bg2', '2b2b30': 'bg3', '2b2b31': 'bg-input', '3a3a41': 'border-strong',
    '333338': 'border', '3b82f6': 'accent', '2563eb': 'accent-active',
    '60a5fa': 'accent-hover', 'ef4444': 'danger', '22c55e': 'ok',
    'f59e0b': 'warn', 'fcd34d': 'warn', '16a34a': 'ok-dim', '4ade80': 'ok',
    '93c5fd': 'accent-hover', 'f87171': 'danger',
}
BORDER = {
    '333338': 'border', '26262b': 'border', '2a2a2f': 'border', '2a2a30': 'border',
    '3a3a41': 'border-strong', '4a4a52': 'border-strong', 'ef4444': 'danger',
    '3b82f6': 'accent', 'f59e0b': 'warn', '22c55e': 'ok', 'fcd34d': 'warn',
}
TEXT = {
    '6f6f78': 'text-3', 'a1a1aa': 'text-2', '8a8a92': 'text-3', 'c9c9d1': 'text-2',
    '52525b': 'text-2', '4a4a52': 'text-3', 'e4e4e7': 'text', 'd4d4d8': 'text',
    'fca5a5': 'text-danger', 'f87171': 'text-danger', 'fecaca': 'text-danger',
    '86efac': 'text-ok', '4ade80': 'text-ok', 'bbf7d0': 'text-ok',
    'fcd34d': 'text-warn', 'fbbf24': 'text-warn', 'fdba74': 'text-warn',
    'f59e0b': 'text-warn', '93c5fd': 'text-info', 'bfdbfe': 'text-info',
    '7dd3fc': 'text-info', '38bdf8': 'text-info', 'c4b5fd': 'text-violet',
    '5eead4': 'text-teal', 'f9a8d4': 'text-pink', '60a5fa': 'accent-hover',
    '3b82f6': 'accent', '22c55e': 'ok', 'ef4444': 'danger',
}

MAPS = {'bg': BG, 'border': BORDER, 'text': TEXT}

pat_cache = {}
def pat_for(prop, hexv):
    key = (prop, hexv)
    if key not in pat_cache:
        pat_cache[key] = re.compile(rf'(?<![\w-]){prop}-\[#{hexv}(/\d+)?\]', re.IGNORECASE)
    return pat_cache[key]

total = 0
changed_files = []
for f in sorted(ROOT.rglob('*.tsx')):
    src = f.read_text(encoding='utf-8')
    out = src
    hits = 0
    for prop, m in MAPS.items():
        for hexv, token in m.items():
            out, n = pat_for(prop, hexv).subn(
                lambda mo: f'{prop}-[var(--{token}){mo.group(1) or ""}]', out)
            hits += n
    if out != src:
        f.write_text(out, encoding='utf-8')
        changed_files.append((str(f.relative_to(ROOT)), hits))
        total += hits

print(f'changed files: {len(changed_files)}, total replacements: {total}')
for name, n in changed_files:
    print(f'  {n:4d}  {name}')
