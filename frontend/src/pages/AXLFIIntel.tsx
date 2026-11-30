/**
 * AXLFI Intelligence — Page Shell
 *
 * Thin orchestrator that fetches all AXLFI data in parallel
 * and delegates rendering to individual widget components.
 *
 * Components live in: components/axlfi/
 */

import { useEffect, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { axlfiApi } from '../lib/api';
import { useIntradaySnapshot } from '../hooks/useIntradaySnapshot';
import { CompactRegimeStatusBanner } from '../components/signals/CompactRegimeStatusBanner';

import {
  MarketRegime,
  IndexSnapshot,
  TacticalPositions,
  OptionWallsPanel,
  InstitutionalSignals,
  MarketMovers,
  ShortVolumeProfile,
  ForwardReturns,
  KillChainTable,
  WhaleTracker,
  OIDistribution,
  AXLFICard,
  fmt,
} from '../components/axlfi';

// New Pro panels wired to live AXLFI Pro schemas
function DarkPoolSectorFlow({ data }: { data: any }) {
  if (!data) {
    return (
      <AXLFICard title="Dark Pool Sector Flow" icon="🏭">
        <div className="text-center py-4 text-text-muted text-xs">Loading sector flow...</div>
      </AXLFICard>
    );
  }
  const sectors = data.sectors || data.rows || data.data || [];
  if (!sectors.length) {
    return (
      <AXLFICard title="Dark Pool Sector Flow" icon="🏭">
        <div className="text-center py-4 text-text-muted text-xs">No sector data available</div>
      </AXLFICard>
    );
  }
  const sorted = [...sectors].sort((a: any, b: any) => Math.abs(b.net_usd ?? b.net_flow ?? 0) - Math.abs(a.net_usd ?? a.net_flow ?? 0));
  return (
    <AXLFICard title="Dark Pool Sector Flow" icon="🏭">
      <div className="space-y-2">
        {sorted.slice(0, 6).map((s: any, i: number) => {
          const flow = s.net_usd ?? s.net_flow ?? s.value ?? 0;
          return (
            <div key={i} className="flex items-center justify-between bg-bg-tertiary rounded-lg px-3 py-2">
              <div>
                <span className="text-sm font-medium text-text-primary">{s.sector || s.name || 'Unknown'}</span>
                {typeof s.short_pct === 'number' && (
                  <span className="text-xs text-text-muted ml-2">{s.short_pct.toFixed(1)}% SV</span>
                )}
              </div>
              <span
                className="text-sm font-bold font-mono"
                style={{ color: flow >= 0 ? '#00ff88' : '#ff3366' }}
              >
                {flow >= 0 ? '+' : '-'}${fmt(Math.abs(flow))}
              </span>
            </div>
          );
        })}
      </div>
    </AXLFICard>
  );
}

function InsiderClusterBuys({ data }: { data: any }) {
  if (!data) {
    return (
      <AXLFICard title="Insider Cluster Buys" icon="👔">
        <div className="text-center py-4 text-text-muted text-xs">Loading insider clusters...</div>
      </AXLFICard>
    );
  }
  const clusters = data.rows || data.clusters || data.data || data || [];
  const list = Array.isArray(clusters) ? clusters : [];
  if (!list.length) {
    return (
      <AXLFICard title="Insider Cluster Buys" icon="👔">
        <div className="text-center py-4 text-text-muted text-xs">No insider clusters found</div>
      </AXLFICard>
    );
  }
  return (
    <AXLFICard title="Insider Cluster Buys" icon="👔">
      <div className="space-y-2">
        {list.slice(0, 6).map((c: any, i: number) => {
          const usd = c.value_usd ?? c.total_value ?? c.value ?? 0;
          return (
            <div key={i} className="flex items-center justify-between bg-bg-tertiary rounded-lg px-3 py-2">
              <div>
                <span className="text-sm font-bold text-text-primary">{c.ticker || c.symbol}</span>
                <span className="text-xs text-text-muted ml-2">{c.insiders || c.count || 0} insiders</span>
                {c.ceo_cfo && (
                  <span className="text-[10px] font-bold ml-1.5 px-1.5 py-0.5 rounded bg-emerald-500/20 text-emerald-400">CEO/CFO</span>
                )}
              </div>
              <span className="text-sm font-bold font-mono" style={{ color: '#00ff88' }}>
                ${fmt(usd)}
              </span>
            </div>
          );
        })}
      </div>
    </AXLFICard>
  );
}

function ShortInterestLeaderboard({ data }: { data: any }) {
  if (!data) {
    return (
      <AXLFICard title="Short Interest & FTD Leaderboard" icon="📉">
        <div className="text-center py-4 text-text-muted text-xs">Loading short interest...</div>
      </AXLFICard>
    );
  }
  const leaders = data.rows || data.leaders || data.data || data || [];
  const list = Array.isArray(leaders) ? leaders : [];
  if (!list.length) {
    return (
      <AXLFICard title="Short Interest & FTD Leaderboard" icon="📉">
        <div className="text-center py-4 text-text-muted text-xs">No short interest data</div>
      </AXLFICard>
    );
  }
  return (
    <AXLFICard title="Short Interest & FTD Leaderboard" icon="📉">
      <div className="space-y-2">
        {list.slice(0, 6).map((s: any, i: number) => {
          const siPct = s.float_pct ?? s.si_pct ?? s.short_interest ?? 0;
          return (
            <div key={i} className="flex items-center justify-between bg-bg-tertiary rounded-lg px-3 py-2">
              <div>
                <span className="text-sm font-bold text-text-primary">{s.ticker || s.symbol}</span>
                {typeof s.days_to_cover === 'number' && (
                  <span className="text-xs text-text-muted ml-2">{s.days_to_cover.toFixed(1)} DTC</span>
                )}
              </div>
              <span
                className="text-sm font-bold font-mono"
                style={{ color: siPct > 20 ? '#ff3366' : '#fbbf24' }}
              >
                {siPct.toFixed(1)}% SI
              </span>
            </div>
          );
        })}
      </div>
    </AXLFICard>
  );
}

export function AXLFIIntel() {
  const [searchParams] = useSearchParams();
  const focusedSymbol = searchParams.get('symbol')?.toUpperCase() || null;
  const [dashboard, setDashboard] = useState<any>(null);
  const [signals, setSignals] = useState<any>(null);
  const [regime, setRegime] = useState<any>(null);
  const [movers, setMovers] = useState<any>(null);
  const [snapshot, setSnapshot] = useState<any>(null);
  const [clusters, setClusters] = useState<any>(null);
  const [spyWalls, setSpyWalls] = useState<any>(null);
  const [qqqWalls, setQqqWalls] = useState<any>(null);
  const [iwmWalls, setIwmWalls] = useState<any>(null);
  const [spyDetail, setSpyDetail] = useState<any>(null);
  const [qqqDetail, setQqqDetail] = useState<any>(null);
  const [iwmDetail, setIwmDetail] = useState<any>(null);
  const [loading, setLoading] = useState(true);

  // Pro data: sector flow, insider clusters, short interest, themes, consensus
  const [dpSectors, setDpSectors] = useState<any>(null);
  const [insiderClusters, setInsiderClusters] = useState<any>(null);
  const [shortLeaders, setShortLeaders] = useState<any>(null);
  const [themes, setThemes] = useState<any>(null);
  const [consensus, setConsensus] = useState<any>(null);

  // Thesis awareness — poll intraday snapshot
  const { snapshot: intradaySnap } = useIntradaySnapshot();
  const thesisValid = intradaySnap ? (intradaySnap.thesis_valid || !intradaySnap.market_open) : true;
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let mounted = true;

    async function load() {
      try {
        const [
          dashRes, sigRes, regRes, regStateRes, movRes, snapRes, clusterRes,
          spyW, qqqW, iwmW, spyD, qqqD, iwmD,
          dpSecRes, insiderRes, shortRes, themesRes, consensusRes
        ] = await Promise.allSettled([
          axlfiApi.dashboard(),
          axlfiApi.signals(),
          axlfiApi.regime(),
          axlfiApi.regimeState(),
          axlfiApi.movers(),
          axlfiApi.snapshot(),
          axlfiApi.clusters('sp500'),
          axlfiApi.wallsToday('SPY'),
          axlfiApi.wallsToday('QQQ'),
          axlfiApi.wallsToday('IWM'),
          axlfiApi.detail('SPY', 60),
          axlfiApi.detail('QQQ', 60),
          axlfiApi.detail('IWM', 60),
          axlfiApi.darkpoolSectors(),
          axlfiApi.insidersClusters(10),
          axlfiApi.shortInterestLeaderboard(10),
          axlfiApi.themesBook('momentum'),
          axlfiApi.institutionsConsensus(),
        ]);

        if (!mounted) return;

        if (dashRes.status === 'fulfilled') setDashboard(dashRes.value);
        if (sigRes.status === 'fulfilled') setSignals(sigRes.value);
        if (regStateRes.status === 'fulfilled' && regStateRes.value) {
          setRegime(regStateRes.value);
        } else if (regRes.status === 'fulfilled') {
          setRegime((regRes.value as any)?.regime || regRes.value);
        }
        if (movRes.status === 'fulfilled') setMovers(movRes.value);
        if (snapRes.status === 'fulfilled') setSnapshot(snapRes.value);
        if (clusterRes.status === 'fulfilled') setClusters(clusterRes.value);
        if (spyW.status === 'fulfilled') setSpyWalls(spyW.value);
        if (qqqW.status === 'fulfilled') setQqqWalls(qqqW.value);
        if (iwmW.status === 'fulfilled') setIwmWalls(iwmW.value);
        if (spyD.status === 'fulfilled') setSpyDetail(spyD.value);
        if (qqqD.status === 'fulfilled') setQqqDetail(qqqD.value);
        if (iwmD.status === 'fulfilled') setIwmDetail(iwmD.value);
        // Pro data
        if (dpSecRes.status === 'fulfilled') setDpSectors(dpSecRes.value);
        if (insiderRes.status === 'fulfilled') setInsiderClusters(insiderRes.value);
        if (shortRes.status === 'fulfilled') setShortLeaders(shortRes.value);
        if (themesRes.status === 'fulfilled') setThemes(themesRes.value);
        if (consensusRes.status === 'fulfilled') setConsensus(consensusRes.value);

      } catch (e: any) {
        if (mounted) setError(e.message);
      } finally {
        if (mounted) setLoading(false);
      }
    }

    load();
    const interval = setInterval(load, 300_000);
    return () => { mounted = false; clearInterval(interval); };
  }, []);

  if (loading) {
    return (
      <main className="min-h-screen bg-bg-primary p-6 flex items-center justify-center">
        <div className="text-center">
          <div className="text-4xl mb-4 animate-pulse">🛰️</div>
          <div className="text-text-secondary text-sm">Loading AXLFI Intelligence...</div>
        </div>
      </main>
    );
  }

  return (
    <main className="min-h-screen bg-bg-primary p-4 md:p-6 lg:p-8">
      <div className="max-w-[1600px] mx-auto">
        <CompactRegimeStatusBanner className="brief-regime-spine" />
        {/* Focused Symbol Banner (from Brief cross-link) */}
        {focusedSymbol && (
          <div style={{
            background: 'rgba(99, 102, 241, 0.1)',
            border: '1px solid rgba(99, 102, 241, 0.25)',
            borderRadius: '0.75rem',
            padding: '0.75rem 1.25rem',
            marginBottom: '1rem',
            display: 'flex',
            justifyContent: 'space-between',
            alignItems: 'center',
          }}>
            <span style={{ color: '#818cf8', fontWeight: 600, fontSize: '0.9rem' }}>
              🔍 Viewing intelligence for {focusedSymbol} — linked from Today's Brief
            </span>
          </div>
        )}
        {/* Thesis Invalid Banner */}
        {!thesisValid && (
          <div style={{
            width: '100%',
            padding: '1rem 1.5rem',
            marginBottom: '1rem',
            background: 'linear-gradient(135deg, #dc2626, #b91c1c)',
            border: '2px solid #ef4444',
            borderRadius: '0.75rem',
            color: '#ffffff',
            boxShadow: '0 0 20px rgba(220, 38, 38, 0.25)',
          }}>
            <div style={{ fontSize: '1.125rem', fontWeight: 700, marginBottom: '0.25rem' }}>
              ⛔ THESIS INVALIDATED — signals below may be stale
            </div>
            {intradaySnap?.thesis_invalidation_reason && (
              <div style={{ fontSize: '0.85rem', opacity: 0.9 }}>
                {intradaySnap.thesis_invalidation_reason}
              </div>
            )}
          </div>
        )}

        {/* Page Header */}
        <div className="mb-8">
          <h1 className="text-3xl font-bold text-text-primary flex items-center gap-3">
            <span>🛰️</span> AXLFI Intelligence
          </h1>
          <p className="text-text-secondary mt-2">
            Dark Pool Regime • Option Walls • Institutional Signals • Forward Returns
          </p>
          {error && (
            <div className="mt-2 text-xs text-accent-orange">⚠️ Partial load: {error}</div>
          )}
        </div>

        {/* Row 1: Regime + Snapshot */}
        <div className="grid grid-cols-1 md:grid-cols-2 gap-6 mb-6">
          <MarketRegime regime={regime} />
          <IndexSnapshot snapshot={snapshot} />
        </div>

        {/* Row 2: Option Walls Today */}
        <OptionWallsPanel spyWalls={spyWalls} qqqWalls={qqqWalls} iwmWalls={iwmWalls} />

        {/* Row 2.5: Whale Tracker — Institutional DP Position */}
        <div className="mb-6">
          <WhaleTracker
            dashboard={dashboard}
            spyDetail={spyDetail}
            qqqDetail={qqqDetail}
            iwmDetail={iwmDetail}
          />
        </div>

        {/* Row 2.7: Option Wall OI Distribution */}
        <div className="mb-6">
          <OIDistribution />
        </div>

        {/* Row 3: Signals + Movers + Short Vol */}
        <div className="grid grid-cols-1 md:grid-cols-3 gap-6 mb-6">
          <InstitutionalSignals data={signals} />
          <MarketMovers movers={movers} />
          <ShortVolumeProfile detail={spyDetail} />
        </div>

        {/* Row 3.5: Pro Institutional Intelligence */}
        <div className="grid grid-cols-1 md:grid-cols-3 gap-6 mb-6">
          <DarkPoolSectorFlow data={dpSectors} />
          <InsiderClusterBuys data={insiderClusters} />
          <ShortInterestLeaderboard data={shortLeaders} />
        </div>

        {/* Row 4: Kill Chain — Signal Vet Table */}
        <div className="mb-6">
          <KillChainTable signalSymbols={signals?.signals ?? signals} thesisValid={thesisValid} />
        </div>

        {/* Row 5: Tactical Positions with themes + consensus */}
        <div className="mb-6">
          <TacticalPositions
            dashboard={dashboard}
            themes={themes}
            consensus={consensus}
            signals={signals}
          />
        </div>

        {/* Row 6: Forward Returns Heatmap */}
        <div className="mb-6">
          <ForwardReturns clusters={clusters} />
        </div>
      </div>
    </main>
  );
}
