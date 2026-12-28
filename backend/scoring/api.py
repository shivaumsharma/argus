"""
Scoring API: how suspicious is this account, or this group of accounts?

It answers from the newest snapshot the stream consumer published and applies the detector's own
rules. It only reports a score. Nothing here bans, blocks or moves money.

Run: uvicorn backend.scoring.api:app --port 8000   (interactive docs at /docs)
"""

import os
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, StringConstraints

from ..streaming.store import STORE_DIR
from .snapshot import NoSnapshot, Snapshot, SnapshotStore, UnknownAccounts

MAX_RING_ACCOUNTS = 500
AccountId = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]

app = FastAPI(title="Argus scoring API", version="1.0.0", description=__doc__.split("\n\nRun:")[0])
snapshots = SnapshotStore(os.environ.get("ARGUS_SERVING_DIR", STORE_DIR / "serving"))


class RingRequest(BaseModel):
    account_ids: list[AccountId] = Field(min_length=2, max_length=MAX_RING_ACCOUNTS,
                                         examples=[["U000001", "U000002", "U000003"]])


def current_snapshot() -> Snapshot:
    return snapshots.current()


Current = Annotated[Snapshot, Depends(current_snapshot)]


@app.exception_handler(NoSnapshot)
def _no_snapshot(_request, exc):
    return JSONResponse(status_code=503, content={"detail": str(exc)}, headers={"Retry-After": "10"})


@app.exception_handler(UnknownAccounts)
def _unknown_accounts(_request, exc):
    return JSONResponse(status_code=404, content={"detail": "Unknown account ids", "account_ids": exc.ids[:20]})


@app.get("/health")
def health():
    """Is the process up?"""
    return {"status": "ok"}


@app.get("/ready")
def ready(snapshot: Current):
    """Is there data to score against? Returns 503 until the first snapshot is published."""
    return {"status": "ready", "snapshot": snapshot.info}


@app.get("/score/account/{user_id}")
def score_account(user_id: str, snapshot: Current):
    """Scores one account from the group it belongs to, with its own sharing and referral features."""
    return {**snapshot.score_account(user_id), "snapshot": snapshot.info["version"]}


@app.post("/score/ring")
def score_ring(request: RingRequest, snapshot: Current):
    """Scores a list of accounts as one group. The list does not have to match a group Argus found."""
    if len(set(request.account_ids)) < 2:
        raise HTTPException(status_code=422, detail="A ring needs at least two different accounts")
    return {**snapshot.score_accounts_as_ring(request.account_ids), "snapshot": snapshot.info["version"]}


@app.get("/score/ring/{ring_id}")
def score_known_ring(ring_id: str, snapshot: Current):
    """The stored verdict for a group Argus found. Ring ids are only stable within one snapshot."""
    ring = snapshot.ring(ring_id)
    if ring is None:
        raise HTTPException(status_code=404, detail=f"Ring {ring_id[:64]} not found")
    return {**ring, "snapshot": snapshot.info["version"]}
