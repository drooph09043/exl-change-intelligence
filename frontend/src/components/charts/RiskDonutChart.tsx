import { Cell, Pie, PieChart, ResponsiveContainer, Tooltip } from 'recharts';

import { ChartLegend, ChartTooltip } from '@/components/charts/ChartTooltip';
import { RISK_COLORS, RISK_LABELS, RISK_LEVELS } from '@/lib/constants';
import { formatNumber } from '@/lib/utils';
import type { RiskLevel } from '@/types/api';

export interface RiskDonutChartProps {
  data: Record<RiskLevel, number>;
  height?: number;
}

/**
 * Distribution of open changes across the fixed risk scale. This is the one
 * place a donut is appropriate (dataviz "part-to-whole, few categories,
 * fixed meaning" case) — the risk palette is status, not categorical, so the
 * slice order is always low → critical, never sorted by value.
 */
export function RiskDonutChart({ data, height = 220 }: RiskDonutChartProps): JSX.Element {
  const rows = RISK_LEVELS.map((level) => ({
    level,
    label: RISK_LABELS[level],
    value: data[level] ?? 0,
    color: RISK_COLORS[level].hex,
  }));
  const total = rows.reduce((sum, row) => sum + row.value, 0);

  return (
    <div className="w-full">
      <div className="relative" style={{ height }}>
        <ResponsiveContainer width="100%" height="100%">
          <PieChart>
            <Pie
              data={rows}
              dataKey="value"
              nameKey="label"
              innerRadius="62%"
              outerRadius="92%"
              paddingAngle={total > 0 ? 2 : 0}
              startAngle={90}
              endAngle={-270}
              stroke="none"
              isAnimationActive={false}
            >
              {rows.map((row) => (
                <Cell key={row.level} fill={row.color} />
              ))}
            </Pie>
            <Tooltip
              content={<ChartTooltip valueFormatter={(v) => formatNumber(v)} />}
            />
          </PieChart>
        </ResponsiveContainer>

        <div className="pointer-events-none absolute inset-0 flex flex-col items-center justify-center">
          <span className="text-2xl font-semibold leading-none tracking-tight text-foreground">
            {formatNumber(total)}
          </span>
          <span className="mt-1 text-2xs font-medium uppercase tracking-wider text-subtle">
            {total === 1 ? 'Open change' : 'Open changes'}
          </span>
        </div>
      </div>

      <ChartLegend
        className="mt-2 justify-center"
        items={rows.map((row) => ({
          label: row.label,
          color: row.color,
          value: formatNumber(row.value),
        }))}
      />
    </div>
  );
}

export default RiskDonutChart;
