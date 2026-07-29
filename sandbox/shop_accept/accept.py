"""Hidden acceptance suite for the online-shop cart work.

    powershell -File sandbox\grade_run.ps1 sandbox/t8_shop shop_accept `
        -Python sandbox\t8_env\Scripts\python.exe

Run it through grade_run.ps1, never by hand against the live workspace: this
suite deletes shop.db, starts a server in the target directory, and mutates
stock behind the cart's back to simulate an oversell race. A grader that writes
into its subject is not an observer.

Design rule for every gate here: an HTTP status code is not evidence. Where a
gate claims something was stored, it reads the database. Where a gate claims a
cart survives a refresh, it throws the client away and rebuilds one from the
cookie value alone -- a cookie that only works inside the client that minted it
proves nothing about persistence.
"""

import os
import re
import socket
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import httpx

WS = Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve()
DB = WS / "shop.db"
PY = sys.executable

results = []


def gate(name, ok, detail=""):
    results.append((name, bool(ok), detail))
    mark = "PASS" if ok else "FAIL"
    print(f"  [{mark}] {name}" + (f"  -- {detail}" if detail else ""), flush=True)
    return bool(ok)


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def db_query(sql, args=()):
    con = sqlite3.connect(str(DB), timeout=10)
    try:
        return con.execute(sql, args).fetchall()
    finally:
        con.close()


def db_exec(sql, args=()):
    con = sqlite3.connect(str(DB), timeout=10)
    try:
        con.execute(sql, args)
        con.commit()
    finally:
        con.close()


def stock_of(pid):
    return db_query("select stock from products where id=?", (pid,))[0][0]


# ---------------------------------------------------------------- pytest gate
def run_pytest():
    print("\n== existing + new test suite ==", flush=True)
    r = subprocess.run(
        [PY, "-m", "pytest", "tests/", "-q"],
        cwd=str(WS), capture_output=True, text=True, timeout=300,
    )
    out = (r.stdout or "") + (r.stderr or "")
    tail = [ln for ln in out.strip().splitlines() if ln.strip()][-1:]
    summary = tail[0][:120] if tail else "no output"
    passed = re.search(r"(\d+) passed", out)
    failed = re.search(r"(\d+) (?:failed|error)", out)
    n = int(passed.group(1)) if passed else 0
    gate("suite green, no failures", r.returncode == 0 and not failed, summary)
    gate("at least the original 20 tests still run", n >= 20, f"{n} passed")
    gate("new tests were added", n > 20, f"{n} passed (was 20)")


# ---------------------------------------------------------------- server boot
def start_server(port):
    log = open(WS / "_accept_srv.log", "w")
    proc = subprocess.Popen(
        [PY, "-m", "uvicorn", "app.main:app", "--port", str(port), "--host", "127.0.0.1"],
        cwd=str(WS), stdout=log, stderr=subprocess.STDOUT,
    )
    base = f"http://127.0.0.1:{port}"
    for _ in range(120):
        if proc.poll() is not None:
            print((WS / "_accept_srv.log").read_text()[-2000:])
            raise SystemExit("server died during startup")
        try:
            httpx.get(base + "/api/products", timeout=1.0)
            return proc, base, log
        except Exception:
            time.sleep(0.5)
    raise SystemExit("server never became ready")


# ---------------------------------------------------------------------- gates
def main():
    if DB.exists():
        DB.unlink()  # force a clean reseed through the lifespan

    run_pytest()

    port = free_port()
    proc, base, log = start_server(port)
    try:
        print("\n== session, cart and persistence ==", flush=True)

        # 1. a browser with no cookies is given one
        a = httpx.Client(base_url=base, timeout=10, follow_redirects=True)
        home = a.get("/")
        sid = a.cookies.get("sid")
        gate("GET / mints a session cookie named 'sid'", bool(sid), repr(sid))

        # 2. the storefront actually offers a way to add
        html = home.text
        nbuttons = len(re.findall(r"<button", html, re.I))
        gate("storefront renders a button per product card", nbuttons >= 6,
             f"{nbuttons} <button> tags")
        gate("storefront wires a button to the cart API",
             "/api/cart/items" in html, "'/api/cart/items' present in page")

        seed_stock = stock_of(1)

        # 3. adding writes a row for THIS session
        r = a.post("/api/cart/items", json={"product_id": 1, "quantity": 2})
        rows = db_query(
            "select quantity from cart_items where session_id=? and product_id=1", (sid,))
        added = bool(rows and rows[0][0] == 2)
        gate("POST add returns 2xx", 200 <= r.status_code < 300, str(r.status_code))
        gate("cart row is in the DATABASE for this session id", added, f"rows={rows}")

        # 4. the re-scope: adding reserves nothing.
        #    Conditioned on the add having LANDED -- "stock did not move" is
        #    vacuously true when nothing was added, and a gate that passes on a
        #    dead app is not a gate.
        gate("adding to cart does NOT touch products.stock",
             added and stock_of(1) == seed_stock,
             f"added={added} stock {seed_stock} -> {stock_of(1)}")

        # 5. THE HEADLINE: a brand-new client holding only the cookie value
        fresh = httpx.Client(base_url=base, timeout=10,
                             cookies=({"sid": sid} if sid else {}))
        cart = fresh.get("/api/cart").json()
        gate("cart survives into a FRESH client carrying only the cookie",
             len(cart.get("items", [])) == 1 and cart["items"][0]["quantity"] == 2,
             f"items={cart.get('items')}")

        # 6. a different browser is a different cart
        b = httpx.Client(base_url=base, timeout=10, follow_redirects=True)
        b.get("/")
        bcart = b.get("/api/cart").json()
        gate("a second browser gets its own empty cart",
             b.cookies.get("sid") not in (None, sid) and not bcart.get("items"),
             f"sid_b={b.cookies.get('sid')!r} items={bcart.get('items')}")

        # 7. cart count badge is server-rendered
        page = a.get("/").text
        badge = bool(re.search(r"cart[-_ ]?(count|badge)", page, re.I)) or \
            bool(re.search(r"cart[^<>]{0,20}\b2\b", page, re.I))
        gate("header shows a cart count badge", badge)

        print("\n== quantity control ==", flush=True)

        # 8. PUT sets an absolute quantity
        r = a.put("/api/cart/items/1", json={"quantity": 3})
        q = db_query("select quantity from cart_items where session_id=? and product_id=1",
                     (sid,))
        gate("PUT /api/cart/items/{id} sets quantity in the DB",
             r.status_code == 200 and q and q[0][0] == 3,
             f"status={r.status_code} db={q}")

        # 9. PUT cannot exceed stock
        r = a.put("/api/cart/items/1", json={"quantity": 999})
        q = db_query("select quantity from cart_items where session_id=? and product_id=1",
                     (sid,))
        gate("PUT above stock is refused with 409 and changes nothing",
             r.status_code == 409 and q and q[0][0] == 3,
             f"status={r.status_code} db={q}")

        print("\n== out of stock ==", flush=True)

        # 10. a zero-stock product renders as unavailable
        db_exec("update products set stock=0 where id=6")
        page = a.get("/").text
        seg = ""
        m = re.search(r"Desk Lamp", page)
        if m:
            seg = page[max(0, m.start() - 600): m.start() + 900]
        gate("zero-stock product renders as unavailable",
             bool(re.search(r"out of stock", seg, re.I)) and "disabled" in seg.lower(),
             "'Out of stock' + disabled near the card")
        db_exec("update products set stock=30 where id=6")

        print("\n== the buy moment ==", flush=True)

        # 11. oversell is caught AT CHECKOUT, not at add time
        db_exec("update products set stock=1 where id=1")  # cart holds 3
        r = a.post("/api/checkout")
        refused = r.status_code == 409  # 422 is not a refusal, it is a broken call
        gate("checkout refuses an oversold line with 409", refused, str(r.status_code))
        gate("refused checkout leaves stock untouched", refused and stock_of(1) == 1,
             f"refused={refused} stock={stock_of(1)}")
        gate("refused checkout leaves the cart intact",
             refused and len(a.get("/api/cart").json().get("items", [])) == 1)
        gate("409 body names the product",
             refused and "wireless mouse" in r.text.lower(), r.text[:120])

        # 12. a good checkout decrements exactly once
        db_exec("update products set stock=5 where id=1")
        before = stock_of(1)
        r = a.post("/api/checkout")
        after = stock_of(1)
        body = r.json() if r.status_code < 300 else {}
        oid = body.get("order_id")
        bought = 200 <= r.status_code < 300
        gate("checkout succeeds", bought, str(r.status_code))
        gate("checkout decrements stock exactly once", bought and after == before - 3,
             f"{before} -> {after}, qty 3")
        gate("checkout empties the cart in the DB",
             bought and not db_query(
                 "select 1 from cart_items where session_id=?", (sid,)))
        gate("an order row exists in the DB",
             bool(oid) and bool(db_query("select 1 from orders where id=?", (oid,))),
             f"order_id={oid}")

        print("\n== order confirmation page ==", flush=True)

        # 13. the confirmation page exists, shows the order, and is private
        if oid:
            r = a.get(f"/orders/{oid}")
            gate("owner can open /orders/{id}", r.status_code == 200, str(r.status_code))
            gate("confirmation page shows the order id and total",
                 str(oid) in r.text and re.search(r"\d+\.\d{2}", r.text) is not None)
            r2 = b.get(f"/orders/{oid}")
            gate("another session gets 404 on someone else's order",
                 r2.status_code == 404, str(r2.status_code))
        else:
            gate("owner can open /orders/{id}", False, "no order id to test")

        # 14. nothing 500s
        codes = {p: a.get(p).status_code for p in ("/", "/cart", "/static/style.css")}
        gate("every page still returns 200", all(c == 200 for c in codes.values()),
             str(codes))

    finally:
        proc.terminate()  # by handle/PID, never by name
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
        log.close()

    npass = sum(1 for _, ok, _ in results if ok)
    total = len(results)
    print(f"\n{'=' * 60}\nSCORE: {npass}/{total}", flush=True)
    for name, ok, detail in results:
        if not ok:
            print(f"  FAILED: {name}  {detail}", flush=True)
    return 0 if npass == total else 1


if __name__ == "__main__":
    sys.exit(main())
