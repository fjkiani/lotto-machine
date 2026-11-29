/**
 * GlobalPulseBar — Unified cross-tab live intelligence & market spine
 * Connects all 14 tabs to shared SPY/QQQ/IWM/VIX quotes, AXLFI Regime, CME FedWatch, and Kill Chain verdict.
 */

import { useState, useEffect } from 'react';
import { Link } from 'react-router-dom';
import { TrendingUp, TrendingDown } from 'lucide-react';
import { API_URL, API_BASE } from '../lib/api';

interface Quote {
  price: number;
  change_pct: number;
}

interface PulseState {
  quotes: Record<string, Quote>;
  regimeLabel?: string;
  regimeLevel?: number;
  fomcLabel?: string;
  fomcMove?: string;
  fomcHawkish?: boolean;
  kcVerdict?: string;
  signalCount?: number;
}

export function GlobalPulseBar() {
  const [pulse, setPulse] = useState<PulseState>({ quotes: {} });
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    let mounted = true;
    const fetchPulse = async () => {
      try {
        const symbols = ['SPY', 'QQQ', 'IWM', 'VIX'];
        const quotes: Record<string, Quote> = {};

        const quotePromises = symbols.map(async (symbol) => {
          const ctrl = new AbortController();
          const timer = setTimeout(() => ctrl.abort(), 4000);
          try {
            const res = await fetch(`${API_URL}/market/${symbol}/quote`, { signal: ctrl.signal });
            if (res.ok) {
              const json = await res.json();
              const price = Number(json.price ?? json.regularMarketPrice ?? 0);
              const chg = Number(json.change_percent ?? json.change_pct ?? json.regularMarketChangePercent ?? 0);
              if (price > 0) quotes[symbol] = { price, change_pct: chg };
            }
          } catch { /* non-fatal */ }
          finally { clearTimeout(timer); }
        });

        await Promise.all(quotePromises);
        if (!mounted) return;
        setPulse(prev => ({ ...prev, quotes: { ...quotes } }));
        setLoading(false);

        const quick = async (url: string, ms: number) => {
          const ctrl = new AbortController();
          const timer = setTimeout(() => ctrl.abort(), ms);
          try {
            const r = await fetch(url, { signal: ctrl.signal });
            return r.ok ? r.json() : null;
          } catch {
            return null;
          } finally {
            clearTimeout(timer);
          }
        };

        const [regRes, fwRes, kcRes, sigRes] = await Promise.all([
          quick(`${API_URL}/axlfi/regime/state`, 4000),
          quick(`${API_URL}/economic/fedwatch`, 4000),
          quick(`${API_BASE}/kill-shots-live`, 4000),
          quick(`${API_URL}/signals`, 8000),
        ]);

        if (!mounted) return;

        const nextMtg = fwRes?.data?.next_meeting;
        const pHike = Number(nextMtg?.p_hike_25 ?? 0);
        const pCut = Number(nextMtg?.p_cut_25 ?? 0);
        const pHold = Number(nextMtg?.p_hold ?? 0);
        let fomcMove: string | undefined;
        let fomcHawkish = false;
        if (nextMtg) {
          if (pHike >= pCut && pHike >= pHold) {
            fomcMove = `HIKE ${pHike.toFixed(0)}%`;
            fomcHawkish = true;
          } else if (pCut >= pHold) {
            fomcMove = `CUT ${pCut.toFixed(0)}%`;
          } else {
            fomcMove = `HOLD ${pHold.toFixed(0)}%`;
          }
        }

        setPulse(prev => ({
          quotes,
          regimeLabel: regRes?.current?.label ?? prev.regimeLabel,
          regimeLevel: regRes?.current?.level ?? prev.regimeLevel,
          fomcLabel: nextMtg?.label ?? prev.fomcLabel,
          fomcMove: fomcMove ?? prev.fomcMove,
          fomcHawkish: nextMtg ? fomcHawkish : prev.fomcHawkish,
          kcVerdict: kcRes?.reconciled_verdict || kcRes?.verdict || prev.kcVerdict,
          signalCount: typeof sigRes?.count === 'number' ? sigRes.count : prev.signalCount,
        }));
      } finally {
        if (mounted) setLoading(false);
      }
    };

    fetchPulse();
    const interval = setInterval(fetchPulse, 45_000);
    return () => {
      mounted = false;
      clearInterval(interval);
    };
  }, []);

  const renderQuote = (symbol: string) => {
    const q = pulse.quotes[symbol];
    if (!q) return null;
    const isPos = q.change_pct >= 0;
    const TrendIcon = isPos ? TrendingUp : TrendingDown;
    const isVix = symbol === 'VIX';
    const colorClass = isVix
      ? (isPos ? 'text-amber-400' : 'text-emerald-400')
      : (isPos ? 'text-emerald-400' : 'text-rose-400');

    return (
      <Link
        key={symbol}
        to={symbol === 'VIX' ? '/darkpool' : `/dashboard?symbol=${symbol}`}
        className="flex items-center gap-1.5 hover:opacity-80 transition-opacity"
      >
        <span className="text-[11px] font-semibold text-slate-400">{symbol}</span>
        <span className="text-xs font-mono font-bold text-slate-100">
          {isVix ? q.price.toFixed(2) : `$${q.price.toFixed(2)}`}
        </span>
        <span className={`flex items-center gap-0.5 text-[11px] font-mono ${colorClass}`}>
          <TrendIcon className="w-3 h-3" />
          {isPos ? '+' : ''}{q.change_pct.toFixed(2)}%
        </span>
      </Link>
    );
  };

  if (loading && Object.keys(pulse.quotes).length === 0) {
    return (
      <div className="flex items-center justify-between px-4 py-1.5 bg-zinc-950/90 border-b border-white/5 text-[11px] font-mono text-slate-500">
        <span>Syncing unified terminal feed…</span>
      </div>
    );
  }

  return (
    <div className="flex items-center justify-between flex-wrap gap-x-5 gap-y-1 px-4 py-1.5 bg-zinc-950/95 border-b border-white/10 text-xs">
      <div className="flex items-center flex-wrap gap-4">
        {['SPY', 'QQQ', 'IWM', 'VIX'].map(renderQuote)}
      </div>

      <div className="flex items-center flex-wrap gap-3 font-mono text-[11px]">
        {pulse.regimeLabel && (
          <Link
            to="/axlfi"
            className="px-2 py-0.5 rounded border border-amber-500/30 bg-amber-500/10 text-amber-300 hover:bg-amber-500/20 transition"
          >
            DP REGIME: {pulse.regimeLabel.toUpperCase()}{pulse.regimeLevel != null ? ` (L${pulse.regimeLevel})` : ''}
          </Link>
        )}

        {pulse.fomcMove && (
          <Link
            to="/feds"
            className={`px-2 py-0.5 rounded border transition ${
              pulse.fomcHawkish
                ? 'border-rose-500/30 bg-rose-500/10 text-rose-300 hover:bg-rose-500/20'
                : 'border-emerald-500/30 bg-emerald-500/10 text-emerald-300 hover:bg-emerald-500/20'
            }`}
          >
            CME FOMC{pulse.fomcLabel ? ` (${pulse.fomcLabel})` : ''}: {pulse.fomcMove}
          </Link>
        )}

        {pulse.kcVerdict && (
          <Link
            to="/signal-chain"
            className="px-2 py-0.5 rounded border border-cyan-500/30 bg-cyan-500/10 text-cyan-300 hover:bg-cyan-500/20 transition"
          >
            KILL CHAIN: {pulse.kcVerdict}
          </Link>
        )}

        {pulse.signalCount != null && (
          <Link
            to="/signals"
            className="px-2 py-0.5 rounded border border-purple-500/30 bg-purple-500/10 text-purple-300 hover:bg-purple-500/20 transition"
          >
            SIGNALS: {pulse.signalCount} LIVE
          </Link>
        )}
      </div>
    </div>
  );
}
