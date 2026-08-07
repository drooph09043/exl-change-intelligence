import {
  Bar,
  BarChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';

import { ChartLegend, ChartTooltip, shortDate } from '@/components/charts/ChartTooltip';
import { CHART_TOKENS } from '@/lib/constants';
import { formatNumber } from '@/lib/utils';

export interface DeploymentTrendDatum {
  date: string;
  success: number;
  failed: number;
}

export interface DeploymentBarChartProps {
  data: DeploymentTrendDatum[];
  height?: number;
}

/**
 * Deployment outcomes per day. Success/failure is a *status* pairing, so it
 * always keeps the good/bad tokens rather than the categorical palette, and
 * ships with a legend — colour is never the only way to tell the bars apart
 * (the stack order and the tooltip both name them too).
 */
export function DeploymentBarChart({ data, height = 220 }: DeploymentBarChartProps): JSX.Element {
  return (
    <div className="w-full">
      <div style={{ height }}>
        <ResponsiveContainer width="100%" height="100%">
          <BarChart data={data} margin={{ top: 6, right: 8, bottom: 0, left: 0 }} barGap={2}>
            <CartesianGrid vertical={false} stroke={CHART_TOKENS.grid} strokeDasharray="3 3" />
            <XAxis
              dataKey="date"
              tickFormatter={shortDate}
              tick={{ fill: CHART_TOKENS.text, fontSize: 11 }}
              axisLine={{ stroke: CHART_TOKENS.grid }}
              tickLine={false}
              minTickGap={28}
            />
            <YAxis
              width={32}
              allowDecimals={false}
              tick={{ fill: CHART_TOKENS.text, fontSize: 11 }}
              axisLine={false}
              tickLine={false}
            />
            <Tooltip
              cursor={{ fill: CHART_TOKENS.grid, opacity: 0.4 }}
              content={
                <ChartTooltip labelFormatter={shortDate} valueFormatter={(v) => formatNumber(v)} />
              }
            />
            <Bar dataKey="success" name="Successful" stackId="deployments" fill={CHART_TOKENS.good} radius={[0, 0, 0, 0]} isAnimationActive={false} />
            <Bar dataKey="failed" name="Failed" stackId="deployments" fill={CHART_TOKENS.bad} radius={[3, 3, 0, 0]} isAnimationActive={false} />
          </BarChart>
        </ResponsiveContainer>
      </div>
      <ChartLegend
        className="mt-2 justify-center"
        items={[
          { label: 'Successful', color: CHART_TOKENS.good },
          { label: 'Failed', color: CHART_TOKENS.bad },
        ]}
      />
    </div>
  );
}

export default DeploymentBarChart;
