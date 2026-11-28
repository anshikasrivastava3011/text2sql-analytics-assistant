import pytest

from t2s.guard import GuardError, validate

TABLES = {
    "customers": {"id", "name", "email", "segment"},
    "orders": {"id", "customer_id", "status", "order_date"},
}
BLOCKED = {"email"}


def v(sql, dialect="postgres", max_rows=100):
    return validate(sql, dialect, TABLES, BLOCKED, max_rows)


def test_simple_select_gets_limit():
    r = v("SELECT id FROM orders")
    assert r.limit_applied and "LIMIT 100" in r.sql.upper()
    assert r.tables == ["orders"]


def test_fenced_and_trailing_semicolon():
    assert "LIMIT" in v("```sql\nSELECT id FROM orders;\n```").sql.upper()


def test_existing_small_limit_kept():
    r = v("SELECT id FROM orders LIMIT 5")
    assert not r.limit_applied and "LIMIT 5" in r.sql.upper()


def test_huge_limit_is_clamped():
    assert "LIMIT 100" in v("SELECT id FROM orders LIMIT 999999").sql.upper()


def test_cte_and_join_allowed():
    sql = "WITH x AS (SELECT customer_id FROM orders) SELECT c.name FROM customers c JOIN x ON x.customer_id=c.id"
    assert sorted(v(sql).tables) == ["customers", "orders"]  # CTE alias `x` is not a real table


def test_union_allowed_and_limited():
    assert "LIMIT" in v("SELECT id FROM orders UNION ALL SELECT id FROM customers").sql.upper()


@pytest.mark.parametrize(
    "sql",
    [
        "DROP TABLE orders",
        "DELETE FROM orders",
        "UPDATE orders SET status='x'",
        "INSERT INTO orders (id) VALUES (1)",
        "TRUNCATE orders",
        "SELECT 1; DROP TABLE orders",
        "SELECT * INTO newt FROM orders",
        "SELECT id FROM orders FOR UPDATE",
        "COPY orders TO '/tmp/x'",
        "SET ROLE postgres",
        "CREATE TABLE t AS SELECT 1",
    ],
)
def test_writes_and_multi_statement_blocked(sql):
    with pytest.raises(GuardError):
        v(sql)


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT pg_sleep(30)",
        "SELECT pg_read_file('/etc/passwd')",
        "SELECT set_config('a','b',false)",
        "SELECT current_setting('x')",
    ],
)
def test_dangerous_functions_blocked(sql):
    with pytest.raises(GuardError, match="not allowed"):
        v(sql)


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT * FROM pg_catalog.pg_tables",
        "SELECT * FROM information_schema.tables",
        "SELECT * FROM pg_shadow",
        "SELECT * FROM secrets",
    ],
)
def test_system_and_unknown_tables_blocked(sql):
    with pytest.raises(GuardError):
        v(sql)


def test_pii_column_blocked():
    with pytest.raises(GuardError, match="restricted"):
        v("SELECT email FROM customers")
    with pytest.raises(GuardError, match="restricted"):
        v("SELECT c.email FROM customers c")


def test_select_star_on_pii_table_blocked_but_count_star_ok():
    with pytest.raises(GuardError, match=r"SELECT \*"):
        v("SELECT * FROM customers")
    with pytest.raises(GuardError, match=r"SELECT \*"):
        v("SELECT c.* FROM customers c")
    assert v("SELECT COUNT(*) FROM customers").tables == ["customers"]
    assert v("SELECT * FROM orders").tables == ["orders"]  # no PII columns there


def test_garbage_and_empty():
    with pytest.raises(GuardError):
        v("")
    with pytest.raises(GuardError):
        v("this is not sql at all (((")


def test_sqlite_dialect():
    assert "LIMIT" in v("SELECT strftime('%Y', order_date) FROM orders", dialect="sqlite").sql.upper()
