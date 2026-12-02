"""Shared GEX calculator accessors."""
from fastapi import HTTPException


def get_gex_calculator():
    """Canonical singleton — must match `backend.app.utils.gex_canonical`."""
    try:
        from backend.app.utils.gex_canonical import get_gex_calculator_singleton

        return get_gex_calculator_singleton()
    except ImportError as e:
        raise HTTPException(
            status_code=503,
            detail=f"GEXCalculator import failed: {e}",
        )
