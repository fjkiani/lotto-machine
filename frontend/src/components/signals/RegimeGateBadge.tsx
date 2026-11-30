/** Regime gate overlay from POST /oracle/analyze (high-VIX engine). */

import { formatSizeFraction } from './regimeUnitFormat';

export interface RegimeGate {
  approved?: boolean;
  veto?: { veto_type?: string; reason?: string } | null;
  sizing?: {
    triple_kill?: boolean;
    no_trade?: boolean;
    recommended_size?: number;
    kill_count?: number;
    reason?: string;
  } | null;
  active_signals?: unknown[];
  evidence_tier?: string;
  error?: string;
}

export interface RegimeGateDisplayProps {
  regimeGate?: RegimeGate | null;
  vetoedOriginalAction?: string | null;
  className?: string;
}

export function RegimeGateBadge({
  regimeGate,
  vetoedOriginalAction,
  className = '',
}: RegimeGateDisplayProps) {
  if (!regimeGate) return null;

  const vetoType = regimeGate.veto?.veto_type;
  const triple = regimeGate.sizing?.triple_kill;
  const noTrade = regimeGate.sizing?.no_trade;
  const size = regimeGate.sizing?.recommended_size;

  return (
    <div
      className={`rounded-lg border border-amber-500/30 bg-amber-500/10 px-3 py-2 text-xs font-mono space-y-1 ${className}`}
    >
      <div className="text-[10px] uppercase tracking-widest text-amber-400/90 font-bold">
        High-VIX regime gate
      </div>
      <div className="flex flex-wrap gap-2 text-text-secondary">
        <span>
          Approved:{' '}
          <span className={regimeGate.approved ? 'text-emerald-400' : 'text-rose-400'}>
            {regimeGate.approved ? 'YES' : 'NO'}
          </span>
        </span>
        {vetoType && (
          <span className="text-rose-400 font-semibold">{vetoType}</span>
        )}
        {triple && <span className="text-rose-300">triple_kill</span>}
        {noTrade && <span className="text-rose-300">no_trade</span>}
        {typeof size === 'number' && (
          <span>size: {formatSizeFraction(size)}</span>
        )}
        {regimeGate.evidence_tier && (
          <span className="text-text-muted">tier: {regimeGate.evidence_tier}</span>
        )}
      </div>
      {vetoedOriginalAction && (
        <div className="text-rose-400/90">
          Vetoed original action: <span className="font-bold">{vetoedOriginalAction}</span>
          {' → WATCH'}
        </div>
      )}
      {regimeGate.veto?.reason && (
        <div className="text-text-muted text-[10px] italic">{regimeGate.veto.reason}</div>
      )}
      {regimeGate.error && (
        <div className="text-text-muted text-[10px]">Gate error: {regimeGate.error}</div>
      )}
    </div>
  );
}