import { Link } from 'react-router-dom';
import {
  AlertTriangle,
  Boxes,
  FileWarning,
  GitCompareArrows,
  Inbox,
  ServerCrash,
} from 'lucide-react';

import { AssetTypeBarChart } from '@/components/charts/AssetTypeBarChart';
import { DeploymentBarChart } from '@/components/charts/DeploymentBarChart';
import { RiskDonutChart } from '@/components/charts/RiskDonutChart';
import { TrendAreaChart } from '@/components/charts/TrendAreaChart';
import { ErrorState } from '@/components/shared/ErrorState';
import { PageHeader } from '@/components/shared/PageHeader';
import { RiskBadge } from '@/components/shared/RiskBadge';
import { ScoreGauge } from '@/components/shared/ScoreGauge';
import { StatTile } from '@/components/shared/StatTile';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { EmptyState } from '@/components/ui/empty-state';
import { Skeleton } from '@/components/ui/skeleton';
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table';
import { useDashboardSummary } from '@/hooks/queries';
import { formatDate, formatNumber } from '@/lib/utils';
import type { RiskLevel } from '@/types/api';

const EMPTY_RISK_DISTRIBUTION: Record<RiskLevel, number> = {
  low: 0,
  medium: 0,
  high: 0,
  critical: 0,
};

function DashboardSkeleton(): JSX.Element {
  return (
    <div className="flex flex-col gap-4" aria-busy="true" aria-label="Loading dashboard">
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
        {Array.from({ length: 4 }, (_, index) => (
          <Card key={index} className="p-4">
            <Skeleton className="h-3 w-24" />
            <Skeleton className="mt-3 h-7 w-16" />
            <Skeleton className="mt-2 h-3 w-32" />
          </Card>
        ))}
      </div>

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
        <Card className="flex items-center justify-center gap-6 p-6 lg:col-span-1">
          <Skeleton className="size-32 shrink-0 rounded-full" />
          <Skeleton className="size-32 shrink-0 rounded-full" />
        </Card>
        <Card className="p-4 lg:col-span-2">
          <Skeleton className="h-4 w-40" />
          <Skeleton className="mt-4 h-52 w-full" />
        </Card>
      </div>

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <Card className="p-4">
          <Skeleton className="h-4 w-36" />
          <Skeleton className="mt-4 h-52 w-full" />
        </Card>
        <Card className="p-4">
          <Skeleton className="h-4 w-36" />
          <Skeleton className="mt-4 h-52 w-full" />
        </Card>
      </div>

      <Card className="p-4">
        <Skeleton className="h-4 w-40" />
        <Skeleton className="mt-4 h-64 w-full" />
      </Card>
    </div>
  );
}

export default function DashboardPage(): JSX.Element {
  const { data, isPending, isError, error, refetch, isRefetching } = useDashboardSummary();

  if (isPending) {
    return (
      <div className="flex flex-col gap-4">
        <PageHeader
          title="Dashboard"
          description="Platform trust, deployment confidence and the changes moving through the estate right now."
        />
        <DashboardSkeleton />
      </div>
    );
  }

  if (isError) {
    return (
      <div className="flex flex-col gap-4">
        <PageHeader title="Dashboard" />
        <ErrorState error={error} onRetry={() => void refetch()} />
      </div>
    );
  }

  const isEmpty = data.assets_monitored === 0 && data.recent_changes.length === 0;

  return (
    <div className="flex flex-col gap-4">
      <PageHeader
        title="Dashboard"
        description="Platform trust, deployment confidence and the changes moving through the estate right now."
      />

      {isEmpty ? (
        <EmptyState
          icon={ServerCrash}
          title="No catalog data yet"
          description="Seed the metadata catalog and run an analysis to populate the dashboard."
        />
      ) : (
        <div className={isRefetching ? 'is-refetching flex flex-col gap-4' : 'flex flex-col gap-4'}>
          {/* Headline stats */}
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
            <StatTile
              label="Assets monitored"
              value={formatNumber(data.assets_monitored)}
              icon={Boxes}
              tone="primary"
              hint="Every table, column, dashboard, model, API and pipeline tracked in the lineage graph."
            />
            <StatTile
              label="Changes, last 30 days"
              value={formatNumber(data.changes_last_30_days)}
              icon={GitCompareArrows}
              tone="accent"
              hint="Schema change reports analyzed in the last 30 days."
            />
            <StatTile
              label="Failed deployments"
              value={formatNumber(data.failed_deployments)}
              icon={FileWarning}
              tone={data.failed_deployments > 0 ? 'danger' : 'default'}
              deltaLabel={`${formatNumber(data.successful_deployments)} successful`}
            />
            <StatTile
              label="Open high-risk changes"
              value={formatNumber(data.open_high_risk_changes)}
              icon={AlertTriangle}
              tone={data.open_high_risk_changes > 0 ? 'warning' : 'default'}
              hint="High or critical risk change reports awaiting a deployment decision."
            />
          </div>

          {/* Scores + trust trend */}
          <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
            <Card className="flex flex-wrap items-center justify-center gap-8 p-6 lg:col-span-1">
              <ScoreGauge
                value={data.trust_score}
                label="Trust score"
                scale="positive"
                size={132}
                caption={`Across ${formatNumber(data.assets_monitored)} assets`}
              />
              <ScoreGauge
                value={data.deployment_confidence}
                label="Deployment confidence"
                scale="positive"
                size={132}
              />
            </Card>

            <Card className="lg:col-span-2">
              <CardHeader>
                <CardTitle>Trust score, last 30 days</CardTitle>
                <CardDescription>Composite score across catalog coverage, breaking changes and deployment history.</CardDescription>
              </CardHeader>
              <CardContent>
                <TrendAreaChart data={data.trends.trust_score} valueFormatter={(v) => formatNumber(v, 1)} />
              </CardContent>
            </Card>
          </div>

          {/* Deployments + risk distribution */}
          <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
            <Card>
              <CardHeader>
                <CardTitle>Deployment outcomes</CardTitle>
                <CardDescription>Successful vs. failed deployments per day.</CardDescription>
              </CardHeader>
              <CardContent>
                <DeploymentBarChart data={data.trends.deployments} />
              </CardContent>
            </Card>

            <Card>
              <CardHeader>
                <CardTitle>Open changes by risk</CardTitle>
                <CardDescription>Distribution of active change reports across the risk scale.</CardDescription>
              </CardHeader>
              <CardContent>
                <RiskDonutChart data={data.risk_distribution ?? EMPTY_RISK_DISTRIBUTION} />
              </CardContent>
            </Card>
          </div>

          {/* Asset mix */}
          <Card>
            <CardHeader>
              <CardTitle>Monitored assets by type</CardTitle>
              <CardDescription>Everything currently tracked in the lineage graph.</CardDescription>
            </CardHeader>
            <CardContent>
              <AssetTypeBarChart data={data.assets_by_type} height={Math.max(180, Object.keys(data.assets_by_type).length * 34)} />
            </CardContent>
          </Card>

          {/* Recent changes */}
          <Card>
            <CardHeader>
              <CardTitle>Recent change reports</CardTitle>
              <CardDescription>Latest schema analyses, most recent first.</CardDescription>
            </CardHeader>
            <CardContent>
              {data.recent_changes.length === 0 ? (
                <EmptyState
                  icon={Inbox}
                  title="No change reports yet"
                  description="Run a schema analysis from the Schema Diff page to see it appear here."
                />
              ) : (
                <Table caption="Recent change reports">
                  <TableHeader>
                    <TableRow>
                      <TableHead>Title</TableHead>
                      <TableHead>Versions</TableHead>
                      <TableHead>Risk</TableHead>
                      <TableHead className="text-right">Breaking</TableHead>
                      <TableHead className="text-right">Impacted</TableHead>
                      <TableHead>Status</TableHead>
                      <TableHead>Author</TableHead>
                      <TableHead className="text-right">Created</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {data.recent_changes.map((change) => (
                      <TableRow key={change.report_id} interactive>
                        <TableCell className="max-w-[16rem]">
                          <Link
                            to={`/change-report/${change.report_id}`}
                            className="font-medium text-foreground underline-offset-2 hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                          >
                            <span className="block truncate">{change.title}</span>
                          </Link>
                        </TableCell>
                        <TableCell className="whitespace-nowrap text-muted-foreground">
                          {change.from_version} &rarr; {change.to_version}
                        </TableCell>
                        <TableCell>
                          <RiskBadge level={change.risk_level} score={change.risk_score} size="sm" />
                        </TableCell>
                        <TableCell className="tabular text-right">{formatNumber(change.breaking_changes)}</TableCell>
                        <TableCell className="tabular text-right">{formatNumber(change.impacted_assets)}</TableCell>
                        <TableCell className="whitespace-nowrap capitalize text-muted-foreground">
                          {change.status}
                        </TableCell>
                        <TableCell className="whitespace-nowrap text-muted-foreground">
                          {change.author ?? '—'}
                        </TableCell>
                        <TableCell className="whitespace-nowrap text-right text-muted-foreground">
                          {formatDate(change.created_at)}
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              )}
            </CardContent>
          </Card>
        </div>
      )}
    </div>
  );
}
