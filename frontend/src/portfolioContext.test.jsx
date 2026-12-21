import { render, waitFor, fireEvent } from '@testing-library/react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { PortfolioProvider, usePortfolio } from './portfolioContext';
import * as api from './api';

vi.mock('./api', () => ({
  fetchPortfolios: vi.fn(),
  getSettings: vi.fn(),
  updateSettings: vi.fn(),
  invalidateDashboardSummaryCache: vi.fn(),
}));

function ApiQueryProbe() {
  const { apiQuery, settingsLoaded, selectedDisplayCurrency } = usePortfolio();
  return (
    <div>
      <span data-testid="settings-loaded">{String(settingsLoaded)}</span>
      <span data-testid="display-currency">{selectedDisplayCurrency ?? 'null'}</span>
      <span data-testid="api-query">{apiQuery ? JSON.stringify(apiQuery) : 'null'}</span>
    </div>
  );
}

function SelectPortfolioProbe() {
  const { selectPortfolio } = usePortfolio();
  return (
    <button
      type="button"
      onClick={() =>
        selectPortfolio(2, 'IndianInvestments', {
          portfolio: { id: 2, name: 'IndianInvestments', base_currency: 'INR' },
        })
      }
    >
      Select INR portfolio
    </button>
  );
}

describe('PortfolioProvider settings readiness', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    api.fetchPortfolios.mockResolvedValue([]);
  });

  it('keeps apiQuery null until settings load', async () => {
    let resolveSettings;
    api.getSettings.mockReturnValueOnce(
      new Promise((resolve) => {
        resolveSettings = () => resolve({ display_currency: 'INR' });
      })
    );

    const { getByTestId } = render(
      <PortfolioProvider>
        <ApiQueryProbe />
      </PortfolioProvider>
    );

    expect(getByTestId('settings-loaded')).toHaveTextContent('false');
    expect(getByTestId('display-currency')).toHaveTextContent('null');
    expect(getByTestId('api-query')).toHaveTextContent('null');

    resolveSettings();
    await waitFor(() => {
      expect(getByTestId('settings-loaded')).toHaveTextContent('true');
      expect(getByTestId('display-currency')).toHaveTextContent('INR');
      expect(getByTestId('api-query')).toHaveTextContent(
        JSON.stringify({ portfolio_scope: 'all', display_currency: 'INR' })
      );
    });
  });

  it('exposes apiQuery immediately when disableFetch is set', () => {
    const { getByTestId } = render(
      <PortfolioProvider disableFetch initialDisplayCurrency="USD">
        <ApiQueryProbe />
      </PortfolioProvider>
    );

    expect(getByTestId('settings-loaded')).toHaveTextContent('true');
    expect(getByTestId('display-currency')).toHaveTextContent('USD');
    expect(getByTestId('api-query')).toHaveTextContent(
      JSON.stringify({ portfolio_scope: 'all', display_currency: 'USD' })
    );
  });
});

describe('PortfolioProvider display currency sync', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    api.fetchPortfolios.mockResolvedValue([
      { id: 2, name: 'IndianInvestments', is_active: true, base_currency: 'INR' },
    ]);
    api.getSettings.mockResolvedValue({ display_currency: 'EUR' });
    api.updateSettings.mockResolvedValue({ display_currency: 'INR' });
  });

  it('syncs display currency when selecting a portfolio with supported base currency', async () => {
    const { getByRole, getByTestId } = render(
      <PortfolioProvider>
        <SelectPortfolioProbe />
        <ApiQueryProbe />
      </PortfolioProvider>
    );

    await waitFor(() => {
      expect(getByTestId('settings-loaded')).toHaveTextContent('true');
    });

    fireEvent.click(getByRole('button', { name: 'Select INR portfolio' }));

    await waitFor(() => {
      expect(api.updateSettings).toHaveBeenCalledWith({ display_currency: 'INR' });
      expect(getByTestId('display-currency')).toHaveTextContent('INR');
    });
  });

  it('preserves display currency when selecting All Portfolios', async () => {
    function SelectAllProbe() {
      const { selectAllPortfolios } = usePortfolio();
      return (
        <button type="button" onClick={() => selectAllPortfolios()}>
          Select all portfolios
        </button>
      );
    }

    const { getByRole, getByTestId } = render(
      <PortfolioProvider>
        <SelectAllProbe />
        <ApiQueryProbe />
      </PortfolioProvider>
    );

    await waitFor(() => {
      expect(getByTestId('display-currency')).toHaveTextContent('EUR');
    });

    fireEvent.click(getByRole('button', { name: 'Select all portfolios' }));

    await waitFor(() => {
      expect(api.updateSettings).not.toHaveBeenCalled();
      expect(getByTestId('display-currency')).toHaveTextContent('EUR');
    });
  });

  it('applies a validated Dashboard default without writing settings or currency', async () => {
    api.fetchPortfolios.mockResolvedValue([
      { id: 2, name: 'IndianInvestments', is_active: true, base_currency: 'INR' },
    ]);
    api.getSettings.mockResolvedValue({
      display_currency: 'EUR',
      dashboard_default_scope: 'portfolio',
      dashboard_default_portfolio_id: 2,
    });

    function DashboardDefaultProbe() {
      const { ensureDashboardDefaultApplied, apiQuery, dashboardScopeReady } = usePortfolio();
      return (
        <div>
          <button type="button" onClick={() => ensureDashboardDefaultApplied()}>
            Apply dashboard default
          </button>
          <span data-testid="ready">{String(dashboardScopeReady)}</span>
          <span data-testid="dashboard-api-query">{apiQuery ? JSON.stringify(apiQuery) : 'null'}</span>
        </div>
      );
    }

    const { getByRole, getByTestId } = render(
      <PortfolioProvider>
        <DashboardDefaultProbe />
        <ApiQueryProbe />
      </PortfolioProvider>
    );

    await waitFor(() => {
      expect(getByTestId('settings-loaded')).toHaveTextContent('true');
    });
    expect(getByTestId('dashboard-api-query')).toHaveTextContent(
      JSON.stringify({ portfolio_scope: 'all', display_currency: 'EUR' })
    );

    fireEvent.click(getByRole('button', { name: 'Apply dashboard default' }));

    await waitFor(() => {
      expect(getByTestId('ready')).toHaveTextContent('true');
      expect(getByTestId('dashboard-api-query')).toHaveTextContent(
        JSON.stringify({ portfolio_id: 2, display_currency: 'EUR' })
      );
    });
    expect(api.updateSettings).not.toHaveBeenCalled();
  });

  it('does not fall back to All Portfolios when validating a saved scope after a Portfolio list error', async () => {
    api.fetchPortfolios.mockRejectedValueOnce(new Error('Failed to load portfolios'));
    api.getSettings.mockResolvedValue({
      display_currency: 'EUR',
      dashboard_default_scope: 'portfolio',
      dashboard_default_portfolio_id: 2,
    });

    function DashboardDefaultProbe() {
      const {
        ensureDashboardDefaultApplied,
        dashboardScopeReady,
        dashboardScopeError,
        selectedPortfolioMode,
      } = usePortfolio();
      return (
        <div>
          <button type="button" onClick={() => ensureDashboardDefaultApplied()}>
            Apply dashboard default
          </button>
          <span data-testid="ready">{String(dashboardScopeReady)}</span>
          <span data-testid="scope-error">{dashboardScopeError || ''}</span>
          <span data-testid="mode">{selectedPortfolioMode}</span>
        </div>
      );
    }

    const { getByRole, getByTestId } = render(
      <PortfolioProvider>
        <DashboardDefaultProbe />
        <ApiQueryProbe />
      </PortfolioProvider>
    );

    await waitFor(() => {
      expect(getByTestId('settings-loaded')).toHaveTextContent('true');
    });
    fireEvent.click(getByRole('button', { name: 'Apply dashboard default' }));

    await waitFor(() => {
      expect(getByTestId('scope-error')).toHaveTextContent(/failed to load portfolios/i);
    });
    expect(getByTestId('ready')).toHaveTextContent('false');
    expect(getByTestId('mode')).toHaveTextContent('all');
  });

  it('falls back to All/EUR apiQuery when GET settings fails', async () => {
    api.getSettings.mockRejectedValueOnce(new Error('Failed to load settings'));

    const { getByTestId } = render(
      <PortfolioProvider>
        <ApiQueryProbe />
      </PortfolioProvider>
    );

    await waitFor(() => {
      expect(getByTestId('settings-loaded')).toHaveTextContent('true');
      expect(getByTestId('display-currency')).toHaveTextContent('EUR');
      expect(getByTestId('api-query')).toHaveTextContent(
        JSON.stringify({ portfolio_scope: 'all', display_currency: 'EUR' })
      );
    });
  });

  it('does not change display currency for unsupported portfolio base currency', async () => {
    function SelectJpyProbe() {
      const { selectPortfolio } = usePortfolio();
      return (
        <button
          type="button"
          onClick={() =>
            selectPortfolio(3, 'Japan PF', {
              portfolio: { id: 3, name: 'Japan PF', base_currency: 'JPY' },
            })
          }
        >
          Select JPY portfolio
        </button>
      );
    }

    const { getByRole, getByTestId } = render(
      <PortfolioProvider>
        <SelectJpyProbe />
        <ApiQueryProbe />
      </PortfolioProvider>
    );

    await waitFor(() => {
      expect(getByTestId('display-currency')).toHaveTextContent('EUR');
    });

    fireEvent.click(getByRole('button', { name: 'Select JPY portfolio' }));

    await waitFor(() => {
      expect(api.updateSettings).not.toHaveBeenCalled();
      expect(getByTestId('display-currency')).toHaveTextContent('EUR');
    });
  });
});
