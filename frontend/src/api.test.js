import { describe, it, expect, vi, beforeEach } from 'vitest';
import * as api from './api';

const defaultFetchOptions = { credentials: 'include' };

describe('API Service', () => {
  beforeEach(() => {
    global.fetch = vi.fn();
    api.invalidateDashboardSummaryCache();
    api.setUnauthorizedHandler(null);
  });

  it('getCachedMutualFundNav reads the exact date using session credentials', async () => {
    const mockResponse = {
      scheme_code: '120503', nav_date: '2026-03-15', nav: '42.5000', status: 'available',
    };
    global.fetch.mockResolvedValueOnce({ ok: true, json: async () => mockResponse });

    expect(await api.getCachedMutualFundNav('120503', '2026-03-15')).toEqual(mockResponse);
    expect(global.fetch).toHaveBeenCalledWith(
      '/api/v1/nav/lookup?scheme_code=120503&nav_date=2026-03-15',
      expect.objectContaining(defaultFetchOptions)
    );
    const options = global.fetch.mock.calls[0][1];
    expect(options.method ?? 'GET').toBe('GET');
    expect(options.body).toBeUndefined();
  });

  it('searchMutualFundSchemes reads stored schemes with the typed query', async () => {
    const payload = {
      query: 'hdf',
      results: [{ scheme_code: '100001', scheme_name: 'HDFC Equity Fund' }],
      truncated: false,
    };
    global.fetch.mockResolvedValueOnce({ ok: true, json: async () => payload });
    const signal = new AbortController().signal;

    expect(await api.searchMutualFundSchemes('hdf & fund', { signal })).toEqual(payload);
    const url = new URL(global.fetch.mock.calls[0][0], 'http://localhost');
    expect(url.pathname).toBe('/api/v1/mutual-funds/schemes');
    expect([...url.searchParams.entries()]).toEqual([['q', 'hdf & fund']]);
    const options = global.fetch.mock.calls[0][1];
    expect(options.method ?? 'GET').toBe('GET');
    expect(options.signal).toBe(signal);
    expect(options.body).toBeUndefined();
  });

  it('fetchTransactionReview reads the scoped queue without a display currency', async () => {
    const payload = {
      portfolio_scope: 'single',
      portfolio_id: 2,
      count: 1,
      transactions: [],
    };
    global.fetch.mockResolvedValueOnce({ ok: true, json: async () => payload });
    expect(await api.fetchTransactionReview({ portfolio_id: 2, display_currency: 'EUR' })).toEqual(payload);
    const url = new URL(global.fetch.mock.calls[0][0], 'http://localhost');
    expect(url.pathname).toBe('/api/v1/transactions/review');
    expect([...url.searchParams.entries()]).toEqual([['portfolio_id', '2']]);
    const options = global.fetch.mock.calls[0][1];
    expect(options.method ?? 'GET').toBe('GET');
    expect(options.body).toBeUndefined();
  });

  it('listOwnedMutualFundFolios reads owned numbers for the selected scheme and portfolio', async () => {
    const payload = {
      scheme_code: '120503',
      portfolio_id: 2,
      query: '001',
      results: [{ folio_number: '00123', portfolio_id: 1, portfolio_name: 'Taxable', same_portfolio: false }],
      truncated: false,
    };
    global.fetch.mockResolvedValueOnce({ ok: true, json: async () => payload });
    const signal = new AbortController().signal;

    expect(await api.listOwnedMutualFundFolios('120503 +/&', '2', { query: '001 23', signal })).toEqual(payload);
    const url = new URL(global.fetch.mock.calls[0][0], 'http://localhost');
    expect(url.pathname).toBe('/api/v1/mutual-funds/folios');
    expect([...url.searchParams.entries()]).toEqual([
      ['scheme_code', '120503 +/&'],
      ['portfolio_id', '2'],
      ['q', '001 23'],
    ]);
    const options = global.fetch.mock.calls[0][1];
    expect(options.method ?? 'GET').toBe('GET');
    expect(options.signal).toBe(signal);
    expect(options.body).toBeUndefined();
  });

  it('getCachedMutualFundNav safely encodes query values without injecting parameters', async () => {
    const schemeCode = '120503 +/&?#=x';
    const navDate = '2026-03-15&extra=1#fragment';
    global.fetch.mockResolvedValueOnce({ ok: true, json: async () => ({ status: 'missing', nav: null }) });

    await api.getCachedMutualFundNav(schemeCode, navDate);

    const url = new URL(global.fetch.mock.calls[0][0], 'http://localhost');
    expect(url.pathname).toBe('/api/v1/nav/lookup');
    expect([...url.searchParams.entries()]).toEqual([
      ['scheme_code', schemeCode], ['nav_date', navDate],
    ]);
    expect(url.hash).toBe('');
  });

  it('getCachedMutualFundNav reports an expired session through the shared handler', async () => {
    const onUnauthorized = vi.fn();
    api.setUnauthorizedHandler(onUnauthorized);
    global.fetch.mockResolvedValueOnce({
      ok: false, status: 401, json: async () => ({ detail: 'Session expired' }),
    });

    await expect(api.getCachedMutualFundNav('120503', '2026-03-15')).rejects.toThrow('Session expired');
    expect(onUnauthorized).toHaveBeenCalledTimes(1);
    expect(global.fetch).toHaveBeenCalledTimes(1);
    expect(global.fetch.mock.calls[0][1]).toEqual(expect.objectContaining(defaultFetchOptions));
  });

  it('fetchMissingMutualFundNav POSTs the exact scheme/date with CSRF and session credentials', async () => {
    document.cookie = 'csrftoken=tok123';
    const mockResponse = {
      scheme_code: '120503', nav_date: '2026-03-15', outcome: 'fetched', nav: '42.500000',
      status: 'available', retry_after_seconds: null, failure_category: null, attempt_id: null,
    };
    global.fetch.mockResolvedValueOnce({ ok: true, json: async () => mockResponse });

    expect(await api.fetchMissingMutualFundNav('120503', '2026-03-15')).toEqual(mockResponse);
    const [url, options] = global.fetch.mock.calls[0];
    expect(url).toBe('/api/v1/nav/fetch-missing');
    expect(options).toEqual(expect.objectContaining(defaultFetchOptions));
    expect(options.method).toBe('POST');
    expect(JSON.parse(options.body)).toEqual({ scheme_code: '120503', nav_date: '2026-03-15' });
    expect(options.headers.get('X-CSRFToken')).toBe('tok123');
    document.cookie = 'csrftoken=; expires=Thu, 01 Jan 1970 00:00:00 GMT';
  });

  it('previewProvisionalMutualFundNav POSTs raw values with CSRF and returns the server market value', async () => {
    document.cookie = 'csrftoken=tok123';
    const mockResponse = { market_value: '1000.3587', nav: '15.288500', status: 'provisional' };
    global.fetch.mockResolvedValueOnce({ ok: true, json: async () => mockResponse });

    expect(await api.previewProvisionalMutualFundNav({
      schemeCode: '120503', navDate: '2026-03-15', provisionalNav: '15.2885',
      unitsAllotted: '65.4321', attemptId: 'att-1', transactionId: null,
    })).toEqual(mockResponse);
    const [url, options] = global.fetch.mock.calls[0];
    expect(url).toBe('/api/v1/nav/provisional-preview');
    expect(options.method).toBe('POST');
    expect(options.credentials).toBe('include');
    expect(options.headers.get('X-CSRFToken')).toBe('tok123');
    expect(JSON.parse(options.body)).toEqual({
      scheme_code: '120503', nav_date: '2026-03-15', provisional_nav: '15.2885',
      units_allotted: '65.4321', attempt_id: 'att-1',
    });
    document.cookie = 'csrftoken=; expires=Thu, 01 Jan 1970 00:00:00 GMT';
  });

  it('previewMutualFundAmount POSTs the selected inputs and returns the server difference', async () => {
    document.cookie = 'csrftoken=tok123';
    const mockResponse = {
      status: 'available', market_value: '4250.0000', difference: '5.0000',
      direction: 'payment_above_value', charge_amount: '5.0000', fees_inferred: false,
    };
    global.fetch.mockResolvedValueOnce({ ok: true, json: async () => mockResponse });

    expect(await api.previewMutualFundAmount({
      schemeCode: '120503', navDate: '2026-03-15', investmentDate: '2026-03-10',
      units: '100', paidValue: '4255.00', type: 'BUY', statementNav: '42.62',
    })).toEqual(mockResponse);
    const [url, options] = global.fetch.mock.calls[0];
    expect(url).toBe('/api/v1/nav/amount-preview');
    expect(options.method).toBe('POST');
    expect(options.credentials).toBe('include');
    expect(options.headers.get('X-CSRFToken')).toBe('tok123');
    expect(JSON.parse(options.body)).toEqual({
      scheme_code: '120503', nav_date: '2026-03-15', investment_date: '2026-03-10',
      units_allotted: '100', paid_value: '4255.00', type: 'BUY', statement_nav: '42.62',
    });
    document.cookie = 'csrftoken=; expires=Thu, 01 Jan 1970 00:00:00 GMT';
  });

  it('previewProvisionalMutualFundNav sends transaction_id for an existing provisional BUY', async () => {
    global.fetch.mockResolvedValueOnce({ ok: true, json: async () => ({}) });
    await api.previewProvisionalMutualFundNav({
      schemeCode: '120503', navDate: '2026-03-15', provisionalNav: '42.5', unitsAllotted: '100',
      attemptId: null, transactionId: 99,
    });
    expect(JSON.parse(global.fetch.mock.calls[0][1].body)).toEqual({
      scheme_code: '120503', nav_date: '2026-03-15', provisional_nav: '42.5', units_allotted: '100',
      transaction_id: 99,
    });
  });

  it('previewProvisionalMutualFundNav sends type and SELL settlement inputs only for SELL', async () => {
    global.fetch.mockResolvedValue({ ok: true, json: async () => ({}) });
    await api.previewProvisionalMutualFundNav({
      schemeCode: '120503', navDate: '2026-03-15', provisionalNav: '42.5', unitsAllotted: '40',
      attemptId: null, transactionId: 99, type: 'SELL', paidValue: '0', fees: '2', actualCashReceived: '',
    });
    expect(JSON.parse(global.fetch.mock.calls[0][1].body)).toEqual({
      scheme_code: '120503', nav_date: '2026-03-15', provisional_nav: '42.5', units_allotted: '40',
      type: 'SELL', transaction_id: 99, paid_value: '0', fees: '2',
    });
    await api.previewProvisionalMutualFundNav({
      schemeCode: '120503', navDate: '2026-03-15', provisionalNav: '42.5', unitsAllotted: '40',
      attemptId: 'att-1', type: 'BUY', paidValue: '1700', fees: '2',
    });
    expect(JSON.parse(global.fetch.mock.calls[1][1].body)).toEqual({
      scheme_code: '120503', nav_date: '2026-03-15', provisional_nav: '42.5', units_allotted: '40',
      type: 'BUY', attempt_id: 'att-1',
    });
  });

  it('fetchMissingMutualFundNav surfaces request errors', async () => {
    global.fetch.mockResolvedValueOnce({
      ok: false, status: 409, json: async () => ({ detail: 'A non-mutual-fund price row already exists' }),
    });
    await expect(api.fetchMissingMutualFundNav('120503', '2026-03-15'))
      .rejects.toThrow('A non-mutual-fund price row already exists');
  });

  it('fetchTransactions calls the correct endpoint', async () => {
    const mockResponse = { items: [], total: 0 };
    global.fetch.mockResolvedValueOnce({
      ok: true,
      json: async () => mockResponse,
    });

    const data = await api.fetchTransactions(1, 20);
    expect(global.fetch).toHaveBeenCalledWith(
      '/api/v1/transactions?page=1&page_size=20&portfolio_scope=all&display_currency=EUR',
      expect.objectContaining(defaultFetchOptions)
    );
    expect(data).toEqual(mockResponse);
  });

  it('fetchTransactionFilterOptions scopes by portfolio without display_currency', async () => {
    global.fetch.mockResolvedValueOnce({
      ok: true,
      json: async () => ({ portfolios: [], symbols: [] }),
    });

    await api.fetchTransactionFilterOptions({ portfolio_id: 2, display_currency: 'INR' });

    expect(global.fetch).toHaveBeenCalledWith(
      '/api/v1/transactions/filter-options?portfolio_id=2',
      expect.objectContaining(defaultFetchOptions)
    );
  });

  it('fetchTransactionFilterOptions keeps all-portfolio scope without display_currency', async () => {
    global.fetch.mockResolvedValueOnce({
      ok: true,
      json: async () => ({ portfolios: [], symbols: [] }),
    });

    await api.fetchTransactionFilterOptions({ portfolio_scope: 'all', display_currency: 'USD' });

    expect(global.fetch).toHaveBeenCalledWith(
      '/api/v1/transactions/filter-options?portfolio_scope=all',
      expect.objectContaining(defaultFetchOptions)
    );
  });

  it('fetchDashboardSummary calls the correct endpoint', async () => {
    const mockResponse = { total_invested: 15000 };
    global.fetch.mockResolvedValueOnce({
      ok: true,
      json: async () => mockResponse,
    });

    const data = await api.fetchDashboardSummary({ portfolio_scope: 'all', display_currency: 'INR' });
    expect(global.fetch).toHaveBeenCalledWith('/api/v1/portfolio/summary?portfolio_scope=all&display_currency=INR', expect.objectContaining(defaultFetchOptions));
    expect(data).toEqual(mockResponse);
  });

  it('fetchDashboardValuationPair requests the default saved pair and treats 404 as a miss', async () => {
    global.fetch.mockResolvedValueOnce({
      ok: true,
      status: 200,
      json: async () => ({ status: 'saved', summary: {}, performance: [] }),
    });
    const signal = new AbortController().signal;
    const hit = await api.fetchDashboardValuationPair(
      { portfolio_scope: 'all', display_currency: 'EUR' },
      { signal }
    );
    expect(global.fetch).toHaveBeenCalledWith(
      '/api/v1/portfolio/dashboard-valuation-pair?metric=value&range=1Y&portfolio_scope=all&display_currency=EUR',
      expect.objectContaining({ ...defaultFetchOptions, signal })
    );
    expect(hit.status).toBe('saved');

    global.fetch.mockResolvedValueOnce({
      ok: false,
      status: 404,
      json: async () => ({ detail: 'Not found' }),
    });
    await expect(
      api.fetchDashboardValuationPair({ portfolio_scope: 'all', display_currency: 'EUR' })
    ).resolves.toEqual({ status: 'unavailable' });
  });

  it('fetchDashboardLinkedRange requests the selected saved range and treats 404 as a miss', async () => {
    global.fetch.mockResolvedValueOnce({
      ok: true,
      status: 200,
      json: async () => ({ status: 'saved', range: '3Y', performance: [] }),
    });
    const hit = await api.fetchDashboardLinkedRange(
      { portfolio_scope: 'all', display_currency: 'EUR' },
      '3Y'
    );
    expect(global.fetch).toHaveBeenCalledWith(
      '/api/v1/portfolio/dashboard-linked-range?metric=value&range=3Y&portfolio_scope=all&display_currency=EUR',
      expect.objectContaining(defaultFetchOptions)
    );
    expect(hit.range).toBe('3Y');

    global.fetch.mockResolvedValueOnce({
      ok: false,
      status: 404,
      json: async () => ({ detail: 'Not found' }),
    });
    await expect(
      api.fetchDashboardLinkedRange({ portfolio_scope: 'all', display_currency: 'EUR' }, '5Y')
    ).resolves.toEqual({ status: 'unavailable' });
  });

  it('checkDashboardValuationPair posts the held version and treats 404 as a miss', async () => {
    global.fetch.mockResolvedValueOnce({
      ok: true,
      status: 200,
      json: async () => ({ status: 'saved', version: 2 }),
    });
    const hit = await api.checkDashboardValuationPair(
      { portfolio_scope: 'all', display_currency: 'EUR' },
      1
    );
    expect(global.fetch).toHaveBeenCalledWith(
      '/api/v1/portfolio/dashboard-valuation-pair/check',
      expect.objectContaining({ method: 'POST' })
    );
    expect(hit.version).toBe(2);

    global.fetch.mockResolvedValueOnce({
      ok: false,
      status: 404,
      json: async () => ({ detail: 'Not found' }),
    });
    await expect(
      api.checkDashboardValuationPair({ portfolio_scope: 'all', display_currency: 'EUR' }, 1)
    ).resolves.toEqual({ status: 'unavailable' });
  });

  it('checkDashboardValuationPair can ask for a version-matched patch', async () => {
    global.fetch.mockResolvedValueOnce({
      ok: true,
      status: 200,
      json: async () => ({ status: 'saved', version: 2, delivery: 'patch' }),
    });
    await api.checkDashboardValuationPair(
      { portfolio_scope: 'all', display_currency: 'EUR' },
      1,
      { linkedRange: '3Y', acceptPatch: true }
    );
    const body = JSON.parse(global.fetch.mock.calls[0][1].body);
    expect(body).toMatchObject({
      held_version: 1,
      linked_range: '3Y',
      accept_patch: true,
      held_payload_format: 1,
      held_range: '3Y',
    });
  });

  it('fetchPortfolioPerformance passes display_currency for value metric', async () => {
    global.fetch.mockResolvedValueOnce({
      ok: true,
      json: async () => [],
    });

    await api.fetchPortfolioPerformance('value', null, '1Y', { portfolio_scope: 'all', display_currency: 'INR' });
    expect(global.fetch).toHaveBeenCalledWith(
      '/api/v1/portfolio/performance?metric=value&range=1Y&portfolio_scope=all&display_currency=INR',
      expect.objectContaining(defaultFetchOptions)
    );
  });

  it('fetchDashboardSummary calls the correct endpoint with EUR default', async () => {
    const mockResponse = { total_invested: 15000 };
    global.fetch.mockResolvedValueOnce({
      ok: true,
      json: async () => mockResponse,
    });

    const data = await api.fetchDashboardSummary();
    expect(global.fetch).toHaveBeenCalledWith('/api/v1/portfolio/summary?portfolio_scope=all&display_currency=EUR', expect.objectContaining(defaultFetchOptions));
    expect(data).toEqual(mockResponse);
  });

  it('fetchDashboardSummary with includeTimeseries false appends query param', async () => {
    const mockResponse = { total_invested: 15000, timeseries: [] };
    global.fetch.mockResolvedValueOnce({
      ok: true,
      json: async () => mockResponse,
    });

    const data = await api.fetchDashboardSummary(
      { portfolio_scope: 'all', display_currency: 'EUR' },
      { includeTimeseries: false }
    );
    const url = global.fetch.mock.calls[0][0];
    expect(url).toContain('portfolio_scope=all');
    expect(url).toContain('display_currency=EUR');
    expect(url).toContain('include_timeseries=false');
    expect(data).toEqual(mockResponse);
  });

  it('fetchDashboardSummary caches until invalidated', async () => {
    const mockResponse = { total_invested: 15000 };
    global.fetch.mockResolvedValueOnce({
      ok: true,
      json: async () => mockResponse,
    });

    const a = await api.fetchDashboardSummary();
    const b = await api.fetchDashboardSummary();
    expect(a).toEqual(mockResponse);
    expect(b).toEqual(mockResponse);
    expect(global.fetch).toHaveBeenCalledTimes(1);

    api.invalidateDashboardSummaryCache();
    global.fetch.mockResolvedValueOnce({
      ok: true,
      json: async () => mockResponse,
    });
    await api.fetchDashboardSummary();
    expect(global.fetch).toHaveBeenCalledTimes(2);
  });

  it('fetchDashboardSummary uses separate cache keys for includeTimeseries false vs default', async () => {
    global.fetch
      .mockResolvedValueOnce({
        ok: true,
        json: async () => ({ total_invested: 1, label: 'light' }),
      })
      .mockResolvedValueOnce({
        ok: true,
        json: async () => ({ total_invested: 2, label: 'full' }),
      });

    const light = await api.fetchDashboardSummary(null, { includeTimeseries: false });
    const full = await api.fetchDashboardSummary();
    expect(light.label).toBe('light');
    expect(full.label).toBe('full');
    expect(global.fetch).toHaveBeenCalledTimes(2);
    expect(global.fetch.mock.calls[0][0]).toContain('include_timeseries=false');
    expect(global.fetch.mock.calls[1][0]).not.toContain('include_timeseries');
  });

  it('fetchHoldings calls the correct endpoint', async () => {
    const mockResponse = { holdings: [] };
    global.fetch.mockResolvedValueOnce({
      ok: true,
      json: async () => mockResponse,
    });

    const data = await api.fetchHoldings();
    expect(global.fetch).toHaveBeenCalledWith('/api/v1/portfolio/holdings?portfolio_scope=all&display_currency=EUR', expect.objectContaining(defaultFetchOptions));
    expect(data).toEqual(mockResponse);
  });

  it('fetchAssetDetails safely round-trips a special-character folio with its scope', async () => {
    const folio = 'F/1 + &?#';
    global.fetch.mockResolvedValueOnce({ ok: true, json: async () => ({ folio_number: folio }) });
    await api.fetchAssetDetails('120503', { portfolio_id: 2, display_currency: 'INR' }, folio);
    const url = new URL(global.fetch.mock.calls[0][0], 'http://localhost');
    expect(url.pathname).toBe('/api/v1/portfolio/assets/120503');
    expect(url.searchParams.get('folio_number')).toBe(folio);
    expect(url.searchParams.get('portfolio_id')).toBe('2');
    expect(url.searchParams.get('display_currency')).toBe('INR');
    expect(url.hash).toBe('');
  });

  it('fetchBankAccounts calls the correct endpoint', async () => {
    global.fetch.mockResolvedValueOnce({ ok: true, json: async () => [] });
    await api.fetchBankAccounts();
    expect(global.fetch).toHaveBeenCalledWith('/api/v1/bank-accounts', expect.objectContaining(defaultFetchOptions));
  });

  it('fetchBankAccounts calls the correct endpoint', async () => {
    global.fetch.mockResolvedValueOnce({ ok: true, json: async () => [] });
    await api.fetchBankAccounts();
    expect(global.fetch).toHaveBeenCalledWith('/api/v1/bank-accounts', expect.objectContaining(defaultFetchOptions));
  });

  it('fetchBankAccountBalance calls balance endpoint with as_of', async () => {
    global.fetch.mockResolvedValueOnce({
      ok: true,
      json: async () => ({ current_balance: 100, balance_as_of_date: 0, as_of_date: '2023-09-23' }),
    });
    await api.fetchBankAccountBalance(5, { as_of: '2023-09-23' });
    expect(global.fetch).toHaveBeenCalledWith(
      '/api/v1/bank-accounts/5/balance?as_of=2023-09-23',
      expect.objectContaining(defaultFetchOptions)
    );
  });

  it('createFixedDeposit throws FixedDepositApiError with structured balance fields', async () => {
    global.fetch.mockResolvedValueOnce({
      ok: false,
      status: 400,
      json: async () => ({
        detail: 'Insufficient bank account balance for this movement.',
        required: 1109389,
        available: 0,
        available_as_of_date: 0,
        current_balance: 1109389,
        shortfall: 1109389,
        currency: 'INR',
        investment_date: '2023-09-23',
        hint: 'Current ledger balance is higher because cash movements exist after the FD investment date.',
      }),
    });
    await expect(
      api.createFixedDeposit({ portfolio_id: 1, bank_account_id: 2, principal_amount: '1109389' })
    ).rejects.toMatchObject({
      name: 'FixedDepositApiError',
      available_as_of_date: 0,
      current_balance: 1109389,
      investment_date: '2023-09-23',
    });
  });

  it('fetchCashMovements calls the correct endpoint with bank_account_id filter', async () => {
    global.fetch.mockResolvedValueOnce({ ok: true, json: async () => ({ items: [], total: 0 }) });
    await api.fetchCashMovements({ bank_account_id: 3, page: 1, page_size: 20 });
    expect(global.fetch).toHaveBeenCalledWith(
      '/api/v1/cash-movements?bank_account_id=3&page=1&page_size=20',
      expect.objectContaining(defaultFetchOptions)
    );
  });

  it('seedBankAccountHistoricalBalance posts to seed-balance endpoint', async () => {
    global.fetch.mockResolvedValueOnce({
      ok: true,
      json: async () => ({
        cash_movement: { id: 1, movement_type: 'MANUAL_DEPOSIT' },
        balance_as_of_date: 100000,
        as_of_date: '2024-01-01',
        currency: 'INR',
      }),
    });
    const payload = {
      date: '2024-01-01',
      amount: '100000',
      reason: 'Historical balance seed for FD creation',
      note: '',
    };
    await api.seedBankAccountHistoricalBalance(7, payload);
    expect(global.fetch).toHaveBeenCalledWith(
      '/api/v1/bank-accounts/7/seed-balance',
      expect.objectContaining({
        method: 'POST',
        body: JSON.stringify(payload),
      })
    );
  });

  it('createCashMovement posts to cash-movements', async () => {
    const payload = {
      bank_account_id: 1,
      movement_type: 'MANUAL_DEPOSIT',
      amount: '100.00',
      movement_date: '2026-06-01',
    };
    global.fetch.mockResolvedValueOnce({ ok: true, json: async () => ({ id: 1, ...payload }) });
    await api.createCashMovement(payload);
    expect(global.fetch).toHaveBeenCalledWith(
      '/api/v1/cash-movements',
      expect.objectContaining({
        ...defaultFetchOptions,
        method: 'POST',
        body: JSON.stringify(payload),
      })
    );
  });

  it('fetchFixedDeposits calls the correct endpoint with portfolio scope', async () => {
    global.fetch.mockResolvedValueOnce({ ok: true, json: async () => [] });
    await api.fetchFixedDeposits({ portfolio_id: 2, display_currency: 'INR' });
    expect(global.fetch).toHaveBeenCalledWith(
      '/api/v1/fixed-deposits?portfolio_id=2',
      expect.objectContaining(defaultFetchOptions)
    );
  });

  it('fetchFixedDepositInterestPayments calls nested FD endpoint', async () => {
    global.fetch.mockResolvedValueOnce({ ok: true, json: async () => [] });
    await api.fetchFixedDepositInterestPayments(7);
    expect(global.fetch).toHaveBeenCalledWith(
      '/api/v1/fixed-deposits/7/interest-payments',
      expect.objectContaining(defaultFetchOptions)
    );
  });

  it('fetchFixedDepositDetail calls detail endpoint with financial year', async () => {
    global.fetch.mockResolvedValueOnce({ ok: true, json: async () => ({}) });
    await api.fetchFixedDepositDetail(3, { financial_year: '2024-25' });
    expect(global.fetch).toHaveBeenCalledWith(
      '/api/v1/fixed-deposits/3/detail?financial_year=2024-25',
      expect.objectContaining(defaultFetchOptions)
    );
  });

  it('updateFixedDepositInterestPayment patches payment', async () => {
    global.fetch.mockResolvedValueOnce({ ok: true, json: async () => ({ id: 1 }) });
    await api.updateFixedDepositInterestPayment(12, { gross_interest: '1000' });
    expect(global.fetch).toHaveBeenCalledWith(
      '/api/v1/fixed-deposit-interest-payments/12',
      expect.objectContaining({
        method: 'PATCH',
        body: JSON.stringify({ gross_interest: '1000' }),
      })
    );
  });

  it('updateFixedDepositInterestPayment preserves future-impact fields on 409', async () => {
    global.fetch.mockResolvedValueOnce({
      ok: false,
      status: 409,
      json: async () => ({
        detail: 'This cash change would make future cash balance negative.',
        currency: 'INR',
        earliest_negative_date: '2024-04-15',
        lowest_balance: -900,
        affected_entries: [
          {
            id: 9,
            date: '2024-04-15',
            entry_type: 'MANUAL_WITHDRAWAL',
            amount: -1000,
            linked_transaction_id: null,
            asset_symbol: null,
          },
        ],
      }),
    });

    await expect(
      api.updateFixedDepositInterestPayment(12, { gross_interest: '100' })
    ).rejects.toMatchObject({
      name: 'FixedDepositApiError',
      status: 409,
      earliest_negative_date: '2024-04-15',
      lowest_balance: -900,
      affected_entries: expect.any(Array),
    });
  });

  it('fetchFixedDepositInterestReport calls report endpoint with filters', async () => {
    global.fetch.mockResolvedValueOnce({
      ok: true,
      json: async () => ({ rows: [], totals: { row_count: 0 } }),
    });
    await api.fetchFixedDepositInterestReport({
      portfolio_scope: 'all',
      display_currency: 'INR',
      start_date: '2024-01-01',
      end_date: '2024-12-31',
      group_by: 'year',
    });
    expect(global.fetch).toHaveBeenCalledWith(
      '/api/v1/reports/fixed-deposit-interest?portfolio_scope=all&display_currency=INR&start_date=2024-01-01&end_date=2024-12-31&group_by=year',
      expect.objectContaining(defaultFetchOptions)
    );
  });

  it('exportFixedDepositInterestReportCsv fetches CSV blob without group_by', async () => {
    const blob = new Blob(['date,source'], { type: 'text/csv' });
    global.fetch.mockResolvedValueOnce({
      ok: true,
      blob: async () => blob,
      headers: {
        get: (name) =>
          name.toLowerCase() === 'content-disposition'
            ? 'attachment; filename="fd-interest-tax-2024-01-01-to-2024-12-31.csv"'
            : null,
      },
    });
    const result = await api.exportFixedDepositInterestReportCsv({
      portfolio_scope: 'all',
      display_currency: 'INR',
      start_date: '2024-01-01',
      end_date: '2024-12-31',
      group_by: 'year',
    });
    expect(global.fetch).toHaveBeenCalledWith(
      '/api/v1/reports/fixed-deposit-interest/export.csv?portfolio_scope=all&display_currency=INR&start_date=2024-01-01&end_date=2024-12-31',
      expect.objectContaining(defaultFetchOptions)
    );
    expect(result.filename).toBe('fd-interest-tax-2024-01-01-to-2024-12-31.csv');
    expect(result.blob).toBe(blob);
  });

  it('createFixedDepositInterestPayment posts to nested FD endpoint', async () => {
    const payload = {
      payment_date: '2024-04-01',
      gross_interest: '1000',
      tax_withheld: '100',
    };
    global.fetch.mockResolvedValueOnce({ ok: true, json: async () => ({ id: 1, ...payload }) });
    await api.createFixedDepositInterestPayment(7, payload);
    expect(global.fetch).toHaveBeenCalledWith(
      '/api/v1/fixed-deposits/7/interest-payments',
      expect.objectContaining({
        ...defaultFetchOptions,
        method: 'POST',
        body: JSON.stringify(payload),
      })
    );
  });

  it('reverseCashMovement posts to reverse endpoint', async () => {
    const payload = { reversal_date: '2026-06-10', reason: 'Duplicate' };
    global.fetch.mockResolvedValueOnce({ ok: true, json: async () => ({ message: 'ok' }) });
    await api.reverseCashMovement(5, payload);
    expect(global.fetch).toHaveBeenCalledWith(
      '/api/v1/cash-movements/5/reverse',
      expect.objectContaining({
        ...defaultFetchOptions,
        method: 'POST',
        body: JSON.stringify(payload),
      })
    );
  });

  it('bank cash mutations invalidate dashboard summary cache', async () => {
    global.fetch
      .mockResolvedValueOnce({
        ok: true,
        json: async () => ({ current_value: 500 }),
      })
      .mockResolvedValueOnce({
        ok: true,
        json: async () => ({ id: 9, message: 'reversed' }),
      })
      .mockResolvedValueOnce({
        ok: true,
        json: async () => ({ current_value: 0 }),
      })
      .mockResolvedValueOnce({
        ok: true,
        json: async () => ({ id: 2 }),
      })
      .mockResolvedValueOnce({
        ok: true,
        json: async () => ({ current_value: 15000 }),
      });

    const primed = await api.fetchDashboardSummary({ portfolio_id: 1, display_currency: 'EUR' });
    expect(primed.current_value).toBe(500);
    expect(global.fetch).toHaveBeenCalledTimes(1);

    await api.reverseCashMovement(3, { reason: 'fix', reversal_date: '2026-01-02' });
    const afterReverse = await api.fetchDashboardSummary({
      portfolio_id: 1,
      display_currency: 'EUR',
    });
    expect(afterReverse.current_value).toBe(0);
    expect(global.fetch).toHaveBeenCalledTimes(3);

    await api.updateBankAccount(4, { include_in_portfolio_value: true });
    const afterInclusion = await api.fetchDashboardSummary({
      portfolio_id: 1,
      display_currency: 'EUR',
    });
    expect(afterInclusion.current_value).toBe(15000);
    expect(global.fetch).toHaveBeenCalledTimes(5);
  });

  it('reverseFixedDepositInterestPayment posts to reverse endpoint', async () => {
    const payload = { reversal_date: '2024-04-15', reason: 'Wrong amount' };
    global.fetch.mockResolvedValueOnce({ ok: true, json: async () => ({ message: 'ok' }) });
    await api.reverseFixedDepositInterestPayment(9, payload);
    expect(global.fetch).toHaveBeenCalledWith(
      '/api/v1/fixed-deposit-interest-payments/9/reverse',
      expect.objectContaining({
        ...defaultFetchOptions,
        method: 'POST',
        body: JSON.stringify(payload),
      })
    );
  });

  it('markFixedDepositMatured posts to mark-matured endpoint', async () => {
    global.fetch.mockResolvedValueOnce({ ok: true, json: async () => ({ id: 7, status: 'MATURED' }) });
    await api.markFixedDepositMatured(7);
    expect(global.fetch).toHaveBeenCalledWith(
      '/api/v1/fixed-deposits/7/mark-matured',
      expect.objectContaining({ ...defaultFetchOptions, method: 'POST' })
    );
  });

  it('settleFixedDeposit posts to settle endpoint', async () => {
    const payload = {
      settlement_type: 'MATURITY',
      settlement_date: '2026-01-01',
      principal_returned: '100000',
      gross_interest: '5000',
      tax_withheld: '500',
    };
    global.fetch.mockResolvedValueOnce({ ok: true, json: async () => ({ id: 1, ...payload }) });
    await api.settleFixedDeposit(7, payload);
    expect(global.fetch).toHaveBeenCalledWith(
      '/api/v1/fixed-deposits/7/settle',
      expect.objectContaining({
        ...defaultFetchOptions,
        method: 'POST',
        body: JSON.stringify(payload),
      })
    );
  });

  it('renewFixedDeposit posts to renew endpoint', async () => {
    const payload = {
      renewal_date: '2026-01-01',
      new_deposit_account_number: 'FD-002',
      new_principal_amount: '100000',
      new_interest_rate_percent: '7.5',
      new_interest_payout_frequency: 'QUARTERLY',
      new_investment_date: '2026-01-01',
      new_maturity_date: '2028-01-01',
      cash_payout_amount: '0',
    };
    global.fetch.mockResolvedValueOnce({
      ok: true,
      json: async () => ({ renewal_id: 1, old_fixed_deposit: { id: 7, status: 'MATURED_SETTLED' } }),
    });
    await api.renewFixedDeposit(7, payload);
    expect(global.fetch).toHaveBeenCalledWith(
      '/api/v1/fixed-deposits/7/renew',
      expect.objectContaining({
        ...defaultFetchOptions,
        method: 'POST',
        body: JSON.stringify(payload),
      })
    );
  });

  it('fetchFixedDepositPendingPayouts sends portfolio scope and status', async () => {
    global.fetch.mockResolvedValueOnce({ ok: true, json: async () => [] });
    await api.fetchFixedDepositPendingPayouts({ portfolio_id: 3, status: 'all' });
    expect(global.fetch).toHaveBeenCalledWith(
      '/api/v1/fixed-deposit-pending-payouts?portfolio_id=3&status=all',
      expect.objectContaining(defaultFetchOptions)
    );
  });

  it('confirmFixedDepositPendingPayout posts to confirm endpoint', async () => {
    const payload = {
      payment_date: '2026-01-12',
      gross_interest: '15000',
      tax_withheld: '1500',
      client_request_id: 'req-1',
    };
    global.fetch.mockResolvedValueOnce({ ok: true, json: async () => ({ id: 4 }) });
    await api.confirmFixedDepositPendingPayout(4, payload);
    expect(global.fetch).toHaveBeenCalledWith(
      '/api/v1/fixed-deposit-pending-payouts/4/confirm',
      expect.objectContaining({
        ...defaultFetchOptions,
        method: 'POST',
        body: JSON.stringify(payload),
      })
    );
  });

  it('fetchFixedDepositPendingPayouts sends discrepancy_status filter', async () => {
    global.fetch.mockResolvedValueOnce({ ok: true, json: async () => [] });
    await api.fetchFixedDepositPendingPayouts({
      portfolio_scope: 'all',
      status: 'confirmed',
      discrepancy_status: 'open',
    });
    expect(global.fetch).toHaveBeenCalledWith(
      '/api/v1/fixed-deposit-pending-payouts?portfolio_scope=all&status=confirmed&discrepancy_status=open',
      expect.objectContaining(defaultFetchOptions)
    );
  });

  it('resolveFixedDepositPendingPayoutDiscrepancy posts comment', async () => {
    global.fetch.mockResolvedValueOnce({
      ok: true,
      json: async () => ({ id: 4, discrepancy_status: 'RESOLVED' }),
    });
    await api.resolveFixedDepositPendingPayoutDiscrepancy(4, 'Bank deducted extra TDS.');
    expect(global.fetch).toHaveBeenCalledWith(
      '/api/v1/fixed-deposit-pending-payouts/4/resolve-discrepancy',
      expect.objectContaining({
        ...defaultFetchOptions,
        method: 'POST',
        body: JSON.stringify({ comment: 'Bank deducted extra TDS.' }),
      })
    );
  });

  it('cancelFixedDeposit posts to cancel endpoint', async () => {
    global.fetch.mockResolvedValueOnce({
      ok: true,
      json: async () => ({ id: 7, status: 'CANCELLED', is_active: false }),
    });
    await api.cancelFixedDeposit(7, { cancellation_date: '2024-06-15' });
    expect(global.fetch).toHaveBeenCalledWith(
      '/api/v1/fixed-deposits/7/cancel',
      expect.objectContaining({
        ...defaultFetchOptions,
        method: 'POST',
        body: JSON.stringify({ cancellation_date: '2024-06-15' }),
      })
    );
  });

  it('withScopeParams uses portfolio_id for real portfolio', () => {
    const params = api.withScopeParams({ page: 1 }, { portfolio_id: 2, display_currency: 'USD' });
    expect(params.get('portfolio_id')).toBe('2');
    expect(params.has('portfolio_scope')).toBe(false);
    expect(params.get('display_currency')).toBe('USD');
  });

  it('withScopeParams never sends both portfolio_scope and portfolio_id', () => {
    const params = api.withScopeParams({}, { portfolio_scope: 'all', display_currency: 'EUR' });
    expect(params.get('portfolio_scope')).toBe('all');
    expect(params.has('portfolio_id')).toBe(false);
  });

  it('fetchPortfolioPerformance sends benchmark for return metrics', async () => {
    global.fetch.mockResolvedValueOnce({ ok: true, json: async () => ({ series: [] }) });
    await api.fetchPortfolioPerformance('cumulative_return', '^GSPC', '1Y', {
      portfolio_scope: 'all',
      display_currency: 'EUR',
    });
    const url = global.fetch.mock.calls[0][0];
    expect(url).toContain('benchmark=%5EGSPC');
    expect(url).toContain('metric=cumulative_return');
    expect(url).toContain('range=1Y');
  });

  it('importTransactionsCsv uses multipart file field', async () => {
    global.fetch.mockResolvedValueOnce({
      ok: true,
      json: async () => ({ success: true, imported_count: 1, errors: [] }),
    });
    const file = new File(['a'], 't.csv', { type: 'text/csv' });
    await api.importTransactionsCsv(file, 1);
    const [, opts] = global.fetch.mock.calls[0];
    expect(opts.method).toBe('POST');
    expect(opts.body).toBeInstanceOf(FormData);
    expect(opts.body.get('file')).toBe(file);
    expect(global.fetch.mock.calls[0][0]).toContain('portfolio_id=1');
  });

  it('importTransactionsCsv reports a reserved security migration rejection', async () => {
    global.fetch.mockResolvedValueOnce({
      ok: false,
      status: 400,
      json: async () => ({
        detail:
          'SECURITY_DELIVERY and SECURITY_RECEIPT are posted only by a verified native broker security migration. Pair the delivery and receipt in that import.',
        code: 'security_migration_import_only',
        errors: [{ row: 2, field: 'Action', message: 'paired import only' }],
      }),
    });
    const file = new File(['a'], 'migration.csv', { type: 'text/csv' });
    await expect(api.importTransactionsCsv(file, 1)).rejects.toMatchObject({
      code: 'security_migration_import_only',
      errors: [{ row: 2, field: 'Action', message: 'paired import only' }],
    });
  });

  it('importTransactionsCsv sends cash preview confirmation flags only when confirmed', async () => {
    global.fetch.mockResolvedValueOnce({
      ok: true,
      json: async () => ({ success: true, imported_count: 1, errors: [] }),
    });
    const file = new File(['a'], 'cash-aware.csv', { type: 'text/csv' });

    await api.importTransactionsCsv(file, 2, {
      createCashDeposits: true,
      cashPreviewConfirmed: true,
    });

    const url = global.fetch.mock.calls[0][0];
    expect(url).toContain('/api/v1/transactions/import-csv?');
    expect(url).toContain('portfolio_id=2');
    expect(url).toContain('create_cash_deposits=true');
    expect(url).toContain('cash_preview_confirmed=true');
  });

  it('previewBrokerStockImport posts the file and explicit listing selections', async () => {
    global.fetch.mockResolvedValueOnce({
      ok: true,
      json: async () => ({ posted: false, rows: [] }),
    });
    const file = new File(['date'], 'broker.csv', { type: 'text/csv' });
    await api.previewBrokerStockImport(file, 7, [{ isin: 'DE000TEST001', asset_symbol: 'SAP.DE' }]);
    const [url, opts] = global.fetch.mock.calls[0];
    expect(url).toContain('/api/v1/transactions/broker-stock-import/preview');
    expect(opts.body).toBeInstanceOf(FormData);
    expect(opts.body.get('portfolio_id')).toBe('7');
    expect(opts.body.get('file')).toBe(file);
    expect(opts.body.get('listing_selections')).toBe(
      JSON.stringify([{ isin: 'DE000TEST001', asset_symbol: 'SAP.DE' }])
    );
  });

  it('previewBrokerStockImport sends an explicit migration pair', async () => {
    global.fetch.mockResolvedValueOnce({
      ok: true,
      json: async () => ({ posted: false, rows: [] }),
    });
    const file = new File(['date'], 'broker.csv', { type: 'text/csv' });
    await api.previewBrokerStockImport(file, 7, [], [
      { delivery_source_row: 2, receipt_source_row: 3 },
    ]);
    const body = global.fetch.mock.calls[0][1].body;
    expect(body.get('migration_decisions')).toBe(
      JSON.stringify([{ delivery_source_row: 2, receipt_source_row: 3 }])
    );
    expect(body.get('listing_selections')).toBeNull();
    expect(body.get('redemption_decisions')).toBeNull();
  });

  it('previewBrokerStockImport sends an explicit bond redemption pair', async () => {
    global.fetch.mockResolvedValueOnce({
      ok: true,
      json: async () => ({ posted: false, rows: [] }),
    });
    const file = new File(['date'], 'broker.csv', { type: 'text/csv' });
    await api.previewBrokerStockImport(file, 7, [], [], [
      { retirement_source_row: 4, principal_source_row: 5 },
    ]);
    const body = global.fetch.mock.calls[0][1].body;
    expect(body.get('redemption_decisions')).toBe(
      JSON.stringify([{ retirement_source_row: 4, principal_source_row: 5 }])
    );
    expect(body.get('migration_decisions')).toBeNull();
  });

  it('applyBrokerStockImport posts the preview revision and does not send the file again', async () => {
    global.fetch.mockResolvedValueOnce({
      ok: true,
      json: async () => ({ posted: true, created_transaction_ids: [1], replayed: false }),
    });
    await api.applyBrokerStockImport({ proposalId: 4, portfolioId: 7, revision: 1 });
    const [url, opts] = global.fetch.mock.calls[0];
    expect(url).toContain('/api/v1/transactions/broker-stock-import/apply');
    expect(JSON.parse(opts.body)).toEqual({
      proposal_id: 4,
      portfolio_id: 7,
      revision: 1,
    });
  });

  it('previewSavingsStatementImport posts the file, account, and currency binding', async () => {
    global.fetch.mockResolvedValueOnce({
      ok: true,
      json: async () => ({ posted: false, rows: [] }),
    });
    const file = new File(['type,date,amount\n'], 'statement.csv', { type: 'text/csv' });
    await api.previewSavingsStatementImport(file, 4, 'EUR', [
      { source_row: 2, occurrence: 'existing' },
    ]);
    const [url, opts] = global.fetch.mock.calls[0];
    expect(url).toContain('/api/v1/savings-statement-import/preview');
    expect(opts.body).toBeInstanceOf(FormData);
    expect(opts.body.get('file')).toBe(file);
    expect(opts.body.get('bank_account_id')).toBe('4');
    expect(opts.body.get('currency')).toBe('EUR');
    expect(opts.body.get('decisions')).toBe(
      JSON.stringify([{ source_row: 2, occurrence: 'existing' }])
    );
  });

  it('listUnlinkedSavingsDeposits reads one account and does not post a link', async () => {
    global.fetch.mockResolvedValueOnce({
      ok: true,
      json: async () => ({ rows: [] }),
    });
    await api.listUnlinkedSavingsDeposits(4);
    const [url, opts] = global.fetch.mock.calls[0];
    expect(url).toContain('/api/v1/savings-statement-import/observations?');
    expect(url).toContain('bank_account_id=4');
    expect(opts.method || 'GET').not.toBe('POST');
  });

  it('applySavingsStatementImport posts the preview binding and does not send the file', async () => {
    global.fetch.mockResolvedValueOnce({
      ok: true,
      json: async () => ({ posted: true, replayed: false, created_movement_ids: [1] }),
    });
    await api.applySavingsStatementImport({
      proposalId: 8,
      bankAccountId: 4,
      currency: 'EUR',
      revision: 1,
    });
    const [url, opts] = global.fetch.mock.calls[0];
    expect(url).toContain('/api/v1/savings-statement-import/apply');
    expect(JSON.parse(opts.body)).toEqual({
      proposal_id: 8,
      bank_account_id: 4,
      currency: 'EUR',
      revision: 1,
    });
  });

  it('listUnmatchedBrokerTransfers reads one portfolio and does not post a link', async () => {
    global.fetch.mockResolvedValueOnce({
      ok: true,
      json: async () => ({ rows: [] }),
    });
    await api.listUnmatchedBrokerTransfers(7);
    const [url, opts] = global.fetch.mock.calls[0];
    expect(url).toContain('/api/v1/transactions/broker-stock-import/transfer-components?');
    expect(url).toContain('portfolio_id=7');
    expect(opts.method || 'GET').toBe('GET');
    expect(opts.body).toBeUndefined();
  });

  it('linkBrokerTransferComponents posts the two component ids and does not send cash', async () => {
    global.fetch.mockResolvedValueOnce({
      ok: true,
      json: async () => ({ link_id: 3, replayed: false, posted: false, created_ledger_entry_ids: [] }),
    });
    await api.linkBrokerTransferComponents({ outgoingComponentId: 8, incomingComponentId: 9 });
    const [url, opts] = global.fetch.mock.calls[0];
    expect(url).toContain('/api/v1/transactions/broker-stock-import/transfer-links');
    expect(JSON.parse(opts.body)).toEqual({
      outgoing_component_id: 8,
      incoming_component_id: 9,
    });
    expect(opts.body).not.toContain('amount');
  });

  it('throws an error on non-ok response', async () => {
    global.fetch.mockResolvedValueOnce({
      ok: false,
      json: async () => ({ message: 'Bad request' }),
    });

    await expect(api.fetchDashboardSummary()).rejects.toThrow('Bad request');
  });

  it('getPortfolioMetricSheet calls analytics performance-metrics with scope and range', async () => {
    global.fetch.mockResolvedValueOnce({ ok: true, json: async () => ({ metrics: {} }) });
    await api.getPortfolioMetricSheet({
      portfolio_scope: 'all',
      display_currency: 'EUR',
      range: '3Y',
      benchmark: '^GSPC',
    });
    const url = global.fetch.mock.calls[0][0];
    expect(url).toContain('/api/v1/analytics/performance-metrics?');
    expect(url).toContain('portfolio_scope=all');
    expect(url).toContain('display_currency=EUR');
    expect(url).toContain('range=3Y');
    expect(url).toContain('benchmark=%5EGSPC');
  });

  it('getAssetMetricSheet encodes symbol and passes folio_number', async () => {
    global.fetch.mockResolvedValueOnce({ ok: true, json: async () => ({ metrics: {} }) });
    await api.getAssetMetricSheet('120503', {
      portfolio_id: 2,
      display_currency: 'INR',
      range: 'ALL',
      folio_number: 'FOLIO-12345',
    });
    const url = global.fetch.mock.calls[0][0];
    expect(url).toContain('/api/v1/analytics/assets/120503/performance-metrics?');
    expect(url).toContain('portfolio_id=2');
    expect(url).toContain('display_currency=INR');
    expect(url).toContain('range=ALL');
    expect(url).toContain('folio_number=FOLIO-12345');
  });

  it('getCompareMetricSheet calls compare endpoint with subjects', async () => {
    global.fetch.mockResolvedValueOnce({ ok: true, json: async () => ({ subjects: [] }) });
    await api.getCompareMetricSheet({
      portfolio_scope: 'all',
      display_currency: 'EUR',
      range: '1Y',
      subjects: 'asset:AAPL,asset:MSFT',
    });
    const url = global.fetch.mock.calls[0][0];
    expect(url).toContain('/api/v1/analytics/compare?');
    expect(url).toContain('subjects=asset%3AAAPL%2Casset%3AMSFT');
    expect(url).toContain('range=1Y');
  });

  it('getCompareMetricSheet requires subjects', async () => {
    await expect(api.getCompareMetricSheet({ range: '1Y' })).rejects.toThrow('subjects is required');
  });

  it('fetchCashBalances calls balances endpoint with portfolio scope', async () => {
    global.fetch.mockResolvedValueOnce({
      ok: true,
      json: async () => ({ portfolio_scope: 'all', balances: [], totals_by_currency: [] }),
    });
    await api.fetchCashBalances({ portfolio_scope: 'all', display_currency: 'EUR' });
    expect(global.fetch).toHaveBeenCalledWith(
      '/api/v1/cash/balances?portfolio_scope=all',
      expect.objectContaining(defaultFetchOptions)
    );
  });

  it('fetchCashBalances passes portfolio_id and filters without display_currency', async () => {
    global.fetch.mockResolvedValueOnce({
      ok: true,
      json: async () => ({ balances: [] }),
    });
    await api.fetchCashBalances({
      portfolio_id: 2,
      display_currency: 'INR',
      as_of_date: '2026-06-01',
      currency: 'EUR',
    });
    const url = global.fetch.mock.calls[0][0];
    expect(url).toContain('/api/v1/cash/balances?');
    expect(url).toContain('portfolio_id=2');
    expect(url).not.toContain('display_currency');
    expect(url).toContain('as_of_date=2026-06-01');
    expect(url).toContain('currency=EUR');
  });

  it('fetchCashOverview calls overview endpoint with scope and display params', async () => {
    global.fetch.mockResolvedValueOnce({
      ok: true,
      json: async () => ({ rows: [], totals: {}, warnings: [] }),
    });
    await api.fetchCashOverview({
      portfolio_scope: 'all',
      display_currency: 'EUR',
      include_unassigned: true,
    });
    const url = global.fetch.mock.calls[0][0];
    expect(url).toContain('/api/v1/cash/overview?');
    expect(url).toContain('portfolio_scope=all');
    expect(url).toContain('display_currency=EUR');
    expect(url).toContain('include_unassigned=true');
  });

  it('fetchCashLedger calls ledger endpoint with pagination and filters', async () => {
    global.fetch.mockResolvedValueOnce({
      ok: true,
      json: async () => ({ items: [], total: 0, page: 1, page_size: 20, pages: 0 }),
    });
    await api.fetchCashLedger({
      portfolio_scope: 'all',
      display_currency: 'EUR',
      page: 2,
      page_size: 50,
      entry_type: 'CASH_DEPOSIT',
      date_from: '2026-01-01',
      date_to: '2026-06-01',
    });
    const url = global.fetch.mock.calls[0][0];
    expect(url).toContain('/api/v1/cash/ledger?');
    expect(url).toContain('portfolio_scope=all');
    expect(url).toContain('page=2');
    expect(url).toContain('page_size=50');
    expect(url).toContain('entry_type=CASH_DEPOSIT');
    expect(url).toContain('date_from=2026-01-01');
    expect(url).toContain('date_to=2026-06-01');
    expect(url).not.toContain('display_currency');
  });

  it('createCashDeposit posts JSON payload and returns parsed body', async () => {
    const responseBody = { id: 1, entry_type: 'CASH_DEPOSIT', amount: 1000 };
    global.fetch.mockResolvedValueOnce({
      ok: true,
      status: 201,
      json: async () => responseBody,
    });
    const payload = {
      portfolio_id: 1,
      date: '2026-06-04',
      currency: 'EUR',
      amount: 1000,
      source_of_funds: 'Bank',
      note: 'Test',
    };
    const result = await api.createCashDeposit(payload);
    const [url, opts] = global.fetch.mock.calls[0];
    expect(url).toBe('/api/v1/cash/deposits');
    expect(opts.method).toBe('POST');
    expect(JSON.parse(opts.body)).toEqual(payload);
    expect(result).toEqual(responseBody);
  });

  it('createCashDeposit reads response body only once on success', async () => {
    let jsonCalls = 0;
    const responseBody = { id: 42, entry_type: 'CASH_DEPOSIT', amount: 250 };
    global.fetch.mockResolvedValueOnce({
      ok: true,
      status: 201,
      json: async () => {
        jsonCalls += 1;
        if (jsonCalls > 1) {
          throw new TypeError("Failed to execute 'json' on 'Response': body stream already read");
        }
        return responseBody;
      },
    });

    const result = await api.createCashDeposit({
      portfolio_id: 1,
      date: '2026-06-04',
      currency: 'EUR',
      amount: 250,
    });

    expect(jsonCalls).toBe(1);
    expect(result).toEqual(responseBody);
  });

  it('createCashDeposit parses validation error once', async () => {
    let jsonCalls = 0;
    global.fetch.mockResolvedValueOnce({
      ok: false,
      status: 400,
      json: async () => {
        jsonCalls += 1;
        if (jsonCalls > 1) {
          throw new TypeError("Failed to execute 'json' on 'Response': body stream already read");
        }
        return { amount: ['amount must be positive'] };
      },
    });

    await expect(
      api.createCashDeposit({
        portfolio_id: 1,
        date: '2026-06-04',
        currency: 'EUR',
        amount: 0,
      })
    ).rejects.toMatchObject({
      name: 'CashApiError',
      message: 'amount: amount must be positive',
    });
    expect(jsonCalls).toBe(1);
  });

  it('createCashWithdrawal reads error body only once', async () => {
    let jsonCalls = 0;
    global.fetch.mockResolvedValueOnce({
      ok: false,
      status: 400,
      json: async () => {
        jsonCalls += 1;
        if (jsonCalls > 1) {
          throw new TypeError("Failed to execute 'json' on 'Response': body stream already read");
        }
        return {
          detail: 'Insufficient cash balance for withdrawal.',
          required: 500,
          available: 100,
          shortfall: 400,
          currency: 'EUR',
        };
      },
    });

    await expect(
      api.createCashWithdrawal({
        portfolio_id: 1,
        date: '2026-06-04',
        currency: 'EUR',
        amount: 500,
      })
    ).rejects.toMatchObject({
      name: 'CashApiError',
      required: 500,
      available: 100,
      shortfall: 400,
      currency: 'EUR',
    });
    expect(jsonCalls).toBe(1);
  });

  it('createCashWithdrawal throws CashApiError with shortfall fields', async () => {
    global.fetch.mockResolvedValueOnce({
      ok: false,
      status: 400,
      json: async () => ({
        detail: 'Insufficient cash balance for withdrawal.',
        required: 500,
        available: 100,
        shortfall: 400,
        currency: 'EUR',
      }),
    });
    await expect(
      api.createCashWithdrawal({
        portfolio_id: 1,
        date: '2026-06-04',
        currency: 'EUR',
        amount: 500,
      })
    ).rejects.toMatchObject({
      name: 'CashApiError',
      message: 'Insufficient cash balance for withdrawal.',
      required: 500,
      available: 100,
      shortfall: 400,
      currency: 'EUR',
    });
  });

  it('createCashTransfer posts JSON payload to transfers endpoint', async () => {
    const responseBody = {
      transfer_group_id: 10,
      date: '2026-06-06',
      source_currency: 'USD',
      source_amount: 1000,
      target_currency: 'EUR',
      target_amount: 920,
      implied_rate: 0.92,
      source_portfolio_id: 1,
      target_portfolio_id: 2,
      entries: [],
    };
    global.fetch.mockResolvedValueOnce({
      ok: true,
      status: 201,
      json: async () => responseBody,
    });
    const payload = {
      source_portfolio_id: 1,
      target_portfolio_id: 2,
      date: '2026-06-06',
      source_currency: 'USD',
      source_amount: 1000,
      target_currency: 'EUR',
      target_amount: 920,
      note: 'Broker conversion',
    };
    const result = await api.createCashTransfer(payload);
    const [url, opts] = global.fetch.mock.calls[0];
    expect(url).toBe('/api/v1/cash/transfers');
    expect(opts.method).toBe('POST');
    expect(JSON.parse(opts.body)).toEqual(payload);
    expect(result).toEqual(responseBody);
  });

  it('createBrokerSavingsTransfer posts the paired transfer payload', async () => {
    const responseBody = {
      id: 4,
      identity: 'broker_savings_transfer:4',
      replayed: false,
    };
    global.fetch.mockResolvedValueOnce({
      ok: true,
      status: 201,
      json: async () => responseBody,
    });
    const payload = {
      portfolio_id: 1,
      bank_account_id: 10,
      date: '2026-06-15',
      currency: 'EUR',
      amount: 40,
      note: '',
      direction: 'BROKER_TO_SAVINGS',
      request_key: 'key-1',
    };
    const result = await api.createBrokerSavingsTransfer(payload);
    const [url, opts] = global.fetch.mock.calls[0];
    expect(url).toBe('/api/v1/cash/broker-savings-transfers');
    expect(opts.method).toBe('POST');
    expect(JSON.parse(opts.body)).toEqual(payload);
    expect(result).toEqual(responseBody);
  });

  it('updateCashLedgerEntry sends PUT with parsed response', async () => {
    const responseBody = { id: 5, entry_type: 'CASH_DEPOSIT', amount: 900 };
    global.fetch.mockResolvedValueOnce({
      ok: true,
      status: 200,
      json: async () => responseBody,
    });
    const result = await api.updateCashLedgerEntry(5, {
      date: '2026-06-02',
      currency: 'EUR',
      amount: 900,
    });
    const [url, opts] = global.fetch.mock.calls[0];
    expect(url).toBe('/api/v1/cash/ledger/5');
    expect(opts.method).toBe('PUT');
    expect(result).toEqual(responseBody);
  });

  it('deleteCashLedgerEntry returns null on 204 without double json read', async () => {
    let jsonCalls = 0;
    global.fetch.mockResolvedValueOnce({
      ok: true,
      status: 204,
      json: async () => {
        jsonCalls += 1;
        throw new TypeError("Failed to execute 'json' on 'Response': body stream already read");
      },
    });
    const result = await api.deleteCashLedgerEntry(9);
    expect(result).toBeNull();
    expect(jsonCalls).toBe(0);
  });

  it('updateCashLedgerEntry surfaces future impact fields', async () => {
    global.fetch.mockResolvedValueOnce({
      ok: false,
      status: 409,
      json: async () => ({
        detail: 'This cash change would make future cash balance negative.',
        currency: 'EUR',
        earliest_negative_date: '2026-06-05',
        lowest_balance: -500,
        affected_entries: [
          {
            id: 2,
            date: '2026-06-05',
            entry_type: 'BUY_SETTLEMENT',
            amount: -1000,
            linked_transaction_id: 99,
            asset_symbol: 'AAPL',
          },
        ],
      }),
    });
    await expect(
      api.updateCashLedgerEntry(1, {
        date: '2026-06-01',
        currency: 'EUR',
        amount: 1,
      })
    ).rejects.toMatchObject({
      name: 'CashApiError',
      earliest_negative_date: '2026-06-05',
      lowest_balance: -500,
      affected_entries: expect.any(Array),
    });
  });

  it('deleteCashLedgerEntry reads error body only once on future impact', async () => {
    let jsonCalls = 0;
    global.fetch.mockResolvedValueOnce({
      ok: false,
      status: 409,
      json: async () => {
        jsonCalls += 1;
        if (jsonCalls > 1) {
          throw new TypeError("Failed to execute 'json' on 'Response': body stream already read");
        }
        return {
          detail: 'This cash change would make future cash balance negative.',
          currency: 'EUR',
          earliest_negative_date: '2026-06-10',
          lowest_balance: -100,
          affected_entries: [],
        };
      },
    });
    await expect(api.deleteCashLedgerEntry(3)).rejects.toMatchObject({
      name: 'CashApiError',
      earliest_negative_date: '2026-06-10',
    });
    expect(jsonCalls).toBe(1);
  });

  it('reverseCashLedgerEntry posts reversal payload', async () => {
    global.fetch.mockResolvedValueOnce({
      ok: true,
      status: 201,
      json: async () => ({
        original: { id: 103, is_reversed: true },
        reversal: { id: 201, entry_type: 'CASH_WITHDRAWAL', amount: -1109389 },
        message: 'Broker cash entry reversed.',
      }),
    });
    await api.reverseCashLedgerEntry(103, {
      reversal_date: '2026-06-26',
      reason: 'Recorded in broker ledger by mistake',
    });
    const [url, options] = global.fetch.mock.calls[0];
    expect(url).toContain('/api/v1/cash/ledger/103/reverse');
    expect(options.method).toBe('POST');
    expect(JSON.parse(options.body)).toEqual({
      reversal_date: '2026-06-26',
      reason: 'Recorded in broker ledger by mistake',
    });
  });

  it('withCashScopeParams never sends display_currency', () => {
    const params = api.withCashScopeParams({ currency: 'EUR' }, { portfolio_scope: 'all' });
    expect(params.get('portfolio_scope')).toBe('all');
    expect(params.has('display_currency')).toBe(false);
    expect(params.get('currency')).toBe('EUR');
  });

  it('createTransaction reads error body only once', async () => {
    let jsonCalls = 0;
    global.fetch.mockResolvedValueOnce({
      ok: false,
      status: 400,
      json: async () => {
        jsonCalls += 1;
        if (jsonCalls > 1) {
          throw new TypeError("Failed to execute 'json' on 'Response': body stream already read");
        }
        return {
          detail: 'Insufficient cash balance for purchase.',
          required: 1005,
          available: 500,
          shortfall: 505,
          currency: 'EUR',
        };
      },
    });

    await expect(
      api.createTransaction({
        asset_symbol: 'AAPL',
        date: '2026-06-04',
        type: 'BUY',
        quantity: 10,
        price_per_share: 100,
        currency: 'EUR',
        portfolio_id: 1,
      })
    ).rejects.toMatchObject({
      name: 'TransactionApiError',
      required: 1005,
      available: 500,
      shortfall: 505,
      currency: 'EUR',
    });
    expect(jsonCalls).toBe(1);
  });

  it('deleteTransaction throws TransactionApiError with future-impact fields', async () => {
    global.fetch.mockResolvedValueOnce({
      ok: false,
      status: 409,
      json: async () => ({
        detail: 'This transaction change would make future cash balance negative.',
        currency: 'EUR',
        earliest_negative_date: '2026-06-10',
        lowest_balance: -500,
        affected_entries: [
          {
            id: 12,
            date: '2026-06-10',
            entry_type: 'BUY_SETTLEMENT',
            amount: -1500,
            linked_transaction_id: 8,
            asset_symbol: 'AAPL',
          },
        ],
      }),
    });
    await expect(api.deleteTransaction(5)).rejects.toMatchObject({
      name: 'TransactionApiError',
      currency: 'EUR',
      earliest_negative_date: '2026-06-10',
      lowest_balance: -500,
      affected_entries: expect.any(Array),
    });
  });

  it('createTransaction throws TransactionApiError with shortfall fields', async () => {
    global.fetch.mockResolvedValueOnce({
      ok: false,
      status: 400,
      json: async () => ({
        detail: 'Insufficient cash balance for purchase.',
        required: 1005,
        available: 500,
        shortfall: 505,
        currency: 'EUR',
      }),
    });
    await expect(
      api.createTransaction({
        asset_symbol: 'AAPL',
        date: '2026-06-04',
        type: 'BUY',
        quantity: 10,
        price_per_share: 100,
        currency: 'EUR',
        portfolio_id: 1,
      })
    ).rejects.toMatchObject({
      name: 'TransactionApiError',
      message: 'Insufficient cash balance for purchase.',
      required: 1005,
      available: 500,
      shortfall: 505,
      currency: 'EUR',
    });
  });

  it('previewCashBulkEntries posts schedule payload', async () => {
    global.fetch.mockResolvedValueOnce({
      ok: true,
      status: 200,
      json: async () => ({ entry_count: 1, entries: [] }),
    });
    await api.previewCashBulkEntries({
      portfolio_id: 1,
      entry_type: 'CASH_DEPOSIT',
      currency: 'EUR',
      amount: 900,
      start_date: '2022-06-01',
      end_date: '2022-12-01',
      frequency: 'monthly',
    });
    const [url, opts] = global.fetch.mock.calls[0];
    expect(url).toBe('/api/v1/cash/bulk-entries/preview');
    expect(JSON.parse(opts.body)).toEqual({
      portfolio_id: 1,
      entry_type: 'CASH_DEPOSIT',
      currency: 'EUR',
      amount: 900,
      start_date: '2022-06-01',
      end_date: '2022-12-01',
      frequency: 'monthly',
      source_of_funds: '',
      note: '',
    });
  });

  it('applyCashBulkEntries always sends confirmed true', async () => {
    global.fetch.mockResolvedValueOnce({
      ok: true,
      status: 200,
      json: async () => ({ created_count: 0 }),
    });
    await api.applyCashBulkEntries({
      portfolio_id: 1,
      entry_type: 'CASH_DEPOSIT',
      currency: 'EUR',
      amount: 900,
      start_date: '2022-06-01',
      frequency: 'once',
    });
    const [, opts] = global.fetch.mock.calls[0];
    expect(JSON.parse(opts.body).confirmed).toBe(true);
  });

  it('previewCashBulkEntries surfaces CashApiError from backend', async () => {
    global.fetch.mockResolvedValueOnce({
      ok: false,
      status: 400,
      json: async () => ({ detail: 'End date is required for monthly frequency.' }),
    });
    await expect(
      api.previewCashBulkEntries({
        portfolio_id: 1,
        entry_type: 'CASH_DEPOSIT',
        currency: 'EUR',
        amount: 900,
        start_date: '2022-06-01',
        frequency: 'monthly',
      })
    ).rejects.toMatchObject({
      name: 'CashApiError',
      message: 'End date is required for monthly frequency.',
    });
  });

  it('createTransaction surfaces field validation errors', async () => {
    global.fetch.mockResolvedValueOnce({
      ok: false,
      status: 400,
      json: async () => ({
        asset_symbol: ['This field is required.'],
      }),
    });
    await expect(
      api.createTransaction({
        date: '2026-06-04',
        type: 'BUY',
        quantity: 1,
        price_per_share: 10,
        currency: 'EUR',
      })
    ).rejects.toMatchObject({
      name: 'TransactionApiError',
      message: 'asset_symbol: This field is required.',
      fieldErrors: { asset_symbol: ['This field is required.'] },
    });
  });
});

const FIRST_USER_SUMMARY = {
  current_value: 91827.45,
  realized_pl: 4412.18,
  total_invested: 67330.02,
  cash_accounts: [{ account_name: 'Prior Broker Cash', native_balance: 2500 }],
  allocation_buckets: { buckets: [{ label: 'Prior Equity', value: 80000 }] },
};

const SECOND_USER_SUMMARY = {
  current_value: 0,
  realized_pl: 0,
  total_invested: 0,
  cash_accounts: [],
  allocation_buckets: { buckets: [] },
};

function summaryCallCount() {
  return global.fetch.mock.calls.filter(([url]) => String(url).includes('/portfolio/summary')).length;
}

function jsonOk(data, status = 200) {
  return {
    ok: true,
    status,
    json: async () => data,
  };
}

function deferred() {
  let resolve;
  let reject;
  const promise = new Promise((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

describe('Dashboard summary cache account isolation', () => {
  const scope = { portfolio_scope: 'all', display_currency: 'EUR' };
  const light = { includeTimeseries: false };

  beforeEach(() => {
    global.fetch = vi.fn();
    api.invalidateDashboardSummaryCache();
    api.setUnauthorizedHandler(null);
  });

  it('does not reuse the previous user summary after logout and register', async () => {
    global.fetch
      .mockResolvedValueOnce(jsonOk(FIRST_USER_SUMMARY))
      .mockResolvedValueOnce(jsonOk({ detail: 'Logged out.' }))
      .mockResolvedValueOnce(jsonOk({ id: 2, username: 'freshuser' }, 201))
      .mockResolvedValueOnce(jsonOk(SECOND_USER_SUMMARY));

    const first = await api.fetchDashboardSummary(scope, light);
    expect(first.current_value).toBe(FIRST_USER_SUMMARY.current_value);
    expect(summaryCallCount()).toBe(1);

    await api.logout();
    await api.register({
      username: 'freshuser',
      email: 'fresh@example.com',
      password: 'StrongPass123!',
      password_confirm: 'StrongPass123!',
    });

    const second = await api.fetchDashboardSummary(scope, light);
    expect(summaryCallCount()).toBe(2);
    expect(second.current_value).toBe(0);
    expect(second.realized_pl).toBe(0);
    expect(second.total_invested).toBe(0);
    expect(second.cash_accounts).toEqual([]);
    expect(second.allocation_buckets.buckets).toEqual([]);
  });

  it('does not reuse the previous user summary after logout and login', async () => {
    global.fetch
      .mockResolvedValueOnce(jsonOk(FIRST_USER_SUMMARY))
      .mockResolvedValueOnce(jsonOk({ detail: 'Logged out.' }))
      .mockResolvedValueOnce(jsonOk({ id: 3, username: 'otheruser' }))
      .mockResolvedValueOnce(jsonOk(SECOND_USER_SUMMARY));

    await api.fetchDashboardSummary(scope, light);
    await api.logout();
    await api.login('otheruser', 'StrongPass123!');

    const second = await api.fetchDashboardSummary(scope, light);
    expect(summaryCallCount()).toBe(2);
    expect(second.current_value).toBe(0);
    expect(second.realized_pl).toBe(0);
    expect(second.total_invested).toBe(0);
    expect(second.cash_accounts).toEqual([]);
    expect(second.allocation_buckets.buckets).toEqual([]);
  });

  it('keeps same-session summary reuse until an auth identity change', async () => {
    global.fetch.mockResolvedValueOnce(jsonOk(FIRST_USER_SUMMARY));
    const first = await api.fetchDashboardSummary(scope, light);
    const again = await api.fetchDashboardSummary(scope, light);
    expect(first).toEqual(FIRST_USER_SUMMARY);
    expect(again).toEqual(FIRST_USER_SUMMARY);
    expect(summaryCallCount()).toBe(1);
  });

  it('does not let a late in-flight summary become the next session cache', async () => {
    const firstHold = deferred();
    global.fetch.mockImplementation((url) => {
      const path = String(url);
      if (path.includes('/portfolio/summary')) {
        if (summaryCallCount() === 1) return firstHold.promise;
        return Promise.resolve(jsonOk(SECOND_USER_SUMMARY));
      }
      if (path.includes('/auth/logout')) return Promise.resolve(jsonOk({ detail: 'Logged out.' }));
      if (path.includes('/auth/register')) {
        return Promise.resolve(jsonOk({ id: 2, username: 'freshuser' }, 201));
      }
      return Promise.resolve(jsonOk({}));
    });

    const firstRead = api.fetchDashboardSummary(scope, light);
    await api.logout();
    await api.register({
      username: 'freshuser',
      email: 'fresh@example.com',
      password: 'StrongPass123!',
      password_confirm: 'StrongPass123!',
    });
    const secondRead = api.fetchDashboardSummary(scope, light);

    firstHold.resolve(jsonOk(FIRST_USER_SUMMARY));
    await firstRead;
    const second = await secondRead;
    expect(summaryCallCount()).toBe(2);
    expect(second.current_value).toBe(0);
    expect(second.cash_accounts).toEqual([]);

    const reused = await api.fetchDashboardSummary(scope, light);
    expect(summaryCallCount()).toBe(2);
    expect(reused.current_value).toBe(0);
    expect(reused.realized_pl).toBe(0);
    expect(reused.total_invested).toBe(0);
    expect(reused.allocation_buckets.buckets).toEqual([]);
  });

  it('drops cached summary data when a non-auth request loses the session', async () => {
    global.fetch
      .mockResolvedValueOnce(jsonOk(FIRST_USER_SUMMARY))
      .mockResolvedValueOnce({
        ok: false,
        status: 401,
        json: async () => ({ detail: 'Authentication credentials were not provided.' }),
      })
      .mockResolvedValueOnce(jsonOk(SECOND_USER_SUMMARY));

    await api.fetchDashboardSummary(scope, light);
    await expect(api.fetchPortfolios()).rejects.toThrow();
    const second = await api.fetchDashboardSummary(scope, light);
    expect(summaryCallCount()).toBe(2);
    expect(second.current_value).toBe(0);
  });

  it('drops cached summary data when the saved pair request loses the session', async () => {
    global.fetch
      .mockResolvedValueOnce(jsonOk(FIRST_USER_SUMMARY))
      .mockResolvedValueOnce({
        ok: false,
        status: 401,
        json: async () => ({ detail: 'Authentication credentials were not provided.' }),
      })
      .mockResolvedValueOnce(jsonOk(SECOND_USER_SUMMARY));

    await api.fetchDashboardSummary(scope, light);
    await expect(api.fetchDashboardValuationPair(scope)).rejects.toThrow();
    const second = await api.fetchDashboardSummary(scope, light);
    expect(summaryCallCount()).toBe(2);
    expect(second.current_value).toBe(0);
    expect(second.cash_accounts).toEqual([]);
  });
});
