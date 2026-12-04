"""Transactional Qwen jobs, compatibility history and finite crash-safe leases."""
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import time
from uuid import uuid4
from fastapi import HTTPException
from app.models import db
from app.services.qwen_payload import encode_payload, decode_payload
from app.services.qwen_provider import BASE, MODEL, identifier
from app.services.credit_service import reserve_credit, settle

ACTIVE = ("queued","submitting","generating","downloading","review")
PUBLIC = ("generation_id","request_key","state","upstream_task_id","upstream_request_id",
          "error","created_at","updated_at","attempts")

def get(job_id, user_id=None):
    with closing(db.get_connection()) as con:
        row = con.execute("SELECT * FROM qwen_jobs WHERE generation_id=?" +
                          (" AND user_id=?" if user_id is not None else ""),
                          (job_id,user_id) if user_id is not None else (job_id,)).fetchone()
    if not row:
        raise HTTPException(404, "?????")
    return dict(row)

def public(row):
    value = {k:row[k] for k in PUBLIC}
    value["request_id"] = value.pop("request_key")
    if row["state"] == "completed":
        value["preview_url"] = f"/api/generations/{row['generation_id']}/preview"
        value["download_url"] = f"/api/qwen/jobs/{row['generation_id']}/download"
    return value

def list_jobs(user_id):
    with closing(db.get_connection()) as con:
        rows = con.execute("SELECT * FROM qwen_jobs WHERE user_id=? ORDER BY created_at DESC LIMIT 30",
                           (user_id,)).fetchall()
    return [public(dict(row)) for row in rows]

def create(user_id, payload):
    encoded = encode_payload(payload)
    digest = hashlib.sha256(encoded.encode()).hexdigest()
    now = time.time()
    gid = uuid4().hex
    with closing(db.get_connection()) as con, con:
        con.execute("BEGIN IMMEDIATE")
        existing = con.execute("SELECT * FROM qwen_jobs WHERE user_id=? AND request_key=?",
                               (user_id,payload["request_id"])).fetchone()
        if existing:
            if existing["payload_hash"] != digest:
                raise HTTPException(409, "??????????????")
            return dict(existing)
        marks = ",".join("?" for _ in ACTIVE)
        total, own = con.execute(
            f"SELECT COUNT(*),COALESCE(SUM(user_id=?),0) FROM qwen_jobs WHERE state IN ({marks})",
            (user_id,*ACTIVE)).fetchone()
        if total >= 16 or own >= 2:
            raise HTTPException(429, "??????????????")
        # Metadata and quota reservation share the same transaction.
        reserve_credit(con,user_id,gid)
        con.execute("""INSERT INTO generations
            (generation_id,user,asset_id,prompt,model,size,quality,status,created_at,type,workflow_json)
            VALUES (?,?,?,?,?,?,?,'pending',?,'qwen_image',?)""",
            (gid,user_id,payload["asset_ids"][0] if payload["asset_ids"] else None,
             payload["prompt"],MODEL,payload["parameters"]["size"],"standard",
             datetime.now(timezone.utc).isoformat(),encoded))
        con.execute("""INSERT INTO qwen_jobs
            (generation_id,user_id,request_key,payload_hash,payload_json,endpoint,model,state,created_at,updated_at)
            VALUES (?,?,?,?,?,?,?,'queued',?,?)""",
            (gid,user_id,payload["request_id"],digest,encoded,BASE,MODEL,now,now))
    return get(gid,user_id)

def claim():
    now = time.time()
    token = uuid4().hex
    with closing(db.get_connection()) as con, con:
        con.execute("BEGIN IMMEDIATE")
        # A process may have died after sending POST but before storing its response.
        con.execute("""UPDATE qwen_jobs SET state='review',error='submission_uncertain',
            lease_owner=NULL,lease_until=0,updated_at=?
            WHERE state='submitting' AND lease_until<?""",(now,now))
        row = con.execute("""SELECT * FROM qwen_jobs
            WHERE state IN ('generating','downloading') AND next_run<=? AND lease_until<?
            ORDER BY created_at LIMIT 1""",(now,now)).fetchone()
        if not row:
            active = con.execute("""SELECT COUNT(*) FROM qwen_jobs
                WHERE state IN ('submitting','generating','downloading','review')""").fetchone()[0]
            if active:
                return None
            row = con.execute("""SELECT * FROM qwen_jobs WHERE state='queued'
                AND next_run<=? AND lease_until<? ORDER BY created_at LIMIT 1""",(now,now)).fetchone()
        if not row:
            return None
        row = dict(row)
        state = "submitting" if row["state"] == "queued" else row["state"]
        con.execute("""UPDATE qwen_jobs SET state=?,lease_owner=?,lease_until=?,updated_at=?,
            submitted_at=CASE WHEN ?='submitting' THEN ? ELSE submitted_at END
            WHERE generation_id=?""",(state,token,now+120,now,state,now,row["generation_id"]))
        if state == "submitting":
            con.execute("UPDATE credit_holds SET submitted=1 WHERE generation_id=? AND state='reserved'",
                        (row["generation_id"],))
        row.update(state=state,lease_owner=token,lease_until=now+120)
        if state == "submitting":
            row["submitted_at"] = now
        return row

def update(row, state, *, task_id=None, request_id=None, error=None, delay=0,
           attempts=None, result=None):
    now = time.time()
    request_id = identifier(request_id)
    with closing(db.get_connection()) as con, con:
        con.execute("BEGIN IMMEDIATE")
        found = con.execute("SELECT lease_owner FROM qwen_jobs WHERE generation_id=?",
                            (row["generation_id"],)).fetchone()
        if not found or found["lease_owner"] != row["lease_owner"]:
            return False
        con.execute("""UPDATE qwen_jobs SET state=?,upstream_task_id=COALESCE(?,upstream_task_id),
            upstream_request_id=COALESCE(?,upstream_request_id),error=?,next_run=?,
            attempts=?,lease_owner=NULL,lease_until=0,updated_at=? WHERE generation_id=?""",
            (state,identifier(task_id),request_id,error,now+delay,
             row["attempts"] if attempts is None else attempts,now,row["generation_id"]))
        if task_id:
            con.execute("UPDATE generations SET task_id=? WHERE generation_id=?",
                        (identifier(task_id),row["generation_id"]))
        if state in ("completed","failed"):
            con.execute("""UPDATE generations SET status=?,error=?,filename=?,width=?,height=?,size_bytes=?
                WHERE generation_id=? AND status='pending'""",
                (state,error,result["filename"] if result else None,
                 result["width"] if result else None,result["height"] if result else None,
                 result["size_bytes"] if result else None,row["generation_id"]))
            settle(con,row["generation_id"],state)
    return True

def resume(job_id,user_id):
    now = time.time()
    with closing(db.get_connection()) as con, con:
        con.execute("BEGIN IMMEDIATE")
        row = con.execute("SELECT * FROM qwen_jobs WHERE generation_id=? AND user_id=?",
                          (job_id,user_id)).fetchone()
        if not row:
            raise HTTPException(404,"?????")
        if (row["state"] != "review" or not row["upstream_task_id"]
                or row["resumes"] >= 3 or now-row["updated_at"] < 30
                or now-(row["submitted_at"] or row["created_at"]) >= 23*3600):
            raise HTTPException(409,"?????????????????????")
        con.execute("""UPDATE qwen_jobs SET state='generating',attempts=0,next_run=0,
            resumes=resumes+1,error=NULL,updated_at=? WHERE generation_id=?""",(now,job_id))
    return get(job_id,user_id)
