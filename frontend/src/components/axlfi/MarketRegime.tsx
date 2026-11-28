/**
 * Market Regime Widget — VIX tier display (1-4) + live regime state
 *
 * Now fetches /axlfi/regime/state for Pro data:
 *   - current.label (e.g. "Tier 2")
 *   - current.level (3)
 *   - current.long (true/false)
 *   - current.sessions ("16 sessions since 2026-11-05")
 *   - long_share_pct (74.5%)
 */
import { useEffect, useState } from 'react';
import { AXLFICard, TIER_COLORS, TIER_LABELS } from './shared';
import { axlfiApi } from '../../lib/api';

interface RegimeState {
  as_of?: string;
  current?: {
    label?: string;
    level?: number;
    long?: boolean;
    sessions?: number | string;
    since?: string;
  };
  long_share_pct?: number;
  date?: string;
}

export function MarketRegime({ regime }: { regime: any }) {
  const [regimeState, setRegimeState] = useState<RegimeState | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    let mounted = true;
    axlfiApi.regimeState()
      .then((data: any) => { if (mounted) setRegimeState(data); })
      .catch(() => { /* silent */ })
      .finally(() => { if (mounted) setLoading(false); });
    return () => { mounted = false; };
  }, []);

  // Derive values from both regime (basic) and regimeState (Pro)
  const tier = regimeState?.current?.level ?? regime?.current_regime ?? 1;
  const color = TIER_COLORS[tier] || '#00d4ff';
  const label = regimeState?.current?.label ?? regime?.tier_label ?? TIER_LABELS[tier] ?? 'UNKNOWN';
  const isLongAllowed = regimeState?.current?.long ?? true;
  const sessions = regimeState?.current?.sessions;
  const longSharePct = regimeState?.long_share_pct;

  // Loading state (while fetching Pro data, show basic regime)
  if (loading && !regime && !regimeState) {
    return (
      <AXLFICard title="Market Regime" icon="🌡️">
        <div className="text-center py-4">
          <div className="animate-pulse text-text-muted text-sm">Loading regime...</div>
        </div>
      </AXLFICard>
    );
  }

  // No data at all
  if (!regime && !regimeState) {
    return (
      <AXLFICard title="Market Regime" icon="🌡️">
        <div className="text-center py-4">
          <span className="text-text-muted text-sm">No Active Regime Alert</span>
        </div>
      </AXLFICard>
    );
  }

  return (
    <AXLFICard title="Market Regime" icon="🌡️">
      <div className="flex flex-col gap-3">
        {/* Top row: Tier label + Badge */}
        <div className="flex items-center justify-between">
          <div>
            <div className="text-3xl font-bold" style={{ color }}>{label}</div>
            <div className="text-text-muted text-xs mt-1">
              Level {tier} • As of {regimeState?.as_of || regime?.as_of || (regime?.date ? new Date(regime.date).toLocaleDateString() : 'Live')}
            </div>
          </div>
          <div className="flex gap-1">
            {[1, 2, 3, 4].map(t => (
              <div
                key={t}
                className="w-8 h-8 rounded-lg flex items-center justify-center text-xs font-bold"
                style={{
                  background: t === tier ? TIER_COLORS[t] : 'rgba(255,255,255,0.05)',
                  color: t === tier ? '#0a0a0f' : 'rgba(255,255,255,0.3)',
                  boxShadow: t === tier ? `0 0 12px ${TIER_COLORS[t]}40` : 'none',
                }}
              >
                {t}
              </div>
            ))}
          </div>
        </div>

        {/* Long/Short Badge */}
        <div className="flex items-center gap-2">
          <span
            className="px-3 py-1 rounded-full text-xs font-bold uppercase tracking-wide"
            style={{
              background: isLongAllowed ? 'rgba(0,255,136,0.15)' : 'rgba(255,51,102,0.15)',
              color: isLongAllowed ? '#00ff88' : '#ff3366',
              border: `1px solid ${isLongAllowed ? 'rgba(0,255,136,0.3)' : 'rgba(255,51,102,0.3)'}`,
            }}
          >
            {isLongAllowed ? '🟢 LONG ALLOWED' : '🔴 SHORT / DEFENSIVE'}
          </span>
        </div>

        {/* Pro stats row */}
        {(sessions || longSharePct !== undefined) && (
          <div className="flex justify-between text-xs text-text-secondary border-t border-border-subtle pt-2 mt-1">
            {sessions && (
              <span>
                {typeof sessions === 'number'
                  ? `${sessions} sessions${regimeState?.current?.since ? ` since ${regimeState.current.since}` : ''}`
                  : sessions}
              </span>
            )}
            {longSharePct !== undefined && (
              <span style={{ color: longSharePct > 50 ? '#00ff88' : '#ff3366' }}>
                Long Share: {longSharePct.toFixed(1)}%
              </span>
            )}
          </div>
        )}
      </div>
    </AXLFICard>
  );
}
