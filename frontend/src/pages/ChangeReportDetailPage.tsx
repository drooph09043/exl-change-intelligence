/**
 * The centrepiece report view. Everything the deterministic engines and the
 * agent pipeline produced for one schema change, one tab per concern so a
 * 94.7-critical / 36-asset / 15-approver report stays navigable instead of
 * turning into a single mile-long scroll.
 */

import { useState } from 'react';
import { useParams } from 'react-router-dom';
import {
  AlertTriangle,
  Clock3,
  FileDiff,
  GitBranch,
  LayoutGrid,
  ListTree,
  PlayCircle,
  Route,
  RotateCcw,
  Target,
} from 'lucide-react';

import { AgentTraceTimeline } from '@/components/report/AgentTraceTimeline';
import { AIExplanationPanel } from '@/components/report/AIExplanationPanel';
import { DeploymentGateCard } from '@/components/report/DeploymentGateCard';
import { ImpactedAssetsView } from '@/components/report/ImpactedAssetsView';
import { MigrationPlanView } from '@/components/report/MigrationPlanView';
import { RiskFactorBars } from '@/components/report/RiskFactorBars';
import { RollbackPlanView } from '@/components/report/RollbackPlanView';
import { SchemaChangesTable } from '@/components/schema/SchemaChangesTable';
import { ErrorState } from '@/components/shared/ErrorState';
import { LoadingState } from '@/components/shared/LoadingState';
import { PageHeader } from '@/components/shared/PageHeader';
import { RiskBadge } from '@/components/shared/RiskBadge';
import { ScoreGauge } from '@/components/shared/ScoreGauge';
import { StatTile } from '@/components/shared/StatTile';
import { Badge } from '@/components/ui/badge';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { EmptyState } from '@/components/ui/empty-state';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs';
import { useChangeReport, useSimulateDeployment } from '@/hooks/queries';
import { DECISION_META } from '@/lib/constants';
import { formatDateTime, formatNumber, titleCase } from '@/lib/utils';

const STATUS_DOT: Record<string, string> = {
  success: 'bg-risk-low',
  completed: 'bg-risk-low',
  failed: 'bg-risk-critical',
  error: 'bg-risk-critical',
  running: 'bg-primary',
  pending: 'bg-subtle',
  skipped: 'bg-subtle',
};

export default function ChangeReportDetailPage(): JSX.Element {
  const { id } = useParams<{ id: string }>();
  const reportId = id ?? null;
  const { data: report, isPending, isError, error, refetch } = useChangeReport(reportId);
  const simulateDeployment = useSimulateDeployment();
  const [simulationOpen, setSimulationOpen] = useState(false);

  const handleSimulate = () => {
    if (!reportId) return;
    setSimulationOpen(true);
    simulateDeployment.mutate({ report_id: reportId });
  };

  if (!reportId) {
    return (
      <EmptyState
        icon={AlertTriangle}
        title="No report selected"
        description="Choose a change report from the list to see its full analysis."
      />
    );
  }

  if (isPending) {
    return (
      <div className="flex flex-col gap-4">
        <PageHeader title="Loading report…" breadcrumbs={[{ label: 'Change reports', to: '/change-report' }]} />
        <LoadingState rows={8} />
      </div>
    );
  }

  if (isError) {
    return (
      <div className="flex flex-col gap-4">
        <PageHeader title="Change report" breadcrumbs={[{ label: 'Change reports', to: '/change-report' }]} />
        <ErrorState error={error} onRetry={() => void refetch()} />
      </div>
    );
  }

  if (!report) {
    return (
      <EmptyState
        icon={AlertTriangle}
        title="Report not found"
        description="This change report may have been removed."
      />
    );
  }

  const breakingCount = report.diff.changes.filter((c) => c.severity === 'breaking').length;
  const gateMeta = report.gate ? DECISION_META[report.gate.decision] : null;

  return (
    <div className="flex flex-col gap-4">
      <PageHeader
        title={report.title}
        description={`Schema change from ${report.from_version} to ${report.to_version}, generated ${formatDateTime(report.generated_at)}.`}
        breadcrumbs={[
          { label: 'Change reports', to: '/change-report' },
          { label: report.title },
        ]}
        actions={
          gateMeta ? (
            <Badge className={`${gateMeta.bg} ${gateMeta.text} ${gateMeta.border}`}>
              {gateMeta.label}
            </Badge>
          ) : null
        }
      />

      {/* Headline numbers — the shape of the whole report before any tab is opened. */}
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-5">
        <StatTile
          label="Risk score"
          value={formatNumber(report.risk.score, 1)}
          icon={AlertTriangle}
          tone={report.risk.level === 'critical' || report.risk.level === 'high' ? 'danger' : 'default'}
        />
        <StatTile label="Breaking changes" value={breakingCount} icon={FileDiff} />
        <StatTile label="Impacted assets" value={report.impacted_assets.length} icon={Target} />
        <StatTile
          label="Deployment confidence"
          value={`${formatNumber(report.risk.deployment_confidence, 0)}%`}
          icon={PlayCircle}
        />
        <StatTile
          label="Required approvers"
          value={report.gate?.required_approvers.length ?? 0}
          icon={ListTree}
        />
      </div>

      <Tabs defaultValue="overview">
        <TabsList aria-label="Report sections" className="flex-wrap">
          <TabsTrigger value="overview">
            <LayoutGrid className="size-3.5" aria-hidden="true" />
            Overview
          </TabsTrigger>
          <TabsTrigger value="impacted">
            <Target className="size-3.5" aria-hidden="true" />
            Impacted assets ({formatNumber(report.impacted_assets.length)})
          </TabsTrigger>
          <TabsTrigger value="schema">
            <FileDiff className="size-3.5" aria-hidden="true" />
            Schema changes ({formatNumber(report.diff.changes.length)})
          </TabsTrigger>
          <TabsTrigger value="migration">
            <Route className="size-3.5" aria-hidden="true" />
            Migration plan
          </TabsTrigger>
          <TabsTrigger value="rollback">
            <RotateCcw className="size-3.5" aria-hidden="true" />
            Rollback plan
          </TabsTrigger>
          <TabsTrigger value="trace">
            <GitBranch className="size-3.5" aria-hidden="true" />
            Agent trace ({formatNumber(report.agent_trace.length)})
            {report.route ? (
              <span
                className="ml-2 rounded-full border border-border px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-muted-foreground"
                title={
                  report.route === 'deep'
                    ? 'This change scored above the risk threshold, so the pipeline additionally ran an investigation and a critique.'
                    : 'This change scored below the risk threshold, so the pipeline explained it and stopped.'
                }
              >
                {report.route} route
              </span>
            ) : null}
          </TabsTrigger>
        </TabsList>

        <TabsContent value="overview" className="pt-4">
          <div className="flex flex-col gap-4">
            <div className="grid gap-4 lg:grid-cols-3">
              <Card className="flex flex-col items-center justify-center p-5 lg:col-span-1">
                <ScoreGauge
                  value={report.risk.score}
                  label="Risk score"
                  scale="risk"
                  caption={`${formatNumber(report.risk.confidence * 100, 0)}% confidence`}
                />
                <div className="mt-3">
                  <RiskBadge level={report.risk.level} size="sm" />
                </div>
              </Card>
              <Card className="lg:col-span-2">
                <CardHeader className="pb-2">
                  <CardTitle>Risk factor breakdown</CardTitle>
                </CardHeader>
                <CardContent>
                  <RiskFactorBars factors={report.risk.factors} score={report.risk.score} />
                </CardContent>
              </Card>
            </div>

            {report.risk.rationale.length > 0 ? (
              <Card>
                <CardHeader className="pb-2">
                  <CardTitle>Rationale</CardTitle>
                </CardHeader>
                <CardContent>
                  <ul className="flex flex-col gap-1.5">
                    {report.risk.rationale.map((line) => (
                      <li key={line} className="flex gap-2 text-xs leading-relaxed text-foreground">
                        <span
                          aria-hidden="true"
                          className="mt-1.5 size-1.5 shrink-0 rounded-full bg-primary dark:bg-accent"
                        />
                        {line}
                      </li>
                    ))}
                  </ul>
                </CardContent>
              </Card>
            ) : null}

            <AIExplanationPanel explanation={report.explanation} />

            <DeploymentGateCard
              gate={report.gate}
              onSimulate={handleSimulate}
              isSimulating={simulateDeployment.isPending}
            />
          </div>
        </TabsContent>

        <TabsContent value="impacted" className="pt-4">
          <ImpactedAssetsView assets={report.impacted_assets} />
        </TabsContent>

        <TabsContent value="schema" className="pt-4">
          <Card>
            <CardHeader className="pb-2">
              <CardTitle>
                {report.from_version} → {report.to_version}
              </CardTitle>
            </CardHeader>
            <CardContent>
              <SchemaChangesTable changes={report.diff.changes} />
            </CardContent>
          </Card>
        </TabsContent>

        <TabsContent value="migration" className="pt-4">
          <MigrationPlanView plan={report.migration_plan} />
        </TabsContent>

        <TabsContent value="rollback" className="pt-4">
          <RollbackPlanView plan={report.rollback_plan} />
        </TabsContent>

        <TabsContent value="trace" className="pt-4">
          {report.investigation ? (
            <div className="mb-4 rounded-lg border border-border bg-muted/40 p-3">
              <p className="mb-1 text-2xs font-semibold uppercase tracking-wider text-subtle">
                Investigator findings
              </p>
              <p className="whitespace-pre-line text-sm text-foreground">
                {report.investigation}
              </p>
              <p className="mt-2 text-[11px] text-muted-foreground">
                Narrative only — the investigator cannot change the risk score.
              </p>
            </div>
          ) : null}

          <AgentTraceTimeline entries={report.agent_trace} />
        </TabsContent>
      </Tabs>

      <Dialog open={simulationOpen} onOpenChange={setSimulationOpen}>
        <DialogContent size="lg">
          <DialogHeader>
            <DialogTitle>Deployment simulation</DialogTitle>
            <DialogDescription>
              Step-by-step run of the deployment gate against this report’s current state.
            </DialogDescription>
          </DialogHeader>
          <div className="max-h-[60vh] overflow-y-auto px-5 pb-5">
            {simulateDeployment.isPending ? (
              <LoadingState variant="spinner" label="Running simulation…" />
            ) : simulateDeployment.isError ? (
              <ErrorState error={simulateDeployment.error} onRetry={handleSimulate} />
            ) : simulateDeployment.data ? (
              <div className="flex flex-col gap-4">
                <div className="flex flex-wrap items-center gap-2">
                  <Badge
                    className={`${DECISION_META[simulateDeployment.data.decision].bg} ${DECISION_META[simulateDeployment.data.decision].text} ${DECISION_META[simulateDeployment.data.decision].border}`}
                  >
                    {DECISION_META[simulateDeployment.data.decision].label}
                  </Badge>
                  <span className="tabular text-xs text-muted-foreground">
                    {formatNumber(simulateDeployment.data.confidence, 0)}% confidence
                  </span>
                </div>

                {simulateDeployment.data.blocking_reasons.length > 0 ? (
                  <div>
                    <h4 className="mb-1.5 text-2xs font-semibold uppercase tracking-wider text-subtle">
                      Blocking reasons
                    </h4>
                    <ul className="flex flex-col gap-1">
                      {simulateDeployment.data.blocking_reasons.map((reason) => (
                        <li key={reason} className="text-xs leading-relaxed text-foreground">
                          {reason}
                        </li>
                      ))}
                    </ul>
                  </div>
                ) : null}

                {simulateDeployment.data.required_approvers.length > 0 ? (
                  <div>
                    <h4 className="mb-1.5 text-2xs font-semibold uppercase tracking-wider text-subtle">
                      Required approvers ({simulateDeployment.data.required_approvers.length})
                    </h4>
                    <div className="flex flex-wrap gap-1.5">
                      {simulateDeployment.data.required_approvers.map((approver) => (
                        <Badge key={approver} variant="outline" size="sm" className="font-mono">
                          {approver}
                        </Badge>
                      ))}
                    </div>
                  </div>
                ) : null}

                <div>
                  <h4 className="mb-1.5 text-2xs font-semibold uppercase tracking-wider text-subtle">
                    Simulation log
                  </h4>
                  <ol className="flex flex-col gap-2">
                    {simulateDeployment.data.simulation_log.map((entry, index) => (
                      <li
                        key={`${entry.step}-${index}`}
                        className="flex gap-2.5 rounded-md border border-border bg-surface-muted/60 px-3 py-2"
                      >
                        <span
                          aria-hidden="true"
                          className={`mt-1 size-2 shrink-0 rounded-full ${STATUS_DOT[entry.status.toLowerCase()] ?? 'bg-subtle'}`}
                        />
                        <div className="min-w-0 flex-1">
                          <div className="flex flex-wrap items-center gap-2">
                            <span className="text-xs font-semibold text-foreground">
                              {titleCase(entry.step)}
                            </span>
                            <span className="text-2xs text-subtle">{titleCase(entry.status)}</span>
                            <span className="ml-auto inline-flex items-center gap-1 text-2xs text-muted-foreground">
                              <Clock3 className="size-3" aria-hidden="true" />
                              {formatDateTime(entry.timestamp)}
                            </span>
                          </div>
                          <p className="mt-0.5 text-xs leading-relaxed text-muted-foreground">
                            {entry.message}
                          </p>
                        </div>
                      </li>
                    ))}
                  </ol>
                </div>
              </div>
            ) : (
              <EmptyState icon={PlayCircle} title="Simulation has not run yet" />
            )}
          </div>
        </DialogContent>
      </Dialog>
    </div>
  );
}
