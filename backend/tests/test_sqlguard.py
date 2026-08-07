"""sqlguard：SQL 只读校验单测。"""
import pytest

from app.engine.sqlguard import SqlGuardError, validate_readonly_sql


def test_plain_select_ok():
    sql = "SELECT id, amount FROM orders WHERE status = 'PAID'"
    assert validate_readonly_sql(sql) == sql


def test_select_with_cte_ok():
    sql = "WITH t AS (SELECT user_id FROM orders) SELECT * FROM t"
    assert validate_readonly_sql(sql) == sql


@pytest.mark.parametrize(
    "sql",
    [
        "INSERT INTO orders (id) VALUES (1)",
        "UPDATE orders SET amount = 0",
        "DELETE FROM orders",
        "DROP TABLE orders",
        "ALTER TABLE orders ADD COLUMN x INT",
        "TRUNCATE TABLE orders",
        "CREATE TABLE x (id INT)",
        "GRANT ALL ON orders TO public",
        "REVOKE ALL ON orders FROM public",
        "CALL some_proc()",
        "EXEC sp_who",
    ],
)
def test_writes_rejected(sql):
    with pytest.raises(SqlGuardError):
        validate_readonly_sql(sql)


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT * FROM orders; DROP TABLE orders;",
        "SELECT * FROM orders; SELECT 1;",
        "SELECT * FROM orders INTO OUTFILE '/tmp/x'",
        "SELECT LOAD_FILE('/etc/passwd')",
        "SELECT SLEEP(10)",
        "SELECT @@version",
    ],
)
def test_dangerous_rejected(sql):
    with pytest.raises(SqlGuardError):
        validate_readonly_sql(sql)


def test_empty_rejected():
    with pytest.raises(SqlGuardError):
        validate_readonly_sql("   ")
    with pytest.raises(SqlGuardError):
        validate_readonly_sql("")


def test_with_trailing_semicolon_rejected():
    # 单语句带尾分号也拦截，防止注入混淆
    with pytest.raises(SqlGuardError):
        validate_readonly_sql("SELECT 1;")
