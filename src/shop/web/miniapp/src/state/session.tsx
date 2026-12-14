/* Session: fetches /api/me once, exposes role + display info. Owner screens are
   gated on role === "owner" (decided by the backend, not the frontend). */

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from "react";
import { api, ApiRequestError } from "../lib/api";
import { describeError, type FriendlyError } from "../lib/errors";
import type { Me } from "../lib/types";
import { ensureHostInitData } from "../lib/host";

interface SessionValue {
  me: Me | null;
  loading: boolean;
  error: FriendlyError | null;
  reload: () => void;
}

const SessionContext = createContext<SessionValue | null>(null);

export function SessionProvider({ children }: { children: ReactNode }) {
  const [me, setMe] = useState<Me | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<FriendlyError | null>(null);
  const [nonce, setNonce] = useState(0);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError(null);
    ensureHostInitData()
      .then(() => api.me())
      .then((res) => {
        if (!cancelled) setMe(res);
      })
      .catch((err: unknown) => {
        if (!cancelled) {
          setMe(null);
          setError(
            describeError(
              err instanceof ApiRequestError ? err : new Error("network"),
            ),
          );
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [nonce]);

  const reload = useCallback(() => setNonce((n) => n + 1), []);

  const value = useMemo<SessionValue>(
    () => ({ me, loading, error, reload }),
    [me, loading, error, reload],
  );

  return (
    <SessionContext.Provider value={value}>{children}</SessionContext.Provider>
  );
}

export function useSession(): SessionValue {
  const ctx = useContext(SessionContext);
  if (!ctx) throw new Error("useSession must be used inside SessionProvider");
  return ctx;
}
