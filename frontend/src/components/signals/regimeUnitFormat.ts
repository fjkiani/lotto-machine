/** Round-3 `*_pct` fields are already in percentage points (e.g. 1.006 → +1.01%). */
export function formatPctPoints(val: number): string {
  if (!Number.isFinite(val)) return '—';
  const sign = val >= 0 ? '+' : '';
  return `${sign}${val.toFixed(2)}%`;
}

/** `compute_point_in_time_features` ret1/ret5 are decimal returns (e.g. -0.015 → -1.50%). */
export function formatReturnDecimal(val: number): string {
  if (!Number.isFinite(val)) return '—';
  const pct = val * 100;
  const sign = pct >= 0 ? '+' : '';
  return `${sign}${pct.toFixed(2)}%`;
}

/** Triple-kill sizing `recommended_size` is a fraction of base (0.5 → 0.50× base). */
export function formatSizeFraction(val: number): string {
  if (!Number.isFinite(val)) return '—';
  return `${val.toFixed(2)}× base`;
}

/** Round-4/6 portfolio slot cap as percent of book (0.333333 → 33.3%). */
export function formatSlotCapPercent(fraction: number): string {
  if (!Number.isFinite(fraction)) return '—';
  return `${(fraction * 100).toFixed(1)}%`;
}

/** C059 frozen macro floors are decimal returns (e.g. -0.02 → −2.0% display threshold). */
export function formatC059FloorDecimal(floor: number): string {
  return formatReturnDecimal(floor);
}