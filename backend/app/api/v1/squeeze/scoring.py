"""yfinance squeeze scoring + curated watchlist."""
import logging
from datetime import datetime
from typing import Optional

from .models import SqueezeCandidateResponse

logger = logging.getLogger(__name__)

# High-SI watchlist — curated, covers classic and current squeeze setups
SQUEEZE_WATCHLIST = [
    'GME', 'AMC', 'BB', 'NOK',
    'LCID', 'RIVN', 'NIO', 'WKHS', 'PLUG', 'FCEL',
    'MARA', 'RIOT', 'HUT', 'BITF', 'COIN', 'MSTR',
    'SAVA', 'PLTR', 'SOFI', 'UPST', 'AFRM', 'CVNA', 'BYND', 'SPCE',
]


def score_squeeze_yfinance(symbol: str) -> Optional[SqueezeCandidateResponse]:
    """
    Score a squeeze candidate using yfinance (no paid API).
    Scoring (0-100): SI 40pts + borrow-proxy 30pts + volume 20pts + momentum 10pts
    """
    import yfinance as yf
    try:
        t = yf.Ticker(symbol)
        info = t.info
        si_pct = float(info.get('shortPercentOfFloat') or 0) * 100
        short_ratio = float(info.get('shortRatio') or 0)
        current_price = float(info.get('currentPrice') or info.get('regularMarketPrice') or 0)
        if current_price <= 0 or si_pct <= 0:
            return None

        si_score = min((si_pct / 30) * 40, 40)
        borrow_fee_score = min(short_ratio * 2, 30)

        hist = t.history(period='5d')
        if hist.empty:
            return None
        cur = float(hist['Close'].iloc[-1])
        ago = float(hist['Close'].iloc[0])
        price_change_5d = ((cur - ago) / ago) * 100 if ago > 0 else 0.0
        vol_cur = float(hist['Volume'].iloc[-1])
        vol_avg = float(hist['Volume'].mean())
        volume_ratio = vol_cur / vol_avg if vol_avg > 0 else 1.0
        volume_score = min((volume_ratio - 1.0) * 10, 20) if volume_ratio > 1.0 else 0.0
        momentum_score = min(max(price_change_5d, 0) * 0.5, 10)
        total_score = si_score + borrow_fee_score + volume_score + momentum_score

        atr_proxy = (float(hist['High'].max()) - float(hist['Low'].min())) / 5
        entry = cur
        stop = round(entry - atr_proxy, 2)
        target = round(entry + atr_proxy * 3, 2)
        rr = 3.0 if atr_proxy > 0 else 0.0

        reasoning, warnings = [], []
        if si_pct >= 20:
            reasoning.append(f'High short interest: {si_pct:.1f}% of float')
        if short_ratio >= 5:
            reasoning.append(f'Hard-to-borrow proxy: {short_ratio:.1f}d to cover')
        if volume_ratio >= 1.5:
            reasoning.append(f'Volume surge: {volume_ratio:.1f}x average')
        if price_change_5d > 5:
            reasoning.append(f'5D momentum: +{price_change_5d:.1f}% — shorts under pressure')
        if si_pct < 15:
            warnings.append('SI% below 15% — weaker squeeze setup')
        if short_ratio < 3:
            warnings.append('Low days-to-cover — borrow not constrained')

        return SqueezeCandidateResponse(
            symbol=symbol,
            score=round(total_score, 1),
            si_score=round(si_score, 1),
            borrow_fee_score=round(borrow_fee_score, 1),
            ftd_score=0.0,
            dp_support_score=0.0,
            short_interest_pct=round(si_pct, 2),
            borrow_fee_pct=round(short_ratio * 2, 2),
            ftd_spike_ratio=1.0,
            dp_buying_pressure=0.0,
            entry_price=round(entry, 2),
            stop_price=stop,
            target_price=target,
            risk_reward_ratio=round(rr, 2),
            reasoning=reasoning,
            warnings=warnings,
            nearest_dp_support=None,
            nearest_dp_resistance=None,
            days_to_cover=round(short_ratio, 1) if short_ratio > 0 else None,
            volume_ratio=round(volume_ratio, 2),
            price_change_5d=round(price_change_5d, 2),
            timestamp=datetime.utcnow().isoformat(),
        )
    except Exception as e:
        logger.debug(f'Error scoring {symbol}: {e}')
        return None
