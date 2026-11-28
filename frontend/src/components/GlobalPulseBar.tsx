/**
 * GlobalPulseBar — Live market pulse strip
 * Fetches market quotes and displays real-time prices below NavBar
 */

import { useState, useEffect } from 'react';
import { TrendingUp, TrendingDown } from 'lucide-react';
import { API_BASE } from '../lib/api';

interface Quote {
  price: number;
  change_pct: number;
  source?: string;
}

interface QuoteData {
  SPY?: Quote;
  QQQ?: Quote;
  IWM?: Quote;
  VIX?: Quote;
}

export function GlobalPulseBar() {
  const [quotes, setQuotes] = useState<QuoteData>({});
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    const fetchQuotes = async () => {
      try {
        const symbols = ['SPY', 'QQQ', 'IWM', 'VIX'];
        const data: QuoteData = {};

        await Promise.all(
          symbols.map(async (symbol) => {
            try {
              const res = await fetch(`${API_BASE}/api/v1/market/${symbol}/quote`);
              if (res.ok) {
                const json = await res.json();
                data[symbol as keyof QuoteData] = {
                  price: json.price ?? json.regularMarketPrice ?? 0,
                  change_pct: json.change_pct ?? json.regularMarketChangePercent ?? 0,
                  source: json.source,
                };
              }
            } catch {
              // Individual symbol fetch failed, continue
            }
          })
        );

        setQuotes(data);
      } catch {
        // Fetch failed, leave quotes empty
      } finally {
        setLoading(false);
      }
    };

    fetchQuotes();
    const interval = setInterval(fetchQuotes, 30000);
    return () => clearInterval(interval);
  }, []);

  const renderQuote = (symbol: string, quote: Quote | undefined) => {
    if (!quote) {
      return (
        <div key={symbol} className="flex items-center gap-2 opacity-50">
          <span className="text-sm text-text-secondary">{symbol}</span>
          <span className="text-lg font-mono font-semibold text-text-primary">--</span>
        </div>
      );
    }

    const isPositive = quote.change_pct >= 0;
    const TrendIcon = isPositive ? TrendingUp : TrendingDown;
    const colorClass = isPositive ? 'text-accent-green' : 'text-red-500';

    return (
      <div key={symbol} className="flex items-center gap-2">
        <span className="text-sm text-text-secondary">{symbol}</span>
        <span className="text-lg font-mono font-semibold text-text-primary">
          ${quote.price.toFixed(2)}
        </span>
        <div className={`flex items-center gap-1 ${colorClass}`}>
          <TrendIcon className="w-4 h-4" />
          <span className="text-sm">
            {isPositive ? '+' : ''}{quote.change_pct.toFixed(2)}%
          </span>
        </div>
      </div>
    );
  };

  if (loading) {
    return (
      <div className="flex items-center justify-center gap-6 px-6 py-2 bg-bg-secondary border-b border-border-subtle">
        <span className="text-sm text-text-secondary animate-pulse">Loading market data...</span>
      </div>
    );
  }

  return (
    <div className="flex items-center justify-center gap-8 px-6 py-2 bg-bg-secondary border-b border-border-subtle">
      {renderQuote('SPY', quotes.SPY)}
      {renderQuote('QQQ', quotes.QQQ)}
      {renderQuote('IWM', quotes.IWM)}
      {renderQuote('VIX', quotes.VIX)}
      <div className="flex items-center gap-2">
        <div className="w-2 h-2 bg-accent-green rounded-full animate-pulse" />
        <span className="text-xs text-text-secondary">Live</span>
      </div>
    </div>
  );
}
