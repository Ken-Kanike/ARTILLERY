"""Shared request checks: who the visitor is and how much they may do."""

from __future__ import annotations

import hashlib
from typing import Optional

from fastapi import Header, HTTPException, Request

from shared import pg
from shared.config import get_settings

HOUR = 3600
DAY = 86400


def visitor_key(request: Request) -> str:
    """A one-way key for the visitor's address, so no IP address is stored."""
    header = get_settings().CLIENT_IP_HEADER
    address = request.headers.get(header, "").split(",")[0].strip() if header else ""
    if not address and request.client:
        address = request.client.host
    return hashlib.sha256(f"artilery:{address}".encode()).hexdigest()[:24]


def require_session(x_session_id: Optional[str] = Header(None)) -> str:
    if not get_settings().SANDBOX:
        raise HTTPException(404, "The sandbox is switched off on this server.")
    if not x_session_id or len(x_session_id) > 64 or not pg.session_exists(x_session_id):
        raise HTTPException(401, "This session has expired. Start a new one.")
    return x_session_id


def limit(request: Request, kind: str, per_hour: int) -> None:
    if not pg.allow(f"{kind}:{visitor_key(request)}", per_hour, HOUR):
        raise HTTPException(429, f"You reached the limit of {per_hour} per hour. Try again later.")
    if not pg.allow(f"{kind}:all", get_settings().ACTIONS_PER_DAY_TOTAL, DAY):
        raise HTTPException(429, "The sandbox reached its limit for today. Try again tomorrow.")
