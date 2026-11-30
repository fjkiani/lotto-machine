import { useCallback, useEffect, useState } from 'react';
import { oracleApi } from '../../lib/api';
import { RegimeGateBadge } from './RegimeGateBadge';
import {
  formatC059FloorDecimal,
  formatPctPoints,
  formatReturnDecimal,
  formatSizeFraction,
  formatSlotCapPercent,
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
  spy_beta_60d?: number | null;
  spy_hedge_notional_per_1k?: number | null;
  features?: {
    regime?: VixRegime;
    vix?: number | null;
    vix3m?: number | null;
    vix_term_ratio?: number | null;
    vix_backwardation?: boolean | null;
    ret1?: number | null;
    ret5?: number | null;
  };
  signals?: RegimeSignal[];
  abstain_reason?: string | null;
  error?: string;
}

interface CreditRateTelemetry {
  status?: string;
  as_of_day?: string;
  hyg_ief_ratio?: number | null;
  hyg_ief_sma20?: number | null;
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
  vix?: number | null;
  inverse_vix_scale?: number | null;
  vol_scaled_slot_weight?: number | null;
  flat_slot_weight?: number | null;
  diagnostic_only?: boolean;
  gating_status?: string;
  unavailable_reason?: string;
}

interface RegimeEdgePayload {
  evaluated_at_utc?: string;
  per_symbol?: PerSymbolRow[];
  universe?: 'core8' | 'all16' | 'untouched12' | 'all28' | 'custom' | string;
  spy_hedge_sizing_telemetry?: string;
  round3_verdict?: string;
  round4_headline?: string;
  prior_claim_correction?: string;
  credit_rate_telemetry?: CreditRateTelemetry | null;
  offline?: boolean;
}

interface PortfolioScoreRow {
  hypothesis: string;
  cost_multiple: number;
  cash_mode: string;
  total_return_pct?: number;
  cagr_pct?: number;
  sharpe?: number;
  sortino?: number;
  max_dd_pct?: number;
  time_in_market_pct?: number;
}

interface PrimaryScoreRow {
  hypothesis: string;
  p_holm?: number;
  verdict?: string;
}

interface GeminiOverlayTierRow {
  tier?: string;
  n_live_calls?: number;
  passive_stress_exp_pct?: number;
  gemini_filtered_stress_exp_pct?: number;
  p50_ms?: number;
}

interface GeminiOverlayAudit {
  overall_verdict?: string;
  leaked_prompts?: number;
  n_total_live_calls?: number;
  http_errors?: number;
  p50_ms?: number;
  gating_policy?: string;
  tiers?: GeminiOverlayTierRow[];
}

interface Round5BookMetrics {
  cagr_pct?: number;
  sharpe?: number;
  max_dd_pct?: number;
  worst_month?: string;
  worst_month_pct?: number;
  year_2008_pct?: number;
  year_2022_pct?: number;
}

interface Round5HoldoutAudit {
  overall_verdict?: string;
  lock_sha256?: string;
  source_commit?: string;
  primary_scores?: Array<{ context?: string; hypothesis?: string; verdict?: string; p_holm?: number }>;
  key_unified_books?: Record<
    string,
    { unified_bil_1x?: Round5BookMetrics; unified_bil_2x?: Round5BookMetrics }
  >;
  crisis_tail_warning?: string;
}

interface RegimePortfolioPayload {
  portfolio_scores?: PortfolioScoreRow[];
  primary_scores?: PrimaryScoreRow[];
  honesty_caveats?: { scope_note?: string; holdout_reason?: string };
  evidence_disclaimer?: string;
  freeze_sha256?: string;
  gemini_overlay_audit?: GeminiOverlayAudit;
  round5_holdout_audit?: Round5HoldoutAudit;
  round6_walkforward_audit?: Round6WalkforwardAudit;
  round7_out_of_universe_audit?: Round7OutOfUniverseAudit;
  unified_verdict?: string;
}

interface Round7OutOfUniverseAudit {
  overall_verdict?: string;
  unified_verdict?: string;
  out_of_universe_verdict?: string;
  freeze_sha256?: string;
  r7_h1_long_only_c059?: {
    n_trades?: number;
    n_entry_days?: number;
    capital_mean_pct?: number;
    p_primary?: number;
    p_holm_m2_conservative?: number;
    out_of_universe_verdict?: string;
    bil_x1?: {
      ending_equity?: number;
      total_return_pct?: number;
      sharpe?: number;
      max_dd_pct?: number;
      return_2022_pct?: number;
    };
  };
  r7_h2_beta_hedged_cash_book?: {
    status?: string;
    stop_day?: string;
    stop_symbol?: string;
    shortfall_usd?: number;
    out_of_universe_verdict?: string;
  };
  evidence_disclaimer?: string;
}

interface Round6WalkforwardAudit {
  overall_verdict?: string;
  confirmatory_scores?: Array<{ hypothesis?: string; p_holm?: number; verdict?: string }>;
  key_portfolio_comparisons?: Record<
    string,
    {
      max_dd_pct?: number;
      sharpe?: number;
      COVID_2020_03?: { return_pct?: number; within_window_max_dd_pct?: number };
      YEAR_2022?: { return_pct?: number };
    }
  >;
  evidence_disclaimer?: string;
  freeze_sha256?: string;
  git_commit?: string;
}

interface C059MacroGateSummary {
  status?: string;
  c059_macro_gate_pass?: boolean | null;
  c059_credit20_pass?: boolean | null;
  c059_rate20_pass?: boolean | null;
  enforced?: boolean;
  gating_status?: string;
}

interface SpyHedgeTicket {
  eligible?: boolean;
  spy_beta_60d?: number | null;
  hedge_symbol?: string;
  hedge_action?: string;
  hedge_notional_per_1k_long?: number;
  recommended_long_size?: number;
  recommended_spy_short_size?: number;
  telemetry_status?: string;
  execution_mode?: string;
  round7_h2_cash_verdict?: string;
  round7_h2_warning?: string;
}

interface RegimeCheckResult {
  approved?: boolean;
  veto?: { veto_type?: string; reason?: string } | null;
  veto_reason?: string | null;
  sizing?: {
    triple_kill?: boolean;
    no_trade?: boolean;
    recommended_size?: number;
    kill_count?: number;
    reason?: string;
  };
  reasons?: string[];
  error?: string;
  c059_macro_gate?: C059MacroGateSummary;
  credit_rate_telemetry?: CreditRateTelemetry | null;
  spy_hedge_ticket?: SpyHedgeTicket | null;
}

const REGIME_CHECK_SYMBOL_SUGGESTIONS = [
  'SPY',
  'QQQ',
  'IWM',
  'DIA',
  'SMH',
  'XLF',
  'XLE',
  'TLT',
  'IGV',
  'XBI',
  'IBB',
  'KBE',
  'XHB',
  'XME',
  'VNQ',
  'GDX',
  'EFA',
  'EWJ',
  'EWZ',
  'SLV',
] as const;

function backwardationPill(
  ratio: number | null | undefined,
  backwardation: boolean | null | undefined,
) {
  if (ratio == null || !Number.isFinite(ratio)) {
    return (
      <span className="text-[10px] font-mono px-2 py-0.5 rounded border border-zinc-500/30 text-zinc-400">
        VIX/VIX3M n/a
      </span>
    );
  }
  const back = backwardation === true;
  return (
    <span
      className={`text-[10px] font-mono px-2 py-0.5 rounded border ${
        back
          ? 'border-rose-500/40 text-rose-300 bg-rose-500/10'
          : 'border-emerald-500/40 text-emerald-300 bg-emerald-500/10'
      }`}
      title="Round-4 H1 requires backwardation (VIX/VIX3M > 1.0)"
    >
      VIX/VIX3M {ratio.toFixed(2)} {back ? 'BACKWARDATION' : 'contango'}
    </span>
  );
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

function portfolioRow(
  rows: PortfolioScoreRow[] | undefined,
  hypothesis: string,
  cash: string,
  cost = 1,
): PortfolioScoreRow | undefined {
  return rows?.find(
    (r) => r.hypothesis === hypothesis && r.cash_mode === cash && r.cost_multiple === cost,
  );
}

function Round4PortfolioTable({ data }: { data: RegimePortfolioPayload | null }) {
  if (!data?.portfolio_scores?.length) {
    return (
      <p className="text-[10px] text-text-muted font-mono border border-border-subtle rounded-lg p-3">
        Round-4 portfolio benchmarks unavailable.
      </p>
    );
  }
  const scores = data.portfolio_scores;
  const h3Holm = data.primary_scores?.find((p) => p.hypothesis === 'H3_HighVIX_MeanRev_1d')?.p_holm;
  const h1Holm = data.primary_scores?.find((p) => p.hypothesis === 'H1_Capitulation_Long_1d')?.p_holm;

  const rows: { label: string; row?: PortfolioScoreRow; holm?: number }[] = [
    { label: 'H3 + BIL (1×STRESS)', row: portfolioRow(scores, 'H3_HighVIX_MeanRev_1d', 'BIL', 1), holm: h3Holm },
    { label: 'H1 + BIL (1×STRESS)', row: portfolioRow(scores, 'H1_Capitulation_Long_1d', 'BIL', 1), holm: h1Holm },
    { label: 'H3 cash ZERO (1×)', row: portfolioRow(scores, 'H3_HighVIX_MeanRev_1d', 'ZERO', 1) },
    { label: 'H1 cash ZERO (1×)', row: portfolioRow(scores, 'H1_Capitulation_Long_1d', 'ZERO', 1) },
    { label: 'SPY buy-hold', row: portfolioRow(scores, 'SPY_buy_hold', 'DIVIDEND_CASH_ZERO', 1) },
    { label: 'SPY/TLT 60/40', row: portfolioRow(scores, 'SPY_TLT_60_40_buy_hold', 'DIVIDEND_CASH_ZERO', 1) },
  ];

  return (
    <div className="overflow-x-auto rounded-xl border border-border-subtle">
      <table className="w-full text-[10px] font-mono">
        <thead className="text-text-muted bg-bg-primary/40">
          <tr>
            <th className="text-left p-2">Strategy</th>
            <th className="text-right p-2">Total%</th>
            <th className="text-right p-2">CAGR%</th>
            <th className="text-right p-2">Sharpe</th>
            <th className="text-right p-2">Sortino</th>
            <th className="text-right p-2">MaxDD%</th>
            <th className="text-right p-2">Tim%</th>
            <th className="text-right p-2">Holm p</th>
          </tr>
        </thead>
        <tbody>
          {rows.map(({ label, row, holm }) => (
            <tr key={label} className="border-t border-border-subtle/60">
              <td className="p-2 text-text-primary">{label}</td>
              <td className="p-2 text-right">{row ? formatPctPoints(row.total_return_pct ?? NaN) : '—'}</td>
              <td className="p-2 text-right">{row ? formatPctPoints(row.cagr_pct ?? NaN) : '—'}</td>
              <td className="p-2 text-right">{row?.sharpe != null ? row.sharpe.toFixed(4) : '—'}</td>
              <td className="p-2 text-right">{row?.sortino != null ? row.sortino.toFixed(4) : '—'}</td>
              <td className="p-2 text-right">{row ? formatPctPoints(row.max_dd_pct ?? NaN) : '—'}</td>
              <td className="p-2 text-right">{row ? formatPctPoints(row.time_in_market_pct ?? NaN) : '—'}</td>
              <td className="p-2 text-right">{holm != null ? holm.toFixed(4) : '—'}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {data.evidence_disclaimer && (
        <p className="text-[9px] text-amber-400/80 p-2 border-t border-border-subtle">{data.evidence_disclaimer}</p>
      )}
    </div>
  );
}

function Round6WalkForwardCallout({ audit }: { audit: Round6WalkforwardAudit | undefined }) {
  if (!audit?.overall_verdict) {
    return (
      <p className="text-[10px] text-text-muted font-mono border border-border-subtle rounded-lg p-3 mt-3">
        Round-6 walk-forward risk-control audit unavailable.
      </p>
    );
  }

  const r6h3 = audit.key_portfolio_comparisons?.R6_H3_PostPanic;
  const r6h2 = audit.key_portfolio_comparisons?.R6_H2_PostPanic_Intraday_OpenToClose;
  const unguarded = audit.key_portfolio_comparisons?.R5_UNGUARDED;
  const holmVals = (audit.confirmatory_scores ?? [])
    .map((r) => r.p_holm)
    .filter((v): v is number => typeof v === 'number' && Number.isFinite(v));
  const holm = holmVals.length ? Math.min(...holmVals) : 0.2059;

  return (
    <div className="mt-3 rounded-xl border border-sky-500/25 bg-sky-500/5 p-3 space-y-2">
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-[10px] uppercase tracking-widest text-sky-200/90 font-bold">
          Round-6 walk-forward · C059 risk control (2017–2026 ALL_16 BIL 1×)
        </span>
        <span className="text-[10px] font-mono font-bold px-2 py-0.5 rounded border border-amber-500/50 text-amber-300 bg-amber-500/10">
          UNPROVEN EDGE (min Holm p={holm.toFixed(3)})
        </span>
      </div>
      <div className="grid grid-cols-1 sm:grid-cols-2 gap-2 text-[10px] font-mono text-text-primary">
        {r6h3 && (
          <div className="rounded border border-border-subtle bg-bg-primary/30 p-2">
            <div className="text-text-muted uppercase text-[9px]">R6_H3 (C059 first-up MOO)</div>
            <div className="mt-1">
              MaxDD {formatPctPoints(r6h3.max_dd_pct ?? NaN)} · Sharpe{' '}
              {r6h3.sharpe != null ? r6h3.sharpe.toFixed(2) : '—'}
              {r6h3.COVID_2020_03 && (
                <>
                  {' '}
                  · COVID window MaxDD{' '}
                  {formatPctPoints(r6h3.COVID_2020_03.within_window_max_dd_pct ?? NaN)}
                </>
              )}
            </div>
          </div>
        )}
        {r6h2 && unguarded && (
          <div className="rounded border border-border-subtle bg-bg-primary/30 p-2">
            <div className="text-text-muted uppercase text-[9px]">R6_H2 intraday vs R5 unguarded</div>
            <div className="mt-1">
              R6_H2 MaxDD {formatPctPoints(r6h2.max_dd_pct ?? NaN)}
              {r6h2.YEAR_2022?.return_pct != null && (
                <> · 2022 {formatPctPoints(r6h2.YEAR_2022.return_pct)}</>
              )}
              {' · '}Unguarded MaxDD {formatPctPoints(unguarded.max_dd_pct ?? NaN)}
            </div>
          </div>
        )}
      </div>
      {audit.evidence_disclaimer && (
        <p className="text-[9px] font-mono text-text-muted leading-relaxed border-t border-border-subtle/60 pt-2">
          {audit.evidence_disclaimer}
        </p>
      )}
      {audit.freeze_sha256 && (
        <p className="text-[8px] font-mono text-text-muted/70 truncate" title={audit.freeze_sha256}>
          freeze {audit.freeze_sha256.slice(0, 8)}… · commit {audit.git_commit ?? '—'}
        </p>
      )}
    </div>
  );
}

function Round7OutOfUniverseCallout({ audit }: { audit: Round7OutOfUniverseAudit | undefined }) {
  if (!audit?.r7_h1_long_only_c059) {
    return (
      <p className="text-[10px] text-text-muted font-mono border border-border-subtle rounded-lg p-3 mt-3">
        Round-7 UNTOUCHED_12 out-of-universe audit unavailable.
      </p>
    );
  }

  const h1 = audit.r7_h1_long_only_c059;
  const h2 = audit.r7_h2_beta_hedged_cash_book;
  const bil = h1.bil_x1;
  const capMean =
    typeof h1.capital_mean_pct === 'number'
      ? `${h1.capital_mean_pct >= 0 ? '+' : ''}${h1.capital_mean_pct.toFixed(3)}%`
      : '—';
  const unadjP = typeof h1.p_primary === 'number' ? h1.p_primary.toFixed(3) : '—';
  const holmP =
    typeof h1.p_holm_m2_conservative === 'number'
      ? h1.p_holm_m2_conservative.toFixed(3)
      : '—';
  const shortfall =
    typeof h2?.shortfall_usd === 'number' ? h2.shortfall_usd.toFixed(2) : '291.20';

  return (
    <div className="mt-3 rounded-xl border border-violet-500/30 bg-violet-500/5 p-3 space-y-2">
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-[10px] uppercase tracking-widest text-violet-200/90 font-bold">
          Round-7 Out-of-Universe (UNTOUCHED_12) audit
        </span>
        <span className="text-[10px] font-mono font-bold px-2 py-0.5 rounded border border-amber-500/50 text-amber-300 bg-amber-500/10">
          UNPROVEN
        </span>
        <span className="text-[9px] font-mono text-rose-300/90">H2 KILLED (collateral)</span>
      </div>
      <div className="text-[10px] font-mono text-text-primary space-y-1.5 leading-relaxed">
        <div>
          <span className="text-text-muted uppercase text-[9px]">R7_H1 · Long-only C059</span>{' '}
          {h1.n_trades ?? '—'} trades / {h1.n_entry_days ?? '—'} entry days · cohort {capMean} ·{' '}
          {bil ? (
            <>
              BIL $100k → ${(bil.ending_equity ?? 0).toLocaleString(undefined, { maximumFractionDigits: 1 })} (
              +{(bil.total_return_pct ?? 0).toFixed(1)}%, Sharpe {(bil.sharpe ?? 0).toFixed(2)}, MaxDD{' '}
              {formatPctPoints(bil.max_dd_pct ?? NaN)}, 2022 {formatPctPoints(bil.return_2022_pct ?? NaN)}
              )
            </>
          ) : (
            'BIL book n/a'
          )}{' '}
          · unadj p={unadjP} (&lt;0.05) · m=2 Holm p={holmP} (≥0.05) →{' '}
          <strong className="text-amber-300">UNPROVEN</strong>
        </div>
        <div className="rounded border border-rose-500/35 bg-rose-500/10 px-2 py-1.5 text-rose-200">
          <span className="text-[9px] uppercase tracking-wide text-rose-300/90">R7_H2 · SPY β60 cash book</span>
          <strong> KILLED (COLLATERAL SHORTFALL)</strong>
          {h2?.stop_day && (
            <>
              {' '}
              — {h2.stop_day} {h2.stop_symbol ?? 'GDX'} ${shortfall} free-cash deficit under 100% short
              collateral + 3×33% long slots
            </>
          )}
          <div className="text-[9px] text-rose-100/90 mt-1">
            MARGIN_ACCOUNT_ONLY — unlevered cash SPY hedge not executable; use R7_H1 long-only or Reg-T
            reserve.
          </div>
        </div>
      </div>
      {audit.evidence_disclaimer && (
        <p className="text-[9px] font-mono text-text-muted border-t border-border-subtle/60 pt-2">
          {audit.evidence_disclaimer}
        </p>
      )}
    </div>
  );
}

function Round5HoldoutSection({ audit }: { audit: Round5HoldoutAudit | undefined }) {
  if (!audit?.overall_verdict) {
    return (
      <p className="text-[10px] text-text-muted font-mono border border-border-subtle rounded-lg p-3 mt-3">
        Round-5 holdout audit unavailable.
      </p>
    );
  }

  const newRecent = audit.key_unified_books?.NEW_RECENT?.unified_bil_1x;
  const allCrisis = audit.key_unified_books?.ALL_CRISIS?.unified_bil_1x;
  const allFull = audit.key_unified_books?.ALL_FULL?.unified_bil_1x;
  const holmVals = (audit.primary_scores ?? [])
    .map((p) => p.p_holm)
    .filter((v): v is number => typeof v === 'number' && Number.isFinite(v));
  const holmLo = holmVals.length ? Math.min(...holmVals) : 0.181;
  const holmHi = holmVals.length ? Math.max(...holmVals) : 0.27;

  return (
    <div className="mt-3 rounded-xl border border-amber-500/25 bg-amber-500/5 p-3 space-y-2">
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-[10px] uppercase tracking-widest text-amber-200/90 font-bold">
          Round-5 · 16-ETF crisis &amp; unseen-asset holdout (2008–2026)
        </span>
        <span className="text-[10px] font-mono font-bold px-2 py-0.5 rounded border border-amber-500/50 text-amber-300 bg-amber-500/10">
          UNPROVEN
        </span>
        <span className="text-[9px] font-mono text-text-muted">
          m=2 Holm p {holmLo.toFixed(3)}–{holmHi.toFixed(3)}
        </span>
      </div>

      <div className="grid grid-cols-1 sm:grid-cols-2 gap-2 text-[10px] font-mono">
        {newRecent && (
          <div className="rounded border border-border-subtle bg-bg-primary/30 p-2">
            <div className="text-text-muted uppercase tracking-wide text-[9px]">Unseen-8 · NEW_RECENT · BIL 1×</div>
            <div className="text-text-primary mt-1">
              CAGR {formatPctPoints(newRecent.cagr_pct ?? NaN)} · Sharpe{' '}
              {newRecent.sharpe != null ? newRecent.sharpe.toFixed(2) : '—'} · MaxDD{' '}
              {formatPctPoints(newRecent.max_dd_pct ?? NaN)}
            </div>
          </div>
        )}
        {allCrisis && (
          <div className="rounded border border-border-subtle bg-bg-primary/30 p-2">
            <div className="text-text-muted uppercase tracking-wide text-[9px]">ALL_CRISIS 2008–2016 · BIL 1×</div>
            <div className="text-text-primary mt-1">
              CAGR {formatPctPoints(allCrisis.cagr_pct ?? NaN)} · MaxDD{' '}
              {formatPctPoints(allCrisis.max_dd_pct ?? NaN)}
            </div>
          </div>
        )}
      </div>

      <div className="rounded border border-amber-600/40 bg-amber-950/20 p-2 text-[10px] font-mono text-amber-200/90 leading-relaxed">
        <div className="font-bold uppercase tracking-wide text-[9px] mb-1">Tail-risk callout</div>
        Crisis clusters: {allCrisis?.worst_month ?? '2008-10'} (
        {formatPctPoints(allCrisis?.worst_month_pct ?? NaN)} month){' '}
        and {allFull?.worst_month ?? '2022-06'} (
        {formatPctPoints(allFull?.worst_month_pct ?? NaN)} month). Full-history MaxDD{' '}
        {formatPctPoints(allFull?.max_dd_pct ?? -31.91)} on ALL_FULL unified BIL 1× — not PROVEN edge.
      </div>

      {audit.crisis_tail_warning && (
        <p className="text-[9px] font-mono text-text-muted leading-relaxed border-t border-border-subtle/60 pt-2">
          {audit.crisis_tail_warning}
        </p>
      )}
      {audit.lock_sha256 && (
        <p className="text-[8px] font-mono text-text-muted/70 truncate" title={audit.lock_sha256}>
          lock {audit.lock_sha256.slice(0, 8)}… · commit {(audit.source_commit ?? '').slice(0, 7)}
        </p>
      )}
    </div>
  );
}

function GeminiOverlayAuditCallout({ audit }: { audit: GeminiOverlayAudit | undefined }) {
  if (!audit?.overall_verdict) {
    return null;
  }
  const tier1 = audit.tiers?.find((t) => t.tier === 'tier1_decision');
  const passiveStress = tier1?.passive_stress_exp_pct;
  const geminiStress = tier1?.gemini_filtered_stress_exp_pct;
  const p50 = audit.p50_ms ?? tier1?.p50_ms;

  return (
    <div className="mt-3 rounded-xl border border-violet-500/30 bg-violet-500/5 p-3 space-y-2">
      <div className="text-[10px] uppercase tracking-widest text-violet-300/90 font-bold">
        LLM overlay audit (Round-4 receipt)
      </div>
      <p className="text-[10px] font-mono text-text-muted leading-relaxed">
        <span className="text-violet-200">{audit.overall_verdict}</span>
        {' · '}
        {audit.n_total_live_calls ?? '—'} verified live calls
        {typeof audit.leaked_prompts === 'number' && (
          <>
            {' · '}
            leaked prompts {audit.leaked_prompts}
          </>
        )}
        {typeof audit.http_errors === 'number' && (
          <>
            {' · '}
            HTTP errors {audit.http_errors}
          </>
        )}
      </p>
      {typeof passiveStress === 'number' && typeof geminiStress === 'number' && (
        <p className="text-[10px] font-mono text-text-primary">
          Passive OOS{' '}
          <span className="text-emerald-400">{formatPctPoints(passiveStress)}</span>
          {' vs '}
          Gemini-filtered{' '}
          <span className="text-rose-400">{formatPctPoints(geminiStress)}</span>
          {' @ 1×STRESS (tier-1 decision) — no incremental edge; mechanical H1/H3 unchanged.'}
        </p>
      )}
      <p className="text-[9px] font-mono text-text-muted">
        {typeof p50 === 'number' && <>p50 latency {p50}ms · </>}
        Policy:{' '}
        <span className="text-amber-300/90">
          {audit.gating_policy ?? 'ADVISORY_ONLY_NEVER_VETO_MECHANICAL_H1_H3'}
        </span>
        {' — LLM commentary only; never vetoes capitulation entries.'}
      </p>
    </div>
  );
}

type UniverseMode = 'core8' | 'all16' | 'untouched12' | 'all28';

export function HighVixRegimeStrip() {
  const [edge, setEdge] = useState<RegimeEdgePayload | null>(null);
  const [portfolio, setPortfolio] = useState<RegimePortfolioPayload | null>(null);
  const [loading, setLoading] = useState(true);
  const [offline, setOffline] = useState(false);
  const [universeMode, setUniverseMode] = useState<UniverseMode>('core8');

  const [checkSymbol, setCheckSymbol] = useState('SPY');
  const [checkAction, setCheckAction] = useState<'LONG' | 'SHORT'>('LONG');
  const [killCount, setKillCount] = useState(0);
  const [enforceC059Gate, setEnforceC059Gate] = useState(true);
  const [checkLoading, setCheckLoading] = useState(false);
  const [checkResult, setCheckResult] = useState<RegimeCheckResult | null>(null);
  const [checkError, setCheckError] = useState<string | null>(null);

  const loadEdge = useCallback(async (mode: UniverseMode = universeMode) => {
    try {
      setLoading(true);
      const [edgeData, portData] = await Promise.all([
        oracleApi.getRegimeEdge({ universe: mode }) as Promise<RegimeEdgePayload>,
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
  }, [universeMode]);

  useEffect(() => {
    void loadEdge(universeMode);
    const id = setInterval(() => void loadEdge(universeMode), 5 * 60 * 1000);
    return () => clearInterval(id);
  }, [loadEdge, universeMode]);

  const runRegimeCheck = async () => {
    setCheckLoading(true);
    setCheckError(null);
    setCheckResult(null);
    try {
      const res = (await oracleApi.postRegimeCheck({
        symbol: checkSymbol.trim().toUpperCase(),
        proposed_action: checkAction,
        kill_count: killCount,
        enforce_c059_gate: enforceC059Gate,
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
            High-VIX regime edge (Round 4)
          </h2>
          <p className="text-[10px] text-text-muted font-mono mt-0.5">
            8-ETF universe · VIX/VIX3M backwardation for H1 · H3 frozen ret1≤−1.5% LONG · not PROVEN
          </p>
        </div>
        <div className="flex flex-wrap gap-2 items-center">
          <div className="flex rounded border border-border-subtle overflow-hidden text-[10px] font-mono">
            <button
              type="button"
              className={`px-2 py-1 ${universeMode === 'core8' ? 'bg-cyan-500/20 text-cyan-300' : 'text-text-muted'}`}
              onClick={() => setUniverseMode('core8')}
            >
              8 Core ETFs
            </button>
            <button
              type="button"
              className={`px-2 py-1 border-l border-border-subtle ${universeMode === 'all16' ? 'bg-cyan-500/20 text-cyan-300' : 'text-text-muted'}`}
              onClick={() => setUniverseMode('all16')}
            >
              All 16 ETFs
            </button>
            <button
              type="button"
              className={`px-2 py-1 border-l border-border-subtle ${universeMode === 'untouched12' ? 'bg-cyan-500/20 text-cyan-300' : 'text-text-muted'}`}
              onClick={() => setUniverseMode('untouched12')}
            >
              Untouched 12 (R7)
            </button>
            <button
              type="button"
              className={`px-2 py-1 border-l border-border-subtle ${universeMode === 'all28' ? 'bg-cyan-500/20 text-cyan-300' : 'text-text-muted'}`}
              onClick={() => setUniverseMode('all28')}
            >
              All 28 ETFs
            </button>
          </div>
          {edge?.per_symbol?.[0]?.features &&
            backwardationPill(
              edge.per_symbol[0].features.vix_term_ratio,
              edge.per_symbol[0].features.vix_backwardation,
            )}
          {(edge?.round4_headline || edge?.round3_verdict) && (
            <span className="text-[10px] font-mono text-amber-400 border border-amber-500/30 rounded px-2 py-1 max-w-md">
              {edge.round4_headline || edge.round3_verdict}
            </span>
          )}
        </div>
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

        <div>
          <div className="text-[10px] uppercase tracking-widest text-text-muted font-bold mb-2">
            Round-4 $100k 3-slot portfolio (historical conditional)
          </div>
          <Round4PortfolioTable data={portfolio} />
          <GeminiOverlayAuditCallout audit={portfolio?.gemini_overlay_audit} />
          <Round5HoldoutSection audit={portfolio?.round5_holdout_audit} />
          <Round6WalkForwardCallout audit={portfolio?.round6_walkforward_audit} />
          <Round7OutOfUniverseCallout audit={portfolio?.round7_out_of_universe_audit} />
        </div>

        <MacroCascadeTelemetryPillStrip telemetry={edge?.credit_rate_telemetry} />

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
                {typeof row.spy_beta_60d === 'number' && Number.isFinite(row.spy_beta_60d) && (
                  <div className="text-[10px] font-mono text-text-muted">
                    β60d {row.spy_beta_60d.toFixed(2)}
                    {typeof row.spy_hedge_notional_per_1k === 'number' && (
                      <span className="ml-2 text-amber-300/80">
                        hedge ${row.spy_hedge_notional_per_1k.toFixed(0)}/$1k
                      </span>
                    )}
                  </div>
                )}
                {typeof row.features?.vix === 'number' && (
                  <div className="text-[10px] font-mono text-text-muted flex flex-wrap gap-2 items-center">
                    <span>VIX≈{row.features.vix.toFixed(2)}</span>
                    {typeof row.features.vix3m === 'number' && (
                      <span>VIX3M≈{row.features.vix3m.toFixed(2)}</span>
                    )}
                    {backwardationPill(row.features.vix_term_ratio ?? null, row.features.vix_backwardation)}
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
              <input
                type="text"
                list="regime-check-symbols"
                className="mt-1 block w-24 bg-bg-primary border border-border-subtle rounded px-2 py-1 text-xs text-text-primary uppercase"
                value={checkSymbol}
                onChange={(e) => setCheckSymbol(e.target.value.toUpperCase())}
              />
              <datalist id="regime-check-symbols">
                {REGIME_CHECK_SYMBOL_SUGGESTIONS.map((s) => (
                  <option key={s} value={s} />
                ))}
              </datalist>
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
            <label className="flex items-center gap-2 text-[10px] font-mono text-text-muted cursor-pointer pb-1">
              <input
                type="checkbox"
                checked={enforceC059Gate}
                onChange={(e) => setEnforceC059Gate(e.target.checked)}
                className="rounded border-border-subtle"
              />
              Enforce C059 Credit/Rate Gate
              <span className="text-zinc-500">(historical risk control — UNPROVEN edge)</span>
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
          {checkResult?.c059_macro_gate && (
            <div className="rounded-lg border border-violet-500/30 bg-violet-500/5 px-3 py-2 text-[10px] font-mono space-y-1">
              <div className="uppercase tracking-widest text-violet-300/90 font-bold">
                C059 macro gate (diagnostic — UNPROVEN edge)
              </div>
              <div className="flex flex-wrap gap-2">
                <span>
                  Status:{' '}
                  <span
                    className={
                      checkResult.c059_macro_gate.status === 'PASS'
                        ? 'text-emerald-400'
                        : 'text-rose-400'
                    }
                  >
                    {checkResult.c059_macro_gate.status ?? 'UNKNOWN'}
                  </span>
                </span>
                {checkResult.c059_macro_gate.enforced && (
                  <span className="text-amber-300">enforced</span>
                )}
                {typeof checkResult.c059_macro_gate.c059_macro_gate_pass === 'boolean' && (
                  <span>
                    macro pass: {checkResult.c059_macro_gate.c059_macro_gate_pass ? 'yes' : 'no'}
                  </span>
                )}
              </div>
            </div>
          )}
          {checkResult?.spy_hedge_ticket && (
            <div className="rounded-lg border border-sky-500/30 bg-sky-500/5 px-3 py-2 text-[10px] font-mono space-y-1">
              <div className="uppercase tracking-widest text-sky-300/90 font-bold">
                SPY β60 hedge ticket (Round-7 diagnostic — UNPROVEN)
              </div>
              {typeof checkResult.spy_hedge_ticket.spy_beta_60d === 'number' && (
                <div>β60d: {checkResult.spy_hedge_ticket.spy_beta_60d.toFixed(4)}</div>
              )}
              {checkResult.spy_hedge_ticket.eligible ? (
                <>
                  {typeof checkResult.spy_hedge_ticket.hedge_notional_per_1k_long === 'number' && (
                    <div>
                      Short SPY MOO hedge: $
                      {checkResult.spy_hedge_ticket.hedge_notional_per_1k_long.toFixed(2)} per
                      $1k long
                    </div>
                  )}
                  {typeof checkResult.spy_hedge_ticket.recommended_spy_short_size === 'number' && (
                    <div>
                      recommended SPY short size:{' '}
                      {formatSizeFraction(checkResult.spy_hedge_ticket.recommended_spy_short_size)}{' '}
                      (vs long {formatSizeFraction(checkResult.spy_hedge_ticket.recommended_long_size)})
                    </div>
                  )}
                </>
              ) : (
                <div className="text-text-muted">Hedge ticket not eligible for this check.</div>
              )}
              {checkResult.spy_hedge_ticket.telemetry_status && (
                <div className="text-zinc-500 italic">{checkResult.spy_hedge_ticket.telemetry_status}</div>
              )}
              {checkResult.spy_hedge_ticket.round7_h2_cash_verdict && (
                <div className="mt-1 rounded border border-rose-500/40 bg-rose-500/10 px-2 py-1 text-rose-200">
                  <div className="font-bold uppercase text-[9px] tracking-wide">
                    {checkResult.spy_hedge_ticket.round7_h2_cash_verdict}
                  </div>
                  {checkResult.spy_hedge_ticket.execution_mode && (
                    <div className="text-[9px] text-rose-100/90 mt-0.5">
                      {checkResult.spy_hedge_ticket.execution_mode.replace(/_/g, ' ')}
                    </div>
                  )}
                  {checkResult.spy_hedge_ticket.round7_h2_warning && (
                    <p className="text-[9px] text-rose-100/80 mt-1 leading-snug">
                      {checkResult.spy_hedge_ticket.round7_h2_warning}
                    </p>
                  )}
                </div>
              )}
            </div>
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

function MacroCascadeTelemetryPillStrip({ telemetry }: { telemetry: CreditRateTelemetry | null | undefined }) {
  if (!telemetry) return null;

  if (telemetry.status === 'unavailable') {
    return (
      <div className="rounded-lg border border-zinc-500/30 bg-bg-primary/30 p-3">
        <MotionTelemetryHeader />
        <p className="text-[10px] font-mono text-zinc-400 mt-2">
          Macro cascade telemetry unavailable
          {telemetry.unavailable_reason ? ` — ${telemetry.unavailable_reason}` : ''}
        </p>
      </div>
    );
  }

  const vsSma =
    telemetry.hyg_ief_below_sma20 == null
      ? 'n/a'
      : telemetry.hyg_ief_below_sma20
        ? 'below SMA20'
        : 'above SMA20';
  const ratio =
    typeof telemetry.hyg_ief_ratio === 'number'
      ? telemetry.hyg_ief_ratio.toFixed(4)
      : '—';
  const flat =
    telemetry.flat_slot_weight != null
      ? formatSlotCapPercent(telemetry.flat_slot_weight)
      : formatSlotCapPercent(1 / 3);
  const scaled =
    typeof telemetry.vol_scaled_slot_weight === 'number'
      ? formatSlotCapPercent(telemetry.vol_scaled_slot_weight)
      : '—';
  const invScale =
    typeof telemetry.inverse_vix_scale === 'number'
      ? formatSizeFraction(telemetry.inverse_vix_scale)
      : '—';

  return (
    <div className="rounded-lg border border-indigo-500/25 bg-indigo-500/5 p-3 space-y-2">
      <MotionTelemetryHeader />
      <div className="flex flex-wrap gap-2">
        <TelemetryPill
          label="HYG/IEF"
          value={`${ratio} · ${vsSma}`}
        />
        {typeof telemetry.hyg_ief_ret5 === 'number' && (
          <TelemetryPill label="HYG/IEF 5d" value={formatReturnDecimal(telemetry.hyg_ief_ret5)} />
        )}
        {typeof telemetry.ief_ret5 === 'number' && (
          <TelemetryPill label="IEF 5d" value={formatReturnDecimal(telemetry.ief_ret5)} />
        )}
        {typeof telemetry.hyg_ief_ret20 === 'number' && (
          <C059GateBadge
            label="Credit20"
            ret20={telemetry.hyg_ief_ret20}
            pass={telemetry.c059_credit20_pass}
            floor={telemetry.c059_credit20_floor ?? -0.02}
            suffix="HYG/IEF 20d"
          />
        )}
        {typeof telemetry.ief_ret20 === 'number' && (
          <C059GateBadge
            label="Rate20"
            ret20={telemetry.ief_ret20}
            pass={telemetry.c059_rate20_pass}
            floor={telemetry.c059_rate20_floor ?? -0.03}
            suffix="IEF 20d"
          />
        )}
        <TelemetryPill
          label="Inv-VIX slot"
          value={`22/VIX→${scaled} (scale ${invScale}, flat ${flat})`}
        />
      </div>
      {telemetry.as_of_day && (
        <p className="text-[9px] font-mono text-text-muted">as_of {telemetry.as_of_day}</p>
      )}
    </div>
  );
}

function MotionTelemetryHeader() {
  return (
    <div className="text-[10px] uppercase tracking-widest text-indigo-300/90 font-bold">
      C059 macro gate telemetry (sealed · risk control only · UNPROVEN edge)
    </div>
  );
}

function C059GateBadge({
  label,
  suffix,
  ret20,
  pass,
  floor,
}: {
  label: string;
  suffix: string;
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
      className={`text-[10px] font-mono px-2 py-0.5 rounded border ${border}`}
      title={`${suffix} vs floor ${formatC059FloorDecimal(floor)} (decimal returns)`}
    >
      {label}: {formatReturnDecimal(ret20)} vs {formatC059FloorDecimal(floor)} ·{' '}
      {blocked ? 'CASCADE VETO' : gatePass ? 'PASS' : 'n/a'}
    </span>
  );
}

function TelemetryPill({ label, value }: { label: string; value: string }) {
  return (
    <span className="text-[10px] font-mono px-2 py-0.5 rounded border border-indigo-500/30 text-indigo-200 bg-bg-primary/40">
      {label}: {value}
    </span>
  );
}