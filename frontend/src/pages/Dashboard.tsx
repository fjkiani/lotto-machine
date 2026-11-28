import { WidgetGrid } from '../components/layout/WidgetGrid';
import { ChartContainer } from '../components/charts/ChartContainer';

export function Dashboard() {
  return (
    <>
      <div className="mb-6">
        <ChartContainer />
      </div>
      <WidgetGrid />
    </>
  );
}
