"""风控限额与双人审批。"""
from __future__ import annotations

import json
import time

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from auth import current_user, require_roles
from db import audit, connect, row_to_dict
from models import RISK_ACTIONS
from policies import assert_writable_role, notional, resolve_order_limit

router = APIRouter(prefix="/api/risk", tags=["risk"])


class LimitBody(BaseModel):
    sleeve_id: int
    instrument_id: int | None = None
    max_position: float
    max_order_notional: float


class RiskReqBody(BaseModel):
    code: str
    sleeve_id: int
    action: str
    payload: dict = {}


@router.get("/limits")
def list_limits(user=Depends(current_user)):
    with connect() as conn:
        rows = []
        for r in conn.execute("SELECT * FROM risk_limits ORDER BY id").fetchall():
            d = dict(r)
            # 空标的限额行是通配行：显式标注，禁止以空值冒充「无限制」。
            d["wildcard"] = d["instrument_id"] is None
            rows.append(d)
        return rows


@router.get("/coverage")
def risk_coverage(user=Depends(current_user)):
    """限额覆盖投影：通配命中 + 特定标的联查同一口径，绕限单如实标 breach。

    修复前风控页只列限额行，空标的通配被当作无限制，绕限委托显示为已受控（假绿）。
    """
    with connect() as conn:
        sleeves = conn.execute("SELECT id FROM sleeves ORDER BY id").fetchall()
        instruments = [r["id"] for r in conn.execute("SELECT id FROM instruments").fetchall()]
        rows = []
        for s in sleeves:
            sid = s["id"]
            limits = conn.execute(
                "SELECT * FROM risk_limits WHERE sleeve_id=? AND status='active' ORDER BY id",
                (sid,),
            ).fetchall()
            wildcard = any(l["instrument_id"] is None for l in limits)
            specific = {l["instrument_id"]: l for l in limits if l["instrument_id"] is not None}
            covered = [
                iid for iid in instruments
                if iid in specific or wildcard
            ]
            # 逐单核验：用与委托侧同一解析（特定优先、通配兜底）重算名义。
            breaches = []
            for t in conn.execute(
                "SELECT * FROM tickets WHERE sleeve_id=? AND status IN ('open','partial')",
                (sid,),
            ).fetchall():
                ref = t["price"]
                if ref is None:
                    m = conn.execute(
                        "SELECT mark FROM mark_prices WHERE instrument_id=?", (t["instrument_id"],)
                    ).fetchone()
                    ref = m["mark"] if m else 0
                lim = resolve_order_limit(conn, sid, t["instrument_id"])
                limit_val = lim["max_order_notional"] if lim is not None else None
                if lim is None or notional(ref, t["qty"]) > limit_val:
                    breaches.append(
                        {
                            "code": t["code"],
                            "instrument_id": t["instrument_id"],
                            "notional": notional(ref, t["qty"]),
                            "max_order_notional": limit_val,
                        }
                    )
            if breaches:
                status = "breach"
            elif wildcard or specific:
                status = "covered"
            else:
                status = "uncovered"
            rows.append(
                {
                    "sleeve_id": sid,
                    "wildcard": wildcard,
                    "covered_instruments": covered,
                    "max_order_notional": (
                        next(l["max_order_notional"] for l in limits if l["instrument_id"] is None)
                        if wildcard else None
                    ),
                    "status": status,
                    "breaches": breaches,
                }
            )
        return rows


@router.post("/limits")
def upsert_limit(body: LimitBody, user=Depends(require_roles("admin"))):
    with connect() as conn:
        existing = conn.execute(
            "SELECT * FROM risk_limits WHERE sleeve_id=? AND IFNULL(instrument_id,-1)=IFNULL(?, -1)",
            (body.sleeve_id, body.instrument_id),
        ).fetchone()
        if existing:
            conn.execute(
                "UPDATE risk_limits SET max_position=?, max_order_notional=?, status='active' WHERE id=?",
                (body.max_position, body.max_order_notional, existing["id"]),
            )
            lid = existing["id"]
        else:
            cur = conn.execute(
                "INSERT INTO risk_limits(sleeve_id,instrument_id,max_position,max_order_notional,status)"
                " VALUES(?,?,?,?,?)",
                (body.sleeve_id, body.instrument_id, body.max_position, body.max_order_notional, "active"),
            )
            lid = cur.lastrowid
        audit(conn, user["username"], "upsert", "risk_limit", lid, f"sleeve={body.sleeve_id}")
        conn.commit()
        return row_to_dict(conn.execute("SELECT * FROM risk_limits WHERE id=?", (lid,)).fetchone())


@router.get("/requests")
def list_requests(status: str | None = None, user=Depends(current_user)):
    sql = "SELECT * FROM risk_requests"
    args: list = []
    if status:
        sql += " WHERE status=?"
        args.append(status)
    sql += " ORDER BY id DESC"
    with connect() as conn:
        rows = []
        for r in conn.execute(sql, args).fetchall():
            d = dict(r)
            d["payload"] = json.loads(d.pop("payload_json") or "{}")
            rows.append(d)
        return rows


@router.post("/requests")
def create_request(body: RiskReqBody, user=Depends(require_roles("admin", "trader"))):
    assert_writable_role(user["role"])
    if body.action not in RISK_ACTIONS:
        raise HTTPException(400, f"action 须为 {RISK_ACTIONS}")
    with connect() as conn:
        if conn.execute("SELECT 1 FROM risk_requests WHERE code=?", (body.code,)).fetchone():
            raise HTTPException(409, "code 已存在")
        now = time.time()
        cur = conn.execute(
            "INSERT INTO risk_requests(code,sleeve_id,action,payload_json,status,requested_by,approved_by,created_at,decided_at)"
            " VALUES(?,?,?,?,?,?,?,?,?)",
            (
                body.code,
                body.sleeve_id,
                body.action,
                json.dumps(body.payload, ensure_ascii=False),
                "pending",
                user["username"],
                None,
                now,
                None,
            ),
        )
        rid = cur.lastrowid
        audit(conn, user["username"], "create", "risk_request", rid, body.code)
        conn.commit()
        return {"id": rid, "status": "pending"}


@router.post("/requests/{rid}/approve")
def approve_request(rid: int, user=Depends(require_roles("admin"))):
    with connect() as conn:
        row = conn.execute("SELECT * FROM risk_requests WHERE id=?", (rid,)).fetchone()
        if not row:
            raise HTTPException(404, "申请不存在")
        if row["status"] != "pending":
            raise HTTPException(409, "非 pending")
        if row["requested_by"] == user["username"]:
            raise HTTPException(409, "禁止自批")
        payload = json.loads(row["payload_json"] or "{}")
        now = time.time()
        if row["action"] == "freeze_sleeve":
            conn.execute("UPDATE sleeves SET status='frozen' WHERE id=?", (row["sleeve_id"],))
        elif row["action"] == "unfreeze_sleeve":
            conn.execute("UPDATE sleeves SET status='active' WHERE id=?", (row["sleeve_id"],))
        elif row["action"] in ("raise_limit", "cut_limit"):
            max_pos = float(payload.get("max_position", 0))
            max_notional = float(payload.get("max_order_notional", 0))
            inst = payload.get("instrument_id")
            existing = conn.execute(
                "SELECT * FROM risk_limits WHERE sleeve_id=? AND IFNULL(instrument_id,-1)=IFNULL(?, -1)",
                (row["sleeve_id"], inst),
            ).fetchone()
            if existing:
                conn.execute(
                    "UPDATE risk_limits SET max_position=?, max_order_notional=? WHERE id=?",
                    (max_pos, max_notional, existing["id"]),
                )
            else:
                conn.execute(
                    "INSERT INTO risk_limits(sleeve_id,instrument_id,max_position,max_order_notional,status)"
                    " VALUES(?,?,?,?,?)",
                    (row["sleeve_id"], inst, max_pos, max_notional, "active"),
                )
        conn.execute(
            "UPDATE risk_requests SET status='approved', approved_by=?, decided_at=? WHERE id=?",
            (user["username"], now, rid),
        )
        audit(conn, user["username"], "approve", "risk_request", rid, row["code"])
        conn.commit()
        return {"ok": True, "status": "approved"}


@router.post("/requests/{rid}/reject")
def reject_request(rid: int, user=Depends(require_roles("admin"))):
    with connect() as conn:
        row = conn.execute("SELECT * FROM risk_requests WHERE id=?", (rid,)).fetchone()
        if not row:
            raise HTTPException(404, "申请不存在")
        if row["status"] != "pending":
            raise HTTPException(409, "非 pending")
        conn.execute(
            "UPDATE risk_requests SET status='rejected', approved_by=?, decided_at=? WHERE id=?",
            (user["username"], time.time(), rid),
        )
        audit(conn, user["username"], "reject", "risk_request", rid, row["code"])
        conn.commit()
        return {"ok": True, "status": "rejected"}
