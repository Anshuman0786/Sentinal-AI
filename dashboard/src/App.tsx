import { lazy, Suspense } from "react";
import { BrowserRouter, Navigate, Outlet, Route, Routes, useLocation } from "react-router-dom";
import { AppLayout, PublicLayout } from "./components/Layout";
import { PixelLoader } from "./components/PixelLoader";
import { AuthProvider, useAuth } from "./context/AuthContext";
import { ThemeProvider } from "./context/ThemeContext";
import { WorkspaceProvider } from "./context/WorkspaceContext";

// Public pages
const LandingPage = lazy(() => import("./pages/public/LandingPage"));
const DocsPage = lazy(() => import("./pages/public/DocsPage"));
const PricingPage = lazy(() => import("./pages/public/PricingPage"));
const LoginPage = lazy(() => import("./pages/public/LoginPage"));
const RegisterPage = lazy(() => import("./pages/public/RegisterPage"));
const ForgotPasswordPage = lazy(() => import("./pages/public/ForgotPasswordPage"));
const ResetPasswordPage = lazy(() => import("./pages/public/ResetPasswordPage"));
const VerifyEmailPage = lazy(() => import("./pages/public/VerifyEmailPage"));
const AcceptInvitePage = lazy(() => import("./pages/public/AcceptInvitePage"));
// Observe
const OverviewPage = lazy(() => import("./pages/app/OverviewPage"));
const ServicesPage = lazy(() => import("./pages/app/ServicesPage"));
const ServiceDetailPage = lazy(() => import("./pages/app/ServiceDetailPage"));
const ServiceMapPage = lazy(() => import("./pages/app/ServiceMapPage"));
const LivePage = lazy(() => import("./pages/app/LivePage"));
const MetricsPage = lazy(() => import("./pages/app/MetricsPage"));
const LogsPage = lazy(() => import("./pages/app/LogsPage"));
const TracesPage = lazy(() => import("./pages/app/TracesPage"));
const TraceDetailPage = lazy(() => import("./pages/app/TraceDetailPage"));
// Investigate
const IncidentsPage = lazy(() => import("./pages/app/IncidentsPage"));
const IncidentDetailPage = lazy(() => import("./pages/app/IncidentDetailPage"));
const AnomaliesPage = lazy(() => import("./pages/app/AnomaliesPage"));
const ReportsPage = lazy(() => import("./pages/app/ReportsPage"));
const FeedbackPage = lazy(() => import("./pages/app/FeedbackPage"));
// Configure
const IntegrationsPage = lazy(() => import("./pages/app/IntegrationsPage"));
const ApiKeysPage = lazy(() => import("./pages/app/ApiKeysPage"));
const AlertRulesPage = lazy(() => import("./pages/app/AlertRulesPage"));
const NotificationsPage = lazy(() => import("./pages/app/NotificationsPage"));
const RunbooksPage = lazy(() => import("./pages/app/RunbooksPage"));
const ModelsPage = lazy(() => import("./pages/app/ModelsPage"));
// Organization
const TeamPage = lazy(() => import("./pages/app/TeamPage"));
const UsagePage = lazy(() => import("./pages/app/UsagePage"));
const OrgSettingsPage = lazy(() => import("./pages/app/OrgSettingsPage"));
const SystemPage = lazy(() => import("./pages/app/SystemPage"));
const AccountPage = lazy(() => import("./pages/app/AccountPage"));

function RequireAuth() {
  const { user } = useAuth();
  const location = useLocation();
  if (user === undefined) return <PixelLoader label="RESTORING SESSION..." />;
  if (user === null) return <Navigate to="/login" replace state={{ from: location.pathname + location.search }} />;
  return (
    <WorkspaceProvider>
      <Outlet />
    </WorkspaceProvider>
  );
}

export default function App() {
  return (
    <ThemeProvider>
      <AuthProvider>
        <BrowserRouter>
          <Suspense fallback={<PixelLoader label="LOADING..." />}>
            <Routes>
              <Route element={<PublicLayout />}>
                <Route path="/" element={<LandingPage />} />
                <Route path="/docs" element={<DocsPage />} />
                <Route path="/pricing" element={<PricingPage />} />
                <Route path="/login" element={<LoginPage />} />
                <Route path="/register" element={<RegisterPage />} />
                <Route path="/forgot-password" element={<ForgotPasswordPage />} />
                <Route path="/reset-password" element={<ResetPasswordPage />} />
                <Route path="/verify-email" element={<VerifyEmailPage />} />
                <Route path="/accept-invite" element={<AcceptInvitePage />} />
              </Route>
              <Route element={<RequireAuth />}>
                <Route path="/app" element={<AppLayout />}>
                  <Route index element={<OverviewPage />} />
                  <Route path="services" element={<ServicesPage />} />
                  <Route path="services/:name" element={<ServiceDetailPage />} />
                  <Route path="map" element={<ServiceMapPage />} />
                  <Route path="live" element={<LivePage />} />
                  <Route path="metrics" element={<MetricsPage />} />
                  <Route path="logs" element={<LogsPage />} />
                  <Route path="traces" element={<TracesPage />} />
                  <Route path="traces/:traceId" element={<TraceDetailPage />} />
                  <Route path="incidents" element={<IncidentsPage />} />
                  <Route path="incidents/history" element={<IncidentsPage history />} />
                  <Route path="incidents/:id" element={<IncidentDetailPage />} />
                  <Route path="anomalies" element={<AnomaliesPage />} />
                  <Route path="reports" element={<ReportsPage />} />
                  <Route path="feedback" element={<FeedbackPage />} />
                  <Route path="integrations" element={<IntegrationsPage />} />
                  <Route path="keys" element={<ApiKeysPage />} />
                  <Route path="alert-rules" element={<AlertRulesPage />} />
                  <Route path="notifications" element={<NotificationsPage />} />
                  <Route path="runbooks" element={<RunbooksPage />} />
                  <Route path="models" element={<ModelsPage />} />
                  <Route path="team" element={<TeamPage />} />
                  <Route path="usage" element={<UsagePage />} />
                  <Route path="settings" element={<OrgSettingsPage />} />
                  <Route path="system" element={<SystemPage />} />
                  <Route path="account" element={<AccountPage />} />
                </Route>
              </Route>
              <Route path="*" element={<Navigate to="/" replace />} />
            </Routes>
          </Suspense>
        </BrowserRouter>
      </AuthProvider>
    </ThemeProvider>
  );
}
