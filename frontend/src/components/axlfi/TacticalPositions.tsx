/**
 * Tactical Positions Widget — AXLFI model long/short positions + institutional momentum
 *
 * Now accepts:
 *   - dashboard: tactical_allocation.positions
 *   - themes: themesBook('momentum') data
 *   - consensus: institutionsConsensus() data - 13F bought/sold tickers
 *   - signals: live AXLFI signals
 */
import { AXLFICard, fmt } from './shared';

interface TacticalPositionsProps {
  dashboard?: any;
  themes?: any;
  consensus?: any;
  signals?: any;
}

export function TacticalPositions({ dashboard, themes, consensus, signals }: TacticalPositionsProps) {
  const positions = dashboard?.tactical_allocation?.positions || [];
  const themesList = themes?.items || themes?.themes || themes?.data || themes?.stocks || [];
  const held = consensus?.held || [];
  const bought = consensus?.bought || consensus?.top_bought || held;
  const sold = consensus?.sold || consensus?.top_sold || [];
  const signalsList = signals?.signals || (Array.isArray(signals) ? signals : []);

  // Check if we have ANY data
  const hasPositions = positions.length > 0;
  const hasThemes = Array.isArray(themesList) && themesList.length > 0;
  const hasConsensus = bought.length > 0 || sold.length > 0 || held.length > 0;
  const hasSignals = Array.isArray(signalsList) && signalsList.length > 0;

  // Loading state - no data at all
  if (!dashboard && !themes && !consensus && !signals) {
    return (
      <AXLFICard title="Institutional Positioning" icon="🎯">
        <div className="text-center py-6">
          <div className="animate-pulse text-text-muted text-sm">Loading institutional data...</div>
        </div>
      </AXLFICard>
    );
  }

  // No data state
  if (!hasPositions && !hasThemes && !hasConsensus && !hasSignals) {
    return (
      <AXLFICard title="Institutional Positioning" icon="🎯">
        <div className="text-center py-6 text-text-muted text-xs">
          No institutional positioning data available
        </div>
      </AXLFICard>
    );
  }

  return (
    <AXLFICard title="Institutional Positioning" icon="🎯" className="col-span-full">
      <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
        {/* Tactical Allocation */}
        <div>
          <div className="text-xs font-semibold text-text-muted uppercase tracking-wide mb-2">
            Tactical Allocation
          </div>
          {hasPositions ? (
            <div className="space-y-1.5">
              {positions.slice(0, 6).map((pos: any, i: number) => (
                <div key={i} className="flex items-center justify-between bg-bg-tertiary rounded-lg px-3 py-2">
                  <div className="flex items-center gap-2">
                    <span
                      className="w-5 h-5 rounded flex items-center justify-center text-xs"
                      style={{
                        background: pos.dir === 1 ? 'rgba(0,255,136,0.2)' : 'rgba(255,51,102,0.2)',
                        color: pos.dir === 1 ? '#00ff88' : '#ff3366',
                      }}
                    >
                      {pos.dir === 1 ? '↑' : '↓'}
                    </span>
                    <span className="text-sm font-bold text-text-primary">{pos.ticker}</span>
                  </div>
                  <span
                    className="text-xs font-semibold uppercase"
                    style={{ color: pos.position === 'long' ? '#00ff88' : '#ff3366' }}
                  >
                    {pos.position}
                  </span>
                </div>
              ))}
            </div>
          ) : hasSignals ? (
            <div className="space-y-1.5">
              {signalsList.slice(0, 6).map((s: any, i: number) => (
                <div key={i} className="flex items-center justify-between bg-bg-tertiary rounded-lg px-3 py-2">
                  <div className="flex items-center gap-2">
                    <span className="text-sm font-bold text-text-primary">{s.symbol || s.ticker}</span>
                    {s.source && <span className="text-[10px] text-text-muted">{s.source}</span>}
                  </div>
                  <span
                    className="text-xs font-semibold"
                    style={{ color: s.dir === 1 ? '#00ff88' : '#ff3366' }}
                  >
                    {s.dir === 1 ? 'LONG' : 'SHORT'}
                  </span>
                </div>
              ))}
            </div>
          ) : (
            <div className="text-xs text-text-muted py-2">No active signals</div>
          )}
        </div>

        {/* Momentum / Themes */}
        <div>
          <div className="text-xs font-semibold text-text-muted uppercase tracking-wide mb-2">
            Momentum Themes
          </div>
          {hasThemes ? (
            <div className="space-y-1.5">
              {themesList.slice(0, 6).map((t: any, i: number) => (
                <div key={i} className="flex items-center justify-between bg-bg-tertiary rounded-lg px-3 py-2 gap-2">
                  <span className="text-xs font-semibold text-text-primary truncate">
                    {t.title || t.name || t.ticker || t.symbol}
                  </span>
                  <span className="text-xs font-mono text-emerald-400 shrink-0">
                    {Array.isArray(t.tickers)
                      ? `${t.tickers.length} tkrs`
                      : (t.score ?? t.momentum) !== undefined
                        ? Number(t.score ?? t.momentum).toFixed(1)
                        : 'ACTIVE'}
                  </span>
                </div>
              ))}
            </div>
          ) : (
            <div className="text-xs text-text-muted py-2">No momentum data</div>
          )}
        </div>

        {/* 13F Consensus */}
        <div>
          <div className="text-xs font-semibold text-text-muted uppercase tracking-wide mb-2">
            13F Consensus (QoQ)
          </div>
          {hasConsensus ? (
            <div className="space-y-3">
              {/* Bought */}
              <div>
                <div className="text-[10px] text-text-muted mb-1">🟢 Institutions Buying</div>
                <div className="flex flex-wrap gap-1">
                  {bought.slice(0, 5).map((t: any, i: number) => (
                    <span
                      key={i}
                      className="px-2 py-0.5 rounded text-xs font-semibold"
                      style={{ background: 'rgba(0,255,136,0.15)', color: '#00ff88' }}
                    >
                      {t.ticker || t.symbol || t}
                    </span>
                  ))}
                  {bought.length === 0 && <span className="text-xs text-text-muted">—</span>}
                </div>
              </div>
              {/* Sold */}
              <div>
                <div className="text-[10px] text-text-muted mb-1">🔴 Institutions Selling</div>
                <div className="flex flex-wrap gap-1">
                  {sold.slice(0, 5).map((t: any, i: number) => (
                    <span
                      key={i}
                      className="px-2 py-0.5 rounded text-xs font-semibold"
                      style={{ background: 'rgba(255,51,102,0.15)', color: '#ff3366' }}
                    >
                      {t.ticker || t.symbol || t}
                    </span>
                  ))}
                  {sold.length === 0 && <span className="text-xs text-text-muted">—</span>}
                </div>
              </div>
            </div>
          ) : (
            <div className="text-xs text-text-muted py-2">No 13F consensus data</div>
          )}
        </div>
      </div>
    </AXLFICard>
  );
}
