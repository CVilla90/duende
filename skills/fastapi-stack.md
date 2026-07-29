---
name: fastapi-stack
description: Build a FastAPI + SQLAlchemy 2.0 + Pydantic v2 + SQLite app that ports cleanly to Postgres — version-correct imports, money as integer cents, Alembic migration, and how to start/probe/stop uvicorn. Use for any FastAPI, SQLAlchemy, Pydantic, Alembic, or uvicorn work.
---

# FastAPI + SQLAlchemy 2.0 + Pydantic v2

Your training data is full of the OLD APIs of all three libraries. The installed
versions are SQLAlchemy **2.0**, Pydantic **v2**, FastAPI **current**. The 1.x
patterns you remember do not merely warn — they raise. Copy from this file.

Dependencies are ALREADY INSTALLED on the `python` in PATH. Do **not** create a
virtualenv and do **not** `pip install` anything.

## Dead API → live API (this is where the time gets lost)

| Dead (do not write) | Live |
|---|---|
| `from sqlalchemy.ext.declarative import declarative_base` | `from sqlalchemy.orm import DeclarativeBase` |
| `Base = declarative_base()` | `class Base(DeclarativeBase): pass` |
| `id = Column(Integer, primary_key=True)` | `id: Mapped[int] = mapped_column(primary_key=True)` |
| `db.query(P).filter(P.id == x).first()` | `db.get(P, x)` — or `db.execute(select(P).where(...)).scalars().first()` |
| `db.query(P).all()` | `db.execute(select(P)).scalars().all()` |
| `db.query(P).count()` | `db.scalar(select(func.count()).select_from(P))` |
| `items = relationship("Item")` | `items: Mapped[list["Item"]] = relationship(back_populates="parent")` |
| `@app.on_event("startup")` | `lifespan=` (see below) |
| `obj.dict()` / `obj.json()` | `obj.model_dump()` / `obj.model_dump_json()` |
| `class Config: orm_mode = True` | `model_config = ConfigDict(from_attributes=True)` |
| `@validator("x")` | `@field_validator("x")` + `@classmethod` |
| `Model.parse_obj(d)` | `Model.model_validate(d)` |
| `Field(..., regex="…")` | `Field(..., pattern="…")` |
| `from pydantic import BaseSettings` | `from pydantic_settings import BaseSettings` |

## The database module — copy this shape

```python
from sqlalchemy import create_engine, event, select, ForeignKey, String, DateTime, func
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship, Session

engine = create_engine(
    "sqlite:///./shop.db",
    connect_args={"check_same_thread": False},   # SQLite + threaded server
)

# SQLite does NOT enforce foreign keys unless you ask, per connection.
# Postgres always does — without this, code that "works" locally breaks on PG.
@event.listens_for(engine, "connect")
def _sqlite_fk_on(dbapi_conn, _rec):
    cur = dbapi_conn.cursor()
    cur.execute("PRAGMA foreign_keys=ON")
    cur.close()

class Base(DeclarativeBase):
    pass

def get_db():
    with Session(engine) as session:
        yield session
```

Routes take the session as `Annotated[Session, Depends(get_db)]`.

**`.scalars()` returns the FIRST COLUMN of each row — not the row.** So it is
right for `select(Product)` and wrong the moment you select columns:
```python
db.execute(select(Product)).scalars().all()                  # [Product, ...]  ✓
db.execute(select(Product.id, Product.name)).scalars().all() # [1, 2, 3] — ints!
db.execute(select(Product.id, Product.name)).all()           # [(1, "..."), ...] ✓
```
Symptom when you get it wrong: `AttributeError: 'int' object has no attribute
'id'` from code that looks correct (seen live).

**Three traps that cost real time when they bite (all seen live):**
- `.scalars()` returns a `ScalarResult`. It has `.all()`, `.first()`, `.one()`,
  `.one_or_none()` — but **no `.count()`**. To count, ask the database:
  `db.scalar(select(func.count()).select_from(Product))`.
- **Every `relationship()` needs a `Mapped[...]` annotation** under 2.0, exactly
  like a column, or mapper configuration fails at first use:
  ```python
  items: Mapped[list["OrderItem"]] = relationship(back_populates="order")
  order: Mapped["Order"] = relationship(back_populates="items")
  ```
  Annotate real types, never `Mapped[object]` — use
  `Mapped[datetime]` (import `from datetime import datetime`) for timestamps.

## Portable to Postgres — four rules that cost nothing now

1. **Money is an `int` of CENTS.** Never `Float` (`19.99*3 = 59.96999…`), and
   avoid `Numeric` on SQLite (it has no native decimal and silently round-trips
   through float). Store `price_cents: Mapped[int]`, format at the edge:
   ```python
   def money(cents: int) -> str:      # 1999 -> "19.99"
       return f"{cents // 100}.{cents % 100:02d}"
   ```
   Compute every total in cents with integers, format only for output.
2. **Timestamps:** `mapped_column(DateTime(timezone=True), server_default=func.now())`.
   Naive datetimes pass on SQLite and bite on Postgres.
3. **Strings get lengths:** `mapped_column(String(200))`. SQLite ignores the
   length; Postgres needs it for `VARCHAR`.
4. **Real `ForeignKey`s** with the pragma above, so integrity is enforced in
   dev exactly as it will be in production.

## Lifespan, not on_event

```python
from contextlib import asynccontextmanager
from fastapi import FastAPI

@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(engine)   # dev bootstrap; Alembic owns real schema
    seed_if_empty()
    yield                              # ← app runs here

app = FastAPI(lifespan=lifespan)
```

**Seed rows must be BUILT FRESH on every call.** A module-level list of ORM
instances is single-use: once committed, those objects are persistent and bound
to a closed session, so a later `s.add(p)` against a new database inserts
nothing. Symptom (cost ~10 minutes live): the first test passes and every test
after it sees an empty table. Keep seed data as plain dicts and construct the
models inside the function.

```python
SEED = [
    {"name": "Wireless Mouse", "price_cents": 1999, "stock": 5},
    # ...
]

def seed_if_empty():
    with Session(engine) as s:
        if s.scalar(select(func.count()).select_from(Product)):
            return
        s.add_all([Product(**row) for row in SEED])   # fresh objects each call
        s.commit()
```

## Jinja2 templates — the signature changed, and the error hides it

`TemplateResponse` now takes the **request FIRST**:

```python
from fastapi import Request
from fastapi.templating import Jinja2Templates

templates = Jinja2Templates(directory="templates")

@app.get("/")
def storefront(request: Request, db: Annotated[Session, Depends(get_db)]):
    products = db.execute(select(Product)).scalars().all()
    return templates.TemplateResponse(request, "storefront.html", {"products": products})
```

The old `TemplateResponse("storefront.html", {"request": request, ...})` form
raises **`TypeError: unhashable type: 'dict'`** — a message that points nowhere
near the real cause (seen live). If you see that error from a template route, it
is the argument order, nothing else.

Mount static files once, and reference them with `url_for`:
```python
from fastapi.staticfiles import StaticFiles
app.mount("/static", StaticFiles(directory="static"), name="static")
```
```html
<link rel="stylesheet" href="{{ url_for('static', path='/style.css') }}">
```

## Alembic — the migration that proves Postgres-readiness

```powershell
alembic init migrations
```
Then make exactly two edits before generating:
- `alembic.ini`: `sqlalchemy.url = sqlite:///./shop.db`
- `migrations/env.py`: import your `Base` and set `target_metadata = Base.metadata`
  (it ships as `target_metadata = None`, which autogenerates an EMPTY migration —
  the single most common Alembic mistake).

```powershell
alembic revision --autogenerate -m "initial schema"
alembic upgrade head
```
**Escape hatch:** if autogenerate fights you twice, stop — write the migration
file by hand with `op.create_table(...)` mirroring your models. A hand-written
migration that runs beats an autogenerated one that doesn't.

## Verifying it — uvicorn never exits, so never just run it

`run_command` waits for exit. Start, probe, and stop in ONE terminating command:

```powershell
$p = Start-Process python -ArgumentList '-m uvicorn app.main:app --port 8123' -PassThru -WindowStyle Hidden -RedirectStandardOutput srv.log -RedirectStandardError srv.err
$ok = $false
foreach ($i in 1..15) {
  Start-Sleep -Seconds 2
  try { $r = Invoke-WebRequest http://localhost:8123/api/products -UseBasicParsing -TimeoutSec 3; $ok = $true; break } catch {}
}
if ($ok) { "PRODUCTS: $($r.StatusCode)"; $r.Content.Substring(0, [Math]::Min(300, $r.Content.Length)) }
else { "SERVER NEVER CAME UP"; Get-Content srv.log, srv.err -ErrorAction SilentlyContinue | Select-Object -Last 25 }
taskkill /PID $($p.Id) /T /F | Out-Null
```

- Port **8123**, not 8000 — a stray server on the default port can fake a pass.
- `taskkill /T` kills the tree; `Stop-Process` orphans the child and holds the port.
- **Kill the server in the SAME command that started it.** A leaked uvicorn makes
  every later run fail with "address already in use" (this happened live).
- Server didn't come up? The answer is in `srv.log`/`srv.err`, not in your source.

## Tests: use TestClient, it needs no server at all

```python
from fastapi.testclient import TestClient
from app.main import app

client = TestClient(app)                  # starts/stops the app in-process

def test_catalog_lists_products():
    r = client.get("/api/products")
    assert r.status_code == 200
    assert len(r.json()) > 0
```
Point tests at a **separate temp DB** (env var or dependency override), never the
dev `shop.db` — tests that mutate real data pass once and fail forever after.

## Rules

- Read the FIRST error in a traceback, not the last line.
- `python -m pytest -q` after every feature; do not stack unverified features.
- NEVER "verify" by re-reading your own source — run it.
- A 200 is not proof a write landed. Query the DB and show the row.
