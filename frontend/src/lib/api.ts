/**
 * API Client for Alpha Terminal Backend
 * 
 * URL Resolution:
 * - In dev mode (Vite), uses relative paths that go through Vite's dev proxy
 * - In production, uses VITE_API_URL from .env.production  
 * - Dead URLs (lotto-machine-wr6t) are filtered out automatically
 * 
 * CANONICAL EXPORTS (use these everywhere):
 *   API_URL  - Full API path including /api/v1 (e.g., https://lotto.onrender.com/api/v1)
 *   API_BASE - Root without /api/v1 (e.g., https://lotto.onrender.com)
 */

const DEAD_URL_PATTERNS = ['lotto-machine-wr6t'];

function isDeadUrl(url: string): boolean {
  return DEAD_URL_PATTERNS.some(pattern => url.includes(pattern));
}

function getApiBaseUrl(): string {
  const envUrl = import.meta.env.VITE_API_URL;
  
  // If VITE_API_URL is explicitly set and valid, respect it in ALL modes
  if (envUrl && !isDeadUrl(envUrl)) {
    // Normalize: ensure no trailing slash
    const normalized = envUrl.replace(/\/+$/, '');
    // Ensure it ends with /api/v1 for API_URL
    if (normalized.endsWith('/api/v1')) {
      return normalized;
    }
    // If set but doesn't end with /api/v1, append it
    return `${normalized}/api/v1`;
  }
  
  // In dev mode, use Vite proxy (relative paths)
  if (import.meta.env.DEV) {
    return '/api/v1';
  }
  
  // Ultimate fallback
  return '/api/v1';
}

function getWsBaseUrl(): string {
  const envUrl = import.meta.env.VITE_WS_URL;
  
  if (envUrl && !isDeadUrl(envUrl)) {
    return envUrl;
  }
  
  // In dev, use relative WS path
  if (import.meta.env.DEV) {
    const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
    return `${protocol}//${window.location.host}/api/v1`;
  }
  
  return 'ws://localhost:8000/api/v1';
}

function getMonitorBaseUrl(): string {
  const envUrl = import.meta.env.VITE_MONITOR_URL;
  
  if (envUrl && !isDeadUrl(envUrl)) {
    return envUrl;
  }
  
  // In dev, use empty string (relative paths go through Vite proxy)
  if (import.meta.env.DEV) {
    return '';
  }
  
  return '';
}

/**
 * CANONICAL API EXPORTS — import these instead of defining inline URLs
 * 
 * API_URL:     Full API path with /api/v1 (for /api/v1/* endpoints)
 * API_BASE:    Root URL without /api/v1 (for root endpoints like /kill-shots-live, /morning-brief)
 * WS_URL:      WebSocket base URL
 * MONITOR_URL: Legacy alias for API_BASE (for backward compatibility)
 */
export const API_URL = getApiBaseUrl();
export const API_BASE = API_URL.replace('/api/v1', '');
export const WS_URL = getWsBaseUrl();
export const MONITOR_URL = getMonitorBaseUrl();

const DEFAULT_TIMEOUT_MS = 40_000; // 40s — allow parallel multi-API fanout + Render cold warmup

function withTimeout(ms: number = DEFAULT_TIMEOUT_MS): { signal: AbortSignal; clear: () => void } {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), ms);
  return {
    signal: controller.signal,
    clear: () => clearTimeout(timer),
  };
}

export const api = {
  baseURL: API_URL,
  wsURL: WS_URL,

  async get<T>(endpoint: string, timeoutMs?: number): Promise<T> {
    const { signal, clear } = withTimeout(timeoutMs);
    try {
      const response = await fetch(`${API_URL}${endpoint}`, { signal });
      if (!response.ok) {
        throw new Error(`API Error: ${response.statusText}`);
      }
      return response.json();
    } catch (e: any) {
      if (e.name === 'AbortError') throw new Error(`Request timed out: ${endpoint}`);
      throw e;
    } finally {
      clear();
    }
  },

  async post<T>(endpoint: string, data: any, timeoutMs?: number): Promise<T> {
    const { signal, clear } = withTimeout(timeoutMs);
    try {
      const response = await fetch(`${API_URL}${endpoint}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(data),
        signal,
      });
      if (!response.ok) {
        throw new Error(`API Error: ${response.statusText}`);
      }
      return response.json();
    } catch (e: any) {
      if (e.name === 'AbortError') throw new Error(`Request timed out: ${endpoint}`);
      throw e;
    } finally {
      clear();
    }
  },
};

// Market Data
export const marketApi = {
  getQuote: (symbol: string) => api.get(`/market/${symbol}/quote`),
  getCandles: (symbol: string, timeframe: string = '1m') =>
    api.get(`/market/${symbol}/candles?timeframe=${timeframe}`),
  getContext: (date?: string) => {
    const params = date ? `?date=${date}` : '';
    return api.get(`/market/context${params}`);
  },
};

// Signals
export const signalsApi = {
  getAll: () => api.get('/signals'),
  getMaster: () => api.get('/signals/master'),
  getById: (id: string) => api.get(`/signals/${id}`),
  getForSymbol: (symbol: string, masterOnly: boolean = false) =>
    api.get(`/signals?symbol=${symbol}&master_only=${masterOnly}`),
  getHistory: (limit: number = 100) => api.get(`/signals/history?limit=${limit}`),
  getScorecard: () => api.get('/signals/scorecard', 30_000),
  getMorningBrief: () => api.get('/signals/morning-brief', 30_000),
  getOutcomeScorecard: () => api.get('/signals/outcomes/scorecard'),
  checkOutcomes: () => api.post('/signals/outcomes/check', {}),
  takeTrade: (signalId: string) => api.post(`/signals/take-trade?signal_id=${signalId}`, {}),
};

// Agents (Savage LLM)
export const agentsApi = {
  analyze: (agentName: string, data?: any) =>
    api.post(`/agents/${agentName}/analyze`, data || {}),
  getNarrative: () => api.get('/agents/narrative/current', 15_000),
  askNarrative: (question: string) =>
    api.post('/agents/narrative/ask', { question }, 15_000),
};

// DP Edge (DP level reaction analysis)
export const dpApi = {
  getEdgeStats: () => api.get('/dp/edge-stats'),
  getRecentInteractions: (days: number = 1, symbol?: string) => {
    const params = new URLSearchParams({ days: days.toString() });
    if (symbol) params.append('symbol', symbol);
    return api.get(`/dp/interactions/recent?${params.toString()}`);
  },
  getDivergenceSignals: () => api.get('/signals/divergence'),
  getPatterns: () => api.get('/dp/patterns'),
  getPrediction: (symbol: string) => api.get(`/dp/prediction/${symbol}`),
  getTrends: (symbol: string, days: number = 30) => api.get(`/dp/trends/${symbol}?days=${days}`),
};

// Dark Pool Data
export const darkpoolApi = {
  getLevels: (symbol: string) => api.get(`/darkpool/${symbol}/levels`),
  getSummary: (symbol: string) => api.get(`/darkpool/${symbol}/summary`),
  getPrints: (symbol: string, limit: number = 10) =>
    api.get(`/darkpool/${symbol}/prints?limit=${limit}`),
  getNarrative: () => api.get('/darkpool/narrative'),
  getTopPositions: (limit: number = 10) =>
    api.get(`/darkpool/top-positions?limit=${limit}`),
};

// Chart / Trap Matrix
export const chartApi = {
  getMatrix: (symbol: string) =>
    api.get(`/charts/${symbol}/matrix`),
  getOHLC: (symbol: string, period: string = '3mo', interval: string = '1d') =>
    api.get(`/charts/${symbol}/ohlc?period=${period}&interval=${interval}`),
};

// System Health
export const healthApi = {
  getCheckers: () => api.get('/health/checkers'),
  getChecker: (name: string) => api.get(`/health/checkers/${name}`),
  getSummary: () => api.get('/health/summary'),
  getHistory: (days: number = 7) => api.get(`/health/history?days=${days}`),
  getWinRates: () => api.get('/health/win-rates'),
};

// Narrative Memory (cross-session intelligence)
export const narrativeApi = {
  getMemory: () => api.get('/narrative/memory'),
  getPreviousSession: () => api.get('/narrative/previous-session'),
  getCurrent: () => api.get('/agents/narrative/current', 15_000),
  ask: (question: string) => api.post('/agents/narrative/ask', { question }, 15_000),
};

// WebSocket
export const createWebSocket = (channel: string): WebSocket => {
  const ws = new WebSocket(`${WS_URL}/ws/${channel}`);
  return ws;
};

// Agent X (Fed Officials Brain)
export const agentxApi = {
  getBrainReport: () => api.get('/agentx/report'),
  enrichTickers: (tickers: string[], politician?: string) => {
    const params = new URLSearchParams({ tickers: tickers.join(',') });
    if (politician) params.append('politician', politician);
    return api.get(`/agentx/enrich?${params.toString()}`);
  },
};

// Kill Chain Intelligence
export const killchainApi = {
  scan: () => api.get('/killchain/scan'),
  narrative: () => api.get('/killchain/narrative'),
  gex: (symbol: string) => api.get(`/killchain/gex/${symbol}`),
  monitor: async () => {
    const { signal, clear } = withTimeout();
    try {
      const res = await fetch(`${MONITOR_URL}/kill-chain`, { signal });
      if (!res.ok) throw new Error(`Kill chain: ${res.statusText}`);
      return res.json();
    } catch (e: any) {
      if (e.name === 'AbortError') throw new Error('Kill chain request timed out');
      throw e;
    } finally { clear(); }
  },
  paperTrades: async () => {
    const { signal, clear } = withTimeout();
    try {
      const res = await fetch(`${MONITOR_URL}/paper-trades`, { signal });
      if (!res.ok) throw new Error(`Paper trades: ${res.statusText}`);
      return res.json();
    } catch (e: any) {
      if (e.name === 'AbortError') throw new Error('Paper trades request timed out');
      throw e;
    } finally { clear(); }
  },
};

// Economic Intelligence
export const economicApi = {
  fedwatch: () => api.get('/economic/fedwatch'),
  calendar: () => api.get('/economic/calendar'),
  upcomingCritical: () => api.get('/economic/upcoming-critical'),
  exploitBrief: (event: string = 'CPI') => api.get(`/economic/exploit-brief?event=${event}`),
  releases: () => api.get('/economic/releases'),
};

// Gamma Exposure
export const gammaApi = {
  get: (symbol: string) => api.get(`/gamma/${symbol}`),
};

// Pivot Points
export const pivotsApi = {
  get: (symbol: string) => api.get(`/pivots/${symbol}`),
};

// COT Positioning
export const cotApi = {
  positioning: () => api.get('/cot/positioning'),
};

// Technical Analysis
export const taApi = {
  consensus: (symbol: string) => api.get(`/ta/${symbol}/consensus`),
};

// Squeeze Scanner
export const squeezeApi = {
  scan: (minScore: number = 55, maxResults: number = 20) => {
    const params = new URLSearchParams({
      min_score: minScore.toString(),
      max_results: maxResults.toString(),
    });
    return api.get(`/squeeze/scan?${params.toString()}`);
  },
  active: () => api.get('/squeeze/active'),
};

// Options Flow
export const optionsApi = {
  flow: (symbol: string, limit: number = 10) =>
    api.get(`/options/${symbol}/flow?limit=${limit}`),
  unusual: (symbol: string) => api.get(`/options/${symbol}/unusual`),
};

// AXLFI Intelligence (Dark Pool + Option Walls + Signals + Clusters)
export const axlfiApi = {
  dashboard:              ()                                                     => api.get('/axlfi/dashboard', 15_000),
  signals:                ()                                                     => api.get('/axlfi/signals'),
  regime:                 ()                                                     => api.get('/axlfi/regime'),
  regimeState:            ()                                                     => api.get('/axlfi/regime/state'),
  movers:                 ()                                                     => api.get('/axlfi/movers'),
  optionWalls:            (sym: string)                                          => api.get(`/axlfi/option-walls/${sym}`),
  wallsToday:             (sym: string)                                          => api.get(`/axlfi/option-walls/${sym}/today`),
  snapshot:               ()                                                     => api.get('/axlfi/snapshot'),
  clusters:               (u: string = 'sp500')                                  => api.get(`/axlfi/clusters/scan?universe=${u}`),
  info:                   (sym: string)                                          => api.get(`/axlfi/info/${sym}`),
  detail:                 (sym: string, w = 30)                                  => api.get(`/axlfi/detail/${sym}?window=${w}`),
  earningsIntel:          (tickers: string[])                                    => api.get(`/axlfi/earnings-intel?tickers=${tickers.join(',')}`),
  darkpoolSectors:        ()                                                     => api.get('/axlfi/darkpool-sectors'),
  shortInterestLeaderboard: (limit: number = 15)                                 => api.get(`/axlfi/short-interest/leaderboard?limit=${limit}`),
  shortInterestFails:     (symbol?: string, limit: number = 15)                  => {
    const params = new URLSearchParams({ limit: limit.toString() });
    if (symbol) params.append('symbol', symbol);
    return api.get(`/axlfi/short-interest/fails?${params.toString()}`);
  },
  insidersOverview:       ()                                                     => api.get('/axlfi/insiders/overview'),
  insidersClusters:       (limit: number = 15)                                   => api.get(`/axlfi/insiders/clusters?limit=${limit}`),
  insidersTrades:         (limit: number = 20)                                   => api.get(`/axlfi/insiders/trades?limit=${limit}`),
  institutionsConsensus:  (window: string = 'qoq', side: string = 'bought', limit: number = 15) => 
    api.get(`/axlfi/institutions/consensus?window=${window}&side=${side}&limit=${limit}`),
  congressTrades:         (limit: number = 25)                                   => api.get(`/axlfi/congress/trades?limit=${limit}`),
  themesBook:             (book: 'momentum' | 'long' | 'short' = 'momentum')      => api.get(`/axlfi/themes/${book}`),
  leadershipLeaders:      (limit: number = 15)                                   => api.get(`/axlfi/leadership/leaders?limit=${limit}`),
  fundamentals:           (symbol: string)                                       => api.get(`/axlfi/charts/${symbol}/fundamentals`),
  backtesterMetrics:      ()                                                     => api.get('/axlfi/backtester/metrics'),
};

// Morning Brief (zero-click pre-market intelligence)
export const briefApi = {
  get: async () => {
    const { signal, clear } = withTimeout(30_000);
    try {
      const res = await fetch(`${MONITOR_URL}/morning-brief`, { signal });
      if (!res.ok) throw new Error(`Brief: ${res.statusText}`);
      return res.json();
    } catch (e: any) {
      if (e.name === 'AbortError') throw new Error('Morning brief request timed out');
      throw e;
    } finally { clear(); }
  },
  generate: async () => {
    const { signal, clear } = withTimeout(120_000);
    try {
      const res = await fetch(`${MONITOR_URL}/morning-brief/generate`, { signal });
      if (!res.ok) throw new Error(`Brief generate: ${res.statusText}`);
      return res.json();
    } catch (e: any) {
      if (e.name === 'AbortError') throw new Error('Brief generation timed out');
      throw e;
    } finally { clear(); }
  },
  signalIntel: async () => {
    const { signal, clear } = withTimeout(60_000);
    try {
      const res = await fetch(`${MONITOR_URL}/signal-intel`, { signal });
      if (!res.ok) throw new Error(`Signal intel: ${res.statusText}`);
      return res.json();
    } catch (e: any) {
      if (e.name === 'AbortError') throw new Error('Signal intel request timed out');
      throw e;
    } finally { clear(); }
  },
};

export const intradayApi = {
  snapshot: () => api.get('/intraday/snapshot'),
};

/** High-VIX regime edge + trade veto (Round 3 mechanical engine). */
/** Round-7 UNTOUCHED_12 out-of-universe audit block on regime-portfolio. */
export interface Round7OutOfUniverseAudit {
  schema?: string;
  overall_verdict?: string;
  unified_verdict?: string;
  out_of_universe_verdict?: string;
  freeze_sha256?: string;
  original_book_sha256?: string;
  biomni_session_id?: string;
  feature_rows?: number;
  spy_sessions?: number;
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

/** SPY β60 hedge ticket — includes Round-7 unlevered-cash collateral kill guard. */
export interface SpyHedgeTicketRound7 {
  eligible?: boolean;
  spy_beta_60d?: number | null;
  execution_mode?: string;
  round7_h2_cash_verdict?: string;
  round7_h2_warning?: string;
  hedge_notional_per_1k_long?: number;
  recommended_spy_short_size?: number;
  recommended_long_size?: number;
  telemetry_status?: string;
}

export interface RegimePortfolioWithRound7 {
  unified_verdict?: string;
  round5_holdout_audit?: Record<string, unknown>;
  round6_walkforward_audit?: Record<string, unknown>;
  round7_out_of_universe_audit?: Round7OutOfUniverseAudit;
}

export const oracleApi = {
  getRegimeEdge: (opts?: {
    symbols?: string;
    universe?: 'core8' | 'all16' | 'untouched12' | 'all28';
  }) => {
    const params = new URLSearchParams();
    if (opts?.universe) {
      params.set('universe', opts.universe);
    } else if (opts?.symbols) {
      params.set('symbols', opts.symbols);
    } else {
      params.set(
        'symbols',
        'SPY,QQQ,IWM,DIA,SMH,XLF,XLE,TLT',
      );
    }
    return api.get(`/oracle/regime-edge?${params.toString()}`, 30_000);
  },
  getRegimePortfolio: () => api.get('/oracle/regime-portfolio', 15_000),
  postRegimeCheck: (body: {
    symbol: string;
    proposed_action: string;
    kill_count: number;
    include_gemini_decision?: boolean;
    enforce_c059_gate?: boolean;
  }) => api.post('/oracle/regime-check', body, 30_000),
};
