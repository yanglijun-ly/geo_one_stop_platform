import { Navigate, Route, Routes } from 'react-router-dom';

import RequireAuth from '@/auth/RequireAuth';
import { isLoggedIn } from '@/auth/storage';
import MainLayout from '@/layouts/MainLayout';
import DashboardPage from '@/pages/Dashboard';
import WriterPage from '@/pages/Writer';
import ArticleListPage from '@/pages/Articles/List';
import ArticleEditorPage from '@/pages/Articles/Editor';
import PublishPage from '@/pages/Publish';
import PublishTasksPage from '@/pages/Publish/Tasks';
import GeoTaskListPage from '@/pages/Geo/List';
import GeoBoardPage from '@/pages/Geo/Board';
import GeoTaskDetailPage from '@/pages/Geo/Detail';
import SettingsPage from '@/pages/Settings';
import LoginPage from '@/pages/Login';

function LoginRoute() {
  if (isLoggedIn()) {
    return <Navigate to="/dashboard" replace />;
  }
  return <LoginPage />;
}

export default function App() {
  return (
    <Routes>
      <Route path="/login" element={<LoginRoute />} />
      <Route element={<RequireAuth />}>
        <Route path="/" element={<MainLayout />}>
          <Route index element={<Navigate to="/dashboard" replace />} />
          <Route path="dashboard" element={<DashboardPage />} />
          <Route path="writer" element={<WriterPage />} />
          <Route path="articles" element={<ArticleListPage />} />
          <Route path="articles/:id" element={<ArticleEditorPage />} />
          <Route path="publish" element={<PublishPage />} />
          <Route path="publish/tasks" element={<PublishTasksPage />} />
          <Route path="geo" element={<GeoTaskListPage />} />
          <Route path="geo/board" element={<GeoBoardPage />} />
          <Route path="geo/:id" element={<GeoTaskDetailPage />} />
          <Route path="settings" element={<SettingsPage />} />
          <Route path="*" element={<Navigate to="/dashboard" replace />} />
        </Route>
      </Route>
    </Routes>
  );
}
