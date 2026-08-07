import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { Navigate, Outlet, BrowserRouter, Route, Routes } from 'react-router-dom';

import { AppShell } from '@/components/layout/AppShell';
import { LoadingState } from '@/components/shared/LoadingState';
import { ToastProvider } from '@/components/ui/toast';
import { ApiError } from '@/lib/api';
import { AuthProvider, useAuth } from '@/hooks/useAuth';

import LoginPage from '@/pages/LoginPage';
import DashboardPage from '@/pages/DashboardPage';
import LineagePage from '@/pages/LineagePage';
import SchemaDiffPage from '@/pages/SchemaDiffPage';
import ChangeReportListPage from '@/pages/ChangeReportListPage';
import ChangeReportDetailPage from '@/pages/ChangeReportDetailPage';
import AssetsPage from '@/pages/AssetsPage';
import ChatPage from '@/pages/ChatPage';
import SettingsPage from '@/pages/SettingsPage';

/**
 * One client for the whole app. 401s are never worth retrying — they mean the
 * session is gone, not that the network hiccuped — everything else gets a
 * couple of quiet retries before surfacing an `ErrorState`.
 */
const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      refetchOnWindowFocus: false,
      retry: (failureCount, error) => {
        if (error instanceof ApiError && (error.isUnauthorized || error.isNotFound)) return false;
        return failureCount < 2;
      },
    },
    mutations: {
      retry: false,
    },
  },
});

/** Gate for every authenticated route: bounce to `/login` until a session exists. */
function ProtectedRoute(): JSX.Element {
  const { isAuthenticated, isLoading } = useAuth();

  if (isLoading) {
    return (
      <div className="flex h-screen w-full items-center justify-center bg-background">
        <LoadingState variant="spinner" label="Checking your session…" />
      </div>
    );
  }

  if (!isAuthenticated) {
    return <Navigate to="/login" replace />;
  }

  return <Outlet />;
}

/** Keeps a signed-in user off the login screen if they land on it directly. */
function PublicOnlyRoute(): JSX.Element {
  const { isAuthenticated, isLoading } = useAuth();

  if (!isLoading && isAuthenticated) {
    return <Navigate to="/" replace />;
  }

  return <Outlet />;
}

function AppRoutes(): JSX.Element {
  return (
    <Routes>
      <Route element={<PublicOnlyRoute />}>
        <Route path="/login" element={<LoginPage />} />
      </Route>

      <Route element={<ProtectedRoute />}>
        <Route element={<AppShell />}>
          <Route path="/" element={<DashboardPage />} />
          <Route path="/lineage" element={<LineagePage />} />
          <Route path="/schema-diff" element={<SchemaDiffPage />} />
          <Route path="/change-report" element={<ChangeReportListPage />} />
          <Route path="/change-report/:id" element={<ChangeReportDetailPage />} />
          <Route path="/assets" element={<AssetsPage />} />
          <Route path="/chat" element={<ChatPage />} />
          <Route path="/settings" element={<SettingsPage />} />
        </Route>
      </Route>

      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  );
}

export default function App(): JSX.Element {
  return (
    <QueryClientProvider client={queryClient}>
      <ToastProvider>
        <BrowserRouter>
          <AuthProvider>
            <AppRoutes />
          </AuthProvider>
        </BrowserRouter>
      </ToastProvider>
    </QueryClientProvider>
  );
}
