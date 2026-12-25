import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { AuthProvider, useAuth } from "./AuthContext";
import { HeartbeatProvider } from "./HeartbeatContext";
import { ThemeProvider } from "./ThemeContext";
import { TransferProvider } from "./TransferContext";
import { AppShell } from "../components/AppShell";
import { LoadingState } from "../components/StateViews";
import { LoginPage } from "../features/auth/LoginPage";
import { DashboardPage } from "../features/dashboard/DashboardPage";
import { FilesPage } from "../features/files/FilesPage";
import { RecentFilesPage } from "../features/recent/RecentFilesPage";
import { SettingsPage } from "../features/settings/SettingsPage";
import { PublicSharePage } from "../features/shares/PublicSharePage";
import { SharedFoldersPage } from "../features/shared/SharedFoldersPage";
import { TrashPage } from "../features/trash/TrashPage";
import { UsersPage } from "../features/users/UsersPage";

export function createQueryClient(): QueryClient {
  return new QueryClient({
    defaultOptions: {
      queries: {
        retry: 1,
        staleTime: 10_000,
        refetchOnWindowFocus: false,
      },
    },
  });
}

function ProtectedRoutes() {
  const { user, isBootstrapping } = useAuth();
  if (isBootstrapping) {
    return (
      <div className="flex min-h-screen items-center justify-center p-6">
        <LoadingState label="Checking session..." />
      </div>
    );
  }
  if (!user) {
    return <Navigate to="/login" replace />;
  }

  return (
    <AppShell>
      <Routes>
        <Route path="/dashboard" element={<DashboardPage />} />
        <Route path="/files" element={<FilesPage />} />
        <Route path="/shared" element={<SharedFoldersPage />} />
        <Route path="/recent" element={<RecentFilesPage />} />
        <Route path="/trash" element={<TrashPage />} />
        <Route path="/users" element={<UsersPage />} />
        <Route path="/settings" element={<SettingsPage />} />
        <Route path="*" element={<Navigate to="/dashboard" replace />} />
      </Routes>
    </AppShell>
  );
}

export function AppRoutes() {
  return (
    <Routes>
      <Route path="/login" element={<LoginPage />} />
      <Route path="/s/:token" element={<PublicSharePage />} />
      <Route path="/*" element={<ProtectedRoutes />} />
    </Routes>
  );
}

const defaultQueryClient = createQueryClient();

export function App() {
  return (
    <QueryClientProvider client={defaultQueryClient}>
      <ThemeProvider>
        <AuthProvider>
          <HeartbeatProvider>
            <TransferProvider>
              <BrowserRouter>
                <AppRoutes />
              </BrowserRouter>
            </TransferProvider>
          </HeartbeatProvider>
        </AuthProvider>
      </ThemeProvider>
    </QueryClientProvider>
  );
}
