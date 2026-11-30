import { useCallback, useEffect, useMemo, useState, type ReactNode } from 'react';
import { oracleApi } from '../../lib/api';
import {
  formatC059FloorDecimal,
  formatPctPoints,
  formatReturnDecimal,
  formatSlotCapPercent,
} from './regimeUnitFormat';

type RegimeSignal = { signal_type?: string; action?: string };
type RegimeVeto = { veto_type?: string; blocked_action?: string };
type PerSymbolRow = {
  symbol?: string;
  features?: {
    regime?: string;
    vix?: number | null;
    vix3m?: number | null;
    vix_term_ratio?: number | null;
    vix_backwardation?: boolean | null;
  };
  signals?: RegimeSignal[];
  vetoes?: RegimeVeto[];
};

interface CreditRateTelemetry {
  status?: string;
  hyg_ief_ratio?: number | null;
  hyg_ief_below_sma20?: boolean | null;
  hyg_ief_ret5?: number | null;
  ief_ret5?: number | null;
  hyg_ief_ret20?: number | null;
  ief_ret20?: number | null;
  c059_credit20_pass?: boolean | null;
  c059_rate20_pass?: boolean | null;
  c059_macro_gate_pass?: boolean | null;
  c059_credit20_floor?: number | null;
  c059_rate20_floor?: number | null;
  vol_scaled_slot_weight?: number | null;
  diagnostic_only?: boolean;
  gating_status?: string;
}

interface RegimeEdgePayload {
  per_symbol?: PerSymbolRow[];
  credit_rate_telemetry?: CreditRateTelemetry | null;
  offline?: boolean;
}

interface Round5HoldoutAudit {
  primary_scores?: Array<{ p_holm?: number }>;
  key_unified_books?: Record<
    string,
    { unified_bil_1x?: { sharpe?: number; max_dd_pct?: number } }
  >;
}

interface GeminiOverlayAudit {
  n_total_live_calls?: number;
  gating_policy?: string;
}

interface Round7OutOfUniverseAudit {
  r7_h1_long_only_c059?: { p_primary?: number; p_holm_m2_conservative?: number };
}

interface RegimePortfolioPayload {
  round5_holdout_audit?: Round5HoldoutAudit;
  round7_out_of_universe_audit?: Round7OutOfUniverseAudit;
  unified_verdict?: string;
  gemini_overlay_audit?: GeminiOverlayAudit;
}

function regimePill(regime: string | undefined) {
  const r = (regime || '—').toUpperCase();
  const colors: Record<string, string> = {
    LOW: 'bg-emerald-500/15 text-emerald-400 border-emerald-500/30',
    MID: 'bg-amber-500/15 text-amber-400 border-amber-500/30',
    HIGH: 'bg-rose-500/15 text-rose-400 border-rose-500/30',
    MISSING: 'bg-zinc-500/15 text-zinc-400 border-zinc-500/30',
  };
  return (
    <span
      className={`text-[9px] font-bold uppercase px-1.5 py-0.5 rounded border ${colors[r] || colors.MISSING}`}
      title="H1/H3 mechanical triggers require VIX > 22 (HIGH regime)"
    >
      VIX regime {r}
    </span>
  );
}

function backwardationBadge(
  ratio: number | null | undefined,
  backwardation: boolean | null | undefined,
) {
  if (ratio == null || !Number.isFinite(ratio)) {
    return (
      <span className="text-[9px] font-mono px-1.5 py-0.5 rounded border border-zinc-500/30 text-zinc-400">
        VIX/VIX3M n/a
      </span>
    );
  }
  const back = backwardation === true;
  return (
    <span
      className={`text-[9px] font-mono px-1.5 py-0.5 rounded border ${
        back
          ? 'border-rose-500/40 text-rose-300 bg-rose-500/10'
          : 'border-emerald-500/40 text-emerald-300 bg-emerald-500/10'
      }`}
    >
      VIX/VIX3M {ratio.toFixed(2)} {back ? 'BACKWARDATION' : 'contango'}
    </span>
  );
}

export function CompactRegimeStatusBanner({ className = '' }: { className?: string }) {
  const [edge, setEdge] = useState<RegimeEdgePayload | null>(null);
  const [portfolio, setPortfolio] = useState<RegimePortfolioPayload | null>(null);
  const [loading, setLoading] = useState(true);
  const [offline, setOffline] = useState(false);

  const load = useCallback(async () => {
    try {
      setLoading(true);
      const [edgeData, portData] = await Promise.all([
        oracleApi.getRegimeEdge({ universe: 'core8' }) as Promise<RegimeEdgePayload>,
        oracleApi.getRegimePortfolio() as Promise<RegimePortfolioPayload>,
      ]);
      setEdge(edgeData);
      setPortfolio(portData);
      setOffline(false);
    } catch {
      setEdge(null);
      setPortfolio(null);
      setOffline(true);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
    const id = setInterval(() => void load(), 5 * 60 * 1000);
    return () => clearInterval(id);
  }, [load]);

  const summary = useMemo(() => {
    const rows = edge?.per_symbol ?? [];
    const spyRow = rows.find((r) => r.symbol === 'SPY') ?? rows[0];
    const vix = spyRow?.features?.vix;

    let h1 = 0;
    let h3 = 0;
    let h2Blocks = 0;
    let crashBlocks = 0;
    for (const row of rows) {
      for (const sig of row.signals ?? []) {
        if (sig.signal_type === 'H1_CAPITULATION_LONG_1D') h1 += 1;
        if (sig.signal_type === 'H3_HighVIX_MeanRev_1d') h3 += 1;
      }
      for (const v of row.vetoes ?? []) {
        if (v.veto_type === 'H2_SHORT_RIP_KILLED_ROUND4') h2Blocks += 1;
        if (v.veto_type === 'CRASH_SHORT_VETO') crashBlocks += 1;
      }
    }
    const regime = spyRow?.features?.regime;
    return { vix, spyRow, regime, h1, h3, h2Blocks, crashBlocks };
  }, [edge]);

  const r5 = portfolio?.round5_holdout_audit;
  const holmVals = (r5?.primary_scores ?? [])
    .map((p) => p.p_holm)
    .filter((v): v is number => typeof v === 'number' && Number.isFinite(v));
  const holmLo = holmVals.length ? Math.min(...holmVals) : 0.181;
  const holmHi = holmVals.length ? Math.max(...holmVals) : 0.27;
  const unseenSharpe = r5?.key_unified_books?.NEW_RECENT?.unified_bil_1x?.sharpe ?? 1.3249;
  const crisisMaxDd =
    r5?.key_unified_books?.ALL_CRISIS?.unified_bil_1x?.max_dd_pct ?? -27.9542;

  const r7h1 = portfolio?.round7_out_of_universe_audit?.r7_h1_long_only_c059;
  const r7Unadj = r7h1?.p_primary ?? 0.042;
  const r7Holm = r7h1?.p_holm_m2_conservative ?? 0.084;

  const gemini = portfolio?.gemini_overlay_audit;
  const geminiCalls = gemini?.n_total_live_calls ?? 536;

  if (loading && !edge && !offline) {
    return (
      <MotionlessBanner className={className}>
        <span className="text-[10px] font-mono text-text-muted animate-pulse">
          Loading regime spine…
        </span>
      </MotionlessBanner>
    );
  }

  if (offline) {
    return (
      <MotionlessBanner className={className}>
        <span className="text-[10px] font-mono text-text-muted">
          Regime spine offline — empirical gate unavailable
        </span>
      </MotionlessBanner>
    );
  }

  const { vix, spyRow, regime, h1, h3, h2Blocks, crashBlocks } = summary;
  const regimeUpper = (regime ?? '').toUpperCase();
  const calmVix =
    regimeUpper !== 'HIGH' &&
    ((typeof vix === 'number' && vix <= 22) ||
      ['LOW', 'MID', 'MISSING'].includes(regimeUpper));

  return (
    <MotionlessBanner className={className}>
      <div className="flex flex-wrap items-center gap-2 text-[10px] font-mono text-text-primary">
        <span className="text-[9px] uppercase tracking-widest text-cyan-300/90 font-bold">
          Regime spine
        </span>
        {typeof vix === 'number' && (
          <span className="px-1.5 py-0.5 rounded border border-border-subtle bg-bg-primary/40">
            VIX {vix.toFixed(2)}
          </span>
        )}
        {calmVix && regimePill(regime)}
        {backwardationBadge(
          spyRow?.features?.vix_term_ratio,
          spyRow?.features?.vix_backwardation,
        )}
        <span className="text-emerald-300/90">
          H1 {h1} · H3 {h3}
        </span>
        <span className="text-rose-300/90">
          H2 rip block {h2Blocks} · crash short veto {crashBlocks}
        </span>
      </div>

      {edge?.credit_rate_telemetry?.status === 'ok' && (
        <CreditMacroTelemetryPills telemetry={edge.credit_rate_telemetry} />
      )}

      <div className="flex flex-wrap items-center gap-2 mt-2">
        <span
          className="text-[9px] font-mono px-2 py-0.5 rounded border border-amber-500/40 text-amber-200 bg-amber-500/10"
          title="Rounds 3–7 empirical gates — no Holm-proven live edge"
        >
          R3–R7: UNPROVEN (R7 UNTOUCHED12 unadj p={r7Unadj.toFixed(3)}, Holm p={r7Holm.toFixed(3)})
        </span>
        <span
          className="text-[9px] font-mono px-2 py-0.5 rounded border border-zinc-500/35 text-zinc-300 bg-zinc-500/10 hidden lg:inline"
          title="Round-5 holdout telemetry"
        >
          R5 m=2 Holm {holmLo.toFixed(3)}–{holmHi.toFixed(3)} · Sharpe {unseenSharpe.toFixed(2)} · Crisis{' '}
          {formatPctPoints(crisisMaxDd)}
        </span>
        <span
          className="text-[9px] font-mono px-2 py-0.5 rounded border border-violet-500/40 text-violet-200 bg-violet-500/10"
          title={gemini?.gating_policy ?? 'ADVISORY_ONLY_NEVER_VETO_MECHANICAL_H1_H3'}
        >
          LLM OVERLAY: ADVISORY ONLY — {geminiCalls}-call OOS audit
        </span>
      </div>
    </MotionlessBanner>
  );
}

function CreditMacroTelemetryPills({ telemetry }: { telemetry: CreditRateTelemetry }) {
  const below = telemetry.hyg_ief_below_sma20 === true;
  const ratio =
    typeof telemetry.hyg_ief_ratio === 'number' && Number.isFinite(telemetry.hyg_ief_ratio)
      ? telemetry.hyg_ief_ratio.toFixed(3)
      : '—';
  const smaLabel = below ? 'below SMA20' : 'above SMA20';
  const hygIef5d =
    typeof telemetry.hyg_ief_ret5 === 'number'
      ? formatReturnDecimal(telemetry.hyg_ief_ret5)
      : null;
  const ief5d =
    typeof telemetry.ief_ret5 === 'number' ? formatReturnDecimal(telemetry.ief_ret5) : null;
  const invSlot =
    typeof telemetry.vol_scaled_slot_weight === 'number'
      ? formatSlotCapPercent(telemetry.vol_scaled_slot_weight)
      : '—';

  const pillClass =
    'text-[9px] font-mono px-1.5 py-0.5 rounded border border-indigo-500/30 text-indigo-200 bg-indigo-500/10';

  return (
    <div className="flex flex-wrap items-center gap-2 mt-2">
      <span className={pillClass} title="HYG/IEF credit stress ratio vs 20d SMA">
        HYG/IEF {ratio} ({smaLabel})
        {hygIef5d != null ? ` · 5d ${hygIef5d}` : ''}
      </span>
      {ief5d != null && (
        <span className={pillClass} title="IEF 5-session return">
          IEF 5d {ief5d}
        </span>
      )}
      {typeof telemetry.hyg_ief_ret20 === 'number' && (
        <C059GateBadge
          label="Credit20"
          ret20={telemetry.hyg_ief_ret20}
          pass={telemetry.c059_credit20_pass}
          floor={telemetry.c059_credit20_floor ?? -0.02}
        />
      )}
      {typeof telemetry.ief_ret20 === 'number' && (
        <C059GateBadge
          label="Rate20"
          ret20={telemetry.ief_ret20}
          pass={telemetry.c059_rate20_pass}
          floor={telemetry.c059_rate20_floor ?? -0.03}
        />
      )}
      <span
        className={pillClass}
        title="Inverse-VIX slot cap (diagnostic only — sealed telemetry, UNPROVEN edge)"
      >
        Inv-VIX Slot {invSlot}
        <span className="text-indigo-300/70 ml-1">· diag · R6 sealed</span>
      </span>
    </div>
  );
}

function C059GateBadge({
  label,
  ret20,
  pass,
  floor,
}: {
  label: string;
  ret20: number;
  pass?: boolean | null;
  floor: number;
}) {
  const blocked = pass === false;
  const gatePass = pass === true;
  const border = blocked
    ? 'border-rose-500/50 text-rose-200 bg-rose-500/10'
    : gatePass
      ? 'border-emerald-500/45 text-emerald-200 bg-emerald-500/10'
      : 'border-indigo-500/30 text-indigo-200 bg-indigo-500/10';
  return (
    <span
      className={`text-[9px] font-mono px-1.5 py-0.5 rounded border ${border}`}
      title={`${label} 20d vs floor ${formatC059FloorDecimal(floor)}`}
    >
      {label} {formatReturnDecimal(ret20)} vs {formatC059FloorDecimal(floor)}{' '}
      {blocked ? 'CASCADE VETO' : gatePass ? 'PASS' : ''}
    </span>
  );
}

function MotionlessBanner({
  children,
  className,
}: {
  children: ReactNode;
  className?: string;
}) {
  return (
    <div
      className={`mb-3 rounded-lg border border-border-subtle bg-bg-primary/30 px-3 py-2 ${className}`}
    >
      {children}
    </div>
  );
}