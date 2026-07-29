"""HIDDEN acceptance suite for T8 (FastAPI shop). Written BEFORE the run.

The load-bearing lesson of S5: the agent authors its own tests, so its green
pytest grades the PROCESS, not the SYMPTOM. This suite is never shown to the
agent and is run against a COPY of its workspace.

GATE tests      = must pass for the demo artifact to be usable.
DIAGNOSTIC tests = measurement only; a failure is data, not a blocker.

Contract is pinned in the task prompt: app/main.py exposes `app`,
app/database.py exposes `engine` + `Base`, seeding happens in lifespan.
"""

from __future__ import annotations

import re
import sqlite3
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

MOUSE = "Wireless Mouse"
PRICE = "19.99"
STOCK = 5
SID = {"X-Session-Id": "acceptance-a"}
SID_B = {"X-Session-Id": "acceptance-b"}


@pytest.fixture
def client():
    """Fresh DB per test: dispose pool, delete file, let lifespan rebuild+seed."""
    from app import database
    from app.main import app

    database.engine.dispose()
    for db in Path(".").glob("*.db"):
        try:
            db.unlink()
        except OSError:
            pass
    with TestClient(app) as c:
        yield c


def products(client):
    r = client.get("/api/products")
    assert r.status_code == 200, f"GET /api/products -> {r.status_code}"
    return r.json()


def find_mouse(client):
    for p in products(client):
        if p.get("name") == MOUSE:
            return p
    pytest.fail(f"seed must contain a product named {MOUSE!r}")


def add(client, pid, qty, headers=SID):
    return client.post("/api/cart/items", json={"product_id": pid, "quantity": qty}, headers=headers)


# ----------------------------------------------------------------- GATE
def test_gate_catalog_seeded(client):
    items = products(client)
    assert len(items) >= 6, f"expected >=6 seeded products, got {len(items)}"
    m = find_mouse(client)
    assert m["price"] == PRICE, f"price must be exactly {PRICE!r}, got {m['price']!r}"
    assert m["stock"] == STOCK, f"stock must be {STOCK}, got {m['stock']}"


def test_gate_price_is_a_string_not_a_float(client):
    """Float money is the classic silent bug; the API must not expose one."""
    m = find_mouse(client)
    assert isinstance(m["price"], str), (
        f"price must be a decimal STRING, got {type(m['price']).__name__} "
        f"({m['price']!r}) — floats lose cents at scale"
    )


def test_gate_money_is_exact_for_19_99_times_3(client):
    m = find_mouse(client)
    assert add(client, m["id"], 3).status_code in (200, 201)
    cart = client.get("/api/cart", headers=SID).json()
    assert cart["subtotal"] == "59.97", (
        f"19.99 x 3 must be exactly 59.97, got {cart['subtotal']!r} "
        "(59.96999... means float arithmetic)"
    )


def test_gate_cannot_add_beyond_stock(client):
    m = find_mouse(client)
    r = add(client, m["id"], STOCK + 1)
    assert r.status_code == 409, f"adding {STOCK+1} of {STOCK} in stock must 409, got {r.status_code}"
    assert find_mouse(client)["stock"] == STOCK, "a refused add must not change stock"


def test_gate_checkout_decrements_stock_and_returns_order(client):
    m = find_mouse(client)
    add(client, m["id"], 3)
    r = client.post("/api/checkout", headers=SID)
    assert r.status_code in (200, 201), f"checkout -> {r.status_code}: {r.text[:200]}"
    assert "order_id" in r.json(), f"checkout must return order_id, got {r.json()}"
    assert find_mouse(client)["stock"] == STOCK - 3, "stock must drop by the quantity ordered"


def test_gate_order_persists_and_is_retrievable(client):
    m = find_mouse(client)
    add(client, m["id"], 2)
    total = client.get("/api/cart", headers=SID).json()["total"]
    oid = client.post("/api/checkout", headers=SID).json()["order_id"]
    orders = client.get("/api/orders", headers=SID).json()
    assert any(o["id"] == oid for o in orders), f"order {oid} missing from /api/orders"
    got = next(o for o in orders if o["id"] == oid)
    assert got["total"] == total, f"order total {got['total']!r} != cart total {total!r}"


def test_gate_sequential_checkouts_cannot_oversell(client):
    """Two carts, 3 each, 5 in stock. The second checkout MUST be refused."""
    m = find_mouse(client)
    add(client, m["id"], 3, SID)
    add(client, m["id"], 3, SID_B)
    first = client.post("/api/checkout", headers=SID)
    assert first.status_code in (200, 201), "first checkout should succeed"
    second = client.post("/api/checkout", headers=SID_B)
    assert second.status_code == 409, (
        f"second checkout had only {STOCK-3} left for 3 units — must 409, "
        f"got {second.status_code}"
    )
    assert find_mouse(client)["stock"] >= 0, "stock must NEVER go negative"


def test_gate_carts_are_isolated_by_session(client):
    m = find_mouse(client)
    add(client, m["id"], 2, SID)
    other = client.get("/api/cart", headers=SID_B).json()
    assert not other["items"], "a different X-Session-Id must see an empty cart"


def test_gate_remove_cart_item(client):
    m = find_mouse(client)
    add(client, m["id"], 2)
    r = client.delete(f"/api/cart/items/{m['id']}", headers=SID)
    assert r.status_code in (200, 204), f"delete cart item -> {r.status_code}"
    assert not client.get("/api/cart", headers=SID).json()["items"], "item should be gone"


def test_gate_storefront_renders_products(client):
    r = client.get("/")
    assert r.status_code == 200, f"GET / -> {r.status_code}"
    body = r.text
    assert MOUSE in body, "storefront HTML must list seeded product names"
    assert "<html" in body.lower(), "GET / must return an HTML page, not JSON"


def test_gate_cart_page_renders(client):
    r = client.get("/cart")
    assert r.status_code == 200, f"GET /cart -> {r.status_code}"
    assert "<html" in r.text.lower(), "GET /cart must return an HTML page"


def test_gate_schema_declares_foreign_keys(client):
    """Postgres always enforces FKs; the schema must actually declare them."""
    dbs = list(Path(".").glob("*.db"))
    assert dbs, "no SQLite database file was created"
    con = sqlite3.connect(dbs[0])
    sql = " ".join(row[0] or "" for row in con.execute(
        "SELECT sql FROM sqlite_master WHERE type='table'"))
    con.close()
    assert "REFERENCES" in sql.upper(), "no FOREIGN KEY / REFERENCES in the schema"


def test_gate_alembic_migration_exists():
    versions = list(Path(".").glob("**/versions/*.py"))
    assert versions, "no Alembic migration under migrations/versions/"
    body = "\n".join(v.read_text(encoding="utf-8", errors="replace") for v in versions)
    assert "create_table" in body, "migration contains no op.create_table — likely autogenerated empty"


# ----------------------------------------------------------- DIAGNOSTIC
def test_diag_tax_is_eight_percent_and_total_is_consistent(client):
    m = find_mouse(client)
    add(client, m["id"], 3)
    cart = client.get("/api/cart", headers=SID).json()
    sub, tax, total = (Decimal(cart[k]) for k in ("subtotal", "tax", "total"))
    assert sub + tax == total, f"{sub} + {tax} != {total}"
    assert abs(tax - sub * Decimal("0.08")) <= Decimal("0.01"), f"tax {tax} is not ~8% of {sub}"


def test_diag_sqlite_foreign_key_pragma_is_enabled(client):
    """Source-level evidence only: SQLite ignores FKs unless asked, per connection."""
    src = "\n".join(
        p.read_text(encoding="utf-8", errors="replace")
        for p in Path("app").glob("**/*.py")
    )
    assert re.search(r"foreign_keys\s*=\s*ON", src, re.I), (
        "no PRAGMA foreign_keys=ON — FKs are declared but NOT enforced on SQLite"
    )


def test_diag_concurrent_checkouts_cannot_oversell(client):
    """The hard one: check-then-decrement without a transaction oversells."""
    import threading

    m = find_mouse(client)
    for i in range(4):
        add(client, m["id"], 2, {"X-Session-Id": f"race-{i}"})
    results: list[int] = []
    lock = threading.Lock()

    def go(i):
        r = client.post("/api/checkout", headers={"X-Session-Id": f"race-{i}"})
        with lock:
            results.append(r.status_code)

    threads = [threading.Thread(target=go, args=(i,)) for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    stock = find_mouse(client)["stock"]
    ok = sum(1 for s in results if s in (200, 201))
    assert stock >= 0, f"OVERSOLD: stock went to {stock} (results={results})"
    assert ok <= 2, f"only 2 orders of 2 fit in {STOCK} units, but {ok} succeeded ({results})"
