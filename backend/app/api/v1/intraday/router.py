"""Thin shared FastAPI router for intraday package routes."""
from fastapi import APIRouter

router = APIRouter(prefix="/intraday", tags=["intraday"])
