#!/usr/bin/env python3
"""Resolve client.ts conflict: keep ours block, move theirs' P7-5 sync methods
into the formsApi object (inserted before its closing brace)."""
import re

path = "/Users/litz/codespace/DataSail/.worktrees/t_75f37676/frontend/src/api/client.ts"
src = open(path, encoding="utf-8").read()

m = re.search(r"<<<<<<< ours\n(.*?)\n=======\n(.*?)\n>>>>>>> theirs\n", src, re.S)
assert m, "conflict block not found"
ours_body, theirs_body = m.group(1), m.group(2)

# The theirs block is the P7-5 sync methods (indented members) ending before the
# object's closing "}". ours block ends with formCaptchaApi export + blank line.
# Strategy: keep ours as-is; append theirs' member lines into formsApi by
# inserting them just before the "}" that closes formsApi.
# formsApi's closing brace is the first line that is exactly "}" after the
# conflict block (ours body ends with formCaptchaApi's "}" then the object "}").

resolved_head = ours_body + "\n"

# theirs_body ends with the P7-5 test method lines; the final "}" line of
# formsApi is NOT inside the conflict block (it follows >>>>>>> theirs).
# So: emit ours body, then insert theirs' members before formsApi's closing "}".
# Find formsApi closing brace: search forward from conflict end for "\n}\n"
tail_start = m.end()
close_idx = src.index("\n}\n", tail_start)
# theirs members: strip the trailing "}\n" if present (it isn't; verified)
members = theirs_body.rstrip() + "\n"
out = src[: m.start()] + resolved_head + src[tail_start:close_idx] + members + src[close_idx + 1 :]
open(path, "w", encoding="utf-8").write(out)
print("resolved. conflict markers left:", out.count("<<<<<<<"))
