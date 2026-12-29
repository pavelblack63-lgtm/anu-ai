import { useQuery } from "@tanstack/react-query";
import { lazy, Suspense, useEffect, useState } from "react";
import { Navigate, Route, Routes } from "react-router-dom";

import { AppLayout } from "@/components/layout/AppLayout";
import { AnalysisPage } from "@/pages/Analysis";
import { AnalyticsPage } from "@/pages/Analytics";
import { AssistantPage } from "@/pages/Assistant";
import { AuditPage } from "@/pages/Audit";
import { DashboardPage } from "@/pages/Dashboard";
import { HistoryPage } from "@/pages/History";
import { LoginPage } from "@/pages/Login";
import { MediaPage } from "@/pages/Media";
import { NotFoundPage } from "@/pages/NotFound";
import { AgentsPage } from "@/pages/Agents";
import { ContentPlanPage } from "@/pages/ContentPlan";
import { IdeasPage } from "@/pages/Ideas";
import { GiveawaysPage } from "@/pages/Giveaways";
import { KnowledgePage } from "@/pages/Knowledge";
import { ModelsPage } from "@/pages/Models";
import { ResearchPage } from "@/pages/Research";
import { SettingsPage } from "@/pages/Settings";
import { apiRequest } from "@/lib/api";
import { useAuthStore } from "@/stores/auth";
import type { PublicSettings, User } from "@/types";

// TipTap тяжёлый: грузим редактор и календарь отдельными чанками
const PostsPage = lazy(() =>
  import("@/pages/Posts").then((module) => ({ default: module.PostsPage })),
);
const CalendarPage = lazy(() =>
  import("@/pages/Calendar").then((module) => ({ default: module.CalendarPage })),
);

function FullScreenLoading() {
  return (
    <div className="grid min-h-screen place-items-center text-sm text-muted-foreground">
      <div className="flex items-center gap-2">
        <span className="h-4 w-4 animate-spin rounded-full border-2 border-muted-foreground/40 border-t-transparent" />
        Загрузка MANU AI…
      </div>
    </div>
  );
}

function ProtectedLayout() {
  const token = useAuthStore((state) => state.token);
  const setUser = useAuthStore((state) => state.setUser);
  const logout = useAuthStore((state) => state.logout);
  const [mobileOpen, setMobileOpen] = useState(false);

  const settings = useQuery({
    queryKey: ["public-settings"],
    queryFn: () => apiRequest<PublicSettings>("/settings/public"),
    staleTime: 60_000,
  });

  const me = useQuery({
    queryKey: ["me", token],
    queryFn: () => apiRequest<User>("/auth/me"),
    enabled: Boolean(token),
    retry: false,
  });

  useEffect(() => {
    if (me.data) setUser(me.data);
  }, [me.data, setUser]);

  useEffect(() => {
    if (me.isError) logout();
  }, [me.isError, logout]);

  if (settings.isLoading) return <FullScreenLoading />;

  if (settings.data?.auth_required && !token) {
    return <Navigate to="/login" replace />;
  }

  return (
    <AppLayout
      mobileOpen={mobileOpen}
      onOpenMobile={() => setMobileOpen(true)}
      onCloseMobile={() => setMobileOpen(false)}
    />
  );
}

export function App() {
  return (
    <Suspense fallback={<FullScreenLoading />}>
      <Routes>
        <Route path="/login" element={<LoginPage />} />
        <Route element={<ProtectedLayout />}>
          <Route index element={<DashboardPage />} />
          <Route path="history" element={<HistoryPage />} />
          <Route path="analysis" element={<AnalysisPage />} />
          <Route path="analytics" element={<AnalyticsPage />} />
          <Route path="posts" element={<PostsPage />} />
          <Route path="calendar" element={<CalendarPage />} />
          <Route path="content-plan" element={<ContentPlanPage />} />
          <Route path="research" element={<ResearchPage />} />
          <Route path="knowledge" element={<KnowledgePage />} />
          <Route path="ideas" element={<IdeasPage />} />
          <Route path="giveaways" element={<GiveawaysPage />} />
          <Route path="agents" element={<AgentsPage />} />
          <Route path="models" element={<ModelsPage />} />
          <Route path="assistant" element={<AssistantPage />} />
          <Route path="media" element={<MediaPage />} />
          <Route path="audit" element={<AuditPage />} />
          <Route path="settings" element={<SettingsPage />} />
          <Route path="*" element={<NotFoundPage />} />
        </Route>
      </Routes>
    </Suspense>
  );
}
