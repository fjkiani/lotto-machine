"""Yahoo Finance options fallback when CBOE returns 403."""
import yfinance as yf
import numpy as np
from scipy.stats import norm
from typing import Dict, List, Optional
from datetime import datetime
import logging

logger = logging.getLogger(__name__)


def black_scholes_greeks(S: float, K: float, T: float, r: float, sigma: float, option_type: str = 'call') -> Dict:
    """Calculate Black-Scholes delta and gamma.
    
    Args:
        S: Spot price
        K: Strike price
        T: Time to expiration in years
        r: Risk-free rate
        sigma: Implied volatility
        option_type: 'call' or 'put'
    
    Returns:
        Dict with 'delta' and 'gamma' values
    """
    if T <= 0 or sigma <= 0 or S <= 0 or K <= 0:
        return {'delta': 0.0, 'gamma': 0.0}
    
    try:
        d1 = (np.log(S / K) + (r + 0.5 * sigma ** 2) * T) / (sigma * np.sqrt(T))
        d2 = d1 - sigma * np.sqrt(T)
        
        gamma = norm.pdf(d1) / (S * sigma * np.sqrt(T))
        
        if option_type == 'call':
            delta = norm.cdf(d1)
        else:
            delta = norm.cdf(d1) - 1
        
        return {'delta': float(delta), 'gamma': float(gamma)}
    except (ValueError, ZeroDivisionError):
        return {'delta': 0.0, 'gamma': 0.0}


class YFOptionsClient:
    """Yahoo Finance options fallback client for when CBOE returns 403."""
    
    def __init__(self, risk_free_rate: float = 0.05):
        self.risk_free_rate = risk_free_rate
        logger.info("📊 YFOptionsClient initialized (yfinance fallback)")
    
    def get_options_chain(self, symbol: str, expiration: Optional[str] = None) -> Dict:
        """Fetch options chain with Greeks from yfinance.
        
        Args:
            symbol: Ticker symbol (e.g., 'SPY', 'QQQ')
            expiration: Specific expiration date (YYYY-MM-DD), or None for nearest
        
        Returns:
            Dict with calls, puts, spot_price, and metadata
        """
        try:
            ticker = yf.Ticker(symbol)
            
            spot_price = None
            try:
                info = ticker.info
                spot_price = info.get('regularMarketPrice') or info.get('currentPrice')
            except Exception:
                pass
            
            if not spot_price:
                try:
                    fast_info = ticker.fast_info
                    spot_price = getattr(fast_info, 'lastPrice', None) or getattr(fast_info, 'regularMarketPrice', None)
                except Exception:
                    pass
            
            if not spot_price:
                hist = ticker.history(period='1d')
                if not hist.empty:
                    spot_price = float(hist['Close'].iloc[-1])
            
            if not spot_price:
                return {'error': f'Could not get spot price for {symbol}', 'symbol': symbol}
            
            spot_price = float(spot_price)
            
            expirations = ticker.options
            if not expirations:
                return {'error': 'No options available', 'symbol': symbol}
            
            exp_date = expiration if expiration in expirations else expirations[0]
            opt_chain = ticker.option_chain(exp_date)
            
            calls = self._process_options(opt_chain.calls, spot_price, exp_date, 'call')
            puts = self._process_options(opt_chain.puts, spot_price, exp_date, 'put')
            
            return {
                'symbol': symbol,
                'spot_price': spot_price,
                'expiration': exp_date,
                'expirations': list(expirations),
                'calls': calls,
                'puts': puts,
                'source': 'yfinance_fallback'
            }
        except Exception as e:
            logger.error(f'YF options error for {symbol}: {e}')
            return {'error': str(e), 'symbol': symbol}
    
    def _process_options(self, df, spot: float, exp_date: str, opt_type: str) -> List[Dict]:
        """Process options dataframe and add Greeks."""
        if df is None or df.empty:
            return []
        
        try:
            exp_dt = datetime.strptime(exp_date, '%Y-%m-%d')
        except ValueError:
            return []
        
        T = max((exp_dt - datetime.now()).days / 365, 0.001)
        
        result = []
        for _, row in df.iterrows():
            try:
                strike = float(row.get('strike', 0))
                if strike <= 0:
                    continue
                
                iv = row.get('impliedVolatility', 0.3)
                if iv is None or np.isnan(iv):
                    iv = 0.3
                iv = float(iv)
                
                greeks = black_scholes_greeks(spot, strike, T, self.risk_free_rate, iv, opt_type)
                
                volume = row.get('volume', 0)
                if volume is None or (isinstance(volume, float) and np.isnan(volume)):
                    volume = 0
                
                oi = row.get('openInterest', 0)
                if oi is None or (isinstance(oi, float) and np.isnan(oi)):
                    oi = 0
                
                result.append({
                    'strike': strike,
                    'lastPrice': float(row.get('lastPrice', 0) or 0),
                    'bid': float(row.get('bid', 0) or 0),
                    'ask': float(row.get('ask', 0) or 0),
                    'volume': int(volume),
                    'openInterest': int(oi),
                    'impliedVolatility': iv,
                    'delta': greeks['delta'],
                    'gamma': greeks['gamma'],
                    'inTheMoney': bool(row.get('inTheMoney', False))
                })
            except Exception as e:
                logger.debug(f"Skipping option row: {e}")
                continue
        
        return result
    
    def compute_gex(self, symbol: str, range_pct: float = 5.0) -> Dict:
        """Compute Gamma Exposure (GEX) for a symbol using yfinance data.
        
        Args:
            symbol: Ticker symbol
            range_pct: Percentage range around spot to focus analysis
        
        Returns:
            Dict with GEX analysis matching GEXCalculator output format
        """
        chain = self.get_options_chain(symbol)
        if 'error' in chain:
            return {
                'ticker': symbol,
                'spot_price': 0,
                'total_gex': 0,
                'gamma_regime': 'UNKNOWN',
                'gamma_flip': None,
                'max_pain': 0,
                'gamma_walls': [],
                'negative_zones': [],
                'total_contracts': 0,
                'total_calls': 0,
                'total_puts': 0,
                'timestamp': '',
                'source': 'yfinance_fallback',
                'error': chain.get('error')
            }
        
        spot = chain['spot_price']
        strike_min = spot * (1 - range_pct / 100)
        strike_max = spot * (1 + range_pct / 100)
        
        strike_gex: Dict[float, float] = {}
        strike_oi: Dict[float, int] = {}
        n_calls = 0
        n_puts = 0
        
        for call in chain['calls']:
            strike = call['strike']
            if strike < strike_min or strike > strike_max:
                continue
            
            n_calls += 1
            gamma = call['gamma']
            oi = call['openInterest']
            
            gex = gamma * oi * 100 * spot * 0.01
            strike_gex[strike] = strike_gex.get(strike, 0) + gex
            strike_oi[strike] = strike_oi.get(strike, 0) + oi
        
        for put in chain['puts']:
            strike = put['strike']
            if strike < strike_min or strike > strike_max:
                continue
            
            n_puts += 1
            gamma = put['gamma']
            oi = put['openInterest']
            
            gex = -gamma * oi * 100 * spot * 0.01
            strike_gex[strike] = strike_gex.get(strike, 0) + gex
            strike_oi[strike] = strike_oi.get(strike, 0) + oi
        
        total_gex = sum(strike_gex.values())
        gamma_regime = 'POSITIVE' if total_gex > 0 else 'NEGATIVE'
        
        max_pain = 0
        if strike_oi:
            max_pain = max(strike_oi.items(), key=lambda x: x[1])[0]
        
        gamma_flip = None
        sorted_by_strike = sorted(strike_gex.items(), key=lambda x: x[0])
        cumulative = 0.0
        prev_cumulative = 0.0
        for strike, gex in sorted_by_strike:
            prev_cumulative = cumulative
            cumulative += gex
            if prev_cumulative * cumulative < 0 and abs(strike - spot) < spot * 0.05:
                gamma_flip = strike
        
        sorted_strikes = sorted(strike_gex.items(), key=lambda x: x[1], reverse=True)
        
        gamma_walls = []
        for strike, gex in sorted_strikes[:10]:
            if gex > 0:
                gamma_walls.append({
                    'strike': strike,
                    'gex': gex,
                    'open_interest': strike_oi.get(strike, 0),
                    'signal': 'SUPPORT'
                })
        
        negative_zones = []
        for strike, gex in sorted(sorted_strikes, key=lambda x: x[1])[:5]:
            if gex < 0:
                negative_zones.append({
                    'strike': strike,
                    'gex': gex,
                    'open_interest': strike_oi.get(strike, 0),
                    'signal': 'RESISTANCE'
                })
        
        return {
            'ticker': symbol,
            'spot_price': spot,
            'total_gex': total_gex,
            'gamma_regime': gamma_regime,
            'gamma_flip': gamma_flip,
            'max_pain': max_pain,
            'gamma_walls': gamma_walls,
            'negative_zones': negative_zones,
            'total_contracts': n_calls + n_puts,
            'total_calls': n_calls,
            'total_puts': n_puts,
            'timestamp': datetime.now().isoformat(),
            'source': 'yfinance_fallback'
        }


_yf_client = None


def get_yf_options_client() -> YFOptionsClient:
    """Get singleton YFOptionsClient instance."""
    global _yf_client
    if _yf_client is None:
        _yf_client = YFOptionsClient()
    return _yf_client


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    
    client = YFOptionsClient()
    
    print("=" * 60)
    print("🐺 YF Options Fallback — Live Test")
    print("=" * 60)
    
    for ticker in ["SPY", "QQQ"]:
        print(f"\n--- {ticker} ---")
        result = client.compute_gex(ticker)
        
        if result.get('error'):
            print(f"  Error: {result['error']}")
            continue
        
        print(f"  Spot: ${result['spot_price']:,.2f}")
        print(f"  Total GEX: {result['total_gex']:,.0f} ({result['gamma_regime']})")
        print(f"  Max Pain: {result['max_pain']:.0f}")
        print(f"  Contracts: {result['total_contracts']:,} ({result['total_calls']:,} calls, {result['total_puts']:,} puts)")
        
        if result['gamma_walls']:
            print(f"  Gamma Walls:")
            for w in result['gamma_walls'][:3]:
                print(f"    {w['strike']:>7.0f}: {w['gex']:>+12,.0f} GEX 🟢")
        
        if result['negative_zones']:
            print(f"  Negative Zones:")
            for z in result['negative_zones'][:3]:
                print(f"    {z['strike']:>7.0f}: {z['gex']:>+12,.0f} GEX 🔴")
        
        if result['gamma_flip']:
            print(f"  Gamma Flip: {result['gamma_flip']:.0f}")
