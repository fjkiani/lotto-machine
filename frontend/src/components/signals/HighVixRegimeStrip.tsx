import { useCallback, useEffect, useState } from 'react';
import { oracleApi } from '../../lib/api';
import { RegimeGateBadge } from './RegimeGateBadge';
import {
  formatPctPoints,
  formatReturnDecimal,
} from './regimeUnitFormat';

export { formatPctPoints } from './regimeUnitFormat';

type VixRegime = 'LOW' | 'MID' | 'HIGH' | 'MISSING' | string;

interface EmpiricalCard {
  evidence_tier?: string;
  pf?: number | null;
  p_hac?: number | null;
  exp_pct?: number | null;
  stress_exp_pct?: number | null;
  double_stress_exp_pct?: number | null;
  stress_day_jackknife_min_exp_pct?: number | null;
  day_jackknife_min_exp_pct?: number | null;
  horizon?: string;
}

interface RegimeSignal {
  signal_type: string;
  action?: string;
  empirical_card_1d?: EmpiricalCard | null;
  empirical_card_5d?: EmpiricalCard | null;
}

interface PerSymbolRow {
  symbol: string;
  features?: {
    regime?: VixRegime;
    vix?: number | null;
    ret1?: number | null;
    ret5?: number | null;
  };
  signals?: RegimeSignal[];
  abstain_reason?: string | null;
  error?: string;
}

interface RegimeEdgePayload {
  evaluated_at_utc?: string;
  per_symbol?: PerSymbolRow[];
  round3_verdict?: string;
  prior_claim_correction?: string;
  offline?: boolean;
}

interface RegimeCheckResult {
  approved?: boolean;
  veto?: { veto_type?: string; reason?: string } | null;
  sizing?: {
    triple_kill?: boolean;
    no_trade?: boolean;
    recommended_size?: number;
    kill_count?: number;
    reason?: string;
  };
  reasons?: string[];
  error?: string;
}

function regimePill(regime: VixRegime | undefined) {
  const r = (regime || '—').toUpperCase();
  const colors: Record<string, string> = {
    LOW: 'bg-emerald-500/15 text-emerald-400 border-emerald-500/30',
    MID: 'bg-amber-500/15 text-amber-400 border-amber-500/30',
    HIGH: 'bg-rose-500/15 text-rose-400 border-rose-500/30',
    MISSING: 'bg-zinc-500/15 text-zinc-400 border-zinc-500/30',
  };
  return (
    <span className={`text-[10px] font-bold uppercase px-2 py-0.5 rounded border ${colors[r] || colors.MISSING}`}>
      VIX {r}
    </span>
  );
}

function EmpiricalMetrics({ card }: { card: EmpiricalCard | null | undefined }) {
  if (!card) return null;
  return (
    <div className="mt-2 grid grid-cols-2 sm:grid-cols-4 gap-2 text-[10px] font-mono text-text-muted">
      {card.evidence_tier && (
        <div className="col-span-2 sm:col-span-4 text-amber-400/90">{card.evidence_tier}</div>
      )}
      {typeof card.exp_pct === 'number' && (
        <AudioMetric label="exp" value={formatPctPoints(card.exp_pct)} />
      )}
      {typeof card.stress_exp_pct === 'number' && (
        <AudioMetric label="1×STRESS" value={formatPctPoints(card.stress_exp_pct)} />
      )}
      {typeof card.double_stress_exp_pct === 'number' && (
        <AudioMetric label="2×STRESS" value={formatPctPoints(card.double_stress_exp_pct)} />
      )}
      {typeof card.pf === 'number' && <AudioMetric label="PF" value={card.pf.toFixed(2)} />}
      {typeof card.p_hac === 'number' && <AudioMetric label="p_hac" value={card.p_hac.toFixed(3)} />}
      {typeof card.day_jackknife_min_exp_pct === 'number' && (
        <AudioMetric label="DayJK Min" value={formatPctPoints(card.day_jackknife_min_exp_pct)} />
      )}
      {typeof card.stress_day_jackknife_min_exp_pct === 'number' && (
        <AudioMetric
          label="DayJK Min (1×STRESS)"
          value={formatPctPoints(card.stress_day_jackknife_min_exp_pct)}
        />
      )}
    </div>
  );
}

function AudioMetric({ label, value }: { label: string; value: string }) {
  return (
    <div className="bg-bg-primary/40 rounded px-2 py-1 border border-border-subtle">
      <div className="text-text-muted/70 uppercase tracking-wide">{label}</div>
      <div className="text-text-primary">{value}</div>
    </div>
  );
}

export function HighVixRegimeStrip() {
  const [edge, setEdge] = useState<RegimeEdgePayload | null>(null);
  const [loading, setLoading] = useState(true);
  const [offline, setOffline] = useState(false);

  const [checkSymbol, setCheckSymbol] = useState('SPY');
  const [checkAction, setCheckAction] = useState<'LONG' | 'SHORT'>('LONG');
  const [killCount, setKillCount] = useState(0);
  const [checkLoading, setCheckLoading] = useState(false);
  const [checkResult, setCheckResult] = useState<RegimeCheckResult | null>(null);
  const [checkError, setCheckError] = useState<string | null>(null);

  const loadEdge = useCallback(async () => {
    try {
      setLoading(true);
      const data = (await oracleApi.getRegimeEdge()) as RegimeEdgePayload;
      setEdge(data);
      setOffline(false);
    } catch {
      setEdge(null);
      setOffline(true);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadEdge();
    const id = setInterval(loadEdge, 5 * 60 * 1000);
    return () => clearInterval(id);
  }, [loadEdge]);

  const runRegimeCheck = async () => {
    setCheckLoading(true);
    setCheckError(null);
    setCheckResult(null);
    try {
      const res = (await oracleApi.postRegimeCheck({
        symbol: checkSymbol,
        proposed_action: checkAction,
        kill_count: killCount,
      })) as RegimeCheckResult;
      setCheckResult(res);
    } catch (e: unknown) {
      setCheckError(e instanceof Error ? e.message : 'Regime check unavailable');
    } finally {
      setCheckLoading(false);
    }
  };

  const abstainLabel = (row: PerSymbolRow) => {
    if (row.abstain_reason) return row.abstain_reason;
    const regime = row.features?.regime;
    if (regime === 'MID' || regime === 'LOW') {
      return `${regime} VIX → NO_HIGH_VIX_SETUP`;
    }
    if ((row.signals?.length ?? 0) === 0 && !row.error) {
      return 'HIGH VIX — no mechanical setup conditions met';
    }
    return null;
  };

  return (
    <div className="glass-card col-span-12 border border-border-subtle overflow-hidden">
      <div className="p-4 border-b border-border-subtle flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-sm font-display font-semibold text-text-primary">
            High-VIX regime edge (Round 3)
          </h2>
          <p className="text-[10px] text-text-muted font-mono mt-0.5">
            Mechanical setups only · evidence tier VALIDATED_LEAD_OOS_PENDING · not live P&amp;L
          </p>
        </div>
        {edge?.round3_verdict && (
          <span className="text-[10px] font-mono text-amber-400 border border-amber-500/30 rounded px-2 py-1">
            {edge.round3_verdict}
          </span>
        )}
      </div>

      <div className="p-4 space-y-4">
        {loading && !edge && !offline && (
          <p className="text-xs text-text-muted font-mono animate-pulse">Loading regime-edge…</p>
        )}
        {offline && (
          <p className="text-xs text-text-muted font-mono border border-border-subtle rounded-lg p-3">
            Regime-edge API offline — no live signal numbers shown.
          </p>
        )}
        {edge?.prior_claim_correction && (
          <p className="text-[10px] text-text-muted italic border-l-2 border-amber-500/40 pl-3">
            {edge.prior_claim_correction}
          </p>
        )}

        {edge?.per_symbol && edge.per_symbol.length > 0 && (
          <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
            {edge.per_symbol.map((row) => (
              <div
                key={row.symbol}
                className="rounded-xl border border-border-subtle bg-bg-primary/30 p-3 space-y-2"
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="font-bold text-text-primary">{row.symbol}</span>
                  {regimePill(row.features?.regime)}
                </div>
                {typeof row.features?.vix === 'number' && (
                  <div className="text-[10px] font-mono text-text-muted">
                    VIX≈{row.features.vix.toFixed(2)}
                  </div>
                )}
                {(typeof row.features?.ret1 === 'number' || typeof row.features?.ret5 === 'number') && (
                  <div className="text-[10px] font-mono text-text-muted flex gap-3">
                    {typeof row.features.ret1 === 'number' && (
                      <span>ret1 {formatReturnDecimal(row.features.ret1)}</span>
                    )}
                    {typeof row.features.ret5 === 'number' && (
                      <span>ret5 {formatReturnDecimal(row.features.ret5)}</span>
                    )}
                  </div>
                )}
                {row.error && (
                  <p className="text-[10px] text-rose-400">{row.error}</p>
                )}
                {(row.signals ?? []).map((sig) => (
                  <div key={sig.signal_type} className="text-xs border-t border-border-subtle pt-2 mt-2">
                    <div className="font-mono text-cyan-400">{sig.signal_type}</div>
                    {sig.action && <SignalActionLabel action={sig.action} />}
                    <EmpiricalMetrics card={sig.empirical_card_1d ?? sig.empirical_card_5d} />
                  </div>
                ))}
                {abstainLabel(row) && (row.signals?.length ?? 0) === 0 && (
                  <p className="text-[10px] text-text-muted font-mono">{abstainLabel(row)}</p>
                )}
              </div>
            ))}
          </div>
        )}

        <div className="rounded-xl border border-border-active/40 bg-bg-primary/20 p-4 space-y-3">
          <div className="text-[10px] uppercase tracking-widest text-text-muted font-bold">
            Trade veto / triple-kill check
          </div>
          <div className="flex flex-wrap gap-2 items-end">
            <label className="text-[10px] font-mono text-text-muted">
              Symbol
              <select
                className="mt-1 block bg-bg-primary border border-border-subtle rounded px-2 py-1 text-xs text-text-primary"
                value={checkSymbol}
                onChange={(e) => setCheckSymbol(e.target.value)}
              >
                {['SPY', 'QQQ', 'IWM'].map((s) => (
                  <option key={s} value={s}>{s}</option>
                ))}
              </select>
            </label>
            <label className="text-[10px] font-mono text-text-muted">
              Action
              <select
                className="mt-1 block bg-bg-primary border border-border-subtle rounded px-2 py-1 text-xs text-text-primary"
                value={checkAction}
                onChange={(e) => setCheckAction(e.target.value as 'LONG' | 'SHORT')}
              >
                <option value="LONG">LONG</option>
                <option value="SHORT">SHORT</option>
              </select>
            </label>
            <label className="text-[10px] font-mono text-text-muted">
              Kill count
              <input
                type="number"
                min={0}
                max={5}
                className="mt-1 block w-16 bg-bg-primary border border-border-subtle rounded px-2 py-1 text-xs text-text-primary"
                value={killCount}
                onChange={(e) => setKillCount(Math.max(0, parseInt(e.target.value, 10) || 0))}
              />
            </label>
            <button
              type="button"
              disabled={checkLoading || offline}
              onClick={() => void runRegimeCheck()}
              className="px-3 py-1.5 rounded bg-cyan-500/20 border border-cyan-500/40 text-xs font-mono text-cyan-300 hover:bg-cyan-500/30 disabled:opacity-40"
            >
              {checkLoading ? 'Checking…' : 'Run check'}
            </button>
          </div>
          {checkError && (
            <p className="text-[10px] text-text-muted font-mono">{checkError}</p>
          )}
          {checkResult && (
            <RegimeGateBadge
              regimeGate={{
                approved: checkResult.approved,
                veto: checkResult.veto,
                sizing: checkResult.sizing,
              }}
            />
          )}
          {checkResult?.reasons && checkResult.reasons.length > 0 && (
            <ul className="text-[10px] text-text-muted font-mono list-disc pl-4">
              {checkResult.reasons.map((r) => (
                <li key={r}>{r}</li>
              ))}
            </ul>
          )}
        </div>
      </div>
    </div>
  );
}

function SignalActionLabel({ action }: { action: string }) {
  const isLong = action.toUpperCase() === 'LONG';
  return (
    <span className={`text-[10px] font-bold ${isLong ? 'text-emerald-400' : 'text-rose-400'}`}>
      {action}
    </span>
  );
}