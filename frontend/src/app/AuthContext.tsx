import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { useQueryClient } from "@tanstack/react-query";
import { api, registerUnauthorizedHandler, setCsrfToken } from "../api/client";
import type { AuthenticatedResponse, SessionSummary, UserProfile } from "../api/types";

interface AuthContextValue {
  user: UserProfile | null;
  session: SessionSummary | null;
  isBootstrapping: boolean;
  setAuthenticated: (auth: AuthenticatedResponse) => void;
  refreshMe: () => Promise<void>;
  logout: () => Promise<void>;
  clearAuthLocal: () => void;
  reauthOpen: boolean;
  requestFreshAuth: () => Promise<boolean>;
  resolveReauth: (succeeded: boolean) => void;
}

const AuthContext = createContext<AuthContextValue | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const queryClient = useQueryClient();
  const [user, setUser] = useState<UserProfile | null>(null);
  const [session, setSession] = useState<SessionSummary | null>(null);
  const [isBootstrapping, setIsBootstrapping] = useState(true);
  const [reauthOpen, setReauthOpen] = useState(false);

  const prevUserIdRef = useRef<string | null>(null);
  const reauthResolverRef = useRef<((ok: boolean) => void) | null>(null);

  const clearAuthLocal = useCallback(() => {
    setCsrfToken(null);
    setUser(null);
    setSession(null);
    prevUserIdRef.current = null;
    // Clear ALL private TanStack Query caches immediately on logout or 401
    queryClient.clear();
  }, [queryClient]);

  const setAuthenticated = useCallback(
    (auth: AuthenticatedResponse) => {
      if (prevUserIdRef.current && prevUserIdRef.current !== auth.user.id) {
        queryClient.clear();
      }
      prevUserIdRef.current = auth.user.id;
      setCsrfToken(auth.csrf_token);
      setUser(auth.user);
      setSession(auth.session);
    },
    [queryClient],
  );

  const refreshMe = useCallback(async () => {
    try {
      const [meResp, csrfResp] = await Promise.all([api.me(), api.csrf()]);
      if (prevUserIdRef.current && prevUserIdRef.current !== meResp.user.id) {
        queryClient.clear();
      }
      prevUserIdRef.current = meResp.user.id;
      setCsrfToken(csrfResp.csrf_token);
      setUser(meResp.user);
      setSession(meResp.session);
    } catch {
      clearAuthLocal();
    }
  }, [clearAuthLocal, queryClient]);

  const logout = useCallback(async () => {
    try {
      await api.logout();
    } catch {
      // Clear local state even if backend is unreachable
    } finally {
      clearAuthLocal();
    }
  }, [clearAuthLocal]);

  const requestFreshAuth = useCallback(() => {
    setReauthOpen(true);
    return new Promise<boolean>((resolve) => {
      reauthResolverRef.current = resolve;
    });
  }, []);

  const resolveReauth = useCallback((succeeded: boolean) => {
    setReauthOpen(false);
    const fn = reauthResolverRef.current;
    reauthResolverRef.current = null;
    if (fn) fn(succeeded);
  }, []);

  useEffect(() => {
    registerUnauthorizedHandler(clearAuthLocal);
    return () => registerUnauthorizedHandler(null);
  }, [clearAuthLocal]);

  useEffect(() => {
    let active = true;
    void (async () => {
      try {
        const [meResp, csrfResp] = await Promise.all([api.me(), api.csrf()]);
        if (!active) return;
        prevUserIdRef.current = meResp.user.id;
        setCsrfToken(csrfResp.csrf_token);
        setUser(meResp.user);
        setSession(meResp.session);
      } catch {
        if (active) clearAuthLocal();
      } finally {
        if (active) setIsBootstrapping(false);
      }
    })();
    return () => {
      active = false;
    };
  }, [clearAuthLocal]);

  const value = useMemo<AuthContextValue>(
    () => ({
      user,
      session,
      isBootstrapping,
      setAuthenticated,
      refreshMe,
      logout,
      clearAuthLocal,
      reauthOpen,
      requestFreshAuth,
      resolveReauth,
    }),
    [
      user,
      session,
      isBootstrapping,
      setAuthenticated,
      refreshMe,
      logout,
      clearAuthLocal,
      reauthOpen,
      requestFreshAuth,
      resolveReauth,
    ],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used inside AuthProvider");
  return ctx;
}
