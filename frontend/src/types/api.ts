/**
 * API types — the single place HTTP shapes are declared.
 *
 * Mirrors `docs/CONTRACTS.md` §2 and the canonical backend enums in
 * `backend/app/domain/enums.py` / `backend/app/domain/models.py`.
 * Nothing here may drift from those files without a contract change.
 */

/* -------------------------------------------------------------------------- */
/* Union types                                                                 */
/* -------------------------------------------------------------------------- */

export type RiskLevel = 'low' | 'medium' | 'high' | 'critical';

export type AssetType =
  | 'table'
  | 'column'
  | 'dashboard'
  | 'kpi'
  | 'ml_model'
  | 'api'
  | 'pipeline'
  | 'report'
  | 'data_contract';

export type Criticality = 'tier_1' | 'tier_2' | 'tier_3';

export type BreakingSeverity = 'breaking' | 'potentially_breaking' | 'non_breaking';

export type ChangeType =
  | 'table_added'
  | 'table_removed'
  | 'table_renamed'
  | 'column_added'
  | 'column_removed'
  | 'column_renamed'
  | 'type_changed'
  | 'nullability_changed'
  | 'primary_key_changed'
  | 'foreign_key_changed'
  | 'default_changed'
  | 'constraint_changed';

export type DeploymentDecision =
  | 'approved'
  | 'approved_with_conditions'
  | 'requires_approval'
  | 'rejected';

export type DeploymentStatus =
  | 'pending'
  | 'analyzing'
  | 'awaiting_approval'
  | 'approved'
  | 'rejected'
  | 'deployed'
  | 'rolled_back'
  | 'failed';

export type NotificationChannel = 'slack' | 'teams' | 'email';

export type UserRole = 'admin' | 'data_engineer' | 'analyst' | 'viewer';

/* -------------------------------------------------------------------------- */
/* Error envelope — §2 preamble                                                */
/* -------------------------------------------------------------------------- */

export interface ApiErrorBody {
  code: string;
  message: string;
  detail?: unknown;
}

export interface ApiErrorEnvelope {
  error: ApiErrorBody;
}

/* -------------------------------------------------------------------------- */
/* 2.1 Auth                                                                    */
/* -------------------------------------------------------------------------- */

export interface User {
  id: string;
  username: string;
  email: string;
  full_name: string;
  role: UserRole;
  avatar_color: string;
}

export interface LoginRequest {
  username: string;
  password: string;
}

export interface LoginResponse {
  access_token: string;
  token_type: string;
  expires_in: number;
  user: User;
}

/* -------------------------------------------------------------------------- */
/* 2.2 Dashboard                                                               */
/* -------------------------------------------------------------------------- */

export interface TrendPoint {
  date: string;
  value: number;
}

export interface DeploymentTrendPoint {
  date: string;
  success: number;
  failed: number;
}

export interface DashboardTrends {
  trust_score: TrendPoint[];
  risk: TrendPoint[];
  deployments: DeploymentTrendPoint[];
  revenue: TrendPoint[];
  orders: TrendPoint[];
}

export interface ChangeSummary {
  report_id: string;
  title: string;
  from_version: string;
  to_version: string;
  risk_score: number;
  risk_level: RiskLevel;
  breaking_changes: number;
  impacted_assets: number;
  status: string;
  created_at: string;
  author: string | null;
}

export interface DashboardSummary {
  trust_score: number;
  deployment_confidence: number;
  assets_monitored: number;
  assets_by_type: Record<string, number>;
  changes_last_30_days: number;
  failed_deployments: number;
  successful_deployments: number;
  open_high_risk_changes: number;
  risk_distribution: Record<RiskLevel, number>;
  recent_changes: ChangeSummary[];
  trends: DashboardTrends;
}

/* -------------------------------------------------------------------------- */
/* 2.3 Schema                                                                  */
/* -------------------------------------------------------------------------- */

export interface ColumnDefinition {
  name: string;
  data_type: string;
  nullable: boolean;
  primary_key: boolean;
  unique: boolean;
  default: string | null;
  foreign_key: string | null;
  description: string | null;
  pii: boolean;
  tags: string[];
}

export interface TableSchema {
  name: string;
  columns: ColumnDefinition[];
  description: string | null;
  owner: string | null;
  domain: string | null;
  criticality: Criticality;
}

export interface SchemaVersion {
  /** Version this draft was branched from; absent on published versions. */
  parent_version?: string | null;
  version: string;
  tables: TableSchema[];
  description: string | null;
  created_at: string;
}

/** Row shape of `GET /api/schema/versions`. */
export interface SchemaVersionSummary {
  version: string;
  description: string | null;
  table_count: number;
  column_count: number;
  created_at: string;
}

export interface SchemaChange {
  change_type: ChangeType;
  severity: BreakingSeverity;
  table: string;
  column: string | null;
  old_value: unknown;
  new_value: unknown;
  detail: string;
  rename_confidence: number | null;
}

export interface SchemaDiff {
  from_version: string;
  to_version: string;
  generated_at: string;
  changes: SchemaChange[];
  /** Keyed by `ChangeType`; only the types actually present are included. */
  summary_counts: Record<string, number>;
}

export interface SchemaAnalyzeRequest {
  from_version?: string;
  to_version?: string;
  from_schema?: SchemaVersion;
  to_schema?: SchemaVersion;
}

/* -------------------------------------------------------------------------- */
/* 2.4 Lineage                                                                 */
/* -------------------------------------------------------------------------- */

export interface LineageNode {
  id: string;
  name: string;
  asset_type: AssetType;
  criticality: Criticality;
  owner: string | null;
  domain: string | null;
  description: string | null;
  columns: string[];
  metadata: Record<string, unknown>;
}

export interface LineageEdge {
  source: string;
  target: string;
  relationship: string;
  columns: string[];
  transformation: string | null;
}

export interface LineageGraph {
  nodes: LineageNode[];
  edges: LineageEdge[];
  root_ids: string[];
}

export interface NodeNeighbors {
  node: LineageNode;
  upstream: LineageNode[];
  downstream: LineageNode[];
}

export interface ImpactedAsset {
  node: LineageNode;
  depth: number;
  path: string[];
  triggering_changes: string[];
  impact_score: number;
  risk_level: RiskLevel;
  failure_mode: string | null;
}

/* -------------------------------------------------------------------------- */
/* 2.5 Change report                                                           */
/* -------------------------------------------------------------------------- */

export interface RiskFactor {
  name: string;
  description: string;
  raw_value: number;
  normalized: number;
  weight: number;
  contribution: number;
}

export interface RiskAssessment {
  score: number;
  level: RiskLevel;
  factors: RiskFactor[];
  confidence: number;
  rationale: string[];
  deployment_confidence: number;
}

export interface AIExplanation {
  headline: string;
  plain_english: string;
  why_risky: string[];
  recommended_actions: string[];
  business_impact: string | null;
  generated_by: string;
  model: string | null;
}

export interface DeploymentGate {
  decision: DeploymentDecision;
  confidence: number;
  blocking_reasons: string[];
  conditions: string[];
  required_approvers: string[];
}

export interface AgentTraceEntry {
  agent: string;
  status: string;
  started_at: string;
  duration_ms: number;
  summary: string;
  tokens_used: number | null;
  error: string | null;
}

export interface ChangeReport {
  /** Which path the pipeline took: "deep" above the risk threshold, else "standard". */
  route?: string;
  /** Investigator findings — what the weighted score does not see. Deep route only. */
  investigation?: string | null;
  report_id: string;
  title: string;
  from_version: string;
  to_version: string;
  diff: SchemaDiff;
  impacted_assets: ImpactedAsset[];
  lineage: LineageGraph;
  risk: RiskAssessment;
  migration_plan: MigrationPlan | null;
  rollback_plan: RollbackPlan | null;
  explanation: AIExplanation | null;
  gate: DeploymentGate | null;
  agent_trace: AgentTraceEntry[];
  generated_at: string;
}

export interface AnalyzeChangeRequest {
  from_version: string;
  to_version: string;
  title?: string;
  author?: string;
}

/* -------------------------------------------------------------------------- */
/* 2.6 Migration / rollback                                                    */
/* -------------------------------------------------------------------------- */

export type MigrationPhase = 'expand' | 'migrate' | 'contract';

export interface MigrationStep {
  order: number;
  title: string;
  description: string;
  sql: string | null;
  phase: string;
  estimated_duration_minutes: number;
  reversible: boolean;
  validation: string | null;
}

export interface OwnerNotification {
  owner: string;
  channel: string;
  assets: string[];
  message: string;
}

export interface MigrationPlan {
  strategy: string;
  summary: string;
  steps: MigrationStep[];
  notifications: OwnerNotification[];
  validation_checklist: string[];
  estimated_duration_minutes: number;
  deprecation_window_days: number;
  requires_downtime: boolean;
}

export interface RollbackStep {
  order: number;
  title: string;
  description: string;
  sql: string | null;
  verification: string | null;
}

export interface RollbackPlan {
  strategy: string;
  summary: string;
  steps: RollbackStep[];
  triggers: string[];
  data_loss_risk: RiskLevel;
  estimated_duration_minutes: number;
  point_of_no_return: string | null;
}

export interface PlanGenerateRequest {
  from_version: string;
  to_version: string;
}

/* -------------------------------------------------------------------------- */
/* 2.7 Assets                                                                  */
/* -------------------------------------------------------------------------- */

export interface AssetPage {
  items: LineageNode[];
  total: number;
  page: number;
  page_size: number;
}

export interface AssetDetail {
  node: LineageNode;
  upstream_count: number;
  downstream_count: number;
  related_report_ids: string[];
}

export interface FacetValue {
  value: string;
  count: number;
}

export interface AssetFacets {
  types: FacetValue[];
  domains: FacetValue[];
  criticalities: FacetValue[];
  owners: FacetValue[];
}

export interface AssetQuery {
  type?: string;
  criticality?: string;
  domain?: string;
  q?: string;
  page?: number;
  page_size?: number;
}

/* -------------------------------------------------------------------------- */
/* 2.8 Deployment                                                              */
/* -------------------------------------------------------------------------- */

export interface SimulationLogEntry {
  step: string;
  status: string;
  message: string;
  timestamp: string;
}

export interface DeploymentSimulation {
  decision: DeploymentDecision;
  confidence: number;
  blocking_reasons: string[];
  conditions: string[];
  required_approvers: string[];
  simulation_log: SimulationLogEntry[];
}

export interface DeploymentRecord {
  id: string;
  report_id: string;
  decision: DeploymentDecision;
  status: DeploymentStatus;
  confidence: number;
  requested_by: string | null;
  approved_by: string | null;
  comment: string | null;
  created_at: string;
  updated_at: string | null;
}

/* -------------------------------------------------------------------------- */
/* 2.9 Chat                                                                    */
/* -------------------------------------------------------------------------- */

export interface ChatCitation {
  asset_id: string;
  name: string;
  asset_type: AssetType;
  reason: string;
}

export interface ChatRequest {
  message: string;
  session_id?: string;
  report_id?: string;
}

export interface ChatResponse {
  /** A schema change the assistant calculated but did not perform. */
  proposal?: Record<string, unknown> | null;
  /** True when the deterministic analyser answered, not a hosted model. */
  is_offline?: boolean;
  session_id: string;
  message_id: string;
  answer: string;
  citations: ChatCitation[];
  suggested_questions: string[];
  agent_trace: AgentTraceEntry[];
  created_at: string;
}

export interface ChatMessage {
  role: 'user' | 'assistant' | 'system';
  content: string;
  created_at: string;
}

export interface ChatSession {
  session_id: string;
  messages: ChatMessage[];
}

/* -------------------------------------------------------------------------- */
/* 2.10 Notifications & audit                                                  */
/* -------------------------------------------------------------------------- */

export interface NotificationRecord {
  id: string;
  channel: NotificationChannel;
  recipient: string;
  subject: string;
  body: string;
  status: string;
  sent_at: string | null;
  report_id: string | null;
}

export interface SendNotificationRequest {
  channel: NotificationChannel;
  recipient: string;
  subject: string;
  body: string;
  report_id?: string;
}

export interface AuditEntry {
  id: string;
  actor: string;
  action: string;
  resource_type: string;
  resource_id: string | null;
  detail: string | null;
  ip_address: string | null;
  created_at: string;
}

export interface AuditQuery {
  actor?: string;
  action?: string;
  page?: number;
  page_size?: number;
}

export interface Paginated<T> {
  items: T[];
  total: number;
  page: number;
  page_size: number;
}

/* -------------------------------------------------------------------------- */
/* 2.11 Webhook simulator                                                      */
/* -------------------------------------------------------------------------- */

export interface GithubWebhookPayload {
  repository: { full_name: string };
  pusher: { name: string };
  head_commit: { id: string; message: string };
  schema_change: { from_version: string; to_version: string };
}

export interface GithubWebhookResponse {
  report_id: string;
  status: string;
  risk_level: RiskLevel;
}

/* -------------------------------------------------------------------------- */
/* Draft schema editing (V2 workstream A/B)                                    */
/* -------------------------------------------------------------------------- */

/** One applied or previewed catalog mutation. */
export interface SchemaMutationResponse {
  kind: 'add_column' | 'update_column' | 'drop_column';
  version: string;
  table: string;
  column: string;
  before: ColumnDefinition | null;
  after: ColumnDefinition | null;
  dry_run: boolean;
  summary: string;
  diff: SchemaDiff | null;
}

/** Fields a caller may change on a column. Only supplied keys are applied. */
export interface UpdateColumnRequest {
  name?: string;
  data_type?: string;
  nullable?: boolean;
  primary_key?: boolean;
  unique?: boolean;
  default?: string | null;
  foreign_key?: string | null;
  description?: string | null;
  pii?: boolean;
  tags?: string[];
}

export interface CreateDraftRequest {
  from_version: string;
  version?: string;
  description?: string;
}
