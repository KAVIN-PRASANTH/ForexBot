"""Aggregate API router for the backend service."""
from __future__ import annotations

from fastapi import APIRouter

from app.api.routes.health import router as health_router
from app.api.routes.trades import router as trades_router

api_router = APIRouter()
api_router.include_router(health_router, prefix="/health", tags=["health"])
api_router.include_router(trades_router, prefix="/trades", tags=["trades"])
api_router.include_router(trades_router, prefix="/analytics", tags=["analytics"])
