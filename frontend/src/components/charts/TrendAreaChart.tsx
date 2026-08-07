import { useId } from 'react';
import {
  Area,
  AreaChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';

import { ChartTooltip, shortDate } from '@/components/charts/ChartTooltip';
import { CHART_TOKENS } from '@/lib/constants';
import { formatCompact } from '@/lib/utils';

export interface TrendPointDatum {
  date: string;
  value: number;
}

export interface TrendAreaChartProps {
  data: TrendPointDatum[];
  /** Line + fill colour; defaults to the brand primary chart slot. */
  color?: string;
  valueFormatter?: (value: number) => string;
  /** Fixed chart height in px — the width always fills its container. */
  height?: number;
}

/**
 * A single continuous series over time — trust score, risk score, revenue.
 * The fill is a soft gradient of the same hue as the stroke so the shape reads
 * even before the tooltip appears (dataviz "trend" mark spec).
 */
export function TrendAreaChart({
  data,
  color = CHART_TOKENS.primary,
  valueFormatter = formatCompact,
  height = 220,
}: TrendAreaChartProps): JSX.Element {
  const gradientId = useId();

  return (
    <div style={{ height }} className="w-full">
      <ResponsiveContainer width="100%" height="100%">
        <AreaChart data={data} margin={{ top: 6, right: 8, bottom: 0, left: 0 }}>
          <defs>
            <linearGradient id={gradientId} x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor={color} stopOpacity={0.32} />
              <stop offset="100%" stopColor={color} stopOpacity={0.02} />
            </linearGradient>
          </defs>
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
            width={42}
            tick={{ fill: CHART_TOKENS.text, fontSize: 11 }}
            axisLine={false}
            tickLine={false}
            tickFormatter={(value: number) => valueFormatter(value)}
          />
          <Tooltip
            cursor={{ stroke: CHART_TOKENS.axis, strokeDasharray: '3 3' }}
            content={
              <ChartTooltip labelFormatter={shortDate} valueFormatter={valueFormatter} />
            }
          />
          <Area
            type="monotone"
            dataKey="value"
            name="Value"
            stroke={color}
            strokeWidth={2}
            fill={`url(#${gradientId})`}
            activeDot={{ r: 4 }}
            isAnimationActive={false}
          />
        </AreaChart>
      </ResponsiveContainer>
    </div>
  );
}

export default TrendAreaChart;
