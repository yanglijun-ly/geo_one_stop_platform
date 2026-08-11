import { Navigate, Outlet, useLocation } from 'react-router-dom';

import { isLoggedIn } from '@/auth/storage';

/** 未登录跳转到登录页，并带上回跳地址。 */
export default function RequireAuth() {
  const location = useLocation();
  if (!isLoggedIn()) {
    const redirect = encodeURIComponent(`${location.pathname}${location.search}`);
    return <Navigate to={`/login?redirect=${redirect}`} replace />;
  }
  return <Outlet />;
}
