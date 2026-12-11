import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { PortfolioProvider, usePortfolio } from '../../portfolioContext';
import * as api from '../../api';
import ContributionCoverageReviewSection, {
  LegacyContributionReviewRedirect,
} from './ContributionCoverageReviewSection';

vi.mock('../../api', () => ({
  fetchReconciliationReport: vi.fn(),
  confirmReconciliationCoverage: vi.fn(),
  createReconciliationCheckpoint: vi.fn(),
  createReconciliationEvidence: vi.fn(),
  supersedeReconciliationCheckpoint: vi.fn(),
  fetchPortfolios: vi.fn(),
  getSettings: vi.fn(),
  updateSettings: vi.fn(),
  invalidateDashboardSummaryCache: vi.fn(),
}));

const report = {
  revision: 'rev-1',
  status: 'needs_review',
  coverage_since: null,
  warnings: ['Opening capital evidence is required before coverage can be confirmed.'],
  checkpoints: [],
  checkpoint_history: [],
  evidence: [],
  net_contributions: { currency: 'EUR' },
};

function renderReview(initialEntry, providerProps = {}) {
  return render(
    <MemoryRouter initialEntries={[initialEntry]}>
      <PortfolioProvider disableFetch {...providerProps}>
        <ContributionCoverageReviewSection />
      </PortfolioProvider>
    </MemoryRouter>
  );
}

describe('Contribution coverage review placement', () => {
  const originalScrollIntoView = Element.prototype.scrollIntoView;

  beforeEach(() => {
    api.fetchReconciliationReport.mockReset();
    api.confirmReconciliationCoverage.mockReset();
    api.fetchReconciliationReport.mockResolvedValue(report);
    api.confirmReconciliationCoverage.mockResolvedValue({ status: 'needs_review' });
    Element.prototype.scrollIntoView = vi.fn();
  });

  afterEach(() => {
    Element.prototype.scrollIntoView = originalScrollIntoView;
  });

  it('loads the workspace for All Portfolios and reveals the direct section', async () => {
    renderReview('/transactions#contribution-coverage-review');
    expect(await screen.findByRole('heading', { name: 'Contribution coverage review' })).toBeInTheDocument();
    expect(document.getElementById('contribution-coverage-review')).toBeInTheDocument();
    await waitFor(() => {
      expect(api.fetchReconciliationReport).toHaveBeenCalledWith({
        portfolio_scope: 'all',
        display_currency: 'EUR',
      });
    });
    expect(Element.prototype.scrollIntoView).toHaveBeenCalled();
  });

  it('keeps a selected portfolio on the review request', async () => {
    renderReview('/transactions#contribution-coverage-review', {
      initialPortfolios: [{ id: 4, name: 'Growth', is_active: true, is_default: false }],
      initialSelection: { mode: 'portfolio', id: 4, name: 'Growth' },
    });
    await screen.findByRole('heading', { name: 'Contribution coverage review' });
    await waitFor(() => {
      expect(api.fetchReconciliationReport).toHaveBeenCalledWith({
        portfolio_id: 4,
        display_currency: 'EUR',
      });
    });
  });

  it('routes the old dashboard anchor to the Transactions section and reveals it', async () => {
    render(
      <MemoryRouter initialEntries={['/dashboard#dashboard-reconciliation']}>
        <LegacyContributionReviewRedirect />
        <PortfolioProvider disableFetch>
          <Routes>
            <Route path="/dashboard" element={<p>Dashboard page</p>} />
            <Route path="/transactions" element={<ContributionCoverageReviewSection />} />
          </Routes>
        </PortfolioProvider>
      </MemoryRouter>
    );
    expect(await screen.findByRole('heading', { name: 'Contribution coverage review' })).toBeInTheDocument();
    expect(screen.queryByText('Dashboard page')).not.toBeInTheDocument();
    await waitFor(() => {
      expect(Element.prototype.scrollIntoView).toHaveBeenCalled();
    });
  });

  it('never displays another scope\'s actionable report when responses arrive late', async () => {
    const pending = [];
    api.fetchReconciliationReport.mockImplementation((query) => new Promise((resolve) => {
      pending.push({ query, resolve });
    }));

    function ScopeSwitch() {
      const { selectPortfolio, selectAllPortfolios } = usePortfolio();
      return (
        <>
          <button
            type="button"
            onClick={() => selectPortfolio(4, 'Growth', {
              portfolio: { id: 4, name: 'Growth', is_active: true, base_currency: 'EUR' },
            })}
          >
            Use Growth
          </button>
          <button type="button" onClick={() => selectAllPortfolios()}>Use All</button>
        </>
      );
    }

    render(
      <MemoryRouter initialEntries={['/transactions']}>
        <PortfolioProvider
          disableFetch
          initialPortfolios={[{ id: 4, name: 'Growth', is_active: true, is_default: false, base_currency: 'EUR' }]}
        >
          <ScopeSwitch />
          <ContributionCoverageReviewSection />
        </PortfolioProvider>
      </MemoryRouter>
    );

    await waitFor(() => expect(pending).toHaveLength(1));
    expect(pending[0].query).toEqual({ portfolio_scope: 'all', display_currency: 'EUR' });

    fireEvent.click(screen.getByRole('button', { name: 'Use Growth' }));
    expect(screen.queryByRole('button', { name: /confirm coverage/i })).not.toBeInTheDocument();
    await waitFor(() => expect(pending).toHaveLength(2));
    expect(pending[1].query).toEqual({ portfolio_id: 4, display_currency: 'EUR' });

    await act(async () => {
      pending[0].resolve({
        ...report,
        revision: 'late-all',
        warnings: ['LATE ALL REPORT'],
      });
    });
    expect(screen.queryByText('LATE ALL REPORT')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /confirm coverage/i })).not.toBeInTheDocument();

    await act(async () => {
      pending[1].resolve({
        ...report,
        revision: 'growth-rev',
        warnings: ['GROWTH REPORT'],
      });
    });
    expect(await screen.findByText('GROWTH REPORT')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /confirm coverage/i })).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: /confirm coverage/i }));
    await waitFor(() => expect(pending).toHaveLength(3));
    expect(pending[2].query).toEqual({ portfolio_id: 4, display_currency: 'EUR' });

    fireEvent.click(screen.getByRole('button', { name: 'Use All' }));
    expect(screen.queryByText('GROWTH REPORT')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /confirm coverage/i })).not.toBeInTheDocument();
    await waitFor(() => expect(pending).toHaveLength(4));
    expect(pending[3].query).toEqual({ portfolio_scope: 'all', display_currency: 'EUR' });

    await act(async () => {
      pending[2].resolve({
        ...report,
        revision: 'stale-growth-refresh',
        warnings: ['STALE GROWTH REFRESH'],
      });
    });
    expect(screen.queryByText('STALE GROWTH REFRESH')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /confirm coverage/i })).not.toBeInTheDocument();

    await act(async () => {
      pending[3].resolve({
        ...report,
        revision: 'all-again',
        warnings: ['ALL AGAIN REPORT'],
      });
    });
    expect(await screen.findByText('ALL AGAIN REPORT')).toBeInTheDocument();
    expect(screen.queryByText('STALE GROWTH REFRESH')).not.toBeInTheDocument();
    expect(screen.queryByText('LATE ALL REPORT')).not.toBeInTheDocument();
    expect(screen.queryByText('GROWTH REPORT')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: /confirm coverage/i })).toBeInTheDocument();
  });

  it('still submits confirmation for the reviewed revision', async () => {
    renderReview('/transactions');
    await screen.findByRole('heading', { name: 'Contribution coverage review' });
    fireEvent.click(screen.getByRole('button', { name: /confirm coverage/i }));
    await waitFor(() => {
      expect(api.confirmReconciliationCoverage).toHaveBeenCalledWith(
        expect.objectContaining({
          reviewed_revision: 'rev-1',
          status: 'reconciled_since_date',
        }),
        { portfolio_scope: 'all', display_currency: 'EUR' }
      );
    });
  });
});
