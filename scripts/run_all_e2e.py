#!/usr/bin/env python3
"""全量 e2e 冒烟：串行运行 scripts/ 下全部 e2e_run*.py，汇总结果。
用法: python3 run_all_e2e.py [base] [api]
"""
import subprocess
import sys
import os
import glob

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5173"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8012"
HERE = os.path.dirname(os.path.abspath(__file__))
PY = "/Users/litz/codespace/DataSail/.venv/bin/python3"

scripts = sorted(glob.glob(os.path.join(HERE, "e2e_run*.py")))
# 已知需要干净库/特殊环境的脚本（main 的 CI 专用），默认仍跑，失败单独标注
print(f"共 {len(scripts)} 个脚本，串行执行中（BASE={BASE} API={API}）")
results = []
for i, s in enumerate(scripts, 1):
    name = os.path.basename(s)
    print(f"\n===== [{i}/{len(scripts)}] {name} =====", flush=True)
    env = dict(os.environ)
    env.pop("PYTHONPATH", None)
    try:
        r = subprocess.run(
            [PY, s, BASE, API], capture_output=True, text=True, timeout=600, env=env,
        )
        out = (r.stdout or "") + (r.stderr or "")
        tail = out.strip().splitlines()
        summary_line = next((ln for ln in reversed(tail) if ("通过" in ln or "PASS" in ln or "失败" in ln or "FAIL" in ln)), tail[-1] if tail else "")
        ok = "0 失败" in summary_line or "0 failed" in summary_line or "通过, 0 失败" in summary_line or "全部通过" in out
        results.append((name, ok, summary_line, r.returncode))
        print(summary_line)
        if not ok:
            # 打印失败行
            for ln in tail:
                if "FAIL" in ln or "失败项" in ln or "Timeout" in ln or "Error" in ln:
                    print("  !", ln[:160])
    except subprocess.TimeoutExpired:
        results.append((name, False, "TIMEOUT>600s", -1))
        print("  TIMEOUT")
    except Exception as e:
        results.append((name, False, str(e)[:120], -1))
        print("  ERROR", e)

print("\n" + "=" * 60)
print("全量汇总：")
for name, ok, line, rc in results:
    print(("  PASS " if ok else "  FAIL ") + name + "  " + (line or ""))
fails = [n for n, ok, _, _ in results if not ok]
print(f"\n{len(results) - len(fails)}/{len(results)} 通过；失败: {fails}")
sys.exit(1 if fails else 0)
