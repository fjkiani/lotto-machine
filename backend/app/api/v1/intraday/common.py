"""Intraday snapshot path + hydration cache."""
SNAPSHOT_PATH = "/tmp/intraday_snapshot.json"
_HYDRATED_CACHE: dict = {"ts": 0.0, "data": None}
_CACHE_TTL_SEC = 45.0
