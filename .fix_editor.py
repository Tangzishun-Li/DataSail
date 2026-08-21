#!/usr/bin/env python3
"""Resolve FormEditorPage.tsx 3 conflicts (git apply --3way markers).
ours = P7-1 tree (new baseline), theirs = old HEAD (P7-4 QR btn + P7-5 sync panel)."""
path = "/Users/litz/codespace/DataSail/.worktrees/t_75f37676/frontend/src/pages/form/FormEditorPage.tsx"
src = open(path, encoding="utf-8").read()

# ── Conflict 1: comment line ──
c1_old = """<<<<<<< ours
=======
        // P6-3: 加载表单设置
>>>>>>> theirs
"""
c1_new = """        // P6-3: 加载表单设置
"""
assert c1_old in src
src = src.replace(c1_old, c1_new)

# ── Conflict 2: toolbar — keep ours' buttons, append theirs' QR button ──
i = src.index("<<<<<<< ours\n          {/* 数据归档 */}")
mid = src.index("\n=======\n", i)
j = src.index("\n>>>>>>> theirs\n", mid)
ours_block = src[i + len("<<<<<<< ours\n"): mid]
theirs_block = src[mid + len("\n=======\n"): j]
assert "QR 码" in theirs_block
src = src[:i] + ours_block + "\n\n" + theirs_block.lstrip("\n") + src[j + len("\n>>>>>>> theirs\n"):]

# ── Conflict 3: right panel — P7-1 property panel (with formSettings) + P7-5 sync panel ──
c3_old_start = "<<<<<<< ours\n            {/* 右侧：属性面板 */}"
i = src.index(c3_old_start)
j = src.index(">>>>>>> theirs\n", i)
end_of_marker = j + len(">>>>>>> theirs\n")
ours_side = src[i + len("<<<<<<< ours\n"): src.index("\n=======\n", i)]
theirs_side = src[src.index("\n=======\n", i) + len("\n=======\n"): j]
assert "FormSyncConfigPanel" in theirs_side

merged = """            {/* 右侧：属性面板（无选中字段时显示表单设置）+ 数据同步 */}
            <div className="flex w-[280px] shrink-0 flex-col border-l border-[var(--border)] bg-[var(--bg-card)]">
              <div className="min-h-0 flex-1 overflow-y-auto">
""" + \
    "\n".join(l for l in ours_side.splitlines() if not l.startswith("<<<<<<<")) .replace(
        '            <FieldPropertyPanel',
        '                <FieldPropertyPanel'
    ) + """
              </div>
              <FormSyncConfigPanel formId={formId} fields={definition.fields} />
"""
# fix indentation of the ours-side FieldPropertyPanel block lines (+2 spaces)
lines = []
for l in ours_side.splitlines():
    if l.strip().startswith("{/*") or l.strip().startswith("<div"):
        continue  # replaced by our own header/div
    if l.strip() == "</div>" if False else False:
        continue
    lines.append(l)
body = "\n".join(lines)
# indent body lines by 2 spaces (they were at 12/14, target 14/16)
body_indented = "\n".join(("  " + l) if l.strip() else l for l in body.splitlines())
merged = """            {/* 右侧：属性面板（无选中字段时显示表单设置）+ 数据同步 */}
            <div className="flex w-[280px] shrink-0 flex-col border-l border-[var(--border)] bg-[var(--bg-card)]">
              <div className="min-h-0 flex-1 overflow-y-auto">
""" + body_indented + """
              </div>
              <FormSyncConfigPanel formId={formId} fields={definition.fields} />
"""
src = src[:i] + merged + src[end_of_marker:]

open(path, "w", encoding="utf-8").write(src)
print("markers left:", src.count("<<<<<<<"), src.count(">>>>>>>"))
