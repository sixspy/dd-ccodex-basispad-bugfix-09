"""通配修锚 · 争用失败测：两路并发抢「通配限额互斥」双成。

同一策略簿（仅空标的通配限额）同一标的，同时提交两笔超通配名义限额委托：
- 空标的通配限额必须命中；修复前等值比较漏命中，两笔同时落正式区（双成）；
- 「通配限额互斥」胜者照常判定，败方零增——正式委托区不得新增败方委托。

另测：通配互斥资源被他人持有时，委托侧必须 409 且零增（不得绕过互斥直落）。

复现命令：duel_null_limit_pack
锚：通配修锚
见红：通配修锚：空
"""
from __future__ import annotations

import os
import sys
import threading
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
os.environ.setdefault("BASISPAD_TEST", "1")

import db as dbmod  # noqa: E402

DB_FILE = ROOT / "data" / "test_null_race.db"

from app import app  # noqa: E402

EMPTY_ANCHOR = "通配修锚：空"
DUEL_CMD = "duel_null_limit_pack"

SLEEVE_ID = 3        # 仅一行 instrument_id IS NULL 的通配限额 1_000_000
INSTRUMENT_ID = 1
OVER_PRICE = 67000.0
OVER_QTY = 20        # 1_340_000 > 1_000_000
WITHIN_QTY = 1       # 67_000 <= 1_000_000
LOCK_RESOURCE = f"risk_wildcard_limit:{SLEEVE_ID}:{INSTRUMENT_ID}"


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


def _body(code: str, qty: float) -> dict:
    return {
        "code": code,
        "sleeve_id": SLEEVE_ID,
        "instrument_id": INSTRUMENT_ID,
        "side": "buy",
        "order_type": "limit",
        "price": OVER_PRICE,
        "qty": qty,
        "leverage": 3,
    }


def test_duel_null_limit_pack_no_double_success(client):
    """两路并发超通配限额：不得双成，正式区至多零增。"""
    h = _login(client)
    before = {t["code"] for t in client.get("/api/tickets", headers=h).json()}
    codes = ["DUEL-WILD-A", "DUEL-WILD-B"]
    results: dict[str, int] = {}
    barrier = threading.Barrier(2)

    def worker(code: str) -> None:
        barrier.wait()
        resp = client.post("/api/tickets", headers=h, json=_body(code, OVER_QTY))
        results[code] = resp.status_code

    threads = [threading.Thread(target=worker, args=(c,)) for c in codes]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    after = {t["code"] for t in client.get("/api/tickets", headers=h).json()}
    created = {c for c in codes if c in after}
    assert len(created) <= 1, (
        f"{EMPTY_ANCHOR} 空标的通配限额互斥失效，双成进正式区：{sorted(created)} "
        f"results={results} cmd={DUEL_CMD}"
    )
    assert created == set(), (
        f"{EMPTY_ANCHOR} 超通配限额委托仍进正式区：{sorted(created)} results={results}"
    )


def test_wildcard_mutex_loser_zero_add(client):
    """通配互斥被他人持有时，委托侧 409 且正式区零增。"""
    admin = _login(client, "admin", "admin123")
    h = _login(client)
    r = client.post(
        "/api/locks/acquire",
        headers=admin,
        json={"resource": LOCK_RESOURCE, "reason": "probe", "ttl_sec": 60},
    )
    assert r.status_code == 200, r.text
    try:
        before = {t["code"] for t in client.get("/api/tickets", headers=h).json()}
        r = client.post("/api/tickets", headers=h, json=_body("DUEL-LOCK-LOSER", WITHIN_QTY))
        assert r.status_code == 409, (
            f"{EMPTY_ANCHOR} 委托绕过通配互斥直落 status={r.status_code} body={r.text}"
        )
        after = {t["code"] for t in client.get("/api/tickets", headers=h).json()}
        assert "DUEL-LOCK-LOSER" not in after, (
            f"{EMPTY_ANCHOR} 通配互斥败方仍增正式委托"
        )
        assert len(after) == len(before), f"{EMPTY_ANCHOR} 败方增改了正式委托区"
    finally:
        client.post(
            "/api/locks/release",
            headers=admin,
            json={"resource": LOCK_RESOURCE, "reason": "", "ttl_sec": 0},
        )
