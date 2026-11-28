/**
 * Forward Returns Heatmap — SP500/NASDAQ100 forward returns by timeframe
 *
 * Handles v2 /axlfi/clusters schema:
 *   - { data: [...] }
 *   - { rows: [...] }
 *   - Direct array
 */
import { AXLFICard, pct } from './shared';

function retColor(val: number): string {
  if (val > 0.05) return '#00ff88';
  if (val > 0.02) return 'rgba(0,255,136,0.7)';
  if (val > 0) return 'rgba(0,255,136,0.4)';
  if (val > -0.02) return 'rgba(255,51,102,0.4)';
  if (val > -0.05) return 'rgba(255,51,102,0.7)';
  return '#ff3366';
}

interface ForwardReturnsProps {
  clusters: any;
}

export function ForwardReturns({ clusters }: ForwardReturnsProps) {
  // Loading state
  if (!clusters) {
    return (
      <AXLFICard title="Forward Returns Heatmap (SP500)" icon="📊" className="col-span-full">
        <div className="text-center py-6">
          <div className="animate-pulse text-text-muted text-sm">Loading forward returns...</div>
        </div>
      </AXLFICard>
    );
  }

  // Parse v2 schema - try multiple formats
  let data: any[] = [];
  if (Array.isArray(clusters)) {
    data = clusters;
  } else if (Array.isArray(clusters.data)) {
    data = clusters.data;
  } else if (Array.isArray(clusters.rows)) {
    data = clusters.rows;
  } else if (clusters.sp500 && Array.isArray(clusters.sp500)) {
    data = clusters.sp500;
  }

  // No data state
  if (data.length === 0) {
    return (
      <AXLFICard title="Forward Returns Heatmap (SP500)" icon="📊" className="col-span-full">
        <div className="text-center py-6 text-text-muted text-xs">
          No forward returns data available
        </div>
      </AXLFICard>
    );
  }

  const TF_IDX: Record<string, number> = { '1d': 0, '2d': 1, '5d': 2, '10d': 3, '20d': 4 };

  // Helper to get return value (decimal, e.g. 0.05 = +5%) across v1 and v2/scan schemas
  const getRet = (item: any, tf: string): number => {
    if (Array.isArray(item.expected) && TF_IDX[tf] !== undefined && typeof item.expected[TF_IDX[tf]] === 'number') {
      return item.expected[TF_IDX[tf]] / 100.0;
    }
    return item[`${tf}_forward_return`] ?? item[`forward_${tf}`] ?? item[`ret_${tf}`] ?? 0;
  };

  // Sort by 20d forward return
  const sorted = [...data].sort((a: any, b: any) => getRet(b, '20d') - getRet(a, '20d'));
  const top20 = sorted.slice(0, 20);

  return (
    <AXLFICard title="Forward Returns Heatmap (SP500)" icon="📊" className="col-span-full">
      <div className="overflow-x-auto">
        <table className="w-full text-xs">
          <thead>
            <tr className="text-text-muted">
              <th className="text-left py-1 px-2">Ticker</th>
              <th className="text-right py-1 px-2">Price</th>
              <th className="text-right py-1 px-2">1D</th>
              <th className="text-right py-1 px-2">2D</th>
              <th className="text-right py-1 px-2">5D</th>
              <th className="text-right py-1 px-2">10D</th>
              <th className="text-right py-1 px-2">20D</th>
            </tr>
          </thead>
          <tbody>
            {top20.map((item: any, i: number) => (
              <tr key={i} className="border-t border-border-subtle hover:bg-bg-hover transition-colors">
                <td className="py-1.5 px-2 font-bold text-text-primary">
                  {item.ticker || item.symbol}
                </td>
                <td className="py-1.5 px-2 text-right text-text-secondary">
                  ${(item.close ?? item.price ?? 0).toFixed(2)}
                </td>
                {['1d', '2d', '5d', '10d', '20d'].map(tf => {
                  const val = getRet(item, tf);
                  return (
                    <td key={tf} className="py-1.5 px-2 text-right font-mono font-semibold" style={{ color: retColor(val) }}>
                      {pct(val)}
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="text-xs text-text-muted mt-2 text-right">
        Showing top 20 of {data.length} tickers by 20D forward return
      </div>
    </AXLFICard>
  );
}
