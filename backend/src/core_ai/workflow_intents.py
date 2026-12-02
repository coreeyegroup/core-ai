"""Durable responses for requests that can be retried after a lost acknowledgment."""
import hashlib
import json

from fastapi import HTTPException
from psycopg.types.json import Jsonb


def fingerprint(body, target=None):
    value = {"target": str(target) if target else None,
             "body": body.model_dump(mode="json", exclude={"request_id"})}
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
                                     allow_nan=False).encode()).hexdigest()


def replay(conn, owner, operation, request, digest, *, lock=False):
    if request is None:
        return None
    if lock:
        key = f"{owner}:{operation}:{request}"
        conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (key,))
    row = conn.execute("""SELECT body_digest,response FROM workflow_intents
        WHERE owner_id=%s AND operation=%s AND request_id=%s""",
        (owner, operation, request)).fetchone()
    if row is None:
        return None
    if row["body_digest"] != digest:
        raise HTTPException(409, "Request ID was already used with different inputs.")
    return row["response"]


def remember(conn, owner, operation, request, digest, response):
    if request is not None:
        conn.execute("""INSERT INTO workflow_intents(owner_id,operation,request_id,body_digest,response)
            VALUES (%s,%s,%s,%s,%s)""", (owner, operation, request, digest, Jsonb(response)))
    return response
