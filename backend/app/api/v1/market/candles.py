"""OHLCV candles endpoint."""
import logging
from datetime import datetime

from fastapi import HTTPException

from .router import router

logger = logging.getLogger(__name__)


@router.get("/market/{symbol}/candles")
async def get_candles(
    symbol: str,
    period: str = "1d",
    interval: str = "5m"
):
    """
    Get OHLCV candles for a symbol.

    Args:
        symbol: Ticker symbol (e.g., 'SPY', 'QQQ')
        period: Time period for data (e.g., '1d', '5d', '1mo', '3mo')
        interval: Candle interval (e.g., '1m', '5m', '15m', '1h', '1d')

    Returns:
        OHLCV candle data for charting
    """
    try:
        import yfinance as yf

        ticker = yf.Ticker(symbol.upper())
        df = ticker.history(period=period, interval=interval)

        if df.empty:
            return {
                'symbol': symbol.upper(),
                'period': period,
                'interval': interval,
                'candles': [],
                'error': 'No data available'
            }

        candles = []
        for idx, row in df.iterrows():
            candles.append({
                'time': idx.isoformat(),
                'open': float(row['Open']),
                'high': float(row['High']),
                'low': float(row['Low']),
                'close': float(row['Close']),
                'volume': int(row['Volume'])
            })

        return {
            'symbol': symbol.upper(),
            'period': period,
            'interval': interval,
            'candles': candles,
            'count': len(candles),
            'timestamp': datetime.utcnow().isoformat()
        }

    except Exception as e:
        logger.error(f"Error fetching candles for {symbol}: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Error fetching candles: {str(e)}")
