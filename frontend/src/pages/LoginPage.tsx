import { useState, type FormEvent } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import {
  GitCompareArrows,
  Lock,
  Network,
  ShieldCheck,
  Sparkles,
  User,
} from 'lucide-react';

import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { useAuth } from '@/hooks/useAuth';
import { ApiError } from '@/lib/api';
import { APP_NAME, APP_ORG, DEMO_CREDENTIALS } from '@/lib/constants';
import { cn } from '@/lib/utils';

interface LocationState {
  from?: { pathname: string };
}

const STORY_POINTS = [
  {
    icon: GitCompareArrows,
    title: 'Schema diffs that read like a story',
    description: 'Every column added, dropped or renamed — scored, explained, and traced to real consumers.',
  },
  {
    icon: Network,
    title: 'Enterprise lineage, not a spreadsheet',
    description: 'Tables, dashboards, models, APIs and pipelines in one graph, kept current automatically.',
  },
  {
    icon: ShieldCheck,
    title: 'Deployment gates with a paper trail',
    description: 'Risk-scored change reports, migration plans and rollback plans an approver can actually read.',
  },
];

export default function LoginPage(): JSX.Element {
  const { login } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();

  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const redirectTo = (location.state as LocationState | null)?.from?.pathname ?? '/';

  async function handleSubmit(event: FormEvent<HTMLFormElement>): Promise<void> {
    event.preventDefault();
    if (!username.trim() || !password) {
      setError('Enter both a username and a password.');
      return;
    }
    setIsSubmitting(true);
    setError(null);
    try {
      await login(username.trim(), password);
      navigate(redirectTo, { replace: true });
    } catch (err) {
      setError(
        err instanceof ApiError ? err.message : 'Unable to sign in. Please try again.',
      );
    } finally {
      setIsSubmitting(false);
    }
  }

  function fillDemo(demoUsername: string, demoPassword: string): void {
    setUsername(demoUsername);
    setPassword(demoPassword);
    setError(null);
  }

  return (
    <div className="grid min-h-screen w-full lg:grid-cols-2">
      {/* Product story */}
      <div className="relative hidden flex-col justify-between overflow-hidden bg-primary px-10 py-12 text-primary-foreground lg:flex">
        <div
          aria-hidden="true"
          className="pointer-events-none absolute inset-0"
          style={{
            background:
              'radial-gradient(60rem 60rem at -10% -10%, rgb(0 163 224 / 0.35), transparent 60%), radial-gradient(50rem 50rem at 110% 120%, rgb(0 163 224 / 0.25), transparent 55%)',
          }}
        />

        <div className="relative flex items-center gap-2.5">
          <span className="flex size-9 items-center justify-center rounded-lg bg-white/10 ring-1 ring-inset ring-white/20">
            <svg viewBox="0 0 32 32" className="size-5" aria-hidden="true">
              <path
                d="M9 10h14M9 16h9M9 22h12"
                stroke="#00A3E0"
                strokeWidth="2.5"
                strokeLinecap="round"
                fill="none"
              />
            </svg>
          </span>
          <span className="text-sm font-semibold uppercase tracking-widest text-white/80">{APP_ORG}</span>
        </div>

        <div className="relative max-w-md">
          <span className="inline-flex items-center gap-1.5 rounded-full bg-white/10 px-3 py-1 text-2xs font-semibold uppercase tracking-wider text-accent ring-1 ring-inset ring-white/15">
            <Sparkles className="size-3" aria-hidden="true" />
            Change Intelligence Platform
          </span>
          <h1 className="mt-4 text-3xl font-semibold leading-tight tracking-tight">
            Know what a schema change will break — before it ships.
          </h1>
          <p className="mt-3 text-sm leading-relaxed text-white/75">
            {APP_NAME} traces every table, dashboard, model, API and pipeline in your data
            estate so risk, blast radius and rollback plans are ready the moment a diff lands.
          </p>

          <ul className="mt-8 flex flex-col gap-5">
            {STORY_POINTS.map((point) => (
              <li key={point.title} className="flex items-start gap-3">
                <span className="mt-0.5 flex size-8 shrink-0 items-center justify-center rounded-md bg-white/10 ring-1 ring-inset ring-white/15">
                  <point.icon className="size-4 text-accent" aria-hidden="true" />
                </span>
                <div>
                  <p className="text-sm font-semibold text-white">{point.title}</p>
                  <p className="mt-0.5 text-xs leading-relaxed text-white/70">{point.description}</p>
                </div>
              </li>
            ))}
          </ul>
        </div>

        <p className="relative text-2xs text-white/50">
          &copy; {new Date().getFullYear()} {APP_ORG}. Internal demo environment — synthetic data only.
        </p>
      </div>

      {/* Login form */}
      <div className="flex flex-col items-center justify-center bg-background px-6 py-12 sm:px-10">
        <div className="w-full max-w-sm">
          <div className="mb-8 flex items-center gap-2.5 lg:hidden">
            <span className="flex size-8 items-center justify-center rounded-lg bg-primary text-primary-foreground">
              <svg viewBox="0 0 32 32" className="size-4.5" aria-hidden="true">
                <path
                  d="M9 10h14M9 16h9M9 22h12"
                  stroke="currentColor"
                  strokeWidth="2.5"
                  strokeLinecap="round"
                  fill="none"
                />
              </svg>
            </span>
            <span className="text-sm font-semibold text-foreground">{APP_NAME}</span>
          </div>

          <h2 className="text-xl font-semibold tracking-tight text-foreground">Sign in</h2>
          <p className="mt-1 text-sm text-muted-foreground">
            Use your platform credentials, or fill a demo account below.
          </p>

          {error ? (
            <Alert variant="danger" className="mt-5">
              <AlertTitle>Sign-in failed</AlertTitle>
              <AlertDescription>{error}</AlertDescription>
            </Alert>
          ) : null}

          <form onSubmit={handleSubmit} className="mt-5 flex flex-col gap-4" noValidate>
            <div className="flex flex-col gap-1.5">
              <Label htmlFor="login-username">Username</Label>
              <div className="relative">
                <User
                  aria-hidden="true"
                  className="pointer-events-none absolute left-2.5 top-1/2 size-4 -translate-y-1/2 text-subtle"
                />
                <Input
                  id="login-username"
                  name="username"
                  autoComplete="username"
                  autoFocus
                  value={username}
                  onChange={(event) => setUsername(event.target.value)}
                  placeholder="e.g. admin"
                  className="pl-8"
                  aria-invalid={Boolean(error)}
                />
              </div>
            </div>

            <div className="flex flex-col gap-1.5">
              <Label htmlFor="login-password">Password</Label>
              <div className="relative">
                <Lock
                  aria-hidden="true"
                  className="pointer-events-none absolute left-2.5 top-1/2 size-4 -translate-y-1/2 text-subtle"
                />
                <Input
                  id="login-password"
                  name="password"
                  type="password"
                  autoComplete="current-password"
                  value={password}
                  onChange={(event) => setPassword(event.target.value)}
                  placeholder="••••••••"
                  className="pl-8"
                  aria-invalid={Boolean(error)}
                />
              </div>
            </div>

            <Button type="submit" size="lg" isLoading={isSubmitting} className="mt-1">
              Sign in
            </Button>
          </form>

          <div className="mt-8">
            <div className="flex items-center gap-3">
              <span className="h-px flex-1 bg-border" />
              <span className="text-2xs font-medium uppercase tracking-wider text-subtle">
                Demo credentials
              </span>
              <span className="h-px flex-1 bg-border" />
            </div>

            <div className="mt-3 flex flex-col gap-2">
              {DEMO_CREDENTIALS.map((cred) => (
                <button
                  key={cred.username}
                  type="button"
                  onClick={() => fillDemo(cred.username, cred.password)}
                  className={cn(
                    'flex w-full items-center justify-between gap-3 rounded-md border border-border-strong bg-surface px-3 py-2.5 text-left transition-colors',
                    'hover:border-primary/40 hover:bg-primary-soft focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring',
                  )}
                >
                  <span className="min-w-0">
                    <span className="block text-sm font-semibold text-foreground">{cred.label}</span>
                    <span className="block truncate text-2xs text-muted-foreground">{cred.description}</span>
                  </span>
                  <span className="shrink-0 rounded border border-border-strong bg-surface-muted px-2 py-1 font-mono text-2xs text-muted-foreground">
                    {cred.username}
                  </span>
                </button>
              ))}
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
