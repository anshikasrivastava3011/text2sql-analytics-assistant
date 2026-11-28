"""Create and fill the demo e-commerce database (deterministic). Works on SQLite and PostgreSQL.

    python scripts/seed.py

Uses ADMIN_DATABASE_URL. On PostgreSQL it also creates the read-only `analyst_ro`
role the app connects with (SELECT only - it cannot write even if the guard failed).
"""
from __future__ import annotations

import os
import random
import sys
from datetime import date, timedelta
from pathlib import Path

import sqlalchemy as sa
from sqlalchemy import text

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

END = date(2026, 10, 31)
START = date(2024, 11, 1)


def build_schema(md: sa.MetaData) -> None:
    sa.Table("customers", md,
             sa.Column("id", sa.Integer, primary_key=True), sa.Column("name", sa.String(80)),
             sa.Column("email", sa.String(120)), sa.Column("city", sa.String(60)),
             sa.Column("country", sa.String(40)), sa.Column("segment", sa.String(20)),
             sa.Column("signup_date", sa.Date))
    sa.Table("categories", md, sa.Column("id", sa.Integer, primary_key=True), sa.Column("name", sa.String(40)))
    sa.Table("products", md,
             sa.Column("id", sa.Integer, primary_key=True), sa.Column("name", sa.String(80)),
             sa.Column("category_id", sa.ForeignKey("categories.id")),
             sa.Column("price", sa.Numeric(10, 2)), sa.Column("cost", sa.Numeric(10, 2)))
    sa.Table("orders", md,
             sa.Column("id", sa.Integer, primary_key=True),
             sa.Column("customer_id", sa.ForeignKey("customers.id")),
             sa.Column("order_date", sa.Date), sa.Column("status", sa.String(20)),
             sa.Column("channel", sa.String(20)))
    sa.Table("order_items", md,
             sa.Column("id", sa.Integer, primary_key=True),
             sa.Column("order_id", sa.ForeignKey("orders.id")),
             sa.Column("product_id", sa.ForeignKey("products.id")),
             sa.Column("quantity", sa.Integer), sa.Column("unit_price", sa.Numeric(10, 2)),
             sa.Column("discount", sa.Numeric(4, 2)))
    sa.Table("returns", md,
             sa.Column("id", sa.Integer, primary_key=True),
             sa.Column("order_item_id", sa.ForeignKey("order_items.id")),
             sa.Column("reason", sa.String(40)), sa.Column("returned_at", sa.Date))


CATEGORIES = ["Electronics", "Home & Kitchen", "Fitness", "Books", "Apparel", "Beauty"]
CITIES = [("Mumbai", "India"), ("Delhi", "India"), ("Bengaluru", "India"), ("Pune", "India"),
          ("London", "UK"), ("Austin", "USA"), ("Singapore", "Singapore"), ("Dubai", "UAE")]
REASONS = ["damaged", "wrong item", "not as described", "changed mind", "late delivery"]
FIRST = ["Aarav", "Diya", "Kabir", "Meera", "Rohan", "Isha", "Vihaan", "Anaya", "Arjun", "Sara",
         "Neil", "Priya", "Zoya", "Dev", "Tara", "Rhea", "Kian", "Nora", "Ravi", "Lena"]
LAST = ["Sharma", "Patel", "Rao", "Khan", "Nair", "Gupta", "Mehta", "Iyer", "Das", "Singh"]


def generate(rng: random.Random):
    customers = []
    for i in range(1, 601):
        city, country = rng.choice(CITIES)
        name = f"{rng.choice(FIRST)} {rng.choice(LAST)}"
        seg = rng.choices(["consumer", "smallbiz", "enterprise"], [70, 22, 8])[0]
        signup = START + timedelta(days=rng.randint(-200, 700))
        customers.append(dict(id=i, name=name, email=f"user{i}@example.com", city=city,
                              country=country, segment=seg, signup_date=signup))
    cats = [dict(id=i + 1, name=n) for i, n in enumerate(CATEGORIES)]
    products = []
    for i in range(1, 61):
        price = round(rng.uniform(8, 450), 2)
        products.append(dict(id=i, name=f"{rng.choice(CATEGORIES)} Item {i}",
                             category_id=rng.randint(1, len(CATEGORIES)), price=price,
                             cost=round(price * rng.uniform(0.35, 0.7), 2)))
    orders, items, returns = [], [], []
    oid = iid = rid = 0
    span = (END - START).days
    for _ in range(7000):
        oid += 1
        c = rng.choice(customers)
        # growth trend: later dates more likely
        d = START + timedelta(days=int(span * rng.random() ** 0.8))
        d = max(d, c["signup_date"]) if c["signup_date"] <= END else d
        status = rng.choices(["completed", "cancelled", "returned"], [86, 8, 6])[0]
        orders.append(dict(id=oid, customer_id=c["id"], order_date=d, status=status,
                           channel=rng.choices(["web", "mobile", "store"], [45, 40, 15])[0]))
        for _ in range(rng.choices([1, 2, 3, 4], [50, 30, 14, 6])[0]):
            iid += 1
            p = rng.choice(products)
            items.append(dict(id=iid, order_id=oid, product_id=p["id"], quantity=rng.randint(1, 4),
                              unit_price=p["price"], discount=rng.choice([0, 0, 0, 0.05, 0.10, 0.20, 0.30])))
            if status == "returned" or (status == "completed" and rng.random() < 0.03):
                rid += 1
                returns.append(dict(id=rid, order_item_id=iid, reason=rng.choice(REASONS),
                                    returned_at=min(d + timedelta(days=rng.randint(2, 20)), END)))
    return customers, cats, products, orders, items, returns


def main() -> None:
    try:
        from dotenv import load_dotenv
        load_dotenv(ROOT / ".env")
    except ImportError:
        pass
    url = os.getenv("ADMIN_DATABASE_URL", f"sqlite:///{(ROOT / 'data' / 'demo.db').as_posix()}")
    if url.startswith("sqlite"):
        (ROOT / "data").mkdir(exist_ok=True)
    engine = sa.create_engine(url)
    md = sa.MetaData()
    build_schema(md)
    md.drop_all(engine)
    md.create_all(engine)
    data = generate(random.Random(42))
    with engine.begin() as conn:
        for tbl, rows in zip(["customers", "categories", "products", "orders", "order_items", "returns"], data):
            conn.execute(md.tables[tbl].insert(), rows)
            print(f"{tbl:12s} {len(rows):>6,} rows")
        if engine.dialect.name == "postgresql":
            pw = os.getenv("RO_PASSWORD", "analyst_ro_pw")
            conn.execute(text(
                "DO $$ BEGIN IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname='analyst_ro') "
                f"THEN CREATE ROLE analyst_ro LOGIN PASSWORD '{pw}'; END IF; END $$"))
            conn.execute(text("ALTER ROLE analyst_ro SET default_transaction_read_only = on"))
            conn.execute(text("GRANT USAGE ON SCHEMA public TO analyst_ro"))
            conn.execute(text("GRANT SELECT ON ALL TABLES IN SCHEMA public TO analyst_ro"))
            print("read-only role analyst_ro ready")
    print(f"done -> {sa.engine.make_url(url).render_as_string(hide_password=True)}")


if __name__ == "__main__":
    main()
