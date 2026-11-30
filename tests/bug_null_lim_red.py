"""通配修锚 · 失败测甲：空标的通配限额未命中时，超限委托仍被建成。

复现夹具起笔：「仅有通配限额时超限委托仍成功」。

正确性口径固定走甲路径——通配限额命中后**整笔拒写回滚**，正式委托零增；
本文件不落影子草案（乙路径），两种口径不得混用。

锚：通配修锚
见红：通配修锚：空
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
os.environ.setdefault("BASISPAD_TEST", "1")

import db as dbmod  # noqa: E402

DB_FILE = ROOT / "data" / "test_null_lim.db"

from app import app  # noqa: E402

ANCHOR = "通配修锚"
EMPTY_ANCHOR = "通配修锚：空"

# 种子：策略簿 3 仅有一行 instrument_id IS NULL 的通配限额 1_000_000。
SLEEVE_ID = 3
INSTRUMENT_ID = 1  # BTC-USDT-PERP，tick 0.1 / lot 0.001
OVER_PRICE = 67000.0
OVER_QTY = 20  # 1_340_000 > 1_000_000
WITHIN_QTY = 1  # 67_000 <= 1_000_000


@pytest.fixture()
def client():
    if DB_FILE.exists():
        DB_FILE.unlink()
    dbmod.DB_PATH = DB_FILE
    dbmod.init_db()
    with TestClient(app) as c:
        yield c
    dbmod.DB_PATH = ROOT / "data" / "test_app.db"
    if DB_FILE.exists():
        DB_FILE.unlink()


def _login(client: TestClient, username: str = "trader", password: str = "trader123") -> dict:
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def _body(code: str, *, sleeve_id: int = SLEEVE_ID, instrument_id: int = INSTRUMENT_ID,
          price: float = OVER_PRICE, qty: float = OVER_QTY) -> dict:
    return {
        "code": code,
        "sleeve_id": sleeve_id,
        "instrument_id": instrument_id,
        "side": "buy",
        "order_type": "limit",
        "price": price,
        "qty": qty,
        "leverage": 3,
    }


def test_null_wildcard_limit_rejects_over_notional(client):
    """失败测甲：通配限额未生效 → 超限委托仍建成（红）。"""
    h = _login(client)
    before = client.get("/api/tickets", headers=h).json()
    r = client.post("/api/tickets", headers=h, json=_body("RED-WILD-OVER-01"))
    assert r.status_code == 409, (
        f"{EMPTY_ANCHOR} 空标的通配限额未命中，超限委托仍建成 "
        f"status={r.status_code} body={r.text}"
    )
    after = client.get("/api/tickets", headers=h).json()
    assert all(t["code"] != "RED-WILD-OVER-01" for t in after), (
        f"{EMPTY_ANCHOR} 超限委托未整笔回滚，正式委托区仍新增"
    )
    assert len(after) == len(before), f"{EMPTY_ANCHOR} 拒写后正式委托数量变化"


def test_null_wildcard_limit_allows_within_notional(client):
    """通配命中但未超限时正常放行，且限额判定不是一刀切。"""
    h = _login(client)
    r = client.post("/api/tickets", headers=h, json=_body("RED-WILD-WITHIN-01", qty=WITHIN_QTY))
    assert r.status_code == 200, f"{EMPTY_ANCHOR} 通配限额内委托被误拒 body={r.text}"
    assert r.json()["code"] == "RED-WILD-WITHIN-01"


def test_specific_limit_precedes_null_wildcard(client):
    """同簿既有特定标的限额时特定行优先，通配行不得抢先生效。"""
    admin = _login(client, "admin", "admin123")
    r = client.post(
        "/api/risk/limits",
        headers=admin,
        json={"sleeve_id": 1, "instrument_id": None, "max_position": 1,
              "max_order_notional": 100_000},
    )
    assert r.status_code == 200, r.text
    h = _login(client)
    # 策略簿 1 / 标的 1 特定限额 500_000；201_000 低于特定、高于通配。
    r = client.post(
        "/api/tickets",
        headers=h,
        json=_body("RED-SPECIFIC-WINS-01", sleeve_id=1, instrument_id=1, qty=3),
    )
    assert r.status_code == 200, (
        f"{EMPTY_ANCHOR} 通配行抢先于特定标的限额生效 body={r.text}"
    )
