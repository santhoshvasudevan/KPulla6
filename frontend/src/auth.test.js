import { createElement } from 'react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { act, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import * as api from './api';
import { AuthProvider, useAuth } from './authContext';
import { PortfolioProvider } from './portfolioContext';
import Dashboard from './pages/Dashboard';
import samplePortfolioMetricSheetPayload from './components/metricSheet/fixtures/samplePortfolioMetricSheetPayload';

describe('API auth handling', () => {
  beforeEach(() => {
    global.fetch = vi.fn();
    api.invalidateDashboardSummaryCache();
    api.setUnauthorizedHandler(null);
  });

  it('fetchCurrentUser calls auth me endpoint with credentials', async () => {
    global.fetch.mockResolvedValueOnce({
      ok: true,
      json: async () => ({ id: 1, username: 'demo', email: 'demo@example.com' }),
    });
    await api.fetchCurrentUser();
    const [, opts] = global.fetch.mock.calls[0];
    expect(global.fetch.mock.calls[0][0]).toContain('/api/v1/auth/me');
    expect(opts.credentials).toBe('include');
  });

  it('401 handling invokes unauthorized handler', async () => {
    const handler = vi.fn();
    api.setUnauthorizedHandler(handler);
    global.fetch.mockResolvedValueOnce({
      ok: false,
      status: 401,
      json: async () => ({ detail: 'Authentication credentials were not provided.' }),
    });
    await expect(api.fetchPortfolios()).rejects.toThrow();
    expect(handler).toHaveBeenCalled();
  });

  it('register surfaces backend field validation errors', async () => {
    global.fetch.mockResolvedValueOnce({
      ok: false,
      status: 400,
      json: async () => ({ username: ['A user with that username already exists.'] }),
    });
    await expect(
      api.register({
        username: 'taken',
        email: 'new@example.com',
        password: 'StrongPass123!',
        password_confirm: 'StrongPass123!',
      })
    ).rejects.toThrow(/username: A user with that username already exists/);
  });

  it('register succeeds with user payload', async () => {
    const created = { id: 2, username: 'newuser', email: 'new@example.com' };
    global.fetch.mockResolvedValueOnce({
      ok: true,
      status: 201,
      json: async () => created,
    });
    const result = await api.register({
      username: 'newuser',
      email: 'new@example.com',
      password: 'StrongPass123!',
      password_confirm: 'StrongPass123!',
    });
    expect(result).toEqual(created);
    expect(global.fetch.mock.calls[0][0]).toContain('/api/v1/auth/register');
  });
});

const FIRST_DASHBOARD_SUMMARY = {
  display_currency: 'EUR',
  base_currency: 'EUR',
  fx_status: 'ok',
  current_value: 91827.45,
  realized_pl: 4412.18,
  unrealized_pl: 1000,
  total_pl: 5412.18,
  total_invested: 67330.02,
  xirr: 0.11,
  cash_accounts: [
    {
      account_kind: 'BROKER',
      account_name: 'Prior Broker Cash',
      portfolio_id: 1,
      portfolio_name: 'Default',
      included_in_portfolio: true,
      native_currency: 'EUR',
      native_balance: 2500,
      counts_in_combined_value: true,
    },
  ],
  allocation_buckets: {
    currency: 'EUR',
    fx_status: 'ok',
    buckets: [{ label: 'Prior Equity', value: 80000, percentage: 100 }],
  },
};

const EMPTY_DASHBOARD_SUMMARY = {
  display_currency: 'EUR',
  base_currency: 'EUR',
  fx_status: 'ok',
  current_value: 0,
  realized_pl: 0,
  unrealized_pl: 0,
  total_pl: 0,
  total_invested: 0,
  xirr: null,
  cash_accounts: [],
  allocation_buckets: { currency: 'EUR', fx_status: 'ok', buckets: [] },
};

function jsonResponse(data, { ok = true, status = 200 } = {}) {
  return {
    ok,
    status,
    json: async () => data,
  };
}

function DashboardSessionHarness({ onReady }) {
  const auth = useAuth();
  onReady(auth);
  if (auth.loading) return createElement('div', null, 'Checking session…');
  if (!auth.user) return createElement('div', null, 'Signed out');
  return createElement(PortfolioProvider, null, createElement(Dashboard));
}

describe('Dashboard account switch isolation', () => {
  let authApi;

  beforeEach(() => {
    authApi = null;
    api.invalidateDashboardSummaryCache();
    api.setUnauthorizedHandler(null);
  });

  function summaryReads() {
    return global.fetch.mock.calls.filter(([url]) => String(url).includes('/portfolio/summary'));
  }

  async function renderSignedInDashboard(fetchImpl) {
    global.fetch = vi.fn(fetchImpl);
    render(
      createElement(
        MemoryRouter,
        null,
        createElement(
          AuthProvider,
          null,
          createElement(DashboardSessionHarness, {
            onReady: (value) => { authApi = value; },
          })
        )
      )
    );
    await screen.findByText('Portfolio Overview');
  }

  it('does not show the previous user Dashboard metrics after logout and register', async () => {
    let currentUser = { id: 1, username: 'owner', email: 'owner@example.com' };
    let summaryPayload = FIRST_DASHBOARD_SUMMARY;

    await renderSignedInDashboard(async (url, options = {}) => {
      const path = String(url);
      const method = String(options.method || 'GET').toUpperCase();
      if (path.includes('/auth/csrf')) return jsonResponse({ detail: 'CSRF cookie set.' });
      if (path.includes('/auth/me')) {
        return currentUser
          ? jsonResponse(currentUser)
          : jsonResponse({ detail: 'Authentication credentials were not provided.' }, { ok: false, status: 401 });
      }
      if (path.includes('/auth/logout') && method === 'POST') {
        currentUser = null;
        summaryPayload = EMPTY_DASHBOARD_SUMMARY;
        return jsonResponse({ detail: 'Logged out.' });
      }
      if (path.includes('/auth/register') && method === 'POST') {
        currentUser = { id: 2, username: 'freshuser', email: 'fresh@example.com' };
        summaryPayload = EMPTY_DASHBOARD_SUMMARY;
        return jsonResponse(currentUser, { status: 201 });
      }
      if (path.includes('/settings')) return jsonResponse({ display_currency: 'EUR' });
      if (path.includes('/portfolios')) return jsonResponse([]);
      if (path.includes('/portfolio/summary')) return jsonResponse(summaryPayload);
      if (path.includes('/portfolio/performance')) return jsonResponse([]);
      if (path.includes('/portfolio/allocation-history')) {
        return jsonResponse({ range: {}, points: [], gaps: [], coverage: 'none', status: 'no_data' });
      }
      if (path.includes('/portfolio/net-contributions')) {
        return jsonResponse({
          known_net_contributions: null,
          opening_capital: null,
          evidence_status: 'missing',
          funding_gap_status: 'unknown',
          fx_gap_status: 'unknown',
        });
      }
      if (path.includes('/transactions/review')) {
        return jsonResponse({ portfolio_scope: 'all', portfolio_id: null, count: 0, transactions: [] });
      }
      if (path.includes('/reconciliation')) {
        return jsonResponse({
          revision: 'abc',
          status: 'needs_review',
          coverage_since: null,
          checkpoint: null,
          evidence: [],
          warnings: [],
          blockers: [],
          net_contributions: { net_contributions: null, coverage_status: 'unknown' },
        });
      }
      if (path.includes('/benchmarks/indices')) return jsonResponse({ indices: [] });
      if (path.includes('/analytics/performance-metrics')) {
        return jsonResponse(samplePortfolioMetricSheetPayload);
      }
      return jsonResponse({});
    });

    expect(
      await screen.findByText(/€91,827\.45/)
    ).toBeInTheDocument();
    expect(screen.getByText(/€4,412\.18/)).toBeInTheDocument();
    expect(screen.getByText(/€67,330\.02/)).toBeInTheDocument();
    expect(screen.getByText('Prior Broker Cash')).toBeInTheDocument();
    expect(screen.getByText('Prior Equity')).toBeInTheDocument();
    expect(summaryReads()).toHaveLength(1);

    await act(async () => {
      await authApi.logout();
    });
    await screen.findByText('Signed out');
    await act(async () => {
      await authApi.register({
        username: 'freshuser',
        email: 'fresh@example.com',
        password: 'StrongPass123!',
        password_confirm: 'StrongPass123!',
      });
    });

    await screen.findByText('Portfolio Overview');
    await waitFor(() => {
      expect(screen.queryByText(/€91,827\.45/)).not.toBeInTheDocument();
      expect(screen.queryByText(/€4,412\.18/)).not.toBeInTheDocument();
      expect(screen.queryByText(/€67,330\.02/)).not.toBeInTheDocument();
      expect(screen.queryByText('Prior Broker Cash')).not.toBeInTheDocument();
      expect(screen.queryByText('Prior Equity')).not.toBeInTheDocument();
    });
    expect(
      within(screen.getByLabelText('Current portfolio value')).getByText(/€0\.00/)
    ).toBeInTheDocument();
    expect(summaryReads().length).toBeGreaterThan(1);
  });

  it('does not show the previous user Dashboard metrics after logout and login', async () => {
    let currentUser = { id: 1, username: 'owner', email: 'owner@example.com' };
    let summaryPayload = FIRST_DASHBOARD_SUMMARY;

    await renderSignedInDashboard(async (url, options = {}) => {
      const path = String(url);
      const method = String(options.method || 'GET').toUpperCase();
      if (path.includes('/auth/csrf')) return jsonResponse({ detail: 'CSRF cookie set.' });
      if (path.includes('/auth/me')) {
        return currentUser
          ? jsonResponse(currentUser)
          : jsonResponse({ detail: 'Authentication credentials were not provided.' }, { ok: false, status: 401 });
      }
      if (path.includes('/auth/logout') && method === 'POST') {
        currentUser = null;
        summaryPayload = EMPTY_DASHBOARD_SUMMARY;
        return jsonResponse({ detail: 'Logged out.' });
      }
      if (path.includes('/auth/login') && method === 'POST') {
        currentUser = { id: 3, username: 'otheruser', email: 'other@example.com' };
        summaryPayload = EMPTY_DASHBOARD_SUMMARY;
        return jsonResponse(currentUser);
      }
      if (path.includes('/settings')) return jsonResponse({ display_currency: 'EUR' });
      if (path.includes('/portfolios')) return jsonResponse([]);
      if (path.includes('/portfolio/summary')) return jsonResponse(summaryPayload);
      if (path.includes('/portfolio/performance')) return jsonResponse([]);
      if (path.includes('/portfolio/allocation-history')) {
        return jsonResponse({ range: {}, points: [], gaps: [], coverage: 'none', status: 'no_data' });
      }
      if (path.includes('/portfolio/net-contributions')) {
        return jsonResponse({
          known_net_contributions: null,
          opening_capital: null,
          evidence_status: 'missing',
          funding_gap_status: 'unknown',
          fx_gap_status: 'unknown',
        });
      }
      if (path.includes('/transactions/review')) {
        return jsonResponse({ portfolio_scope: 'all', portfolio_id: null, count: 0, transactions: [] });
      }
      if (path.includes('/reconciliation')) {
        return jsonResponse({
          revision: 'abc',
          status: 'needs_review',
          coverage_since: null,
          checkpoint: null,
          evidence: [],
          warnings: [],
          blockers: [],
          net_contributions: { net_contributions: null, coverage_status: 'unknown' },
        });
      }
      if (path.includes('/benchmarks/indices')) return jsonResponse({ indices: [] });
      if (path.includes('/analytics/performance-metrics')) {
        return jsonResponse(samplePortfolioMetricSheetPayload);
      }
      return jsonResponse({});
    });

    expect(await screen.findByText(/€91,827\.45/)).toBeInTheDocument();
    expect(screen.getByText('Prior Broker Cash')).toBeInTheDocument();
    expect(summaryReads()).toHaveLength(1);

    await act(async () => {
      await authApi.logout();
    });
    await screen.findByText('Signed out');
    await act(async () => {
      await authApi.login('otheruser', 'StrongPass123!');
    });

    await screen.findByText('Portfolio Overview');
    await waitFor(() => {
      expect(screen.queryByText(/€91,827\.45/)).not.toBeInTheDocument();
      expect(screen.queryByText(/€4,412\.18/)).not.toBeInTheDocument();
      expect(screen.queryByText(/€67,330\.02/)).not.toBeInTheDocument();
      expect(screen.queryByText('Prior Broker Cash')).not.toBeInTheDocument();
      expect(screen.queryByText('Prior Equity')).not.toBeInTheDocument();
    });
    expect(
      within(screen.getByLabelText('Current portfolio value')).getByText(/€0\.00/)
    ).toBeInTheDocument();
    expect(summaryReads().length).toBeGreaterThan(1);
  });
});
