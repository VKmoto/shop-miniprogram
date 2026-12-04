import type { ReactNode } from "react";
import { EmptyState } from "./EmptyState";
import { ErrorState } from "./ErrorState";
import { SkeletonList } from "./Skeleton";

interface ScreenStateArgs<T> {
  loading: boolean;
  error: { title?: string; message: string; fatal?: boolean } | null;
  data: T | null;
  /** Returns true when data is present but empty. */
  isEmpty?: (data: T) => boolean;
  skeleton?: ReactNode;
  empty: (reload: () => void) => ReactNode;
  content: (data: T) => ReactNode;
  reload: () => void;
}

/** Renders exactly one of: loading (skeleton) / error / empty / content. */
export function ScreenState<T>({
  loading,
  error,
  data,
  isEmpty,
  skeleton,
  empty,
  content,
  reload,
}: ScreenStateArgs<T>) {
  if (loading) return <>{skeleton ?? <SkeletonList />}</>;
  if (error)
    return (
      <ErrorState title={error.title} message={error.message} fatal={error.fatal} onRetry={reload} />
    );
  if (data === null || (isEmpty && isEmpty(data))) return <>{empty(reload)}</>;
  return <>{content(data)}</>;
}

export { EmptyState };
