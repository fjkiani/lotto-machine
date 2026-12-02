"""Lazy-init singletons for economic API enrichment modules."""
import logging
import sys
from pathlib import Path

# backend/ root (parents: common→economic→v1→api→app→backend)
_BACKEND_ROOT = Path(__file__).resolve().parents[4]
if str(_BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(_BACKEND_ROOT))

logger = logging.getLogger(__name__)

_te_scraper = None
_fedwatch = None
_release_detector = None
_fed_predictor = None
_threshold_engine = None
_nowcast_client = None
_macro_regime = None


def get_te_scraper():
    global _te_scraper
    if _te_scraper is None:
        from live_monitoring.enrichment.apis.te_calendar_scraper import TECalendarScraper
        _te_scraper = TECalendarScraper(cache_ttl=300)
    return _te_scraper


def get_fedwatch():
    global _fedwatch
    if _fedwatch is None:
        from live_monitoring.enrichment.apis.fedwatch_diy import FedWatchEngine
        _fedwatch = FedWatchEngine()
    return _fedwatch


def get_release_detector():
    global _release_detector
    if _release_detector is None:
        from live_monitoring.enrichment.apis.release_detector import ReleaseDetector
        _release_detector = ReleaseDetector()
    return _release_detector


def get_fed_predictor():
    global _fed_predictor
    if _fed_predictor is None:
        from live_monitoring.agents.economic.fed_shift_predictor import FedShiftPredictor
        _fed_predictor = FedShiftPredictor()
    return _fed_predictor


def get_threshold_engine():
    global _threshold_engine
    if _threshold_engine is None:
        from live_monitoring.enrichment.apis.dynamic_threshold_engine import DynamicThresholdEngine
        _threshold_engine = DynamicThresholdEngine()
    return _threshold_engine


def get_nowcast_client():
    global _nowcast_client
    if _nowcast_client is None:
        from live_monitoring.enrichment.apis.cleveland_fed_nowcast import ClevelandFedNowcast
        _nowcast_client = ClevelandFedNowcast()
    return _nowcast_client


def get_macro_regime():
    global _macro_regime
    if _macro_regime is None:
        from live_monitoring.agents.economic.macro_regime_detector import MacroRegimeDetector
        _macro_regime = MacroRegimeDetector()
    return _macro_regime
