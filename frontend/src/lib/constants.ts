/**
 * Design tokens expressed as data: risk/status colours, asset-type identity,
 * criticality tiers, severity, and the categorical chart palette.
 *
 * Colour rules (dataviz skill):
 *  - RISK_COLORS / SEVERITY_META are the *status* scale: reserved meaning, never
 *    reused as a series colour, and always shipped with an icon + text label.
 *  - CHART_COLORS is the *categorical* palette: fixed order, never cycled past 8.
 *    Values are `rgb(var(--exl-chart-N))` so they re-step for the dark surface
 *    automatically; both mode sets pass validate_palette.js.
 */

import {
  Activity,
  Boxes,
  BrainCircuit,
  Columns3,
  FileText,
  Gauge,
  LayoutDashboard,
  Plug,
  ScrollText,
  Table2,
  Workflow,
  type LucideIcon,
} from 'lucide-react';
import type { AssetType, BreakingSeverity, Criticality, DeploymentDecision, RiskLevel } from '@/types/api';

export interface ColorTokens {
  /** Tailwind background classes (light + dark). */
  bg: string;
  /** Tailwind text colour classes (light + dark). */
  text: string;
  /** Tailwind border classes (light + dark). */
  border: string;
  /** Raw hex, for SVG marks and canvas rendering. */
  hex: string;
}

/* -------------------------------------------------------------------------- */
/* Risk — the fixed status scale from docs/CONTRACTS.md §3                     */
/* -------------------------------------------------------------------------- */

export const RISK_COLORS: Record<RiskLevel, ColorTokens> = {
  low: {
    bg: 'bg-emerald-50 dark:bg-emerald-500/10',
    text: 'text-emerald-700 dark:text-emerald-300',
    border: 'border-emerald-200 dark:border-emerald-500/30',
    hex: '#10B981',
  },
  medium: {
    bg: 'bg-amber-50 dark:bg-amber-500/10',
    text: 'text-amber-700 dark:text-amber-300',
    border: 'border-amber-200 dark:border-amber-500/30',
    hex: '#F59E0B',
  },
  high: {
    bg: 'bg-orange-50 dark:bg-orange-500/10',
    text: 'text-orange-700 dark:text-orange-300',
    border: 'border-orange-200 dark:border-orange-500/30',
    hex: '#F97316',
  },
  critical: {
    bg: 'bg-red-50 dark:bg-red-500/10',
    text: 'text-red-700 dark:text-red-300',
    border: 'border-red-200 dark:border-red-500/30',
    hex: '#EF4444',
  },
};

export const RISK_LEVELS: RiskLevel[] = ['low', 'medium', 'high', 'critical'];

export const RISK_LABELS: Record<RiskLevel, string> = {
  low: 'Low',
  medium: 'Medium',
  high: 'High',
  critical: 'Critical',
};

/** Numeric bands, mirroring `RiskLevel.from_score` in the backend. */
export const RISK_THRESHOLDS: Record<RiskLevel, number> = {
  low: 0,
  medium: 30,
  high: 60,
  critical: 80,
};

export function riskLevelFromScore(score: number): RiskLevel {
  if (score >= RISK_THRESHOLDS.critical) return 'critical';
  if (score >= RISK_THRESHOLDS.high) return 'high';
  if (score >= RISK_THRESHOLDS.medium) return 'medium';
  return 'low';
}

/* -------------------------------------------------------------------------- */
/* Asset types                                                                 */
/* -------------------------------------------------------------------------- */

export interface AssetTypeMeta {
  label: string;
  icon: LucideIcon;
  /** Light-surface hex; use `color` for a theme-reactive value. */
  hex: string;
  /** Theme-reactive CSS colour, safe for SVG fill/stroke. */
  color: string;
  /** Plural label for facets and counts. */
  plural: string;
}

export const ASSET_TYPE_META: Record<AssetType, AssetTypeMeta> = {
  table: {
    label: 'Table',
    plural: 'Tables',
    icon: Table2,
    hex: '#1a5fc4',
    color: 'rgb(var(--exl-chart-1))',
  },
  column: {
    label: 'Column',
    plural: 'Columns',
    icon: Columns3,
    hex: '#4a3aa7',
    color: 'rgb(var(--exl-chart-7))',
  },
  dashboard: {
    label: 'Dashboard',
    plural: 'Dashboards',
    icon: LayoutDashboard,
    hex: '#eb6834',
    color: 'rgb(var(--exl-chart-2))',
  },
  kpi: {
    label: 'KPI',
    plural: 'KPIs',
    icon: Gauge,
    hex: '#eda100',
    color: 'rgb(var(--exl-chart-4))',
  },
  ml_model: {
    label: 'ML Model',
    plural: 'ML Models',
    icon: BrainCircuit,
    hex: '#1baf7a',
    color: 'rgb(var(--exl-chart-3))',
  },
  api: {
    label: 'API',
    plural: 'APIs',
    icon: Plug,
    hex: '#e87ba4',
    color: 'rgb(var(--exl-chart-5))',
  },
  pipeline: {
    label: 'Pipeline',
    plural: 'Pipelines',
    icon: Workflow,
    hex: '#008300',
    color: 'rgb(var(--exl-chart-6))',
  },
  report: {
    label: 'Report',
    plural: 'Reports',
    icon: FileText,
    hex: '#e34948',
    color: 'rgb(var(--exl-chart-8))',
  },
  data_contract: {
    label: 'Data Contract',
    plural: 'Data Contracts',
    icon: ScrollText,
    hex: '#4a3aa7',
    color: 'rgb(var(--exl-chart-7))',
  },
};

export const ASSET_TYPES: AssetType[] = [
  'table',
  'column',
  'dashboard',
  'kpi',
  'ml_model',
  'api',
  'pipeline',
  'report',
  'data_contract',
];

/** Fallback for an unrecognised asset type coming off the wire. */
export const FALLBACK_ASSET_META: AssetTypeMeta = {
  label: 'Asset',
  plural: 'Assets',
  icon: Boxes,
  hex: '#1a5fc4',
  color: 'rgb(var(--exl-chart-1))',
};

export function assetTypeMeta(type: string): AssetTypeMeta {
  return ASSET_TYPE_META[type as AssetType] ?? FALLBACK_ASSET_META;
}

/* -------------------------------------------------------------------------- */
/* Criticality                                                                 */
/* -------------------------------------------------------------------------- */

export interface CriticalityMeta {
  label: string;
  hex: string;
  description: string;
  bg: string;
  text: string;
  border: string;
}

export const CRITICALITY_META: Record<Criticality, CriticalityMeta> = {
  tier_1: {
    label: 'Tier 1',
    hex: '#EF4444',
    description: 'Revenue or regulatory impacting',
    bg: 'bg-red-50 dark:bg-red-500/10',
    text: 'text-red-700 dark:text-red-300',
    border: 'border-red-200 dark:border-red-500/30',
  },
  tier_2: {
    label: 'Tier 2',
    hex: '#F59E0B',
    description: 'Important operational asset',
    bg: 'bg-amber-50 dark:bg-amber-500/10',
    text: 'text-amber-700 dark:text-amber-300',
    border: 'border-amber-200 dark:border-amber-500/30',
  },
  tier_3: {
    label: 'Tier 3',
    hex: '#64748B',
    description: 'Internal or exploratory',
    bg: 'bg-slate-100 dark:bg-slate-500/10',
    text: 'text-slate-700 dark:text-slate-300',
    border: 'border-slate-200 dark:border-slate-500/30',
  },
};

export const CRITICALITIES: Criticality[] = ['tier_1', 'tier_2', 'tier_3'];

/* -------------------------------------------------------------------------- */
/* Breaking severity                                                           */
/* -------------------------------------------------------------------------- */

export interface SeverityMeta {
  label: string;
  hex: string;
  description: string;
  bg: string;
  text: string;
  border: string;
}

export const SEVERITY_META: Record<BreakingSeverity, SeverityMeta> = {
  breaking: {
    label: 'Breaking',
    hex: '#EF4444',
    description: 'Existing consumers will fail',
    bg: 'bg-red-50 dark:bg-red-500/10',
    text: 'text-red-700 dark:text-red-300',
    border: 'border-red-200 dark:border-red-500/30',
  },
  potentially_breaking: {
    label: 'Potentially breaking',
    hex: '#F59E0B',
    description: 'May fail depending on usage',
    bg: 'bg-amber-50 dark:bg-amber-500/10',
    text: 'text-amber-700 dark:text-amber-300',
    border: 'border-amber-200 dark:border-amber-500/30',
  },
  non_breaking: {
    label: 'Non-breaking',
    hex: '#10B981',
    description: 'Backwards compatible',
    bg: 'bg-emerald-50 dark:bg-emerald-500/10',
    text: 'text-emerald-700 dark:text-emerald-300',
    border: 'border-emerald-200 dark:border-emerald-500/30',
  },
};

export const SEVERITIES: BreakingSeverity[] = [
  'breaking',
  'potentially_breaking',
  'non_breaking',
];

/* -------------------------------------------------------------------------- */
/* Deployment decision                                                         */
/* -------------------------------------------------------------------------- */

export const DECISION_META: Record<
  DeploymentDecision,
  { label: string; bg: string; text: string; border: string; hex: string }
> = {
  approved: {
    label: 'Approved',
    hex: '#10B981',
    bg: 'bg-emerald-50 dark:bg-emerald-500/10',
    text: 'text-emerald-700 dark:text-emerald-300',
    border: 'border-emerald-200 dark:border-emerald-500/30',
  },
  approved_with_conditions: {
    label: 'Approved with conditions',
    hex: '#F59E0B',
    bg: 'bg-amber-50 dark:bg-amber-500/10',
    text: 'text-amber-700 dark:text-amber-300',
    border: 'border-amber-200 dark:border-amber-500/30',
  },
  requires_approval: {
    label: 'Requires approval',
    hex: '#F97316',
    bg: 'bg-orange-50 dark:bg-orange-500/10',
    text: 'text-orange-700 dark:text-orange-300',
    border: 'border-orange-200 dark:border-orange-500/30',
  },
  rejected: {
    label: 'Rejected',
    hex: '#EF4444',
    bg: 'bg-red-50 dark:bg-red-500/10',
    text: 'text-red-700 dark:text-red-300',
    border: 'border-red-200 dark:border-red-500/30',
  },
};

/* -------------------------------------------------------------------------- */
/* Charts                                                                      */
/* -------------------------------------------------------------------------- */

/**
 * Categorical series palette — fixed order, assigned in sequence, never cycled.
 * Theme-reactive: each entry resolves to the light or dark step of the same hue.
 * Validated (adjacent pairs, both modes) with the dataviz palette validator.
 */
export const CHART_COLORS: string[] = [
  'rgb(var(--exl-chart-1))',
  'rgb(var(--exl-chart-2))',
  'rgb(var(--exl-chart-3))',
  'rgb(var(--exl-chart-4))',
  'rgb(var(--exl-chart-5))',
  'rgb(var(--exl-chart-6))',
  'rgb(var(--exl-chart-7))',
  'rgb(var(--exl-chart-8))',
];

/** Chart chrome, all theme-reactive. */
export const CHART_TOKENS = {
  grid: 'rgb(var(--exl-chart-grid))',
  axis: 'rgb(var(--exl-chart-axis))',
  surface: 'rgb(var(--exl-surface))',
  text: 'rgb(var(--exl-muted-foreground))',
  primary: 'rgb(var(--exl-chart-1))',
  /** Status tokens — only for series that *mean* good/bad. */
  good: '#10B981',
  bad: '#EF4444',
} as const;

/* -------------------------------------------------------------------------- */
/* Misc                                                                        */
/* -------------------------------------------------------------------------- */

export const APP_NAME = 'Change Intelligence';
export const APP_ORG = 'EXL';
export const THEME_STORAGE_KEY = 'exl.theme';

export const DEMO_CREDENTIALS: Array<{
  username: string;
  password: string;
  label: string;
  description: string;
}> = [
  {
    username: 'admin',
    password: 'admin123',
    label: 'Administrator',
    description: 'Full access, deployment approvals',
  },
  {
    username: 'engineer',
    password: 'engineer123',
    label: 'Data Engineer',
    description: 'Runs analyses, migration plans',
  },
  {
    username: 'analyst',
    password: 'analyst123',
    label: 'Analyst',
    description: 'Read-only lineage and reports',
  },
];
