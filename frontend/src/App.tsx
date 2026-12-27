import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { Route, Routes } from "react-router";
import { api, session } from "./lib/api";
import { UserContext } from "./lib/hooks";
import type { User } from "./lib/types";
import { Alerts } from "./pages/Alerts";
import { Anomalies } from "./pages/Anomalies";
import { Compare } from "./pages/Compare";
import { Datasets } from "./pages/Datasets";
import { Drift } from "./pages/Drift";
import { Explain } from "./pages/Explain";
import { Login } from "./pages/Login";
import { ModelDetail } from "./pages/ModelDetail";
import { Models } from "./pages/Models";
import { Overview } from "./pages/Overview";
import { PerformancePage } from "./pages/Performance";
import { Predictions } from "./pages/Predictions";
import { Reports } from "./pages/Reports";
import { Settings } from "./pages/Settings";
import { Shell } from "./Shell";
import { Empty, ErrorNote, Skeleton } from "./ui";

export function App() {
  const client = useQueryClient();
  const [signedIn, setSignedIn] = useState(() => session.get() !== null);
  const me = useQuery({
    queryKey: ["me"],
    queryFn: () => api.get<User>("/auth/me"),
    enabled: signedIn,
  });
  useEffect(() => {
    const out = () => {
      client.clear();
      setSignedIn(false);
    };
    window.addEventListener("modelpulse:signed-out", out);
    return () => window.removeEventListener("modelpulse:signed-out", out);
  }, [client]);

  if (!signedIn) return <Login onSignedIn={() => setSignedIn(true)} />;
  if (!me.data)
    return (
      <main className="mx-auto max-w-md p-10">
        {me.error ? <ErrorNote error={me.error} onRetry={() => void me.refetch()} /> : <Skeleton />}
      </main>
    );
  return (
    <UserContext value={me.data}>
      <Shell>
        <Routes>
          <Route index element={<Overview />} />
          <Route path="models" element={<Models />} />
          <Route path="models/:id" element={<ModelDetail />} />
          <Route path="datasets" element={<Datasets />} />
          <Route path="drift" element={<Drift />} />
          <Route path="performance" element={<PerformancePage />} />
          <Route path="predictions" element={<Predictions />} />
          <Route path="anomalies" element={<Anomalies />} />
          <Route path="explain" element={<Explain />} />
          <Route path="compare" element={<Compare />} />
          <Route path="alerts" element={<Alerts />} />
          <Route path="reports" element={<Reports />} />
          <Route path="settings" element={<Settings />} />
          <Route
            path="*"
            element={<Empty title="This page does not exist">Choose a page from the menu.</Empty>}
          />
        </Routes>
      </Shell>
    </UserContext>
  );
}
