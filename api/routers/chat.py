"""
Artilery API — Chat Router.

POST /chat — Ask the chatbot a question about the current session
GET  /chat — Earlier turns of the conversation
"""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from agents.chatbot.agent import ask
from api.deps import limit, require_session
from shared import context, pg
from shared.config import get_settings

router = APIRouter(prefix="/chat")


class ChatRequest(BaseModel):
    query: str = Field(min_length=1, max_length=500)


class ChatResponse(BaseModel):
    answer: str
    sources: list[str] = []


@router.post("", response_model=ChatResponse)
def chat(body: ChatRequest, request: Request, session: str = Depends(require_session)) -> ChatResponse:
    limit(request, "chat", get_settings().CHATS_PER_HOUR)
    with context.event_context({"session_id": session, "payload": {}}):
        history = pg.PgState().get_chat_history(session, limit=6)
        result = asyncio.run(ask(query=body.query, session_id=session, history=history))
    return ChatResponse(answer=result["answer"], sources=result["sources"])


@router.get("")
def history(session: str = Depends(require_session)) -> dict[str, list[dict[str, Any]]]:
    with context.event_context({"session_id": session, "payload": {}}):
        return {"turns": pg.PgState().get_chat_history(session, limit=50)}
