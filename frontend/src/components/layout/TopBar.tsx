import { useEffect, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { Bell, LogOut, Menu, Moon, Search, Settings, Sun } from 'lucide-react';

import { Avatar } from '@/components/ui/avatar';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { useAuth } from '@/hooks/useAuth';
import { useNotifications } from '@/hooks/queries';
import { useTheme } from '@/hooks/useTheme';
import { cn, formatRelativeTime, titleCase } from '@/lib/utils';

/** Closes a popover when a click lands outside every ref in `refs`. */
function useClickOutside(refs: Array<React.RefObject<HTMLElement>>, onOutside: () => void): void {
  useEffect(() => {
    function handle(event: MouseEvent): void {
      const target = event.target as Node;
      if (refs.some((ref) => ref.current?.contains(target))) return;
      onOutside();
    }
    document.addEventListener('mousedown', handle);
    return () => document.removeEventListener('mousedown', handle);
  }, [refs, onOutside]);
}

export interface TopBarProps {
  onOpenMobileNav: () => void;
}

export function TopBar({ onOpenMobileNav }: TopBarProps): JSX.Element {
  const navigate = useNavigate();
  const { user, logout } = useAuth();
  const { theme, toggleTheme } = useTheme();
  const { data: notifications } = useNotifications();

  const [search, setSearch] = useState('');
  const [notifOpen, setNotifOpen] = useState(false);
  const [userMenuOpen, setUserMenuOpen] = useState(false);

  const notifRef = useRef<HTMLDivElement>(null);
  const userRef = useRef<HTMLDivElement>(null);

  useClickOutside([notifRef], () => setNotifOpen(false));
  useClickOutside([userRef], () => setUserMenuOpen(false));

  const unsent = (notifications ?? []).filter((n) => n.status !== 'sent').length;

  function handleSearchSubmit(event: React.FormEvent<HTMLFormElement>): void {
    event.preventDefault();
    const term = search.trim();
    if (!term) return;
    navigate(`/assets?q=${encodeURIComponent(term)}`);
  }

  function handleLogout(): void {
    setUserMenuOpen(false);
    logout();
    navigate('/login', { replace: true });
  }

  return (
    <header className="flex h-14 shrink-0 items-center gap-3 border-b border-border bg-surface px-3 sm:px-4">
      <Button
        type="button"
        variant="ghost"
        size="icon"
        className="lg:hidden"
        onClick={onOpenMobileNav}
        aria-label="Open navigation"
      >
        <Menu aria-hidden="true" />
      </Button>

      <form onSubmit={handleSearchSubmit} className="relative min-w-0 max-w-md flex-1">
        <label htmlFor="topbar-search" className="sr-only">
          Search assets
        </label>
        <Search
          aria-hidden="true"
          className="pointer-events-none absolute left-2.5 top-1/2 size-4 -translate-y-1/2 text-subtle"
        />
        <Input
          id="topbar-search"
          type="search"
          value={search}
          onChange={(event) => setSearch(event.target.value)}
          placeholder="Search tables, dashboards, models…"
          className="pl-8"
        />
      </form>

      <div className="ml-auto flex shrink-0 items-center gap-1.5">
        <Button
          type="button"
          variant="ghost"
          size="icon"
          onClick={toggleTheme}
          aria-label={theme === 'dark' ? 'Switch to light theme' : 'Switch to dark theme'}
        >
          {theme === 'dark' ? <Sun aria-hidden="true" /> : <Moon aria-hidden="true" />}
        </Button>

        <div ref={notifRef} className="relative">
          <Button
            type="button"
            variant="ghost"
            size="icon"
            aria-label="Notifications"
            aria-expanded={notifOpen}
            onClick={() => setNotifOpen((open) => !open)}
          >
            <Bell aria-hidden="true" />
          </Button>
          {unsent > 0 ? (
            <span className="absolute right-1.5 top-1.5 flex size-2 rounded-full bg-risk-critical" aria-hidden="true" />
          ) : null}

          {notifOpen ? (
            <div
              role="menu"
              aria-label="Notifications"
              className="absolute right-0 top-full z-50 mt-2 w-80 animate-slide-up rounded-lg border border-border bg-surface-raised shadow-overlay"
            >
              <div className="flex items-center justify-between border-b border-border px-3 py-2.5">
                <p className="text-sm font-semibold text-foreground">Notifications</p>
                {notifications && notifications.length > 0 ? (
                  <Badge size="sm">{notifications.length}</Badge>
                ) : null}
              </div>
              <ul className="max-h-80 overflow-y-auto">
                {!notifications || notifications.length === 0 ? (
                  <li className="px-3 py-6 text-center text-xs text-muted-foreground">
                    You&rsquo;re all caught up — no notifications yet.
                  </li>
                ) : (
                  notifications.slice(0, 8).map((entry) => (
                    <li key={entry.id} className="border-b border-border px-3 py-2.5 last:border-0">
                      <div className="flex items-start justify-between gap-2">
                        <p className="text-xs font-semibold leading-snug text-foreground">{entry.subject}</p>
                        <span className="shrink-0 text-2xs uppercase tracking-wider text-subtle">
                          {titleCase(entry.channel)}
                        </span>
                      </div>
                      <p className="mt-0.5 line-clamp-2 text-2xs leading-relaxed text-muted-foreground">
                        {entry.body}
                      </p>
                      {entry.sent_at ? (
                        <p className="mt-1 text-2xs text-subtle">{formatRelativeTime(entry.sent_at)}</p>
                      ) : null}
                    </li>
                  ))
                )}
              </ul>
            </div>
          ) : null}
        </div>

        <div ref={userRef} className="relative">
          <button
            type="button"
            onClick={() => setUserMenuOpen((open) => !open)}
            aria-label="Open account menu"
            aria-expanded={userMenuOpen}
            className={cn(
              'flex items-center gap-2 rounded-md py-1 pl-1 pr-2 transition-colors hover:bg-surface-muted',
              'focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring',
            )}
          >
            <Avatar name={user?.full_name ?? user?.username ?? '?'} color={user?.avatar_color} size="sm" />
            <span className="hidden text-left leading-tight sm:block">
              <span className="block max-w-[9rem] truncate text-xs font-semibold text-foreground">
                {user?.full_name ?? user?.username}
              </span>
              <span className="block text-2xs text-muted-foreground">{titleCase(user?.role ?? '')}</span>
            </span>
          </button>

          {userMenuOpen ? (
            <div
              role="menu"
              aria-label="Account"
              className="absolute right-0 top-full z-50 mt-2 w-56 animate-slide-up rounded-lg border border-border bg-surface-raised shadow-overlay"
            >
              <div className="border-b border-border px-3 py-2.5">
                <p className="truncate text-sm font-semibold text-foreground">
                  {user?.full_name ?? user?.username}
                </p>
                <p className="truncate text-2xs text-muted-foreground">{user?.email}</p>
              </div>
              <div className="p-1.5">
                <button
                  type="button"
                  role="menuitem"
                  onClick={() => {
                    setUserMenuOpen(false);
                    navigate('/settings');
                  }}
                  className="flex w-full items-center gap-2 rounded-md px-2.5 py-2 text-left text-sm text-foreground transition-colors hover:bg-surface-muted"
                >
                  <Settings className="size-4 text-subtle" aria-hidden="true" />
                  Settings
                </button>
                <button
                  type="button"
                  role="menuitem"
                  onClick={handleLogout}
                  className="flex w-full items-center gap-2 rounded-md px-2.5 py-2 text-left text-sm text-red-600 transition-colors hover:bg-red-50 dark:text-red-400 dark:hover:bg-red-500/10"
                >
                  <LogOut className="size-4" aria-hidden="true" />
                  Sign out
                </button>
              </div>
            </div>
          ) : null}
        </div>
      </div>
    </header>
  );
}
