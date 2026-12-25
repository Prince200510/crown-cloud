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
import { ApiError, api } from "../api/client";
import { useAuth } from "./AuthContext";

export type ConnectionStatus =
  | "connected"
  | "reconnecting"
  | "disconnected"
  | "storage_unavailable"
  | "server_error";

export interface HeartbeatState {
  status: ConnectionStatus;
  stale: boolean;
  lastReceivedAt: string | null;
  serverTime: string | null;
  consecutiveMisses: number;
  pollNow: () => void;
}

const BASE_INTERVAL_MS = 15_000;
const MAX_BACKOFF_MS = 60_000;

const HeartbeatContext = createContext<HeartbeatState | null>(null);

export function HeartbeatProvider({ children }: { children: ReactNode }) {
  const { user, clearAuthLocal } = useAuth();
  const [status, setStatus] = useState<ConnectionStatus>("connected");
  const [stale, setStale] = useState(false);
  const [lastReceivedAt, setLastReceivedAt] = useState<string | null>(null);
  const [serverTime, setServerTime] = useState<string | null>(null);
  const [consecutiveMisses, setConsecutiveMisses] = useState(0);

  const missesRef = useRef(0);
  const timerRef = useRef<number | null>(null);
  const abortRef = useRef<AbortController | null>(null);

  const clearTimer = () => {
    if (timerRef.current !== null) {
      window.clearTimeout(timerRef.current);
      timerRef.current = null;
    }
    if (abortRef.current) {
      abortRef.current.abort();
      abortRef.current = null;
    }
  };

  const runPoll = useCallback(async () => {
    if (!user) return;
    if (typeof document !== "undefined" && document.visibilityState === "hidden") {
      return;
    }

    const ctrl = new AbortController();
    abortRef.current = ctrl;

    let nextDelay = BASE_INTERVAL_MS;
    try {
      const res = await api.heartbeat(ctrl.signal);
      missesRef.current = 0;
      setConsecutiveMisses(0);
      setStatus("connected");
      setStale(false);
      setLastReceivedAt(new Date().toISOString());
      setServerTime(res.server_time);
    } catch (err) {
      if (ctrl.signal.aborted) return;
      if (err instanceof ApiError) {
        if (err.status === 401) {
          clearAuthLocal();
          return;
        }
        if (err.status === 503 && err.code === "storage_unavailable") {
          missesRef.current += 1;
          setConsecutiveMisses(missesRef.current);
          setStatus("storage_unavailable");
          setStale(true);
        } else if (err.status >= 500 && err.status !== 502 && err.status !== 504) {
          missesRef.current += 1;
          setConsecutiveMisses(missesRef.current);
          setStatus("server_error");
          setStale(true);
        } else {
          missesRef.current += 1;
          setConsecutiveMisses(missesRef.current);
          setStatus(missesRef.current >= 3 ? "disconnected" : "reconnecting");
          setStale(true);
        }
      } else {
        missesRef.current += 1;
        setConsecutiveMisses(missesRef.current);
        setStatus(missesRef.current >= 3 ? "disconnected" : "reconnecting");
        setStale(true);
      }

      const exp = Math.min(MAX_BACKOFF_MS, BASE_INTERVAL_MS * 2 ** Math.min(missesRef.current, 2));
      const jitter = Math.floor(Math.random() * 2000);
      nextDelay = Math.min(MAX_BACKOFF_MS, exp + jitter);
    }

    if (user && (typeof document === "undefined" || document.visibilityState !== "hidden")) {
      timerRef.current = window.setTimeout(() => {
        void runPoll();
      }, nextDelay);
    }
  }, [user, clearAuthLocal]);

  const pollNow = useCallback(() => {
    clearTimer();
    void runPoll();
  }, [runPoll]);

  useEffect(() => {
    if (!user) {
      clearTimer();
      missesRef.current = 0;
      setConsecutiveMisses(0);
      setStatus("connected");
      setStale(false);
      setLastReceivedAt(null);
      setServerTime(null);
      return;
    }

    void runPoll();

    const onVisibilityChange = () => {
      if (document.visibilityState === "visible") {
        clearTimer();
        void runPoll();
      } else {
        clearTimer();
      }
    };

    document.addEventListener("visibilitychange", onVisibilityChange);
    return () => {
      document.removeEventListener("visibilitychange", onVisibilityChange);
      clearTimer();
    };
  }, [user, runPoll]);

  const value = useMemo<HeartbeatState>(
    () => ({
      status,
      stale,
      lastReceivedAt,
      serverTime,
      consecutiveMisses,
      pollNow,
    }),
    [status, stale, lastReceivedAt, serverTime, consecutiveMisses, pollNow],
  );

  return <HeartbeatContext.Provider value={value}>{children}</HeartbeatContext.Provider>;
}

export function useHeartbeat(): HeartbeatState {
  const ctx = useContext(HeartbeatContext);
  if (!ctx) throw new Error("useHeartbeat must be used inside HeartbeatProvider");
  return ctx;
}
