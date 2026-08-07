import { Bar, BarChart, Cell, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';

import { ChartTooltip } from '@/components/charts/ChartTooltip';
import { assetTypeMeta, CHART_TOKENS } from '@/lib/constants';
import { formatNumber } from '@/lib/utils';

export interface AssetTypeBarChartProps {
  data: Record<string, number>;
  height?: number;
}

/**
 * Monitored assets by type — a ranked, labelled-category comparison, so a
 * horizontal bar (dataviz "ranked categories" spec) rather than a donut: it is
 * meant to be *read* off the axis, not eyeballed as a proportion. Each bar
 * keeps its asset type's identity colour so it matches the icon used
 * everywhere else in the app.
 */
export function AssetTypeBarChart({ data, height = 220 }: AssetTypeBarChartProps): JSX.Element {
  const rows = Object.entries(data)
    .map(([type, value]) => ({ type, label: assetTypeMeta(type).label, value, color: assetTypeMeta(type).hex }))
    .sort((a, b) => b.value - a.value);

  return (
    <div style={{ height }} className="w-full">
      <ResponsiveContainer width="100%" height="100%">
        <BarChart
          data={rows}
          layout="vertical"
          margin={{ top: 4, right: 16, bottom: 0, left: 0 }}
          barCategoryGap="22%"
        >
          <XAxis
            type="number"
            allowDecimals={false}
            tick={{ fill: CHART_TOKENS.text, fontSize: 11 }}
            axisLine={false}
            tickLine={false}
          />
          <YAxis
            type="category"
            dataKey="label"
            width={84}
            tick={{ fill: CHART_TOKENS.text, fontSize: 11 }}
            axisLine={false}
            tickLine={false}
          />
          <Tooltip
            cursor={{ fill: CHART_TOKENS.grid, opacity: 0.4 }}
            content={<ChartTooltip valueFormatter={(v) => formatNumber(v)} />}
          />
          <Bar dataKey="value" name="Assets" radius={[0, 4, 4, 0]} isAnimationActive={false}>
            {rows.map((row) => (
              <Cell key={row.type} fill={row.color} />
            ))}
          </Bar>
        </BarChart>
      </ResponsiveContainer>
    </div>
  );
}

export default AssetTypeBarChart;
