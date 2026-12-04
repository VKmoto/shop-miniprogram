import { useCallback, useEffect, useRef, useState } from "react";
import { describeError, type FriendlyError } from "../lib/errors";

export interface UseApiState<T> {
  data: T | null;
  loading: boolean;
  error: FriendlyError | null;
  reload: () => void;
}

/**
 * Generic loader with the four required UI states (loading / empty / error /
 * content) — empty is derived by the consumer from `data`. `deps` behaves like
 * useEffect deps; changing them re-fetches. Stale responses are ignored.
 */
export function useApi<T>(
  fetcher: () => Promise<T>,
  deps: ReadonlyArray<unknown> = [],
): UseApiState<T> {
  const [data, setData] = useState<T | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<FriendlyError | null>(null);
  const [nonce, setNonce] = useState(0);
  const seq = useRef(0);
  const fetcherRef = useRef(fetcher);
  fetcherRef.current = fetcher;

  useEffect(() => {
    const mySeq = ++seq.current;
    let cancelled = false;
    setLoading(true);
    setError(null);
    fetcherRef
      .current()
      .then((res) => {
        if (!cancelled && mySeq === seq.current) setData(res);
      })
      .catch((err: unknown) => {
        if (!cancelled && mySeq === seq.current) {
          setData(null);
          setError(describeError(err));
        }
      })
      .finally(() => {
        if (!cancelled && mySeq === seq.current) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [...deps, nonce]);

  const reload = useCallback(() => setNonce((n) => n + 1), []);

  return { data, loading, error, reload };
}
