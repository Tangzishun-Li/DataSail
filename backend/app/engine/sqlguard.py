"""SQL 只读校验：只允许单条 SELECT，拦截 DDL/DML/多语句/危险子句。"""
from __future__ import annotations

import re

import sqlparse
from sqlparse.sql import Identifier, IdentifierList, TokenList
from sqlparse.tokens import DML, DDL, Keyword

# 写操作关键字（首 token 或任意位置）
FORBIDDEN_KEYWORDS = {
    "INSERT", "UPDATE", "DELETE", "DROP", "ALTER", "TRUNCATE", "CREATE",
    "GRANT", "REVOKE", "MERGE", "REPLACE", "UPSERT", "CALL", "EXEC",
    "EXECUTE", "VACUUM", "ATTACH", "DETACH", "REINDEX", "COPY", "LOAD",
    "SET", "USE", "COMMENT",
    # INTO：MySQL 的 SELECT ... INTO <table> 会建表/写数据（OUTFILE/DUMPFILE/
    # 用户变量已在上方短语规则拦截），只读 SQL 中没有任何合法的 INTO 用法
    "INTO",
}

# 危险子句（出现在 SELECT 内部也要拦截）
FORBIDDEN_PHRASES = [
    r"\bINTO\s+OUTFILE\b",
    r"\bINTO\s+DUMPFILE\b",
    r"\bLOAD_FILE\s*\(",
    r"\bSLEEP\s*\(",
    r"\bBENCHMARK\s*\(",
    r"\bINTO\s+@",          # 用户变量
    r"@@",                  # 系统变量
]

DML_START = {"SELECT", "WITH", "VALUES", "TABLE"}


class SqlGuardError(Exception):
    pass


def validate_readonly_sql(sql: str) -> str:
    """校验并返回规范化后的 SQL。非法则抛 SqlGuardError。"""
    if not sql or not sql.strip():
        raise SqlGuardError("SQL 不能为空")

    # 危险短语拦截
    for pat in FORBIDDEN_PHRASES:
        if re.search(pat, sql, re.IGNORECASE):
            raise SqlGuardError(f"SQL 包含被禁止的写法: {pat}")

    parsed = sqlparse.parse(sql)
    if not parsed:
        raise SqlGuardError("SQL 无法解析")
    # 多语句拦截（分号分隔）
    if len(parsed) > 1:
        raise SqlGuardError("只允许单条 SQL 语句")

    stmt = parsed[0]
    tokens = [t for t in stmt.tokens if not t.is_whitespace and not _is_comment(t)]

    first = _first_dml(tokens)
    if first is None:
        raise SqlGuardError("只允许 SELECT 查询语句")

    # 任意位置出现写关键字都拦截
    for t in tokens:
        if t.ttype in (DDL,) or (
            t.ttype in (Keyword, DML) and t.value.upper() in FORBIDDEN_KEYWORDS
        ):
            raise SqlGuardError(f"SQL 包含写操作关键字: {t.value.upper()}")

    # 不允许分号残留（多语句已拦截，这里兜底）
    if ";" in sql:
        raise SqlGuardError("SQL 不允许包含分号")

    return sql.strip()


def _is_comment(t) -> bool:
    return t.ttype in (sqlparse.tokens.Comment.Single, sqlparse.tokens.Comment.Multi) or (
        getattr(t, "ttype", None) is not None and "Comment" in str(t.ttype)
    )


def _first_dml(tokens) -> str | None:
    """找语句第一个关键字，判断是否为 SELECT 系。"""
    for t in tokens:
        val = t.value.upper()
        if val in DML_START:
            return val
        # 跳过括号/注释/空白
        if t.ttype in (Keyword, DML):
            return val if val in DML_START else None
        if t.ttype not in (sqlparse.tokens.Punctuation,):
            if val in DML_START:
                return val
    return None
