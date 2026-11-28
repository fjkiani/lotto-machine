/**
 * Short Volume Profile — 30-day short volume vs total volume bar chart
 *
 * Parses multiple data formats:
 *   - detail.individual_short_volume: {short_volume, total_volume, short_volume_pct}
 *   - detail.individual_short_volume_table?.data: array of rows
 *   - detail.points: array with short_volume fields
 */
import { AXLFICard } from './shared';

interface ShortVolumeProfileProps {
  detail: any;
}

export function ShortVolumeProfile({ detail }: ShortVolumeProfileProps) {
  // Try multiple data formats
  let dates: string[] = [];
  let shortVol: number[] = [];
  let totalVol: number[] = [];
  let svPct: number[] = [];

  // Format 1: individual_short_volume_table.data array (complete v2 schema with short_volume_pct)
  if (detail?.individual_short_volume_table?.data?.length) {
    const rows = detail.individual_short_volume_table.data;
    rows.forEach((row: any) => {
      dates.push(row.date || row.Date || '');
      shortVol.push(row.short_volume || row.shortVolume || 0);
      totalVol.push(row.total_volume || row.totalVolume || 0);
      const rawPct = row.short_volume_pct ?? row['short_volume%'] ?? row.short_pct ?? row.sv_pct ?? 0;
      svPct.push(rawPct > 0 && rawPct <= 1 ? rawPct * 100 : rawPct);
    });
  }
  // Format 2: individual_short_volume object
  else if (detail?.individual_short_volume?.short_volume?.length) {
    const sv = detail.individual_short_volume;
    dates = detail.individual_dark_pool_position_data?.dates || sv.dates || [];
    shortVol = sv.short_volume || [];
    totalVol = sv.total_volume || [];
    svPct = (sv.short_volume_pct || sv.short_pct || []).map((v: number) => (v > 0 && v <= 1 ? v * 100 : v));
  }
  // Format 3: points array
  else if (detail?.points) {
    detail.points.forEach((p: any) => {
      dates.push(p.date || p.Date || '');
      shortVol.push(p.short_volume || p.shortVolume || 0);
      totalVol.push(p.total_volume || p.totalVolume || 0);
      svPct.push(p.short_volume_pct || p.short_pct || p.sv_pct || 0);
    });
  }

  // Loading state
  if (!detail) {
    return (
      <AXLFICard title="Short Volume (30D)" icon="📉">
        <div className="text-center py-6">
          <div className="animate-pulse text-text-muted text-sm">Loading short volume data...</div>
        </div>
      </AXLFICard>
    );
  }

  // No data state
  if (shortVol.length === 0) {
    return (
      <AXLFICard title={`${detail.symbol || 'SPY'} Short Volume (30D)`} icon="📉">
        <div className="text-center py-6 text-text-muted text-xs">
          No short volume data available
        </div>
      </AXLFICard>
    );
  }

  const maxVol = Math.max(...totalVol, 1);
  const symbol = detail.symbol || 'SPY';
  const latestSVPct = svPct[svPct.length - 1] || 0;

  // Show last 15 days
  const displayCount = Math.min(15, shortVol.length);

  return (
    <AXLFICard title={`${symbol} Short Volume (30D)`} icon="📉">
      <div className="space-y-1">
        {shortVol.slice(-displayCount).map((_: any, i: number) => {
          const idx = shortVol.length - displayCount + i;
          const svRatio = (shortVol[idx] || 0) / maxVol;
          const tvRatio = (totalVol[idx] || 0) / maxVol;
          const pctVal = svPct[idx] || 0;

          return (
            <div key={i} className="flex items-center gap-2 text-xs">
              <span className="text-text-muted w-14 text-right shrink-0">
                {dates[idx] ? dates[idx].slice(5) : `D${idx}`}
              </span>
              <div className="flex-1 h-4 bg-bg-tertiary rounded overflow-hidden relative">
                <div
                  className="absolute inset-y-0 left-0 rounded opacity-30"
                  style={{ width: `${tvRatio * 100}%`, background: '#4a5568' }}
                />
                <div
                  className="absolute inset-y-0 left-0 rounded"
                  style={{ width: `${svRatio * 100}%`, background: '#ff3366' }}
                />
              </div>
              <span
                className="w-10 text-right font-mono shrink-0"
                style={{ color: pctVal > 50 ? '#ff3366' : pctVal > 40 ? '#fbbf24' : '#94a3b8' }}
              >
                {pctVal.toFixed(0)}%
              </span>
            </div>
          );
        })}
      </div>
      <div className="flex justify-between text-xs text-text-muted mt-3">
        <span>■ Short Volume  ■ Total Volume</span>
        <span
          style={{ color: latestSVPct > 50 ? '#ff3366' : latestSVPct > 40 ? '#fbbf24' : '#94a3b8' }}
        >
          Latest: {latestSVPct.toFixed(1)}% SV
        </span>
      </div>
    </AXLFICard>
  );
}
