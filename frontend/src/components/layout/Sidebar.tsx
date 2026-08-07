import type { ReactNode } from 'react';
import { NavLink } from 'react-router-dom';
import {
  Boxes,
  ChevronsLeft,
  ChevronsRight,
  FileStack,
  GitCompareArrows,
  LayoutDashboard,
  MessageSquareText,
  Network,
  Settings,
  type LucideIcon,
} from 'lucide-react';

import { APP_NAME, APP_ORG } from '@/lib/constants';
import { cn } from '@/lib/utils';

export interface NavItem {
  to: string;
  label: string;
  icon: LucideIcon;
  /** Only the dashboard route needs an exact match; everything else nests (e.g. `/change-report/:id`). */
  end?: boolean;
}

export const NAV_ITEMS: NavItem[] = [
  { to: '/', label: 'Dashboard', icon: LayoutDashboard, end: true },
  { to: '/lineage', label: 'Lineage', icon: Network },
  { to: '/schema-diff', label: 'Schema Diff', icon: GitCompareArrows },
  { to: '/change-report', label: 'Change Reports', icon: FileStack },
  { to: '/assets', label: 'Assets', icon: Boxes },
  { to: '/chat', label: 'Ask AI', icon: MessageSquareText },
  { to: '/settings', label: 'Settings', icon: Settings },
];

export interface SidebarProps {
  collapsed?: boolean;
  onToggleCollapse?: () => void;
  /** Fired on nav-link click — lets the mobile drawer close itself. */
  onNavigate?: () => void;
  className?: string;
}

function Brand({ collapsed }: { collapsed: boolean }): JSX.Element {
  return (
    <div className={cn('flex items-center gap-2.5 px-3 py-4', collapsed && 'justify-center px-0')}>
      <span className="flex size-8 shrink-0 items-center justify-center rounded-lg bg-primary text-primary-foreground shadow-sm">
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
      {collapsed ? null : (
        <div className="min-w-0 leading-tight">
          <p className="truncate text-sm font-semibold text-foreground">{APP_NAME}</p>
          <p className="truncate text-2xs uppercase tracking-wider text-subtle">{APP_ORG}</p>
        </div>
      )}
    </div>
  );
}

/**
 * Primary navigation. Collapses to an icon rail; active route is signalled by
 * both a filled background and the icon colour so it survives a colour-blind
 * pass, not by hue alone.
 */
export function Sidebar({
  collapsed = false,
  onToggleCollapse,
  onNavigate,
  className,
}: SidebarProps): JSX.Element {
  return (
    <aside
      className={cn(
        'flex h-full shrink-0 flex-col border-r border-border bg-surface transition-[width] duration-200',
        collapsed ? 'w-16' : 'w-60',
        className,
      )}
    >
      <Brand collapsed={collapsed} />

      <nav aria-label="Primary" className="flex-1 overflow-y-auto px-2 py-2">
        <ul className="flex flex-col gap-0.5">
          {NAV_ITEMS.map((item) => (
            <li key={item.to}>
              <NavLink
                to={item.to}
                end={item.end}
                onClick={onNavigate}
                title={collapsed ? item.label : undefined}
                className={({ isActive }) =>
                  cn(
                    'group flex items-center gap-2.5 rounded-md px-2.5 py-2 text-sm font-medium transition-colors',
                    'focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-1 focus-visible:ring-offset-background',
                    collapsed && 'justify-center px-0',
                    isActive
                      ? 'bg-primary-soft text-primary dark:text-accent'
                      : 'text-muted-foreground hover:bg-surface-muted hover:text-foreground',
                  )
                }
              >
                {({ isActive }): ReactNode => (
                  <>
                    <item.icon
                      aria-hidden="true"
                      className={cn(
                        'size-4.5 shrink-0',
                        isActive ? 'text-primary dark:text-accent' : 'text-subtle group-hover:text-foreground',
                      )}
                    />
                    {collapsed ? <span className="sr-only">{item.label}</span> : <span className="truncate">{item.label}</span>}
                  </>
                )}
              </NavLink>
            </li>
          ))}
        </ul>
      </nav>

      {onToggleCollapse ? (
        <div className="border-t border-border p-2">
          <button
            type="button"
            onClick={onToggleCollapse}
            aria-label={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
            className={cn(
              'flex w-full items-center gap-2.5 rounded-md px-2.5 py-2 text-xs font-medium text-muted-foreground transition-colors hover:bg-surface-muted hover:text-foreground',
              'focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring',
              collapsed && 'justify-center px-0',
            )}
          >
            {collapsed ? (
              <ChevronsRight className="size-4 shrink-0" aria-hidden="true" />
            ) : (
              <>
                <ChevronsLeft className="size-4 shrink-0" aria-hidden="true" />
                Collapse
              </>
            )}
          </button>
        </div>
      ) : null}
    </aside>
  );
}
