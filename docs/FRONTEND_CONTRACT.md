# Frontend Module Contract

Pins the exact module paths and exports shared between frontend work streams so
they can be built in parallel. Read together with `docs/CONTRACTS.md` §2 (REST
API) and §3 (conventions).

## Path aliases

`@/*` → `src/*` (configured in both `tsconfig.json` and `vite.config.ts`).

## Foundation modules (built by stream UI-1, consumed by UI-2)

### `@/lib/api.ts`
```ts
export class ApiError extends Error { code: string; status: number; detail?: unknown }
export const api: {
  get<T>(path: string, params?: Record<string, unknown>): Promise<T>
  post<T>(path: string, body?: unknown): Promise<T>
  put<T>(path: string, body?: unknown): Promise<T>
  del<T>(path: string): Promise<T>
}
export function setAuthToken(token: string | null): void
export function getAuthToken(): string | null
```
Base URL is `import.meta.env.VITE_API_BASE_URL ?? '/api'`.

### `@/lib/utils.ts`
```ts
export function cn(...inputs: ClassValue[]): string          // clsx + tailwind-merge
export function formatNumber(n: number, digits?: number): string
export function formatCompact(n: number): string             // 1.2K / 3.4M
export function formatCurrency(n: number): string
export function formatPercent(n: number, digits?: number): string
export function formatDate(iso: string): string              // "6 Aug 2026"
export function formatDateTime(iso: string): string
export function formatRelativeTime(iso: string): string      // "3h ago"
export function titleCase(s: string): string                 // "column_added" -> "Column Added"
```

### `@/lib/constants.ts`
```ts
export const RISK_COLORS: Record<RiskLevel, { bg: string; text: string; border: string; hex: string }>
export const ASSET_TYPE_META: Record<AssetType, { label: string; icon: LucideIcon; hex: string }>
export const CRITICALITY_META: Record<Criticality, { label: string; hex: string }>
export const SEVERITY_META: Record<BreakingSeverity, { label: string; hex: string }>
export const CHART_COLORS: string[]
```

### `@/types/api.ts`
Mirrors `docs/CONTRACTS.md` §2 exactly. Every interface listed there is exported
with the same name (`ChangeReport`, `SchemaDiff`, `SchemaChange`, `LineageGraph`,
`LineageNode`, `LineageEdge`, `ImpactedAsset`, `RiskAssessment`, `RiskFactor`,
`MigrationPlan`, `MigrationStep`, `RollbackPlan`, `RollbackStep`, `AIExplanation`,
`DeploymentGate`, `AgentTraceEntry`, `ChangeSummary`, `DashboardSummary`, `User`,
`SchemaVersion`, `TableSchema`, `ColumnDefinition`, `AssetPage`, `ChatResponse`,
`AuditEntry`, `NotificationRecord`, `DeploymentRecord`) plus the union types
`RiskLevel`, `AssetType`, `Criticality`, `BreakingSeverity`, `ChangeType`,
`DeploymentDecision`.

### `@/hooks/useAuth.tsx`
```ts
export function AuthProvider(props: { children: ReactNode }): JSX.Element
export function useAuth(): {
  user: User | null; isAuthenticated: boolean; isLoading: boolean
  login(username: string, password: string): Promise<void>
  logout(): void
}
```

### `@/hooks/queries.ts`
TanStack Query hooks, all typed, all using `@/lib/api`:
```ts
export function useDashboardSummary()
export function useSchemaVersions()
export function useSchemaVersion(version: string)
export function useSchemaDiff(from: string, to: string, enabled?: boolean)
export function useLineageGraph(filters?: { assetTypes?: string[]; domain?: string })
export function useNodeNeighbors(nodeId: string | null)
export function useDownstream(nodeId: string | null, depth?: number)
export function useChangeReports()
export function useChangeReport(reportId: string | null)
export function useAnalyzeChange()        // mutation
export function useAssets(params: {...})
export function useAssetFacets()
export function useAsset(assetId: string | null)
export function useSendChat()             // mutation
export function useSimulateDeployment()   // mutation
export function useDeployments()
export function useAuditLog(params?: {...})
export function useNotifications()
```

### `@/components/ui/*`
shadcn-style primitives, hand-written (no CLI). Each file exports the named
components below:
- `button.tsx` → `Button`, `buttonVariants`
- `card.tsx` → `Card`, `CardHeader`, `CardTitle`, `CardDescription`, `CardContent`, `CardFooter`
- `badge.tsx` → `Badge`, `badgeVariants`
- `input.tsx` → `Input`; `textarea.tsx` → `Textarea`; `label.tsx` → `Label`
- `table.tsx` → `Table`, `TableHeader`, `TableBody`, `TableRow`, `TableHead`, `TableCell`
- `tabs.tsx` → `Tabs`, `TabsList`, `TabsTrigger`, `TabsContent`
- `dialog.tsx` → `Dialog`, `DialogTrigger`, `DialogContent`, `DialogHeader`, `DialogTitle`, `DialogDescription`, `DialogFooter`
- `select.tsx` → `Select` (simple native-backed select with `options` prop)
- `skeleton.tsx` → `Skeleton`; `separator.tsx` → `Separator`; `progress.tsx` → `Progress`
- `avatar.tsx` → `Avatar`; `tooltip.tsx` → `Tooltip`; `alert.tsx` → `Alert`, `AlertTitle`, `AlertDescription`
- `scroll-area.tsx` → `ScrollArea`; `toast.tsx` → `ToastProvider`, `useToast`
- `empty-state.tsx` → `EmptyState` (props: `icon`, `title`, `description`, `action?`)

### `@/components/shared/*` (built by UI-1)
- `RiskBadge.tsx` → `RiskBadge` (props `{ level: RiskLevel; score?: number; size?: 'sm'|'md' }`)
- `AssetTypeIcon.tsx` → `AssetTypeIcon` (props `{ type: AssetType; className?: string }`)
- `SeverityBadge.tsx` → `SeverityBadge` (props `{ severity: BreakingSeverity }`)
- `PageHeader.tsx` → `PageHeader` (props `{ title, description?, actions?, breadcrumbs? }`)
- `StatTile.tsx` → `StatTile` (props `{ label, value, delta?, icon?, hint?, tone? }`)
- `ScoreGauge.tsx` → `ScoreGauge` (props `{ value: number; label: string; size?: number }`)
- `LoadingState.tsx` → `LoadingState`; `ErrorState.tsx` → `ErrorState` (props `{ error, onRetry? }`)
- `CodeBlock.tsx` → `CodeBlock` (props `{ code: string; language?: string; filename?: string }`)

### `@/components/layout/*` (built by UI-1)
- `AppShell.tsx` → `AppShell` (sidebar + topbar + `<Outlet/>`)
- `Sidebar.tsx`, `TopBar.tsx`

### `@/components/charts/*` (built by UI-1)
Recharts wrappers, all responsive, all taking plain data arrays:
- `TrendAreaChart.tsx` → `TrendAreaChart` (props `{ data: {date:string; value:number}[]; color?; valueFormatter? }`)
- `DeploymentBarChart.tsx` → `DeploymentBarChart` (props `{ data: {date:string; success:number; failed:number}[] }`)
- `RiskDonutChart.tsx` → `RiskDonutChart` (props `{ data: Record<RiskLevel, number> }`)
- `AssetTypeBarChart.tsx` → `AssetTypeBarChart` (props `{ data: Record<string, number> }`)

## Pages (built by stream UI-2, except Login + Dashboard which UI-1 builds)

Every page is a default export from `@/pages/<Name>.tsx`:
`LoginPage`, `DashboardPage` (UI-1); `LineagePage`, `SchemaDiffPage`,
`ChangeReportListPage`, `ChangeReportDetailPage`, `AssetsPage`, `ChatPage`,
`SettingsPage` (UI-2).

Routing lives in `@/App.tsx` (owned by UI-1) and already references all of the
above paths, so UI-2 only has to create the files.

## Lineage components (UI-2)
`@/components/lineage/` → `LineageCanvas.tsx` (React Flow wrapper),
`AssetNode.tsx` (custom node), `LineageControls.tsx` (filters/legend),
`NodeDetailPanel.tsx` (side panel).
