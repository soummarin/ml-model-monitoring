import {
  keepPreviousData,
  useMutation,
  useQuery,
  useQueryClient,
  type QueryKey,
} from "@tanstack/react-query";
import { createContext, useCallback, useContext, useMemo } from "react";
import { useSearchParams } from "react-router";
import { api } from "./api";
import type { Model, Page, Run, User, Version } from "./types";

export const UserContext = createContext<User | null>(null);
export function useUser() {
  const user = useContext(UserContext);
  return {
    user,
    canEdit: user?.role === "admin" || user?.role === "engineer",
    isAdmin: user?.role === "admin",
  };
}

export const useModels = () =>
  useQuery({ queryKey: ["models"], queryFn: () => api.get<Model[]>("/models") });

/** Reads and writes several URL parameters, so every view can be linked and reloaded. */
export function useParamsState() {
  const [params, setParams] = useSearchParams();
  const set = useCallback(
    (next: Record<string, string | null>) =>
      setParams(
        (prev) => {
          const p = new URLSearchParams(prev);
          for (const [k, v] of Object.entries(next)) {
            if (v === null || v === "") p.delete(k);
            else p.set(k, v);
          }
          return p;
        },
        { replace: true },
      ),
    [setParams],
  );
  return [params, set] as const;
}

/** The version in the URL, or the first active one. */
export function useSelectedVersion() {
  const models = useModels();
  const [params] = useParamsState();
  const id = params.get("v");
  const picked = useMemo(() => {
    const all = (models.data ?? []).flatMap((m) =>
      m.versions.map((v) => ({ model: m, version: v })),
    );
    return (
      all.find((x) => x.version.id === id) ??
      all.find((x) => x.version.is_active && x.model.is_active) ??
      all[0] ??
      null
    );
  }, [models.data, id]);
  return { models, picked };
}
export type Picked = { model: Model; version: Version };

const unfinished = (r: Run) => r.status === "queued" || r.status === "running";

export const useRuns = (versionId: string) =>
  useQuery({
    queryKey: ["runs", versionId],
    queryFn: () => api.get<Page<Run>>(`/versions/${versionId}/runs`, { limit: 40 }),
    // Poll only while something is actually in progress.
    refetchInterval: (q) => (q.state.data?.items.some(unfinished) ? 1500 : false),
    placeholderData: keepPreviousData,
  });

export function useAction<A, R>(fn: (a: A) => Promise<R>, invalidates: QueryKey[]) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: fn,
    onSuccess: () => {
      for (const queryKey of invalidates) void client.invalidateQueries({ queryKey });
    },
  });
}
