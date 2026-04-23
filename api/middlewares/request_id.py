# -*- coding: utf-8 -*-
"""
Request ID middleware for traceable API errors and logs.
"""

from __future__ import annotations

from uuid import uuid4

from fastapi import Request
from starlette.middleware.base import BaseHTTPMiddleware


def ensure_request_id(request: Request) -> str:
    """Return the active request id, creating and storing one when needed."""
    request_id = getattr(request.state, "request_id", None)
    if isinstance(request_id, str) and request_id:
        return request_id

    request_id = request.headers.get("X-Request-ID") or uuid4().hex
    request.state.request_id = request_id
    return request_id


class RequestIdMiddleware(BaseHTTPMiddleware):
    """Attach request_id on each request."""

    async def dispatch(self, request: Request, call_next):
        request_id = ensure_request_id(request)
        response = await call_next(request)
        response.headers["X-Request-ID"] = request_id
        return response


def add_request_id_middleware(app) -> None:
    """Register request-id middleware for all incoming requests."""
    app.add_middleware(RequestIdMiddleware)
