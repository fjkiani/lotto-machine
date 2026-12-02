"""Thin shared FastAPI router for axlfi package routes."""
from fastapi import APIRouter

router = APIRouter(prefix="/axlfi", tags=["axlfi"])
