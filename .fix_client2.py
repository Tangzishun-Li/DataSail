#!/usr/bin/env python3
"""Move the misplaced P7-5 sync methods out of formAuditApi into formsApi."""
path = "/Users/litz/codespace/DataSail/.worktrees/t_75f37676/frontend/src/api/client.ts"
src = open(path, encoding="utf-8").read()

start_marker = "  },  // ── P7-5 数据同步 ──\n"
end_marker = "      `/api/forms/${id}/sync/configs/${configId}/test`, { method: 'POST' },\n    ),\n"

i = src.index(start_marker)
j = src.index(end_marker) + len(end_marker)
block = src[i + len("  },") : j]  # keep leading "\n  // ── P7-5..." style
# Rebuild clean block: starts with the comment line
block_clean = block.lstrip(",")
if not block_clean.startswith("\n"):
    block_clean = "\n" + block_clean
# Remove from formAuditApi; restore its proper close
src_fixed = src[:i] + "  },\n" + src[j:]

# Insert into formsApi before its closing brace (after retentionCleanup line)
anchor = "  retentionCleanup: () => api<{ deleted: number }>('/api/forms/retention/cleanup', { method: 'POST' }),\n}"
k = src_fixed.index(anchor) + len(anchor) - len("}")
out = src_fixed[:k] + block_clean.rstrip("\n") + "\n" + src_fixed[k:]
open(path, "w", encoding="utf-8").write(out)

# sanity
import re
fa = out.index("export const formAuditApi")
fs_end = out.index("retentionCleanup")
assert "getSyncConfig" not in out[fa:], "sync methods still inside formAuditApi region"
print("moved OK; getSyncConfig now after formsApi start:", out.index("getSyncConfig") > out.index("export const formsApi"))
