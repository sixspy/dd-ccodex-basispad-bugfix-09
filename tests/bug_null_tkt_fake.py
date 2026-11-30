"""通配修锚 · 失败测乙：风控页把绕限委托当成已受控「假绿」。

与测甲同一口径（甲路径：命中拒写）。本文件只校验受控状态投影：
- 空标的通配限额必须在风控页显式为通配覆盖（wildcard=True），
  不得以 0/空/无行冒充「无限制」；
- 已存在于正式委托区的绕限单（历史旁路）必须被风控页标为 breach，
  不得继续显示为已受控（假绿）。

锚：通配修锚
见红：通配修锚：空
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
os.environ.setdefault("BASISPAD_TEST", "1")

import db as dbmod  # noqa: E402

DB_FILE = ROOT / "data" / "test_null_tkt.db"

from app import app  # noqa: E402

EMPTY_ANCHOR = "通配修锚：空"

SLEEVE_ID = 3        # 仅一行 instrument_id IS NULL 的通配限额 1_000_000
ROGUE_QTY = 20       # 20 * 67000 = 1_340_000 > 1_000_000
ROGUE_PRICE = 67000.0


@pytest.fixture()
def client():
    if DB_FILE.exists():
        DB_FILE.unlink()
    dbmod.DB_PATH = DB_FILE
    dbmod.init_db()
    # 置换入一条旁路超限委托（模拟修复前绕过通配限额落库的正式委托）。
    with dbmod.connect() as conn:
        conn.execute(
            "INSERT INTO tickets(code,sleeve_id,instrument_id,side,order_type,price,qty,"
            "filled_qty,status,leverage,created_by,created_at,note)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            ("ROGUE-WILD-001", SLEEVE_ID, 1, "buy", "limit", ROGUE_PRICE, ROGUE_QTY,
             0, "open", 3, "trader", time.time(), "旁路超限"),
        )
        conn.commit()
    with TestClient(app) as c:
        yield c
    dbmod.DB_PATH = ROOT / "data" / "test_app.db"
    if DB_FILE.exists():
        DB_FILE.unlink()


def _login(client: TestClient, username: str = "trader", password: str = "trader123") -> dict:
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def test_wildcard_limit_projected_as_covered(client):
    """只有通配行时，风控页必须显示通配覆盖与限额值。"""
    h = _login(client)
    r = client.get("/api/risk/coverage", headers=h)
    assert r.status_code == 200, (
        f"{EMPTY_ANCHOR} 风控页无覆盖投影，绕限委托仍被当已受控 "
        f"status={r.status_code} body={r.text}"
    )
    rows = {row["sleeve_id"]: row for row in r.json()}
    cov = rows[SLEEVE_ID]
    assert cov["wildcard"] is True, f"{EMPTY_ANCHOR} 通配行未投影为通配：{cov}"
    assert cov["max_order_notional"] == 1_000_000.0, (
        f"{EMPTY_ANCHOR} 通配限额未投影：{cov}"
    )
    assert cov["covered_instruments"], f"{EMPTY_ANCHOR} 通配未声明受控标的：{cov}"


def test_bypassed_ticket_flagged_not_fake_green(client):
    """旁路超限单必须被标 breach，不得在风控页显示为已受控。"""
    h = _login(client)
    r = client.get("/api/risk/coverage", headers=h)
    assert r.status_code == 200, (
        f"{EMPTY_ANCHOR} 风控页无覆盖投影，绕限委托假绿 status={r.status_code}"
    )
    rows = {row["sleeve_id"]: row for row in r.json()}
    cov = rows[SLEEVE_ID]
    breaches = {b["code"] for b in cov["breaches"]}
    assert "ROGUE-WILD-001" in breaches, (
        f"{EMPTY_ANCHOR} 绕限委托未被标记 breach，风控页假绿：{cov}"
    )
    assert cov["status"] == "breach", f"{EMPTY_ANCHOR} 覆盖状态未转 breach：{cov}"


def test_sleeve_without_limits_not_fake_green(client):
    """无任何限额行的策略簿（策略簿 4）不得被判成已受控。"""
    h = _login(client)
    r = client.get("/api/risk/coverage", headers=h)
    assert r.status_code == 200, r.text
    rows = {row["sleeve_id"]: row for row in r.json()}
    cov = rows.get(4)
    assert cov is not None, f"{EMPTY_ANCHOR} 风控页漏掉无限额策略簿"
    assert cov["wildcard"] is False, f"{EMPTY_ANCHOR} 无限额簿被判成通配受控：{cov}"
    assert cov["covered_instruments"] == [], f"{EMPTY_ANCHOR} 无限额簿被伪造成已覆盖：{cov}"
    assert cov["status"] == "uncovered", f"{EMPTY_ANCHOR} 无限额簿未标 uncovered：{cov}"
