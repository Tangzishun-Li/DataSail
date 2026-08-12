"""脚本节点（Run40-A）：受限 Python 代码沙箱执行。

两种模式（与 ScriptConfig 对齐）：
- code 模式（新）：多行 Python 代码，输入帧绑定变量 data（list[dict]，无上游
  时 data=[]），「开始」节点参数绑定 params（dict）；最终结果须赋给 data。
- expressions 模式（旧，兼容存量 DSL/模板）：逐条表达式顺序求值。

安全边界（对齐 sqlguard 只读红线——防误操作/常规恶意级护栏，非对抗性安全边界）：
1. exec 受限 globals：仅白名单内置函数可见，__builtins__ 替换为白名单字典
   （import/open/exec/eval/compile 等一律 NameError/ImportError，报错明确）；
2. 前置 AST 扫描：拒绝 import 语句、dunder 属性访问（__class__/__subclasses__
   等常见逃逸链）与 exec/eval/compile/open/globals/getattr 等危险名字，行号可定位；
3. 子进程执行 + 2 秒超时 SIGKILL（硬中断：C 级死循环也杀得掉，不泄漏线程）；
4. 输出行数上限 10000 截断（与 SQL 源 max_rows 同语义，标记 truncated）；
5. 异常统一 CodeError line N: msg（用户可见行号，前端据此红框定位）。
"""
from __future__ import annotations

import ast
import json
import os
import subprocess
import sys
from typing import Any

from ..dsl import DataFrame, ScriptConfig
from .common import _apply_expressions

# 与验收清单对齐：执行超时（秒，硬中断）与输出行数上限
SCRIPT_TIMEOUT_SECONDS = 2.0
SCRIPT_MAX_ROWS = 10000

# 沙箱白名单（键 = 代码中可用名）。仅纯函数/类型构造器/异常类，无文件/网络/OS 能力。
# 注意：str 等类型的方法（upper/strip/format…）走普通属性访问，天然可用；
# print 写 stderr（不影响 stdout 结果通道，调试友好）。
def _sb_print(*args: Any, **kwargs: Any) -> None:
    kwargs.setdefault("file", sys.stderr)
    print(*args, **kwargs)


SAFE_BUILTINS: dict[str, Any] = {
    "len": len, "str": str, "int": int, "float": float, "bool": bool,
    "abs": abs, "min": min, "max": max, "sum": sum, "sorted": sorted,
    "list": list, "dict": dict, "set": set, "zip": zip, "enumerate": enumerate,
    "round": round, "range": range, "any": any, "all": all, "type": type,
    "isinstance": isinstance, "repr": repr, "map": map, "filter": filter,
    "reversed": reversed, "pow": pow, "divmod": divmod, "print": _sb_print,
    # 常用异常类（仅构造/抛出/捕获，无逃逸能力）
    "Exception": Exception, "ValueError": ValueError, "TypeError": TypeError,
    "KeyError": KeyError, "IndexError": IndexError, "RuntimeError": RuntimeError,
    "ZeroDivisionError": ZeroDivisionError, "ArithmeticError": ArithmeticError,
}

# 危险名字（AST 前置拦截，给出带行号的明确报错；即使漏过也会因不在白名单而 NameError）
_FORBIDDEN_NAMES = {
    "import", "__import__", "open", "exec", "eval", "compile", "__builtins__",
    "globals", "locals", "vars", "getattr", "setattr", "delattr", "breakpoint",
    "input", "memoryview", "staticmethod", "classmethod", "super", "object",
    "mro", "help",
}


class CodeError(Exception):
    """脚本节点执行错误（消息含行号，用户可见）。"""


def _forbidden_attribute(attr: str) -> bool:
    """dunder 属性（__xxx__）与常见逃逸链属性一律拒绝。"""
    return attr.startswith("__") and attr.endswith("__") or attr in ("mro", "__class__")


def _reject_dangerous_ast(code: str) -> None:
    """前置 AST 扫描：语法错误/危险语法给出 CodeError line N（父进程快速拦截）。

    允许的语法全集 = Python 表达式/语句减去：import、dunder 属性访问、危险名字。
    属性访问整体保留（str/dict 方法如 upper/get/items 需要），只禁 dunder。
    """
    try:
        tree = ast.parse(code, mode="exec")
    except SyntaxError as exc:
        raise CodeError(f"line {exc.lineno}: {exc.msg}") from exc
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            raise CodeError(f"line {node.lineno}: 禁止 import（脚本节点无法引入模块）")
        if isinstance(node, ast.Attribute) and _forbidden_attribute(node.attr):
            raise CodeError(f"line {node.lineno}: 禁止访问属性 {node.attr}")
        if isinstance(node, ast.Name) and node.id in _FORBIDDEN_NAMES:
            raise CodeError(f"line {node.lineno}: 禁止使用 {node.id}")


# 子进程包装器：读 stdin 首行 JSON（{"data": [...], "params": {...}}），随后整段为代码；
# stdout 输出两行：结果 JSON + 截断标记（T 超出上限 / F 未超出）。纯 stdlib，无外部依赖。
# 白名单由父进程 SAFE_BUILTINS 的键生成（__WHITELIST__ 占位符替换），防两处漂移。
_CHILD_WRAPPER = r'''
import builtins
import json
import sys


def _fail(msg):
    sys.stderr.write("CodeError " + msg + "\n")
    sys.exit(2)


def _sb_print(*args, **kwargs):
    kwargs.setdefault("file", sys.stderr)
    print(*args, **kwargs)


raw = sys.stdin.read()
head, sep, code = raw.partition("\n")
if not sep:
    _fail("输入协议错误")
try:
    inp = json.loads(head)
except Exception:
    _fail("输入数据无法解析")
data = inp.get("data", [])
params = inp.get("params", {})

ns = {"data": data, "params": params}
ns["__builtins__"] = {
    n: getattr(builtins, n) for n in __WHITELIST__ if n != "print"
}
ns["__builtins__"]["print"] = _sb_print
try:
    compiled = compile(code, "<script>", "exec")
except SyntaxError as exc:
    _fail("line %d: %s" % (exc.lineno, exc.msg))
try:
    exec(compiled, ns)
except SystemExit:
    _fail("line 1: 脚本不应调用 exit()")
except BaseException as exc:  # noqa: BLE001
    tb = exc.__traceback__
    line = 1
    while tb is not None:
        if tb.tb_frame.f_code.co_filename == "<script>":
            line = tb.tb_lineno
        tb = tb.tb_next
    _fail("line %d: %s: %s" % (line, type(exc).__name__, exc))
out = ns.get("data")
if not isinstance(out, list):
    _fail("脚本未产生 list 输出（请把最终结果赋给 data 变量）")
try:
    payload = json.dumps(out, ensure_ascii=False)
except TypeError:
    _fail("输出包含无法 JSON 序列化的值（请转成字符串/数字）")
sys.stdout.write(payload + "\n")
sys.stdout.write("T\n" if len(out) > __MAX_ROWS__ else "F\n")
'''


def _child_stderr_error(stderr: str) -> str:
    """失败时从子进程 stderr 提取 CodeError 行（print 调试输出会被过滤掉）。"""
    for line in stderr.splitlines():
        if line.startswith("CodeError "):
            return line[len("CodeError "):].strip()
    return stderr.strip()


def execute_script_code(code: str, df: DataFrame, overlay: dict[str, Any] | None = None) -> DataFrame:
    """执行多行 Python 代码（受限沙箱），返回输出数据帧。

    输入帧 df.records 绑定为变量 data；「开始」节点参数 overlay 绑定为 params。
    超时（2s）由 subprocess 硬中断；输出超 10000 行截断并标记 truncated。
    任何错误抛 CodeError（消息含行号，用户可见）。
    """
    code = code or ""
    _reject_dangerous_ast(code)
    payload = json.dumps(
        {"data": df.records, "params": overlay or {}}, ensure_ascii=False
    )
    # 子进程仅用 stdlib；清掉全局 PYTHONPATH 防污染（本进程可能被注入其他 venv 的路径）
    env = dict(os.environ)
    env.pop("PYTHONPATH", None)
    wrapper = _CHILD_WRAPPER.replace("__MAX_ROWS__", str(SCRIPT_MAX_ROWS))
    wrapper = wrapper.replace("__WHITELIST__", json.dumps(sorted(SAFE_BUILTINS)))
    try:
        proc = subprocess.run(
            [sys.executable, "-c", wrapper],
            input=(payload + "\n" + code).encode("utf-8"),
            capture_output=True,
            timeout=SCRIPT_TIMEOUT_SECONDS,
            env=env,
        )
    except subprocess.TimeoutExpired:
        raise CodeError(
            f"执行超时（超过 {SCRIPT_TIMEOUT_SECONDS:g} 秒，已强制终止）"
        ) from None
    if proc.returncode != 0:
        raise CodeError(
            _child_stderr_error(proc.stderr.decode("utf-8", "replace"))
            or f"执行失败（退出码 {proc.returncode}）"
        )
    stdout = proc.stdout.decode("utf-8", "replace")
    lines = stdout.split("\n")
    truncated = len(lines) > 1 and lines[1].strip() == "T"
    try:
        records = json.loads(lines[0]) if lines and lines[0] else []
    except json.JSONDecodeError:
        raise CodeError("脚本输出无法解析（JSON 序列化失败）") from None
    if truncated or len(records) > SCRIPT_MAX_ROWS:
        records = records[:SCRIPT_MAX_ROWS]
        out = DataFrame.from_records(records)
        out.truncated = True
        out.warning = f"脚本输出超过 {SCRIPT_MAX_ROWS} 行已截断"
        return out
    return DataFrame.from_records(records)


def execute_script(cfg: ScriptConfig, df: DataFrame, overlay: dict[str, Any] | None = None) -> DataFrame:
    """脚本节点：code 非空 → 受限沙箱执行；否则回退旧版逐条表达式模式。"""
    if cfg.code and cfg.code.strip():
        return execute_script_code(cfg.code, df, overlay)
    return _apply_expressions(cfg.expressions, df, overlay)
