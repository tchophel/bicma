import { ConfirmProvider } from "./components/Confirm";
import { Suspense, lazy } from "react";
import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";
import { AuthProvider, useAuth } from "./auth";
import { ToastProvider } from "./components/Toast";
import { GlobalLoader, Loader } from "./components/Loader";
import { PublicLayout, StaffLayout } from "./components/Layout";
import { Home } from "./pages/public/Home";
import { NotFound } from "./pages/public/NotFound";
import { Login } from "./pages/staff/Login";
import { NdiReturn } from "./pages/staff/NdiReturn";
import { GoogleCallback } from "./pages/staff/GoogleCallback";

const FormBuilderPage = lazy(() => import("./pages/staff/FormBuilder").then((m) => ({ default: m.FormBuilderPage })));
const PasswordRecovery = lazy(() => import("./pages/staff/PasswordRecovery").then((m) => ({ default: m.PasswordRecovery })));
const Help = lazy(() => import("./pages/staff/Help").then((m) => ({ default: m.Help })));
const Submit = lazy(() => import("./pages/public/Submit").then((m) => ({ default: m.Submit })));
const Submitted = lazy(() => import("./pages/public/Submit").then((m) => ({ default: m.Submitted })));
const Track = lazy(() => import("./pages/public/Track").then((m) => ({ default: m.Track })));
const Vdp = lazy(() => import("./pages/public/Vdp").then((m) => ({ default: m.Vdp })));
const Categories = lazy(() => import("./pages/staff/Categories").then((m) => ({ default: m.Categories })));
const ComplaintView = lazy(() => import("./pages/staff/ComplaintView").then((m) => ({ default: m.ComplaintView })));
const Complaints = lazy(() => import("./pages/staff/Complaints").then((m) => ({ default: m.Complaints })));
const DashboardPage = lazy(() => import("./pages/staff/Dashboard").then((m) => ({ default: m.DashboardPage })));
const Divisions = lazy(() => import("./pages/staff/Divisions").then((m) => ({ default: m.Divisions })));
const Dzongkhags = lazy(() => import("./pages/staff/Dzongkhags").then((m) => ({ default: m.Dzongkhags })));
const Profile = lazy(() => import("./pages/staff/Profile").then((m) => ({ default: m.Profile })));
const Register = lazy(() => import("./pages/staff/Register").then((m) => ({ default: m.Register })));
const SettingsPage = lazy(() => import("./pages/staff/Settings").then((m) => ({ default: m.SettingsPage })));
const WorkflowPage = lazy(() => import("./pages/staff/Workflow").then((m) => ({ default: m.WorkflowPage })));
const Users = lazy(() => import("./pages/staff/Users").then((m) => ({ default: m.Users })));
const Reports = lazy(() => import("./pages/staff/Reports").then((m) => ({ default: m.Reports })));
const Permissions = lazy(() => import("./pages/staff/Permissions").then((m) => ({ default: m.Permissions })));
const Uploads = lazy(() => import("./pages/staff/Uploads").then((m) => ({ default: m.Uploads })));
const Logs = lazy(() => import("./pages/staff/Logs").then((m) => ({ default: m.Logs })));
const Roles = lazy(() => import("./pages/staff/MasterPage").then((m) => ({ default: m.Roles })));
const CableTv = lazy(() => import("./pages/staff/CableTv").then((m) => ({ default: m.CableTv })));
const Channels = lazy(() => import("./pages/staff/MasterPage").then((m) => ({ default: m.Channels })));
const ClosureReasons = lazy(() => import("./pages/staff/MasterPage").then((m) => ({ default: m.ClosureReasons })));
const Gewogs = lazy(() => import("./pages/staff/MasterPage").then((m) => ({ default: m.Gewogs })));
const Languages = lazy(() => import("./pages/staff/MasterPage").then((m) => ({ default: m.Languages })));
const Outcomes = lazy(() => import("./pages/staff/MasterPage").then((m) => ({ default: m.Outcomes })));
const Priorities = lazy(() => import("./pages/staff/MasterPage").then((m) => ({ default: m.Priorities })));
const ProviderTypes = lazy(() => import("./pages/staff/MasterPage").then((m) => ({ default: m.ProviderTypes })));
const Providers = lazy(() => import("./pages/staff/MasterPage").then((m) => ({ default: m.Providers })));

function AdminOnly({ children }: { children: JSX.Element }) {
  const { user } = useAuth();
  return user?.base_role === "super_admin" ? children : <Navigate to="/staff/dashboard" replace />;
}

export default function App() {
  return (
    <ToastProvider>
    <ConfirmProvider>
    <AuthProvider>
      <GlobalLoader />
      <BrowserRouter>
        <Suspense fallback={<Loader label="Loading" />}>
        <Routes>
          <Route element={<PublicLayout />}>
            <Route index element={<Home />} />
            <Route path="submit" element={<Submit />} />
            <Route path="submitted" element={<Submitted />} />
            <Route path="track" element={<Track />} />
            <Route path="vulnerability-disclosure-policy" element={<Vdp />} />
            <Route path="help" element={<Navigate to="/staff/help" replace />} />
            <Route path="staff" element={<Login />} />
            <Route path="ndi/return" element={<NdiReturn />} />
            <Route path="staff/login/ndi" element={<NdiReturn />} />
            <Route path="staff/login/google" element={<GoogleCallback />} />
            <Route path="staff/forgot-password" element={<PasswordRecovery key="request" />} />
            <Route path="staff/reset-password/:uid/:token" element={<PasswordRecovery key="reset" reset />} />
            <Route path="*" element={<NotFound />} />
          </Route>
          <Route path="staff" element={<StaffLayout />}>
            <Route path="profile" element={<Profile />} />
            <Route path="help" element={<AdminOnly><Help /></AdminOnly>} />
            <Route path="settings" element={<AdminOnly><SettingsPage /></AdminOnly>} />
            <Route path="workflow" element={<AdminOnly><WorkflowPage /></AdminOnly>} />
            <Route path="dashboard" element={<DashboardPage />} />
            <Route path="complaints" element={<Complaints />} />
            <Route path="complaints/:id" element={<ComplaintView />} />
            <Route path="register" element={<Register />} />
            <Route path="users" element={<AdminOnly><Users /></AdminOnly>} />
            <Route path="dzongkhags" element={<AdminOnly><Dzongkhags /></AdminOnly>} />
            <Route path="divisions" element={<AdminOnly><Divisions /></AdminOnly>} />
            <Route path="categories" element={<AdminOnly><Categories /></AdminOnly>} />
            <Route path="form-builder" element={<AdminOnly><FormBuilderPage /></AdminOnly>} />
            <Route path="roles" element={<AdminOnly><Roles /></AdminOnly>} />
            <Route path="uploads" element={<AdminOnly><Uploads /></AdminOnly>} />
            <Route path="permissions" element={<AdminOnly><Permissions /></AdminOnly>} />
            <Route path="reports" element={<Reports />} />
            <Route path="cable-tv" element={<AdminOnly><CableTv /></AdminOnly>} />
            <Route path="gewogs" element={<AdminOnly><Gewogs /></AdminOnly>} />
            <Route path="channels" element={<AdminOnly><Channels /></AdminOnly>} />
            <Route path="languages" element={<AdminOnly><Languages /></AdminOnly>} />
            <Route path="providers" element={<AdminOnly><Providers /></AdminOnly>} />
            <Route path="provider-types" element={<AdminOnly><ProviderTypes /></AdminOnly>} />
            <Route path="priorities" element={<AdminOnly><Priorities /></AdminOnly>} />
            <Route path="outcomes" element={<AdminOnly><Outcomes /></AdminOnly>} />
            <Route path="closure-reasons" element={<AdminOnly><ClosureReasons /></AdminOnly>} />
            <Route path="logs" element={<AdminOnly><Logs /></AdminOnly>} />
            <Route path="audit" element={<Navigate to="/staff/logs?tab=audit" replace />} />
          </Route>
        </Routes>
        </Suspense>
      </BrowserRouter>
    </AuthProvider>
    </ConfirmProvider>
    </ToastProvider>
  );
}
