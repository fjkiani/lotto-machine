-- =============================================================================
-- Zeta Unified Signal & Alpaca Execution Ledger (Supabase Postgres 17)
-- Project: gpirjathvfoqjurjhdxq (Club Billionaire / org ablunudbibdsdstzfbff)
--
-- Follows Supabase Postgres Best Practices & Security Checklist:
--   1. Identity PKs (BIGINT GENERATED ALWAYS AS IDENTITY) + TIMESTAMPTZ
--   2. Targeted B-tree indexes on high-cardinality query/sort predicates
--   3. Row Level Security (RLS) ENABLED on all backend ledger tables so
--      public `anon` cannot read/mutate trading orders or signal ledgers,
--      while backend `service_role` writes/reads seamlessly.
-- =============================================================================

-- 1. Kill Chain State (singleton JSONB state surviving Render container restarts)
CREATE TABLE IF NOT EXISTS public.kill_chain_state (
    id          INTEGER PRIMARY KEY DEFAULT 1,
    state       JSONB NOT NULL DEFAULT '{}'::jsonb,
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT kill_chain_state_singleton CHECK (id = 1)
);

INSERT INTO public.kill_chain_state (id, state)
VALUES (
    1,
    '{"triple_active": false, "last_check": null, "spy_price": 0.0, "position": {"entry_price": 0.0, "activated_at": null, "current_pnl": 0.0}}'::jsonb
)
ON CONFLICT (id) DO NOTHING;

-- 2. Canonical Kill-Chain / GEX / DVR Snapshots
CREATE TABLE IF NOT EXISTS public.canonical_snapshots (
    id                   BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    captured_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    spy_price            DOUBLE PRECISION,
    gex_net              DOUBLE PRECISION,
    gex_regime           TEXT,
    gex_symbol           TEXT DEFAULT 'SPY',
    dvr_pct              DOUBLE PRECISION,
    dvr_triggered        BOOLEAN DEFAULT FALSE,
    cot_specs_net        INTEGER,
    kill_chain_score     INTEGER,
    kill_chain_verdict   TEXT,
    kill_chain_direction TEXT,
    confluence           TEXT,
    vix                  DOUBLE PRECISION,
    war_status           INTEGER,
    oil_wti              DOUBLE PRECISION,
    macro_regime         TEXT,
    zo_directive         TEXT,
    payload              JSONB NOT NULL DEFAULT '{}'::jsonb
);

CREATE INDEX IF NOT EXISTS idx_canonical_snapshots_captured_at
    ON public.canonical_snapshots (captured_at DESC);
CREATE INDEX IF NOT EXISTS idx_canonical_snapshots_symbol_captured
    ON public.canonical_snapshots (gex_symbol, captured_at DESC);

-- 3. Unified Oracle Signals (deduped by slug via UNIQUE constraint)
CREATE TABLE IF NOT EXISTS public.oracle_signals (
    id                 BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    slug               TEXT UNIQUE NOT NULL,
    created_at         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    title              TEXT,
    action             TEXT,
    confidence         DOUBLE PRECISION,
    risk_level         TEXT,
    strategy           JSONB,
    kill_chain_score   INTEGER,
    kill_chain_verdict TEXT,
    payload            JSONB NOT NULL DEFAULT '{}'::jsonb
);

CREATE INDEX IF NOT EXISTS idx_oracle_signals_created_at
    ON public.oracle_signals (created_at DESC);

-- 4. High-VIX Regime / C059 / H1 / H3 / Credit-Cascade Daily Evaluations
CREATE TABLE IF NOT EXISTS public.regime_edge_evaluations (
    id                      BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    evaluated_at            TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    signal_day              TEXT NOT NULL,
    universe                TEXT NOT NULL,
    vix                     DOUBLE PRECISION,
    vix3m                   DOUBLE PRECISION,
    vix_backwardation       BOOLEAN,
    hyg_ief_ret20           DOUBLE PRECISION,
    ief_ret20               DOUBLE PRECISION,
    c059_macro_gate_pass    BOOLEAN,
    vol_scaled_slot_weight  DOUBLE PRECISION,
    actionable_c059_symbols JSONB NOT NULL DEFAULT '[]'::jsonb,
    actionable_h1_symbols   JSONB NOT NULL DEFAULT '[]'::jsonb,
    actionable_h3_symbols   JSONB NOT NULL DEFAULT '[]'::jsonb,
    vetoed_h2_symbols       JSONB NOT NULL DEFAULT '[]'::jsonb,
    payload                 JSONB NOT NULL DEFAULT '{}'::jsonb,
    CONSTRAINT uq_regime_eval_day_universe UNIQUE (signal_day, universe)
);

CREATE INDEX IF NOT EXISTS idx_regime_evals_evaluated_at
    ON public.regime_edge_evaluations (evaluated_at DESC);

-- 5. Morning & Intraday Master Brief Hourly Snapshots
CREATE TABLE IF NOT EXISTS public.brief_snapshots (
    id                     BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    captured_at            TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    brief_hour_bucket      TEXT UNIQUE NOT NULL,
    scan_time_s            DOUBLE PRECISION,
    integrity_status       TEXT,
    degraded_count         INTEGER DEFAULT 0,
    kill_chain_alert_level TEXT,
    gex_regime             TEXT,
    fed_next_meeting       TEXT,
    payload                JSONB NOT NULL DEFAULT '{}'::jsonb
);

CREATE INDEX IF NOT EXISTS idx_brief_snapshots_captured_at
    ON public.brief_snapshots (captured_at DESC);

-- 6. Alpaca Automated Order & Pre-Trade Audit Trail (Idempotent by client_order_id)
CREATE TABLE IF NOT EXISTS public.alpaca_orders_audit (
    id               BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    client_order_id  TEXT UNIQUE NOT NULL,
    alpaca_order_id  TEXT,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at       TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    signal_day       TEXT NOT NULL,
    symbol           TEXT NOT NULL,
    side             TEXT NOT NULL,
    order_type       TEXT NOT NULL,
    time_in_force    TEXT NOT NULL,
    qty              INTEGER NOT NULL DEFAULT 0,
    ref_price        DOUBLE PRECISION,
    notional_usd     DOUBLE PRECISION,
    slot_weight      DOUBLE PRECISION,
    strategy_leg     TEXT NOT NULL,
    c059_gates       JSONB NOT NULL DEFAULT '{}'::jsonb,
    vet_snapshot     JSONB NOT NULL DEFAULT '{}'::jsonb,
    dry_run          BOOLEAN NOT NULL DEFAULT TRUE,
    broker_mode      TEXT NOT NULL DEFAULT 'paper',
    status           TEXT NOT NULL,
    filled_qty       INTEGER DEFAULT 0,
    filled_avg_price DOUBLE PRECISION,
    exit_reason      TEXT,
    error_message    TEXT,
    broker_payload   JSONB NOT NULL DEFAULT '{}'::jsonb
);

CREATE INDEX IF NOT EXISTS idx_alpaca_orders_signal_day
    ON public.alpaca_orders_audit (signal_day DESC, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_alpaca_orders_symbol_status
    ON public.alpaca_orders_audit (symbol, status);

-- Enable RLS on all backend ledger tables (service_role bypasses RLS automatically;
-- anon and public roles have zero direct row access to trading ledgers).
ALTER TABLE public.kill_chain_state ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.canonical_snapshots ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.oracle_signals ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.regime_edge_evaluations ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.brief_snapshots ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.alpaca_orders_audit ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON public.kill_chain_state FROM anon;
REVOKE ALL ON public.canonical_snapshots FROM anon;
REVOKE ALL ON public.oracle_signals FROM anon;
REVOKE ALL ON public.regime_edge_evaluations FROM anon;
REVOKE ALL ON public.brief_snapshots FROM anon;
REVOKE ALL ON public.alpaca_orders_audit FROM anon;

GRANT ALL ON public.kill_chain_state TO service_role;
GRANT ALL ON public.canonical_snapshots TO service_role;
GRANT ALL ON public.oracle_signals TO service_role;
GRANT ALL ON public.regime_edge_evaluations TO service_role;
GRANT ALL ON public.brief_snapshots TO service_role;
GRANT ALL ON public.alpaca_orders_audit TO service_role;

NOTIFY pgrst, 'reload schema';
