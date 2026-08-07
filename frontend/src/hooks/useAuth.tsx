import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { ApiError, api, getAuthToken, setAuthToken } from '@/lib/api';
import type { LoginResponse, User } from '@/types/api';

interface AuthContextValue {
  user: User | null;
  isAuthenticated: boolean;
  isLoading: boolean;
  login(username: string, password: string): Promise<void>;
  logout(): void;
}

const AuthContext = createContext<AuthContextValue | null>(null);

const USER_STORAGE_KEY = 'exl.auth.user';

function readCachedUser(): User | null {
  try {
    const raw = window.localStorage.getItem(USER_STORAGE_KEY);
    return raw ? (JSON.parse(raw) as User) : null;
  } catch {
    return null;
  }
}

function writeCachedUser(user: User | null): void {
  try {
    if (user) window.localStorage.setItem(USER_STORAGE_KEY, JSON.stringify(user));
    else window.localStorage.removeItem(USER_STORAGE_KEY);
  } catch {
    /* storage unavailable */
  }
}

export function AuthProvider({ children }: { children: ReactNode }): JSX.Element {
  const queryClient = useQueryClient();
  // Optimistically restore the cached user so a reload doesn't flash the login
  // screen; `/auth/me` then confirms or clears it.
  const [user, setUser] = useState<User | null>(() => (getAuthToken() ? readCachedUser() : null));
  const [isLoading, setIsLoading] = useState<boolean>(() => Boolean(getAuthToken()));

  useEffect(() => {
    let cancelled = false;
    const token = getAuthToken();

    if (!token) {
      setIsLoading(false);
      return;
    }

    setIsLoading(true);
    api
      .get<User>('/auth/me')
      .then((me) => {
        if (cancelled) return;
        setUser(me);
        writeCachedUser(me);
      })
      .catch((error: unknown) => {
        if (cancelled) return;
        // Only drop the session on a genuine auth failure — a backend that is
        // merely down should not sign the user out.
        if (error instanceof ApiError && error.isUnauthorized) {
          setAuthToken(null);
          writeCachedUser(null);
          setUser(null);
        }
      })
      .finally(() => {
        if (!cancelled) setIsLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, []);

  const login = useCallback(
    async (username: string, password: string): Promise<void> => {
      const response = await api.post<LoginResponse>('/auth/login', { username, password });
      setAuthToken(response.access_token);
      setUser(response.user);
      writeCachedUser(response.user);
      // A new identity may see different data — start from a clean cache.
      await queryClient.invalidateQueries();
    },
    [queryClient],
  );

  const logout = useCallback((): void => {
    setAuthToken(null);
    writeCachedUser(null);
    setUser(null);
    queryClient.clear();
  }, [queryClient]);

  const value = useMemo<AuthContextValue>(
    () => ({
      user,
      isAuthenticated: Boolean(user),
      isLoading,
      login,
      logout,
    }),
    [user, isLoading, login, logout],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthContextValue {
  const context = useContext(AuthContext);
  if (!context) {
    throw new Error('useAuth must be used inside <AuthProvider>');
  }
  return context;
}
