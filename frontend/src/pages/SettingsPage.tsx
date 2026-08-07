import { useQuery } from '@tanstack/react-query';
import {
  BadgeCheck,
  Bell,
  CircleHelp,
  Cpu,
  Mail,
  MessageSquare,
  Moon,
  ShieldAlert,
  Sun,
} from 'lucide-react';
import type { LucideIcon } from 'lucide-react';
import { PageHeader } from '@/components/shared/PageHeader';
import { LoadingState } from '@/components/shared/LoadingState';
import { ErrorState } from '@/components/shared/ErrorState';
import { EmptyState } from '@/components/ui/empty-state';
import { Avatar } from '@/components/ui/avatar';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Separator } from '@/components/ui/separator';
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table';
import { useAuth } from '@/hooks/useAuth';
import { useTheme } from '@/hooks/useTheme';
import { useNotifications } from '@/hooks/queries';
import { api, type ApiError } from '@/lib/api';
import { DEMO_CREDENTIALS, RISK_COLORS, RISK_LABELS, RISK_THRESHOLDS } from '@/lib/constants';
import { formatDateTime, titleCase } from '@/lib/utils';
import type { NotificationChannel } from '@/types/api';

/**
 * Shape of `GET /health` (docs/BUILD_SPEC.md §6). Not part of the frozen
 * `types/api.ts` contract, so it's declared locally and read defensively —
 * every field is optional and unrecognised keys are tolerated.
 */
interface HealthComponentStatus {
  status?: string;
  provider?: string;
  model?: string | null;
  backend?: string;
  offline?: boolean;
  [key: string]: unknown;
}

interface HealthResponse {
  status?: string;
  app?: HealthComponentStatus;
  database?: HealthComponentStatus;
  graph?: HealthComponentStatus;
  llm?: HealthComponentStatus;
  [key: string]: unknown;
}

function useHealth() {
  return useQuery<HealthResponse, ApiError>({
    queryKey: ['health'],
    queryFn: () => api.get<HealthResponse>('/health'),
    staleTime: 30_000,
    retry: 1,
  });
}

const NOTIFICATION_CHANNEL_META: Record<
  NotificationChannel,
  { label: string; description: string; icon: LucideIcon }
> = {
  slack: {
    label: 'Slack',
    description: 'Deployment gates and high-risk changes post to the owning team channel.',
    icon: MessageSquare,
  },
  teams: {
    label: 'Microsoft Teams',
    description: 'Mirrors Slack alerts for teams standardised on Teams.',
    icon: MessageSquare,
  },
  email: {
    label: 'Email',
    description: 'Digest of migration plans and rollback instructions for asset owners.',
    icon: Mail,
  },
};

function StatusPill({ ok, label }: { ok: boolean | undefined; label: string }): JSX.Element {
  if (ok === undefined) {
    return (
      <Badge variant="outline" size="sm">
        {label}: unknown
      </Badge>
    );
  }
  return (
    <Badge variant={ok ? 'success' : 'danger'} size="sm">
      {label}: {ok ? 'healthy' : 'degraded'}
    </Badge>
  );
}

function isHealthy(status: string | undefined): boolean | undefined {
  if (!status) return undefined;
  return ['ok', 'healthy', 'up', 'connected', 'online'].includes(status.toLowerCase());
}

export default function SettingsPage(): JSX.Element {
  const { user, isLoading: authLoading } = useAuth();
  const { theme, toggleTheme } = useTheme();
  const healthQuery = useHealth();
  const notificationsQuery = useNotifications();

  return (
    <div className="flex flex-col gap-4">
      <PageHeader
        title="Settings"
        description="Your profile, appearance, platform health and the read-only reference data used across the demo."
      />

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        {/* Profile ---------------------------------------------------- */}
        <Card>
          <CardHeader>
            <CardTitle>Profile</CardTitle>
            <CardDescription>Signed-in identity, from the auth session.</CardDescription>
          </CardHeader>
          <CardContent>
            {authLoading ? (
              <LoadingState variant="spinner" label="Loading profile…" />
            ) : !user ? (
              <EmptyState icon={ShieldAlert} title="Not signed in" description="Sign in to see your profile." />
            ) : (
              <div className="flex items-center gap-3">
                <Avatar name={user.full_name} color={user.avatar_color} size="lg" />
                <div className="min-w-0">
                  <p className="truncate text-sm font-semibold text-foreground">{user.full_name}</p>
                  <p className="truncate text-xs text-muted-foreground">{user.email}</p>
                  <div className="mt-1.5 flex items-center gap-1.5">
                    <Badge size="sm" variant="primary">
                      {titleCase(user.role)}
                    </Badge>
                    <span className="text-2xs text-subtle">@{user.username}</span>
                  </div>
                </div>
              </div>
            )}
          </CardContent>
        </Card>

        {/* Appearance -------------------------------------------------- */}
        <Card>
          <CardHeader>
            <CardTitle>Appearance</CardTitle>
            <CardDescription>Theme preference, stored in this browser.</CardDescription>
          </CardHeader>
          <CardContent>
            <div className="flex items-center justify-between rounded-lg border border-border p-3">
              <div className="flex items-center gap-2.5">
                <span className="inline-flex size-8 items-center justify-center rounded-md bg-surface-muted text-muted-foreground">
                  {theme === 'dark' ? <Moon className="size-4" /> : <Sun className="size-4" />}
                </span>
                <div>
                  <p className="text-sm font-medium text-foreground">
                    {theme === 'dark' ? 'Dark mode' : 'Light mode'}
                  </p>
                  <p className="text-xs text-muted-foreground">Applies instantly, everywhere.</p>
                </div>
              </div>
              <Button variant="secondary" size="sm" onClick={toggleTheme}>
                Switch to {theme === 'dark' ? 'light' : 'dark'}
              </Button>
            </div>
          </CardContent>
        </Card>

        {/* LLM / platform health ---------------------------------------- */}
        <Card>
          <CardHeader>
            <CardTitle className="flex items-center gap-1.5">
              <Cpu className="size-4 text-muted-foreground" aria-hidden="true" />
              Platform health
            </CardTitle>
            <CardDescription>Live status from GET /health.</CardDescription>
          </CardHeader>
          <CardContent>
            {healthQuery.isPending ? (
              <LoadingState variant="spinner" label="Checking platform health…" />
            ) : healthQuery.isError ? (
              <ErrorState
                error={healthQuery.error}
                onRetry={() => void healthQuery.refetch()}
                title="Health check unavailable"
              />
            ) : (
              <div className="space-y-3">
                <div className="flex flex-wrap gap-1.5">
                  <StatusPill ok={isHealthy(healthQuery.data.status)} label="API" />
                  <StatusPill ok={isHealthy(healthQuery.data.database?.status)} label="Database" />
                  <StatusPill ok={isHealthy(healthQuery.data.graph?.status)} label="Graph store" />
                  <StatusPill ok={isHealthy(healthQuery.data.llm?.status)} label="LLM" />
                </div>
                <Separator />
                <dl className="grid grid-cols-2 gap-3 text-xs">
                  <div>
                    <dt className="text-subtle">LLM provider</dt>
                    <dd className="mt-0.5 font-medium text-foreground">
                      {healthQuery.data.llm?.provider ?? 'Unknown'}
                    </dd>
                  </div>
                  <div>
                    <dt className="text-subtle">Model</dt>
                    <dd className="mt-0.5 font-medium text-foreground">
                      {healthQuery.data.llm?.model ?? 'Deterministic (offline)'}
                    </dd>
                  </div>
                </dl>
                {healthQuery.data.llm?.offline ? (
                  <p className="text-2xs text-subtle">
                    Running in offline mode — narrative text is deterministic; numbers, SQL and asset
                    lists always come from the engines, never the model.
                  </p>
                ) : null}
              </div>
            )}
          </CardContent>
        </Card>

        {/* Risk thresholds ------------------------------------------------ */}
        <Card>
          <CardHeader>
            <CardTitle className="flex items-center gap-1.5">
              <ShieldAlert className="size-4 text-muted-foreground" aria-hidden="true" />
              Risk thresholds
            </CardTitle>
            <CardDescription>Score bands used to classify a change's risk level.</CardDescription>
          </CardHeader>
          <CardContent>
            <ul className="space-y-2">
              {(Object.keys(RISK_THRESHOLDS) as Array<keyof typeof RISK_THRESHOLDS>).map((level) => (
                <li key={level} className="flex items-center justify-between text-sm">
                  <span className="flex items-center gap-2">
                    <span
                      className="size-2.5 rounded-full"
                      style={{ backgroundColor: RISK_COLORS[level].hex }}
                      aria-hidden="true"
                    />
                    {RISK_LABELS[level]}
                  </span>
                  <span className="tabular text-muted-foreground">
                    ≥ {RISK_THRESHOLDS[level]}
                  </span>
                </li>
              ))}
            </ul>
            <p className="mt-3 text-2xs text-subtle">
              Configured server-side in <code>app.core.config</code> — shown here for reference only.
            </p>
          </CardContent>
        </Card>

        {/* Demo credentials ------------------------------------------------ */}
        <Card>
          <CardHeader>
            <CardTitle className="flex items-center gap-1.5">
              <BadgeCheck className="size-4 text-muted-foreground" aria-hidden="true" />
              Demo credentials
            </CardTitle>
            <CardDescription>Seeded accounts for walking through each role.</CardDescription>
          </CardHeader>
          <CardContent>
            <Table caption="Demo credentials">
              <TableHeader>
                <TableRow>
                  <TableHead>Role</TableHead>
                  <TableHead>Username</TableHead>
                  <TableHead>Password</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {DEMO_CREDENTIALS.map((credential) => (
                  <TableRow key={credential.username}>
                    <TableCell>
                      <p className="font-medium text-foreground">{credential.label}</p>
                      <p className="text-2xs text-subtle">{credential.description}</p>
                    </TableCell>
                    <TableCell className="font-mono">{credential.username}</TableCell>
                    <TableCell className="font-mono">{credential.password}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </CardContent>
        </Card>

        {/* Notification channels ------------------------------------------- */}
        <Card>
          <CardHeader>
            <CardTitle className="flex items-center gap-1.5">
              <Bell className="size-4 text-muted-foreground" aria-hidden="true" />
              Notification channels
            </CardTitle>
            <CardDescription>
              Where owners are alerted. Channel routing is configured server-side; no write endpoint
              is exposed here.
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-3">
            {(Object.keys(NOTIFICATION_CHANNEL_META) as NotificationChannel[]).map((channel) => {
              const meta = NOTIFICATION_CHANNEL_META[channel];
              const Icon = meta.icon;
              return (
                <div key={channel} className="flex items-start gap-2.5">
                  <span className="mt-0.5 inline-flex size-7 shrink-0 items-center justify-center rounded-md bg-surface-muted text-muted-foreground">
                    <Icon className="size-3.5" aria-hidden="true" />
                  </span>
                  <div>
                    <p className="text-sm font-medium text-foreground">{meta.label}</p>
                    <p className="text-xs text-muted-foreground">{meta.description}</p>
                  </div>
                </div>
              );
            })}
          </CardContent>
        </Card>
      </div>

      {/* Recent notifications --------------------------------------------- */}
      <Card>
        <CardHeader>
          <CardTitle>Recent notifications</CardTitle>
          <CardDescription>Latest deliveries across all channels, from GET /api/notifications.</CardDescription>
        </CardHeader>
        <CardContent>
          {notificationsQuery.isPending ? (
            <LoadingState rows={3} />
          ) : notificationsQuery.isError ? (
            <ErrorState error={notificationsQuery.error} onRetry={() => void notificationsQuery.refetch()} />
          ) : notificationsQuery.data.length === 0 ? (
            <EmptyState
              icon={CircleHelp}
              title="No notifications yet"
              description="Notifications appear here once a change report notifies asset owners."
            />
          ) : (
            <Table caption="Recent notifications">
              <TableHeader>
                <TableRow>
                  <TableHead>Channel</TableHead>
                  <TableHead>Recipient</TableHead>
                  <TableHead>Subject</TableHead>
                  <TableHead>Status</TableHead>
                  <TableHead>Sent</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {notificationsQuery.data.slice(0, 10).map((notification) => (
                  <TableRow key={notification.id}>
                    <TableCell>
                      <Badge size="sm" variant="outline">
                        {NOTIFICATION_CHANNEL_META[notification.channel]?.label ?? notification.channel}
                      </Badge>
                    </TableCell>
                    <TableCell className="text-muted-foreground">{notification.recipient}</TableCell>
                    <TableCell className="max-w-xs truncate">{notification.subject}</TableCell>
                    <TableCell>
                      <Badge size="sm" variant={notification.status === 'sent' ? 'success' : 'outline'}>
                        {notification.status}
                      </Badge>
                    </TableCell>
                    <TableCell className="text-muted-foreground">
                      {notification.sent_at ? formatDateTime(notification.sent_at) : '—'}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
