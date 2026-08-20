/**
 * TanStack Query v5 hooks. Every server read/write in the app goes through one
 * of these — components never call `@/lib/api` directly.
 */

import {
  useMutation,
  useQuery,
  useQueryClient,
  type UseMutationResult,
  type UseQueryResult,
} from '@tanstack/react-query';
import { api, type ApiError } from '@/lib/api';
import type {
  AnalyzeChangeRequest,
  AssetDetail,
  AssetFacets,
  AssetPage,
  AssetQuery,
  AuditEntry,
  AuditQuery,
  ChangeReport,
  ChangeSummary,
  ChatRequest,
  ChatResponse,
  ChatSession,
  DashboardSummary,
  DeploymentRecord,
  DeploymentSimulation,
  ImpactedAsset,
  LineageGraph,
  MigrationPlan,
  NodeNeighbors,
  NotificationRecord,
  Paginated,
  RollbackPlan,
  SchemaDiff,
  SchemaVersion,
  SchemaVersionSummary,
  SchemaMutationResponse,
  UpdateColumnRequest,
  CreateDraftRequest,
  ColumnDefinition,
} from '@/types/api';

/** Stable, hierarchical cache keys so partial invalidation is possible. */
export const queryKeys = {
  dashboard: ['dashboard', 'summary'] as const,
  schemaVersions: ['schema', 'versions'] as const,
  schemaVersion: (version: string) => ['schema', 'version', version] as const,
  schemaDiff: (from: string, to: string) => ['schema', 'diff', from, to] as const,
  lineageGraph: (filters: LineageFilters | undefined) => ['lineage', 'graph', filters ?? {}] as const,
  nodeNeighbors: (nodeId: string) => ['lineage', 'node', nodeId] as const,
  downstream: (nodeId: string, depth: number) => ['lineage', 'downstream', nodeId, depth] as const,
  upstream: (nodeId: string, depth: number) => ['lineage', 'upstream', nodeId, depth] as const,
  impact: (nodeId: string) => ['lineage', 'impact', nodeId] as const,
  changeReports: ['change-report', 'list'] as const,
  changeReport: (reportId: string) => ['change-report', reportId] as const,
  assets: (params: AssetQuery) => ['assets', 'list', params] as const,
  assetFacets: ['assets', 'facets'] as const,
  asset: (assetId: string) => ['assets', assetId] as const,
  chatSession: (sessionId: string) => ['chat', 'session', sessionId] as const,
  deployments: ['deployment', 'list'] as const,
  audit: (params: AuditQuery) => ['audit', params] as const,
  notifications: ['notifications'] as const,
  migration: (reportId: string) => ['migration', reportId] as const,
  rollback: (reportId: string) => ['rollback', reportId] as const,
};

export interface LineageFilters {
  assetTypes?: string[];
  domain?: string;
}

const MINUTE = 60_000;

/* -------------------------------------------------------------------------- */
/* Dashboard                                                                   */
/* -------------------------------------------------------------------------- */

export function useDashboardSummary(): UseQueryResult<DashboardSummary, ApiError> {
  return useQuery<DashboardSummary, ApiError>({
    queryKey: queryKeys.dashboard,
    queryFn: () => api.get<DashboardSummary>('/dashboard/summary'),
    staleTime: 2 * MINUTE,
  });
}

/* -------------------------------------------------------------------------- */
/* Schema                                                                      */
/* -------------------------------------------------------------------------- */

export function useSchemaVersions(): UseQueryResult<SchemaVersionSummary[], ApiError> {
  return useQuery<SchemaVersionSummary[], ApiError>({
    queryKey: queryKeys.schemaVersions,
    queryFn: () => api.get<SchemaVersionSummary[]>('/schema/versions'),
    staleTime: 30 * MINUTE,
  });
}

export function useSchemaVersion(version: string): UseQueryResult<SchemaVersion, ApiError> {
  return useQuery<SchemaVersion, ApiError>({
    queryKey: queryKeys.schemaVersion(version),
    queryFn: () => api.get<SchemaVersion>(`/schema/versions/${encodeURIComponent(version)}`),
    enabled: Boolean(version),
    staleTime: 30 * MINUTE,
  });
}

export function useSchemaDiff(
  from: string,
  to: string,
  enabled = true,
): UseQueryResult<SchemaDiff, ApiError> {
  return useQuery<SchemaDiff, ApiError>({
    queryKey: queryKeys.schemaDiff(from, to),
    queryFn: () => api.get<SchemaDiff>('/schema/diff', { from, to }),
    enabled: enabled && Boolean(from) && Boolean(to) && from !== to,
    staleTime: 10 * MINUTE,
  });
}

/* -------------------------------------------------------------------------- */
/* Lineage                                                                     */
/* -------------------------------------------------------------------------- */

export function useLineageGraph(
  filters?: LineageFilters,
): UseQueryResult<LineageGraph, ApiError> {
  return useQuery<LineageGraph, ApiError>({
    queryKey: queryKeys.lineageGraph(filters),
    queryFn: () =>
      api.get<LineageGraph>('/lineage/graph', {
        asset_types: filters?.assetTypes?.length ? filters.assetTypes : undefined,
        domain: filters?.domain,
      }),
    staleTime: 10 * MINUTE,
  });
}

export function useNodeNeighbors(
  nodeId: string | null,
): UseQueryResult<NodeNeighbors, ApiError> {
  return useQuery<NodeNeighbors, ApiError>({
    queryKey: queryKeys.nodeNeighbors(nodeId ?? '__none__'),
    queryFn: () => api.get<NodeNeighbors>(`/lineage/node/${encodeURIComponent(nodeId as string)}`),
    enabled: Boolean(nodeId),
    staleTime: 10 * MINUTE,
  });
}

export function useDownstream(
  nodeId: string | null,
  depth = 5,
): UseQueryResult<LineageGraph, ApiError> {
  return useQuery<LineageGraph, ApiError>({
    queryKey: queryKeys.downstream(nodeId ?? '__none__', depth),
    queryFn: () =>
      api.get<LineageGraph>(`/lineage/downstream/${encodeURIComponent(nodeId as string)}`, {
        depth,
      }),
    enabled: Boolean(nodeId),
    staleTime: 10 * MINUTE,
  });
}

export function useUpstream(
  nodeId: string | null,
  depth = 5,
): UseQueryResult<LineageGraph, ApiError> {
  return useQuery<LineageGraph, ApiError>({
    queryKey: queryKeys.upstream(nodeId ?? '__none__', depth),
    queryFn: () =>
      api.get<LineageGraph>(`/lineage/upstream/${encodeURIComponent(nodeId as string)}`, {
        depth,
      }),
    enabled: Boolean(nodeId),
    staleTime: 10 * MINUTE,
  });
}

export function useNodeImpact(nodeId: string | null): UseQueryResult<ImpactedAsset[], ApiError> {
  return useQuery<ImpactedAsset[], ApiError>({
    queryKey: queryKeys.impact(nodeId ?? '__none__'),
    queryFn: () =>
      api.get<ImpactedAsset[]>(`/lineage/impact/${encodeURIComponent(nodeId as string)}`),
    enabled: Boolean(nodeId),
    staleTime: 10 * MINUTE,
  });
}

/* -------------------------------------------------------------------------- */
/* Change reports                                                              */
/* -------------------------------------------------------------------------- */

export function useChangeReports(): UseQueryResult<ChangeSummary[], ApiError> {
  return useQuery<ChangeSummary[], ApiError>({
    queryKey: queryKeys.changeReports,
    queryFn: () => api.get<ChangeSummary[]>('/change-report'),
    staleTime: MINUTE,
  });
}

export function useChangeReport(
  reportId: string | null,
): UseQueryResult<ChangeReport, ApiError> {
  return useQuery<ChangeReport, ApiError>({
    queryKey: queryKeys.changeReport(reportId ?? '__none__'),
    queryFn: () =>
      api.get<ChangeReport>(`/change-report/${encodeURIComponent(reportId as string)}`),
    enabled: Boolean(reportId),
    staleTime: 5 * MINUTE,
  });
}

export function useAnalyzeChange(): UseMutationResult<
  ChangeReport,
  ApiError,
  AnalyzeChangeRequest
> {
  const queryClient = useQueryClient();
  return useMutation<ChangeReport, ApiError, AnalyzeChangeRequest>({
    mutationFn: (body) => api.post<ChangeReport>('/change-report/analyze', body),
    onSuccess: (report) => {
      queryClient.setQueryData(queryKeys.changeReport(report.report_id), report);
      void queryClient.invalidateQueries({ queryKey: queryKeys.changeReports });
      void queryClient.invalidateQueries({ queryKey: queryKeys.dashboard });
    },
  });
}

/* -------------------------------------------------------------------------- */
/* Migration & rollback                                                        */
/* -------------------------------------------------------------------------- */

export function useMigrationPlan(
  reportId: string | null,
): UseQueryResult<MigrationPlan, ApiError> {
  return useQuery<MigrationPlan, ApiError>({
    queryKey: queryKeys.migration(reportId ?? '__none__'),
    queryFn: () => api.get<MigrationPlan>(`/migration/${encodeURIComponent(reportId as string)}`),
    enabled: Boolean(reportId),
    staleTime: 5 * MINUTE,
  });
}

export function useRollbackPlan(
  reportId: string | null,
): UseQueryResult<RollbackPlan, ApiError> {
  return useQuery<RollbackPlan, ApiError>({
    queryKey: queryKeys.rollback(reportId ?? '__none__'),
    queryFn: () => api.get<RollbackPlan>(`/rollback/${encodeURIComponent(reportId as string)}`),
    enabled: Boolean(reportId),
    staleTime: 5 * MINUTE,
  });
}

/* -------------------------------------------------------------------------- */
/* Assets                                                                      */
/* -------------------------------------------------------------------------- */

export function useAssets(params: AssetQuery): UseQueryResult<AssetPage, ApiError> {
  return useQuery<AssetPage, ApiError>({
    queryKey: queryKeys.assets(params),
    queryFn: () => api.get<AssetPage>('/assets', { ...params }),
    // Keep the previous page visible while the next one loads — no skeleton flash.
    placeholderData: (previous) => previous,
    staleTime: 5 * MINUTE,
  });
}

export function useAssetFacets(): UseQueryResult<AssetFacets, ApiError> {
  return useQuery<AssetFacets, ApiError>({
    queryKey: queryKeys.assetFacets,
    queryFn: () => api.get<AssetFacets>('/assets/facets'),
    staleTime: 30 * MINUTE,
  });
}

export function useAsset(assetId: string | null): UseQueryResult<AssetDetail, ApiError> {
  return useQuery<AssetDetail, ApiError>({
    queryKey: queryKeys.asset(assetId ?? '__none__'),
    queryFn: () => api.get<AssetDetail>(`/assets/${encodeURIComponent(assetId as string)}`),
    enabled: Boolean(assetId),
    staleTime: 10 * MINUTE,
  });
}

/* -------------------------------------------------------------------------- */
/* Chat                                                                        */
/* -------------------------------------------------------------------------- */

export function useSendChat(): UseMutationResult<ChatResponse, ApiError, ChatRequest> {
  const queryClient = useQueryClient();
  return useMutation<ChatResponse, ApiError, ChatRequest>({
    mutationFn: (body) => api.post<ChatResponse>('/chat', body),
    onSuccess: (response) => {
      void queryClient.invalidateQueries({
        queryKey: queryKeys.chatSession(response.session_id),
      });
    },
  });
}

export function useChatSession(
  sessionId: string | null,
): UseQueryResult<ChatSession, ApiError> {
  return useQuery<ChatSession, ApiError>({
    queryKey: queryKeys.chatSession(sessionId ?? '__none__'),
    queryFn: () =>
      api.get<ChatSession>(`/chat/sessions/${encodeURIComponent(sessionId as string)}`),
    enabled: Boolean(sessionId),
  });
}

/* -------------------------------------------------------------------------- */
/* Deployment                                                                  */
/* -------------------------------------------------------------------------- */

export function useSimulateDeployment(): UseMutationResult<
  DeploymentSimulation,
  ApiError,
  { report_id: string }
> {
  const queryClient = useQueryClient();
  return useMutation<DeploymentSimulation, ApiError, { report_id: string }>({
    mutationFn: (body) => api.post<DeploymentSimulation>('/deployment/simulate', body),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: queryKeys.deployments });
    },
  });
}

export function useDeployments(): UseQueryResult<DeploymentRecord[], ApiError> {
  return useQuery<DeploymentRecord[], ApiError>({
    queryKey: queryKeys.deployments,
    queryFn: () => api.get<DeploymentRecord[]>('/deployment'),
    staleTime: MINUTE,
  });
}

export function useApproveDeployment(): UseMutationResult<
  DeploymentRecord,
  ApiError,
  { deploymentId: string; comment?: string }
> {
  const queryClient = useQueryClient();
  return useMutation<DeploymentRecord, ApiError, { deploymentId: string; comment?: string }>({
    mutationFn: ({ deploymentId, comment }) =>
      api.post<DeploymentRecord>(
        `/deployment/${encodeURIComponent(deploymentId)}/approve`,
        { comment },
      ),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: queryKeys.deployments });
      void queryClient.invalidateQueries({ queryKey: queryKeys.dashboard });
    },
  });
}

export function useRejectDeployment(): UseMutationResult<
  DeploymentRecord,
  ApiError,
  { deploymentId: string; reason: string }
> {
  const queryClient = useQueryClient();
  return useMutation<DeploymentRecord, ApiError, { deploymentId: string; reason: string }>({
    mutationFn: ({ deploymentId, reason }) =>
      api.post<DeploymentRecord>(
        `/deployment/${encodeURIComponent(deploymentId)}/reject`,
        { reason },
      ),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: queryKeys.deployments });
      void queryClient.invalidateQueries({ queryKey: queryKeys.dashboard });
    },
  });
}

/* -------------------------------------------------------------------------- */
/* Audit & notifications                                                       */
/* -------------------------------------------------------------------------- */

export function useAuditLog(
  params: AuditQuery = {},
): UseQueryResult<Paginated<AuditEntry>, ApiError> {
  return useQuery<Paginated<AuditEntry>, ApiError>({
    queryKey: queryKeys.audit(params),
    queryFn: () => api.get<Paginated<AuditEntry>>('/audit', { ...params }),
    placeholderData: (previous) => previous,
    staleTime: MINUTE,
  });
}

export function useNotifications(): UseQueryResult<NotificationRecord[], ApiError> {
  return useQuery<NotificationRecord[], ApiError>({
    queryKey: queryKeys.notifications,
    queryFn: () => api.get<NotificationRecord[]>('/notifications'),
    staleTime: MINUTE,
  });
}


/* -------------------------------------------------------------------------- */
/* Draft schema editing                                                        */
/* -------------------------------------------------------------------------- */

/**
 * Column edits target a draft version; published versions are immutable.
 *
 * None of these hooks invalidate caches themselves. The server announces every
 * applied mutation over the event stream, and `useEventStream` invalidates on
 * receipt -- so the refresh happens once, for every open tab, rather than only
 * in the one that issued the request.
 */

const encode = encodeURIComponent;

function columnPath(version: string, table: string, column?: string): string {
  const base = `/schema/versions/${encode(version)}/tables/${encode(table)}/columns`;
  return column ? `${base}/${encode(column)}` : base;
}

export function useCreateDraft() {
  return useMutation<SchemaVersion, ApiError, CreateDraftRequest>({
    mutationFn: (body) => api.post<SchemaVersion>('/schema/versions', body),
  });
}

export interface AddColumnVars {
  version: string;
  table: string;
  column: ColumnDefinition;
  baseline?: string;
  dryRun?: boolean;
}

export function useAddColumn() {
  return useMutation<SchemaMutationResponse, ApiError, AddColumnVars>({
    mutationFn: ({ version, table, column, baseline, dryRun }) =>
      api.post<SchemaMutationResponse>(
        `${columnPath(version, table)}?${new URLSearchParams({
          ...(baseline ? { baseline } : {}),
          ...(dryRun ? { dry_run: 'true' } : {}),
        }).toString()}`,
        { column },
      ),
  });
}

export interface UpdateColumnVars {
  version: string;
  table: string;
  column: string;
  changes: UpdateColumnRequest;
  baseline?: string;
  dryRun?: boolean;
}

export function useUpdateColumn() {
  return useMutation<SchemaMutationResponse, ApiError, UpdateColumnVars>({
    mutationFn: ({ version, table, column, changes, baseline, dryRun }) =>
      api.patch<SchemaMutationResponse>(columnPath(version, table, column), changes, {
        baseline,
        dry_run: dryRun ? 'true' : undefined,
      }),
  });
}

export interface DropColumnVars {
  version: string;
  table: string;
  column: string;
  baseline?: string;
  dryRun?: boolean;
}

export function useDropColumn() {
  return useMutation<SchemaMutationResponse, ApiError, DropColumnVars>({
    mutationFn: ({ version, table, column, baseline, dryRun }) =>
      api.del<SchemaMutationResponse>(columnPath(version, table, column), {
        baseline,
        dry_run: dryRun ? 'true' : undefined,
      }),
  });
}

/**
 * Delete a draft. Published versions cannot be deleted -- the server rejects
 * them -- so this can only ever throw away working state.
 */
export function useDiscardDraft() {
  return useMutation<void, ApiError, string>({
    mutationFn: (version) => api.del<void>(`/schema/versions/${encode(version)}`),
  });
}
