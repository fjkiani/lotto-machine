import { WidgetGrid } from '../components/layout/WidgetGrid';
import { ChartContainer } from '../components/charts/ChartContainer';
import { HighVixRegimeStrip } from '../components/signals/HighVixRegimeStrip';

export function Dashboard() {
  return (
    <>
      <div className="mb-6">
        <ChartContainer />
      </div>
      <div className="grid grid-cols-12 gap-6 mb-6">
        <HighVixRegimeStrip />
      </div>
      <WidgetGrid />
    </>
  );
}
