import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react';
import {
  fetchCurrentUser,
  login as apiLogin,
  logout as apiLogout,
  register as apiRegister,
  ensureCsrfCookie,
  invalidateDashboardSummaryCache,
} from './api';

const AuthContext = createContext(null);

export function AuthProvider({ children }) {
  const [user, setUser] = useState(null);
  const [loading, setLoading] = useState(true);
  const userIdRef = useRef(null);

  const applyUser = useCallback((nextUser) => {
    const nextId = nextUser?.id ?? null;
    if (userIdRef.current !== nextId) {
      invalidateDashboardSummaryCache();
    }
    userIdRef.current = nextId;
    setUser(nextUser);
  }, []);

  const refreshUser = useCallback(async () => {
    try {
      const current = await fetchCurrentUser();
      applyUser(current);
      return current;
    } catch {
      applyUser(null);
      return null;
    }
  }, [applyUser]);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        await ensureCsrfCookie();
        const current = await fetchCurrentUser();
        if (!cancelled) applyUser(current);
      } catch {
        if (!cancelled) applyUser(null);
      } finally {
        if (!cancelled) setLoading(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [applyUser]);

  const login = useCallback(async (usernameOrEmail, password) => {
    await ensureCsrfCookie();
    const loggedIn = await apiLogin(usernameOrEmail, password);
    applyUser(loggedIn);
    return loggedIn;
  }, [applyUser]);

  const register = useCallback(async (payload) => {
    await ensureCsrfCookie();
    const created = await apiRegister(payload);
    applyUser(created);
    return created;
  }, [applyUser]);

  const logout = useCallback(async () => {
    await apiLogout();
    applyUser(null);
  }, [applyUser]);

  const value = useMemo(
    () => ({
      user,
      loading,
      isAuthenticated: Boolean(user),
      login,
      logout,
      register,
      refreshUser,
    }),
    [user, loading, login, logout, register, refreshUser]
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth() {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error('useAuth must be used within AuthProvider');
  return ctx;
}
