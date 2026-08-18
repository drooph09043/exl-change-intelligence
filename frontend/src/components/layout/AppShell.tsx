import { useCallback, useState } from 'react';
import { Outlet } from 'react-router-dom';

import { Sidebar } from '@/components/layout/Sidebar';
import { TopBar } from '@/components/layout/TopBar';
import { LiveImpactBanner } from '@/components/shared/LiveImpactBanner';
import { Sheet, SheetContent } from '@/components/ui/sheet';
import { LiveEventsProvider } from '@/hooks/useLiveEvents';

const SIDEBAR_STORAGE_KEY = 'exl.sidebar.collapsed';

function readCollapsed(): boolean {
  try {
    return window.localStorage.getItem(SIDEBAR_STORAGE_KEY) === '1';
  } catch {
    return false;
  }
}

/** Sidebar + top bar chrome for every authenticated route; the route itself renders in `<Outlet/>`. */
export function AppShell(): JSX.Element {
  const [collapsed, setCollapsed] = useState<boolean>(readCollapsed);
  const [mobileNavOpen, setMobileNavOpen] = useState(false);

  const toggleCollapsed = useCallback(() => {
    setCollapsed((current) => {
      const next = !current;
      try {
        window.localStorage.setItem(SIDEBAR_STORAGE_KEY, next ? '1' : '0');
      } catch {
        /* storage unavailable */
      }
      return next;
    });
  }, []);

  return (
    <LiveEventsProvider>
    <div className="flex h-full w-full overflow-hidden bg-background">
      <Sidebar collapsed={collapsed} onToggleCollapse={toggleCollapsed} className="hidden lg:flex" />

      <Sheet open={mobileNavOpen} onOpenChange={setMobileNavOpen}>
        <SheetContent side="left" className="w-64 p-0">
          <Sidebar onNavigate={() => setMobileNavOpen(false)} />
        </SheetContent>
      </Sheet>

      <div className="flex min-w-0 flex-1 flex-col">
        <TopBar onOpenMobileNav={() => setMobileNavOpen(true)} />
        <main className="flex-1 overflow-y-auto p-4 sm:p-6">
          <div className="mx-auto flex max-w-[1600px] flex-col gap-4">
            <LiveImpactBanner />
            <Outlet />
          </div>
        </main>
      </div>
    </div>
    </LiveEventsProvider>
  );
}

export default AppShell;
