import type React from 'react';
import { Suspense, lazy, useEffect } from 'react';
import { BrowserRouter as Router, Navigate, Route, Routes, useLocation } from 'react-router-dom';
import LoginPage from './pages/LoginPage';
import NotFoundPage from './pages/NotFoundPage';
import { ApiErrorAlert, Loading, Shell } from './components/common';
import { AuthProvider, useAuth } from './contexts/AuthContext';
import { useAgentChatStore } from './stores/agentChatStore';
import './App.css';

const HomePage = lazy(() => import('./pages/HomePage'));
const BacktestPage = lazy(() => import('./pages/BacktestPage'));
const SettingsPage = lazy(() => import('./pages/SettingsPage'));
const ChatPage = lazy(() => import('./pages/ChatPage'));
const PortfolioPage = lazy(() => import('./pages/PortfolioPage'));
const ReportFilePage = lazy(() => import('./pages/ReportFilePage'));
const ScreenerPage = lazy(() => import('./pages/ScreenerPage'));

function renderPageRoute(page: React.ReactNode, label: string): React.ReactNode {
  return (
    <Suspense fallback={<Loading label={label} className="min-h-[40vh]" />}>
      {page}
    </Suspense>
  );
}

const AppContent: React.FC = () => {
  const location = useLocation();
  const { authEnabled, loggedIn, isLoading, loadError, refreshStatus } = useAuth();

  useEffect(() => {
    useAgentChatStore.getState().setCurrentRoute(location.pathname);
  }, [location.pathname]);

  if (isLoading) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-base">
        <div className="h-8 w-8 animate-spin rounded-full border-2 border-cyan/20 border-t-cyan" />
      </div>
    );
  }

  if (loadError) {
    return (
      <div className="flex min-h-screen flex-col items-center justify-center gap-4 bg-base px-4">
        <div className="w-full max-w-lg">
          <ApiErrorAlert error={loadError} />
        </div>
        <button
          type="button"
          className="btn-primary"
          onClick={() => void refreshStatus()}
        >
          重试
        </button>
      </div>
    );
  }

  if (authEnabled && !loggedIn) {
    if (location.pathname === '/login') {
      return <LoginPage />;
    }
    const redirect = encodeURIComponent(location.pathname + location.search);
    return <Navigate to={`/login?redirect=${redirect}`} replace />;
  }

  if (location.pathname === '/login') {
    return <Navigate to="/" replace />;
  }

  return (
    <Routes>
      <Route element={<Shell />}>
        <Route path="/" element={renderPageRoute(<HomePage />, '正在加载首页工作台')} />
        <Route path="/screener" element={renderPageRoute(<ScreenerPage />, '正在加载选股工作台')} />
        <Route path="/chat" element={renderPageRoute(<ChatPage />, '正在加载问股工作台')} />
        <Route path="/logs/:filename" element={renderPageRoute(<ReportFilePage />, '正在加载报告文件')} />
        <Route path="/portfolio" element={renderPageRoute(<PortfolioPage />, '正在加载持仓页')} />
        <Route path="/backtest" element={renderPageRoute(<BacktestPage />, '正在加载回测页')} />
        <Route path="/settings" element={renderPageRoute(<SettingsPage />, '正在加载设置页')} />
        <Route path="*" element={<NotFoundPage />} />
      </Route>
      <Route path="/login" element={<LoginPage />} />
    </Routes>
  );
};

const App: React.FC = () => {
  return (
    <Router>
      <AuthProvider>
        <AppContent />
      </AuthProvider>
    </Router>
  );
};

export default App;
