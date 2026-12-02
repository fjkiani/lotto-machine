"""Darkpool sectors (Pro)."""
import logging
from datetime import datetime
from typing import Any, Callable, Optional

from fastapi import HTTPException, Query

from .common import _extract_rows, _get_client, _require_data, _safe_call
from .router import router

logger = logging.getLogger(__name__)

@router.get("/darkpool-sectors")
async def darkpool_sectors():
    """Pro-gated sector dark-pool aggregate. Fail-closed on 403/paywall."""
    def _run():
        data = _get_client().get_darkpool_sectors()
        return _require_data(data, "Darkpool sectors unavailable (Pro)", pro=True)
    return _safe_call(_run, "Darkpool sectors")
