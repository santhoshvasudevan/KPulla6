const API_ROOT = (import.meta.env.VITE_API_BASE_URL || '').replace(/\/$/, '');
const BASE_URL = `${API_ROOT}/api/v1`;

let _dashboardSummaryCacheByScope = new Map();
let _dashboardSummaryCacheGeneration = 0;
let _onUnauthorized = null;

export function setUnauthorizedHandler(handler) {
  _onUnauthorized = handler;
}

export function invalidateDashboardSummaryCache() {
  _dashboardSummaryCacheGeneration += 1;
  _dashboardSummaryCacheByScope = new Map();
}

function getCookie(name) {
  if (typeof document === 'undefined') return '';
  const match = document.cookie.match(new RegExp(`(?:^|; )${name}=([^;]*)`));
  return match ? decodeURIComponent(match[1]) : '';
}

function defaultFetchOptions(options = {}) {
  const headers = new Headers(options.headers || {});
  const method = (options.method || 'GET').toUpperCase();
  if (method !== 'GET' && method !== 'HEAD' && method !== 'OPTIONS') {
    const csrf = getCookie('csrftoken');
    if (csrf) headers.set('X-CSRFToken', csrf);
  }
  if (!headers.has('Content-Type') && options.body && !(options.body instanceof FormData)) {
    headers.set('Content-Type', 'application/json');
  }
  return {
    credentials: 'include',
    ...options,
    headers,
  };
}

function buildUrl(path, params) {
  const qs = params ? `?${params.toString()}` : '';
  return `${BASE_URL}${path}${qs}`;
}

export async function getCachedMutualFundNav(schemeCode, navDate) {
  const params = new URLSearchParams({ scheme_code: schemeCode, nav_date: navDate });
  return fetchWithHandling(`/nav/lookup?${params.toString()}`);
}

export async function searchMutualFundSchemes(query, { signal } = {}) {
  const params = new URLSearchParams({ q: query });
  return fetchWithHandling(`/mutual-funds/schemes?${params.toString()}`, { signal });
}

export async function listOwnedMutualFundFolios(schemeCode, portfolioId, { query = '', signal } = {}) {
  const params = new URLSearchParams({
    scheme_code: schemeCode,
    portfolio_id: String(portfolioId),
  });
  if (query) params.set('q', query);
  return fetchWithHandling(`/mutual-funds/folios?${params.toString()}`, { signal });
}

export async function fetchMissingMutualFundNav(schemeCode, navDate) {
  return fetchWithHandling('/nav/fetch-missing', {
    method: 'POST',
    body: JSON.stringify({ scheme_code: schemeCode, nav_date: navDate }),
  });
}

export async function previewProvisionalMutualFundNav({
  schemeCode, navDate, provisionalNav, unitsAllotted, attemptId, transactionId,
  type, paidValue, fees, actualCashReceived,
}) {
  const body = {
    scheme_code: schemeCode,
    nav_date: navDate,
    provisional_nav: provisionalNav,
    units_allotted: unitsAllotted,
  };
  if (type) body.type = type;
  if (attemptId) body.attempt_id = attemptId;
  if (transactionId != null) body.transaction_id = transactionId;
  if (type === 'SELL') {
    if (paidValue !== undefined && paidValue !== '') body.paid_value = paidValue;
    if (fees !== undefined && fees !== '') body.fees = fees;
    if (actualCashReceived !== undefined && actualCashReceived !== '') {
      body.actual_cash_received = actualCashReceived;
    }
  }
  return fetchWithHandling('/nav/provisional-preview', {
    method: 'POST',
    body: JSON.stringify(body),
  });
}

export async function previewMutualFundAmount({
  schemeCode, navDate, investmentDate, units, paidValue, type, statementNav,
}) {
  const body = {
    scheme_code: schemeCode,
    nav_date: navDate,
    investment_date: investmentDate,
    units_allotted: units,
    paid_value: paidValue,
    type,
  };
  if (statementNav) body.statement_nav = statementNav;
  return fetchWithHandling('/nav/amount-preview', {
    method: 'POST',
    body: JSON.stringify(body),
  });
}

export async function fetchWithHandling(path, options = {}) {
  const response = await fetch(buildUrl(path), defaultFetchOptions(options));
  if (response.status === 401 && !path.startsWith('/auth/')) {
    invalidateDashboardSummaryCache();
    if (_onUnauthorized) _onUnauthorized();
  }
  if (!response.ok) {
    const errorData = await response.json().catch(() => ({}));
    const detail = errorData.detail;
    let message =
      typeof detail === 'string'
        ? detail
        : Array.isArray(detail)
          ? detail.map((d) => d.msg || JSON.stringify(d)).join('; ')
          : errorData.message || '';
    if (!message && typeof errorData === 'object') {
      const fieldMsgs = Object.entries(errorData)
        .filter(([key]) => key !== 'detail' && key !== 'message' && key !== 'hint')
        .map(([key, val]) => {
          const text = Array.isArray(val) ? val.join(', ') : String(val);
          return `${key}: ${text}`;
        });
      if (fieldMsgs.length) message = fieldMsgs.join('; ');
    }
    if (typeof errorData.hint === 'string' && errorData.hint) {
      message = message ? `${message} ${errorData.hint}` : errorData.hint;
    }
    if (!message) message = `Request failed (${response.status})`;
    throw new Error(message);
  }
  if (response.status === 204) return null;
  return response.json();
}

function _scopeKey(scopeParams) {
  if (!scopeParams) return 'portfolio_scope=all';
  const parts = [];
  if (scopeParams.portfolio_id != null) {
    parts.push(`portfolio_id=${scopeParams.portfolio_id}`);
  } else {
    parts.push('portfolio_scope=all');
  }
  parts.push(`display_currency=${encodeURIComponent(scopeParams.display_currency || 'EUR')}`);
  return parts.join('&');
}

export function withScopeParams(params, scopeParams) {
  const out = new URLSearchParams(params || {});
  if (scopeParams?.portfolio_id != null) {
    out.set('portfolio_id', String(scopeParams.portfolio_id));
  } else {
    out.set('portfolio_scope', 'all');
  }
  out.set('display_currency', String(scopeParams?.display_currency || 'EUR'));
  return out;
}

export async function fetchHealth() {
  return fetchWithHandling('/health');
}

export async function ensureCsrfCookie() {
  return fetchWithHandling('/auth/csrf');
}

export async function fetchCurrentUser() {
  return fetchWithHandling('/auth/me');
}

export async function login(usernameOrEmail, password) {
  const user = await fetchWithHandling('/auth/login', {
    method: 'POST',
    body: JSON.stringify({ username_or_email: usernameOrEmail, password }),
  });
  invalidateDashboardSummaryCache();
  return user;
}

export async function logout() {
  const result = await fetchWithHandling('/auth/logout', { method: 'POST' });
  invalidateDashboardSummaryCache();
  return result;
}

export async function register(payload) {
  const user = await fetchWithHandling('/auth/register', {
    method: 'POST',
    body: JSON.stringify(payload),
  });
  invalidateDashboardSummaryCache();
  return user;
}

export async function requestPasswordReset(email) {
  return fetchWithHandling('/auth/password-reset', {
    method: 'POST',
    body: JSON.stringify({ email }),
  });
}

export async function fetchPortfolios() {
  return fetchWithHandling('/portfolios');
}

export async function createPortfolio(data) {
  return fetchWithHandling('/portfolios', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(data),
  });
}

export async function updatePortfolio(id, data) {
  return fetchWithHandling(`/portfolios/${id}`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(data),
  });
}

export async function deletePortfolio(id) {
  return fetchWithHandling(`/portfolios/${id}`, { method: 'DELETE' });
}

export async function fetchTransactionReview(scopeParams = null) {
  const params = withScopeParams({}, scopeParams);
  params.delete('display_currency');
  return fetchWithHandling(`/transactions/review?${params.toString()}`);
}

export async function fetchTransactions(page = 1, pageSize = 20, scopeParams = null, filters = null) {
  const params = withScopeParams({ page, page_size: pageSize }, scopeParams);
  if (filters) {
    if (Array.isArray(filters.symbols) && filters.symbols.length > 0) {
      params.set('symbols', filters.symbols.join(','));
    }
    if (filters.date_from) params.set('date_from', filters.date_from);
    if (filters.date_to) params.set('date_to', filters.date_to);
  }
  return fetchWithHandling(`/transactions?${params.toString()}`);
}

export async function fetchTransactionFilterOptions(scopeParams = null) {
  const params = withScopeParams({}, scopeParams);
  // display_currency is irrelevant for filter options; keep payload minimal.
  params.delete('display_currency');
  return fetchWithHandling(`/transactions/filter-options?${params.toString()}`);
}

function _summaryCacheKey(scopeParams, options = {}) {
  const ts =
    options.includeTimeseries === false
      ? 'false'
      : options.includeTimeseries === true
        ? 'true'
        : 'default';
  return `${_scopeKey(scopeParams)}&include_timeseries=${ts}`;
}

export async function fetchDashboardSummary(scopeParams = null, options = {}) {
  const generation = _dashboardSummaryCacheGeneration;
  const key = _summaryCacheKey(scopeParams, options);
  const cache = _dashboardSummaryCacheByScope;
  if (cache.has(key)) {
    return cache.get(key);
  }
  const params = withScopeParams({}, scopeParams);
  if (options.includeTimeseries === false) {
    params.set('include_timeseries', 'false');
  } else if (options.includeTimeseries === true) {
    params.set('include_timeseries', 'true');
  }
  const pending = fetchWithHandling(`/portfolio/summary?${params.toString()}`);
  if (generation === _dashboardSummaryCacheGeneration) {
    _dashboardSummaryCacheByScope.set(key, pending);
  }
  return pending;
}

export async function fetchHoldings(scopeParams = null) {
  const params = withScopeParams({}, scopeParams);
  return fetchWithHandling(`/portfolio/holdings?${params.toString()}`);
}

export async function fetchDashboardValuationPair(scopeParams = null, { signal } = {}) {
  const params = withScopeParams({ metric: 'value', range: '1Y' }, scopeParams);
  const response = await fetch(
    buildUrl('/portfolio/dashboard-valuation-pair', params),
    defaultFetchOptions({ signal })
  );
  if (response.status === 401) {
    invalidateDashboardSummaryCache();
    if (_onUnauthorized) _onUnauthorized();
  }
  if (response.status === 404) {
    return { status: 'unavailable' };
  }
  if (!response.ok) {
    const errorData = await response.json().catch(() => ({}));
    throw new Error(errorData.detail || 'Saved Dashboard pair unavailable');
  }
  return response.json();
}

export async function fetchDashboardLinkedRange(scopeParams = null, range = '1Y', { signal } = {}) {
  const params = withScopeParams({ metric: 'value', range }, scopeParams);
  const response = await fetch(
    buildUrl('/portfolio/dashboard-linked-range', params),
    defaultFetchOptions({ signal })
  );
  if (response.status === 401) {
    invalidateDashboardSummaryCache();
    if (_onUnauthorized) _onUnauthorized();
  }
  if (response.status === 404) {
    return { status: 'unavailable' };
  }
  if (!response.ok) {
    const errorData = await response.json().catch(() => ({}));
    throw new Error(errorData.detail || 'Saved Dashboard linked range unavailable');
  }
  return response.json();
}

export async function checkDashboardValuationPair(scopeParams = null, heldVersion = null, { signal, linkedRange, acceptPatch = false } = {}) {
  const activeRange = linkedRange || '1Y';
  const body = {
    metric: 'value',
    range: '1Y',
    held_version: heldVersion,
    linked_range: activeRange,
    ...(scopeParams || {}),
  };
  if (acceptPatch) {
    body.accept_patch = true;
    body.held_payload_format = 1;
    body.held_range = activeRange;
  }
  const response = await fetch(
    buildUrl('/portfolio/dashboard-valuation-pair/check'),
    defaultFetchOptions({
      method: 'POST',
      body: JSON.stringify(body),
      signal,
    })
  );
  if (response.status === 401) {
    invalidateDashboardSummaryCache();
    if (_onUnauthorized) _onUnauthorized();
  }
  if (response.status === 404) {
    return { status: 'unavailable' };
  }
  if (!response.ok) {
    const errorData = await response.json().catch(() => ({}));
    throw new Error(errorData.detail || 'Saved Dashboard pair check failed');
  }
  return response.json();
}

export async function fetchPortfolioPerformance(
  metric = 'value',
  benchmarkSymbol = null,
  range = '1Y',
  scopeParams = null
) {
  const params = withScopeParams({ metric, range }, scopeParams);
  if (benchmarkSymbol && (metric === 'cumulative_return' || metric === 'twror')) {
    params.set('benchmark', benchmarkSymbol);
  }
  return fetchWithHandling(`/portfolio/performance?${params.toString()}`);
}

export async function fetchAllocationHistory(range = 'ALL', scopeParams = null) {
  const params = withScopeParams({ range }, scopeParams);
  return fetchWithHandling(`/portfolio/allocation-history?${params.toString()}`);
}

export async function fetchNetContributions(scopeParams = null) {
  const params = withScopeParams({}, scopeParams);
  return fetchWithHandling(`/portfolio/net-contributions?${params.toString()}`);
}

export async function previewSavingsFunding(payload) {
  return fetchWithHandling('/savings-funding-review/preview', {
    method: 'POST', body: JSON.stringify(payload),
  });
}

export async function confirmSavingsFunding(payload) {
  const result = await fetchWithHandling('/savings-funding-review/confirm', {
    method: 'POST', body: JSON.stringify(payload),
  });
  invalidateDashboardSummaryCache();
  return result;
}

export async function fetchReconciliationReport(scopeParams = null) {
  const params = withScopeParams({}, scopeParams);
  return fetchWithHandling(`/portfolio/reconciliation-report?${params.toString()}`);
}

export async function createReconciliationCheckpoint(payload, scopeParams = null) {
  const params = withScopeParams({}, scopeParams);
  return fetchWithHandling(`/portfolio/reconciliation/checkpoints?${params.toString()}`, {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}

export async function supersedeReconciliationCheckpoint(checkpointId, payload, scopeParams = null) {
  const params = withScopeParams({}, scopeParams);
  const id = encodeURIComponent(String(checkpointId));
  return fetchWithHandling(
    `/portfolio/reconciliation/checkpoints/${id}/supersede?${params.toString()}`,
    {
      method: 'POST',
      body: JSON.stringify(payload),
    }
  );
}

export async function createReconciliationEvidence(payload, scopeParams = null) {
  const params = withScopeParams({}, scopeParams);
  return fetchWithHandling(`/portfolio/reconciliation/evidence?${params.toString()}`, {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}

export async function confirmReconciliationCoverage(payload, scopeParams = null) {
  const params = withScopeParams({}, scopeParams);
  return fetchWithHandling(`/portfolio/reconciliation/confirm?${params.toString()}`, {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}

export async function fetchBenchmarkIndices() {
  const data = await fetchWithHandling('/benchmarks/indices');
  return data.indices || [];
}

export async function fetchAssetDetails(assetSymbol, scopeParams = null, folioNumber = null) {
  const sym = encodeURIComponent(assetSymbol);
  const params = withScopeParams({}, scopeParams);
  if (folioNumber) params.set("folio_number", folioNumber);
  return fetchWithHandling(`/portfolio/assets/${sym}?${params.toString()}`);
}

const RESERVED_API_ERROR_KEYS = [
  'detail',
  'message',
  'hint',
  'required',
  'available',
  'available_as_of_date',
  'current_balance',
  'shortfall',
  'currency',
  'investment_date',
  'latest_ledger_balance_date',
  'earliest_negative_date',
  'lowest_balance',
  'affected_entries',
];

function extractFieldErrors(errorData) {
  if (!errorData || typeof errorData !== 'object') return {};
  return Object.fromEntries(
    Object.entries(errorData).filter(([key]) => !RESERVED_API_ERROR_KEYS.includes(key))
  );
}

function buildApiErrorMessage(errorData, status) {
  if (!errorData || typeof errorData !== 'object') {
    return `Request failed (${status})`;
  }
  const detail = errorData.detail;
  let message =
    typeof detail === 'string'
      ? detail
      : Array.isArray(detail)
        ? detail.map((d) => d.msg || JSON.stringify(d)).join('; ')
        : errorData.message || '';
  if (!message && typeof errorData === 'object') {
    const fieldMsgs = Object.entries(errorData)
      .filter(([key]) => !RESERVED_API_ERROR_KEYS.includes(key))
      .map(([key, val]) => {
        const text = Array.isArray(val) ? val.join(', ') : String(val);
        return `${key}: ${text}`;
      });
    if (fieldMsgs.length) message = fieldMsgs.join('; ');
  }
  if (!message) message = `Request failed (${status})`;
  return message;
}

/** Structured API errors (detail, shortfall fields, field validation). */
export class ApiError extends Error {
  constructor(message, extras = {}) {
    super(message);
    this.name = 'ApiError';
    this.status = extras.status;
    this.detail = extras.detail;
    this.required = extras.required;
    this.available = extras.available;
    this.shortfall = extras.shortfall;
    this.currency = extras.currency;
    this.data = extras.data ?? null;
    this.fieldErrors = extras.fieldErrors ?? extractFieldErrors(this.data ?? {});
    this.earliest_negative_date = extras.earliest_negative_date;
    this.lowest_balance = extras.lowest_balance;
    this.affected_entries = extras.affected_entries ?? null;
  }
}

/** Fixed deposit write errors may include insufficient bank-balance fields. */
export class FixedDepositApiError extends ApiError {
  constructor(message, extras = {}) {
    super(message, extras);
    this.name = 'FixedDepositApiError';
    this.hint = extras.hint;
    this.available_as_of_date = extras.available_as_of_date;
    this.current_balance = extras.current_balance;
    this.investment_date = extras.investment_date;
    this.latest_ledger_balance_date = extras.latest_ledger_balance_date;
    this.bank_account_id = extras.bank_account_id;
    this.bank_account_portfolio_id = extras.bank_account_portfolio_id;
    this.bank_account_portfolio_name = extras.bank_account_portfolio_name;
    this.requested_portfolio_id = extras.requested_portfolio_id;
    this.portfolio_assignment_status = extras.portfolio_assignment_status;
    this.suggested_seed_date = extras.suggested_seed_date;
    this.suggested_seed_amount = extras.suggested_seed_amount;
  }
}

function buildFixedDepositApiError(errorData, status) {
  const data = errorData && typeof errorData === 'object' ? errorData : {};
  let message = buildApiErrorMessage(data, status);
  if (typeof data.hint === 'string' && data.hint && !message.includes(data.hint)) {
    message = message ? `${message} ${data.hint}` : data.hint;
  }
  return new FixedDepositApiError(message, {
    status,
    detail: data.detail,
    required: data.required,
    available: data.available,
    available_as_of_date: data.available_as_of_date,
    current_balance: data.current_balance,
    shortfall: data.shortfall,
    currency: data.currency,
    investment_date: data.investment_date,
    latest_ledger_balance_date: data.latest_ledger_balance_date,
    hint: data.hint,
    bank_account_id: data.bank_account_id,
    bank_account_portfolio_id: data.bank_account_portfolio_id,
    bank_account_portfolio_name: data.bank_account_portfolio_name,
    requested_portfolio_id: data.requested_portfolio_id,
    portfolio_assignment_status: data.portfolio_assignment_status,
    suggested_seed_date: data.suggested_seed_date,
    suggested_seed_amount: data.suggested_seed_amount,
    earliest_negative_date: data.earliest_negative_date,
    lowest_balance: data.lowest_balance,
    affected_entries: data.affected_entries,
    data,
  });
}

async function fixedDepositRequestWithHandling(path, { method = 'POST', body } = {}) {
  const hasJsonBody = body != null && method !== 'GET' && method !== 'DELETE';
  const response = await fetch(
    buildUrl(path),
    defaultFetchOptions({
      method,
      headers: hasJsonBody ? { 'Content-Type': 'application/json' } : undefined,
      body: hasJsonBody ? JSON.stringify(body) : undefined,
    })
  );
  if (response.status === 401 && !path.startsWith('/auth/')) {
    invalidateDashboardSummaryCache();
    if (_onUnauthorized) _onUnauthorized();
  }

  const payload =
    response.status === 204 ? null : await response.json().catch(() => null);

  if (!response.ok) {
    throw buildFixedDepositApiError(
      payload && typeof payload === 'object' ? payload : {},
      response.status
    );
  }
  return payload;
}

/** Transaction write errors may include insufficient-cash fields from the backend. */
export class TransactionApiError extends ApiError {
  constructor(message, extras = {}) {
    super(message, extras);
    this.name = 'TransactionApiError';
  }
}

function buildTransactionApiError(errorData, status) {
  const data = errorData && typeof errorData === 'object' ? errorData : {};
  return new TransactionApiError(buildApiErrorMessage(data, status), {
    status,
    detail: data.detail,
    required: data.required,
    available: data.available,
    shortfall: data.shortfall,
    currency: data.currency,
    earliest_negative_date: data.earliest_negative_date,
    lowest_balance: data.lowest_balance,
    affected_entries: data.affected_entries,
    data,
  });
}

/** Structured future-impact rejection from transaction or cash write APIs. */
export function futureImpactFromApiError(err) {
  if (!err || err.earliest_negative_date == null) return null;
  return {
    detail: err.detail ?? err.message,
    currency: err.currency,
    earliest_negative_date: err.earliest_negative_date,
    lowest_balance: err.lowest_balance,
    affected_entries: err.affected_entries,
  };
}

async function transactionRequestWithHandling(path, { method = 'POST', body } = {}) {
  const hasJsonBody = body != null && method !== 'GET' && method !== 'DELETE';
  const response = await fetch(
    buildUrl(path),
    defaultFetchOptions({
      method,
      headers: hasJsonBody ? { 'Content-Type': 'application/json' } : undefined,
      body: hasJsonBody ? JSON.stringify(body) : undefined,
    })
  );
  if (response.status === 401 && !path.startsWith('/auth/')) {
    invalidateDashboardSummaryCache();
    if (_onUnauthorized) _onUnauthorized();
  }

  const payload =
    response.status === 204 ? null : await response.json().catch(() => null);

  if (!response.ok) {
    throw buildTransactionApiError(
      payload && typeof payload === 'object' ? payload : {},
      response.status
    );
  }
  return payload;
}

export async function createTransaction(data) {
  const res = await transactionRequestWithHandling('/transactions', { method: 'POST', body: data });
  invalidateDashboardSummaryCache();
  return res;
}

export async function createPendingMfPurchase(data) {
  const res = await transactionRequestWithHandling('/transactions/pending-purchases', {
    method: 'POST',
    body: data,
  });
  invalidateDashboardSummaryCache();
  return res;
}

export async function previewPendingMfCompletion(id, data) {
  return transactionRequestWithHandling(
    `/transactions/pending-purchases/${id}/completion-preview`,
    { method: 'POST', body: data }
  );
}

export async function completePendingMfPurchase(id, data) {
  const res = await transactionRequestWithHandling(
    `/transactions/pending-purchases/${id}/complete`,
    { method: 'POST', body: data }
  );
  invalidateDashboardSummaryCache();
  return res;
}

export async function createPendingMfRedemption(data) {
  const res = await transactionRequestWithHandling('/transactions/pending-redemptions', {
    method: 'POST',
    body: data,
  });
  invalidateDashboardSummaryCache();
  return res;
}

export async function previewPendingMfRedemptionVerification(id, data) {
  return transactionRequestWithHandling(
    `/transactions/pending-redemptions/${id}/verification-preview`,
    { method: 'POST', body: data }
  );
}

export async function verifyPendingMfRedemption(id, data) {
  const res = await transactionRequestWithHandling(
    `/transactions/pending-redemptions/${id}/verify`,
    { method: 'POST', body: data }
  );
  invalidateDashboardSummaryCache();
  return res;
}

export async function previewPendingMfRedemptionReceipt(id, data) {
  return transactionRequestWithHandling(
    `/transactions/pending-redemptions/${id}/receipt-preview`,
    { method: 'POST', body: data }
  );
}

export async function receivePendingMfRedemption(id, data) {
  const res = await transactionRequestWithHandling(
    `/transactions/pending-redemptions/${id}/receipt`,
    { method: 'POST', body: data }
  );
  invalidateDashboardSummaryCache();
  return res;
}

export async function updateTransaction(id, data) {
  const res = await transactionRequestWithHandling(`/transactions/${id}`, { method: 'PUT', body: data });
  invalidateDashboardSummaryCache();
  return res;
}

export async function deleteTransaction(id) {
  const res = await transactionRequestWithHandling(`/transactions/${id}`, { method: 'DELETE' });
  invalidateDashboardSummaryCache();
  return res;
}

function _csvImportQuery(portfolioId, options = {}) {
  const params = new URLSearchParams();
  if (portfolioId != null) {
    params.set('portfolio_id', String(portfolioId));
  }
  if (options.createCashDeposits) {
    params.set('create_cash_deposits', 'true');
  }
  if (options.cashPreviewConfirmed) {
    params.set('cash_preview_confirmed', 'true');
  }
  const qs = params.toString();
  return qs ? `?${qs}` : '';
}

export async function previewCsvImportCash(file, portfolioId = null) {
  const formData = new FormData();
  formData.append('file', file);
  const response = await fetch(
    buildUrl(`/transactions/import-csv/preview-cash${_csvImportQuery(portfolioId)}`),
    defaultFetchOptions({
      method: 'POST',
      body: formData,
    })
  );
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    const err = new Error(data.detail || data.message || 'Cash preview failed');
    if (data.code) err.code = data.code;
    if (Array.isArray(data.errors)) err.errors = data.errors;
    throw err;
  }
  return data;
}

export async function importTransactionsCsv(file, portfolioId = null, options = {}) {
  const formData = new FormData();
  formData.append('file', file);
  const response = await fetch(
    buildUrl(`/transactions/import-csv${_csvImportQuery(portfolioId, options)}`),
    defaultFetchOptions({
      method: 'POST',
      body: formData,
    })
  );
  const data = await response.json().catch(() => ({}));
  if (response.status === 409) {
    const err = new Error(data.detail || 'CSV import requires cash deposit confirmation');
    err.code = 'csv_cash_preview_required';
    err.preview = data;
    throw err;
  }
  if (!response.ok) {
    const err = new Error(data.detail || data.message || 'Import failed');
    if (data.code) err.code = data.code;
    if (Array.isArray(data.errors)) err.errors = data.errors;
    throw err;
  }
  invalidateDashboardSummaryCache();
  return data;
}

export async function previewBrokerStockImport(
  file,
  portfolioId,
  listingSelections = [],
  migrationDecisions = [],
  redemptionDecisions = []
) {
  const formData = new FormData();
  formData.append('file', file);
  formData.append('portfolio_id', String(portfolioId));
  if (listingSelections.length) {
    formData.append('listing_selections', JSON.stringify(listingSelections));
  }
  if (migrationDecisions.length) {
    formData.append('migration_decisions', JSON.stringify(migrationDecisions));
  }
  if (redemptionDecisions.length) {
    formData.append('redemption_decisions', JSON.stringify(redemptionDecisions));
  }
  const response = await fetch(
    buildUrl('/transactions/broker-stock-import/preview'),
    defaultFetchOptions({ method: 'POST', body: formData })
  );
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new TransactionApiError(data.detail || 'Broker trade preview failed', { status: response.status, data });
  }
  return data;
}

export async function listUnmatchedBrokerTransfers(portfolioId) {
  const params = new URLSearchParams({ portfolio_id: String(portfolioId) });
  const response = await fetch(
    buildUrl('/transactions/broker-stock-import/transfer-components', params),
    defaultFetchOptions()
  );
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new TransactionApiError(data.detail || 'Posted transfers could not be loaded', {
      status: response.status,
      code: data.code,
      data,
    });
  }
  return data;
}

export async function linkBrokerTransferComponents({ outgoingComponentId, incomingComponentId }) {
  const response = await fetch(
    buildUrl('/transactions/broker-stock-import/transfer-links'),
    defaultFetchOptions({
      method: 'POST',
      body: JSON.stringify({
        outgoing_component_id: outgoingComponentId,
        incoming_component_id: incomingComponentId,
      }),
    })
  );
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new TransactionApiError(data.detail || 'Broker transfer link failed', {
      status: response.status,
      code: data.code,
      data,
    });
  }
  return data;
}

export async function applyBrokerStockImport({ proposalId, portfolioId, revision }) {
  const response = await fetch(
    buildUrl('/transactions/broker-stock-import/apply'),
    defaultFetchOptions({
      method: 'POST',
      body: JSON.stringify({
        proposal_id: proposalId,
        portfolio_id: portfolioId,
        revision,
      }),
    })
  );
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new TransactionApiError(data.detail || 'Broker trade import failed', {
      status: response.status,
      code: data.code,
      data,
    });
  }
  invalidateDashboardSummaryCache();
  return data;
}

export async function fetchStatementCorrectionCandidates(portfolioId) {
  const params = new URLSearchParams({ portfolio_id: String(portfolioId) });
  const response = await fetch(
    buildUrl('/statement-corrections/candidates', params),
    defaultFetchOptions()
  );
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new TransactionApiError(data.detail || 'Statement records could not be loaded', {
      status: response.status,
      code: data.code,
      data,
    });
  }
  return data;
}

export async function previewStatementCorrection({ portfolioId, reason, rows }) {
  const response = await fetch(
    buildUrl('/statement-corrections/preview'),
    defaultFetchOptions({
      method: 'POST',
      body: JSON.stringify({
        portfolio_id: portfolioId,
        reason,
        rows,
      }),
    })
  );
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new TransactionApiError(data.detail || 'Statement correction preview failed', {
      status: response.status,
      code: data.code,
      data,
    });
  }
  return data;
}

export async function applyStatementCorrection({ proposalId, portfolioId, revision }) {
  const response = await fetch(
    buildUrl('/statement-corrections/apply'),
    defaultFetchOptions({
      method: 'POST',
      body: JSON.stringify({
        proposal_id: proposalId,
        portfolio_id: portfolioId,
        revision,
      }),
    })
  );
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new TransactionApiError(data.detail || 'Statement correction failed', {
      status: response.status,
      code: data.code,
      data,
    });
  }
  invalidateDashboardSummaryCache();
  return data;
}

export async function previewSavingsStatementImport(file, bankAccountId, currency, decisions = []) {
  const formData = new FormData();
  formData.append('file', file);
  formData.append('bank_account_id', String(bankAccountId));
  formData.append('currency', currency);
  if (decisions.length) {
    formData.append('decisions', JSON.stringify(decisions));
  }
  const response = await fetch(
    buildUrl('/savings-statement-import/preview'),
    defaultFetchOptions({ method: 'POST', body: formData })
  );
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new TransactionApiError(data.detail || 'Savings statement preview failed', {
      status: response.status,
      code: data.code,
      data,
    });
  }
  return data;
}

export async function applySavingsStatementImport({ proposalId, bankAccountId, currency, revision }) {
  const response = await fetch(
    buildUrl('/savings-statement-import/apply'),
    defaultFetchOptions({
      method: 'POST',
      body: JSON.stringify({
        proposal_id: proposalId,
        bank_account_id: bankAccountId,
        currency,
        revision,
      }),
    })
  );
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new TransactionApiError(data.detail || 'Savings statement import failed', {
      status: response.status,
      code: data.code,
      data,
    });
  }
  invalidateDashboardSummaryCache();
  return data;
}

export async function listUnlinkedSavingsDeposits(bankAccountId) {
  const params = new URLSearchParams({ bank_account_id: String(bankAccountId) });
  const response = await fetch(
    buildUrl('/savings-statement-import/observations', params),
    defaultFetchOptions()
  );
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new TransactionApiError(data.detail || 'Applied savings deposits could not be loaded', {
      status: response.status,
      code: data.code,
      data,
    });
  }
  return data;
}

export async function linkSavingsStatementBrokerTransfer({
  observationId,
  brokerSavingsTransferId,
  brokerLedgerEntryId,
}) {
  const response = await fetch(
    buildUrl('/savings-statement-import/broker-links'),
    defaultFetchOptions({
      method: 'POST',
      body: JSON.stringify({
        observation_id: observationId,
        broker_savings_transfer_id: brokerSavingsTransferId,
        broker_ledger_entry_id: brokerLedgerEntryId,
      }),
    })
  );
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new TransactionApiError(data.detail || 'Savings statement link failed', {
      status: response.status,
      code: data.code,
      data,
    });
  }
  return data;
}

export async function getSettings() {
  return fetchWithHandling('/settings');
}

export async function updateSettings(data) {
  const res = await fetchWithHandling('/settings', {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(data),
  });
  invalidateDashboardSummaryCache();
  return res;
}

export async function refreshPrices() {
  return fetchWithHandling('/prices/refresh', { method: 'POST' });
}

export async function forceSyncPortfolio() {
  return fetchWithHandling('/portfolio/force-sync', { method: 'POST' });
}

function _scopeParamsFromMetricSheetParams(params = {}) {
  const { portfolio_id, portfolio_scope, display_currency } = params;
  if (portfolio_id != null) {
    return { portfolio_id, display_currency };
  }
  return {
    portfolio_scope: portfolio_scope ?? 'all',
    display_currency,
  };
}

export function buildMetricSheetQueryParams(params = {}) {
  const {
    portfolio_id,
    portfolio_scope,
    display_currency,
    range = '1Y',
    benchmark,
    folio_number,
    subjects,
    ...rest
  } = params;

  const qs = withScopeParams({ range, ...rest }, _scopeParamsFromMetricSheetParams(params));

  if (benchmark) {
    qs.set('benchmark', benchmark);
  }
  if (folio_number) {
    qs.set('folio_number', folio_number);
  }
  if (subjects) {
    qs.set('subjects', subjects);
  }

  return qs;
}

/** GET /api/v1/analytics/performance-metrics — portfolio Metric Sheet. */
export async function getPortfolioMetricSheet(params = {}) {
  const qs = buildMetricSheetQueryParams(params);
  return fetchWithHandling(`/analytics/performance-metrics?${qs.toString()}`);
}

/** GET /api/v1/analytics/assets/{symbol}/performance-metrics — asset Metric Sheet. */
export async function getAssetMetricSheet(assetSymbol, params = {}) {
  const sym = encodeURIComponent(assetSymbol);
  const qs = buildMetricSheetQueryParams(params);
  return fetchWithHandling(`/analytics/assets/${sym}/performance-metrics?${qs.toString()}`);
}

/** GET /api/v1/analytics/compare — two-asset Metric Sheet comparison. */
export async function getCompareMetricSheet(params = {}) {
  if (!params.subjects) {
    throw new Error('subjects is required for compare Metric Sheet');
  }
  const qs = buildMetricSheetQueryParams(params);
  return fetchWithHandling(`/analytics/compare?${qs.toString()}`);
}

/** Cash API errors may include insufficient-cash fields from the backend. */
export class CashApiError extends ApiError {
  constructor(message, extras = {}) {
    super(message, extras);
    this.name = 'CashApiError';
  }
}

export function withCashScopeParams(params, scopeParams) {
  const out = new URLSearchParams(params || {});
  if (scopeParams?.portfolio_id != null) {
    out.set('portfolio_id', String(scopeParams.portfolio_id));
  } else {
    out.set('portfolio_scope', scopeParams?.portfolio_scope ?? 'all');
  }
  return out;
}

function cashScopeFromPortfolioContext(scopeParams) {
  if (!scopeParams) return null;
  if (scopeParams.portfolio_id != null) {
    return { portfolio_id: scopeParams.portfolio_id };
  }
  return { portfolio_scope: scopeParams.portfolio_scope ?? 'all' };
}

function appendCashQueryParams(qs, extra = {}) {
  if (extra.as_of_date) qs.set('as_of_date', extra.as_of_date);
  if (extra.currency) qs.set('currency', extra.currency);
  if (extra.display_currency) qs.set('display_currency', extra.display_currency);
  if (extra.include_unassigned != null && extra.include_unassigned !== '') {
    qs.set('include_unassigned', String(extra.include_unassigned));
  }
  if (extra.entry_type) qs.set('entry_type', extra.entry_type);
  if (extra.date_from) qs.set('date_from', extra.date_from);
  if (extra.date_to) qs.set('date_to', extra.date_to);
  if (extra.page != null) qs.set('page', String(extra.page));
  if (extra.page_size != null) qs.set('page_size', String(extra.page_size));
  return qs;
}


async function cashRequestWithHandling(path, { method = 'POST', body, invalidateSummary = true } = {}) {
  const hasJsonBody = body != null && method !== 'GET' && method !== 'DELETE';
  const response = await fetch(
    buildUrl(path),
    defaultFetchOptions({
      method,
      headers: hasJsonBody ? { 'Content-Type': 'application/json' } : undefined,
      body: hasJsonBody ? JSON.stringify(body) : undefined,
    })
  );
  if (response.status === 401 && !path.startsWith('/auth/')) {
    invalidateDashboardSummaryCache();
    if (_onUnauthorized) _onUnauthorized();
  }

  const payload =
    response.status === 204 ? null : await response.json().catch(() => null);

  if (!response.ok) {
    const errorData = payload && typeof payload === 'object' ? payload : {};
    throw new CashApiError(buildApiErrorMessage(errorData, response.status), {
      status: response.status,
      detail: errorData.detail,
      required: errorData.required,
      available: errorData.available,
      shortfall: errorData.shortfall,
      currency: errorData.currency,
      earliest_negative_date: errorData.earliest_negative_date,
      lowest_balance: errorData.lowest_balance,
      affected_entries: errorData.affected_entries,
      data: errorData,
    });
  }
  if (invalidateSummary) {
    invalidateDashboardSummaryCache();
  }
  return payload;
}

async function postCashWithHandling(path, body, options = {}) {
  return cashRequestWithHandling(path, { method: 'POST', body, ...options });
}

/** GET /api/v1/cash/balances — native balances; no display-currency conversion. */
export async function fetchCashBalances(params = {}) {
  const {
    portfolio_scope,
    portfolio_id,
    as_of_date,
    currency,
    display_currency: _displayCurrency,
    ...rest
  } = params;
  const scope = cashScopeFromPortfolioContext({ portfolio_scope, portfolio_id });
  const qs = appendCashQueryParams(withCashScopeParams(rest, scope), {
    as_of_date,
    currency,
  });
  return fetchWithHandling(`/cash/balances?${qs.toString()}`);
}

/** GET /api/v1/cash/overview — read-only broker + bank cash rows (CASH-UNIFY-1). */
export async function fetchCashOverview(params = {}) {
  const {
    portfolio_scope,
    portfolio_id,
    as_of_date,
    display_currency,
    include_unassigned,
    ...rest
  } = params;
  const scope = cashScopeFromPortfolioContext({ portfolio_scope, portfolio_id });
  const qs = appendCashQueryParams(withCashScopeParams(rest, scope), {
    as_of_date,
    display_currency,
    include_unassigned,
  });
  return fetchWithHandling(`/cash/overview?${qs.toString()}`);
}

/** GET /api/v1/cash/ledger — paginated ledger entries. */
export async function fetchCashLedger(params = {}) {
  const {
    portfolio_scope,
    portfolio_id,
    currency,
    entry_type,
    date_from,
    date_to,
    page = 1,
    page_size = 20,
    display_currency: _displayCurrency,
    ...rest
  } = params;
  const scope = cashScopeFromPortfolioContext({ portfolio_scope, portfolio_id });
  const qs = appendCashQueryParams(withCashScopeParams(rest, scope), {
    currency,
    entry_type,
    date_from,
    date_to,
    page,
    page_size,
  });
  return fetchWithHandling(`/cash/ledger?${qs.toString()}`);
}

/** POST /api/v1/cash/deposits */
export async function createCashDeposit(payload) {
  return postCashWithHandling('/cash/deposits', payload);
}

/** POST /api/v1/cash/withdrawals */
export async function createCashWithdrawal(payload) {
  return postCashWithHandling('/cash/withdrawals', payload);
}

/** POST /api/v1/cash/transfers — same-currency portfolio-to-portfolio transfer (Cash-8A). */
export async function createCashTransfer(payload) {
  return postCashWithHandling('/cash/transfers', payload);
}

/** GET /api/v1/cash/broker-savings-transfers */
export async function fetchBrokerSavingsTransfers(params = {}) {
  const qs = new URLSearchParams();
  if (params.portfolio_id != null && params.portfolio_id !== '') {
    qs.set('portfolio_id', String(params.portfolio_id));
  }
  const query = qs.toString();
  return fetchWithHandling(
    `/cash/broker-savings-transfers${query ? `?${query}` : ''}`
  );
}

/** POST /api/v1/cash/broker-savings-transfers — same-currency broker to linked savings. */
export async function createBrokerSavingsTransfer(payload) {
  return postCashWithHandling('/cash/broker-savings-transfers', payload);
}

/** PUT /api/v1/cash/ledger/{id} — manual deposit/withdrawal only. */
export async function updateCashLedgerEntry(id, payload) {
  return cashRequestWithHandling(`/cash/ledger/${id}`, { method: 'PUT', body: payload });
}

/** DELETE /api/v1/cash/ledger/{id} — manual deposit/withdrawal only. */
export async function deleteCashLedgerEntry(id) {
  return cashRequestWithHandling(`/cash/ledger/${id}`, { method: 'DELETE' });
}

/** POST /api/v1/cash/ledger/{id}/reverse — audited broker cash reversal (CASH-CORR-1A). */
export async function reverseCashLedgerEntry(id, payload) {
  return cashRequestWithHandling(`/cash/ledger/${id}/reverse`, {
    method: 'POST',
    body: payload,
  });
}

function buildCashBulkEntriesBody(payload = {}) {
  const body = {
    portfolio_id: payload.portfolio_id,
    entry_type: payload.entry_type,
    currency: payload.currency,
    amount: payload.amount,
    start_date: payload.start_date,
    frequency: payload.frequency,
    source_of_funds: payload.source_of_funds || '',
    note: payload.note || '',
  };
  if (payload.end_date) body.end_date = payload.end_date;
  return body;
}

/** POST /api/v1/cash/bulk-entries/preview — schedule manual cash rows (Cash-7D). */
export async function previewCashBulkEntries(payload) {
  return postCashWithHandling('/cash/bulk-entries/preview', buildCashBulkEntriesBody(payload), {
    invalidateSummary: false,
  });
}

/** POST /api/v1/cash/bulk-entries/apply — confirmed bulk manual entries. */
export async function applyCashBulkEntries(payload) {
  return postCashWithHandling('/cash/bulk-entries/apply', {
    ...buildCashBulkEntriesBody(payload),
    confirmed: true,
  });
}

/** GET /api/v1/bank-accounts */
export async function fetchBankAccounts() {
  return fetchWithHandling('/bank-accounts');
}

/** POST /api/v1/bank-accounts */
export async function createBankAccount(payload) {
  const res = await fetchWithHandling('/bank-accounts', {
    method: 'POST',
    body: JSON.stringify(payload),
  });
  invalidateDashboardSummaryCache();
  return res;
}

/** PUT /api/v1/bank-accounts/{id} */
export async function updateBankAccount(id, payload) {
  const res = await fetchWithHandling(`/bank-accounts/${id}`, {
    method: 'PUT',
    body: JSON.stringify(payload),
  });
  invalidateDashboardSummaryCache();
  return res;
}

/** DELETE /api/v1/bank-accounts/{id} — soft deactivate */
export async function deleteBankAccount(id) {
  const res = await fetchWithHandling(`/bank-accounts/${id}`, { method: 'DELETE' });
  invalidateDashboardSummaryCache();
  return res;
}

/** GET /api/v1/bank-accounts/{id}/balance — current and optional as-of ledger balance */
export async function fetchBankAccountBalance(id, { as_of } = {}) {
  const params = new URLSearchParams();
  if (as_of) params.set('as_of', as_of);
  const qs = params.toString();
  return fetchWithHandling(qs ? `/bank-accounts/${id}/balance?${qs}` : `/bank-accounts/${id}/balance`);
}

/** POST /api/v1/bank-accounts/{id}/seed-balance — historical MANUAL_DEPOSIT for backdated FD funding */
export async function seedBankAccountHistoricalBalance(id, payload) {
  return fetchWithHandling(`/bank-accounts/${id}/seed-balance`, {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}

/** POST /api/v1/bank-accounts/{id}/seed-opening-balance */
export async function seedBankAccountOpeningBalance(id) {
  return fetchWithHandling(`/bank-accounts/${id}/seed-opening-balance`, {
    method: 'POST',
  });
}

/** GET /api/v1/cash-movements */
export async function fetchCashMovements(params = {}) {
  const search = new URLSearchParams();
  if (params.bank_account_id != null) {
    search.set('bank_account_id', String(params.bank_account_id));
  }
  if (params.page != null) search.set('page', String(params.page));
  if (params.page_size != null) search.set('page_size', String(params.page_size));
  const qs = search.toString();
  return fetchWithHandling(qs ? `/cash-movements?${qs}` : '/cash-movements');
}

/** POST /api/v1/cash-movements */
export async function createCashMovement(payload) {
  const res = await fetchWithHandling('/cash-movements', {
    method: 'POST',
    body: JSON.stringify(payload),
  });
  invalidateDashboardSummaryCache();
  return res;
}

/** POST /api/v1/cash-movements/{id}/reverse */
export async function reverseCashMovement(movementId, payload) {
  const res = await fetchWithHandling(`/cash-movements/${movementId}/reverse`, {
    method: 'POST',
    body: JSON.stringify(payload),
  });
  invalidateDashboardSummaryCache();
  return res;
}

function withFdScopeParams(params, scopeParams) {
  const out = new URLSearchParams(params || {});
  if (scopeParams?.portfolio_id != null) {
    out.set('portfolio_id', String(scopeParams.portfolio_id));
  } else {
    out.set('portfolio_scope', 'all');
  }
  return out;
}

/** GET /api/v1/fixed-deposits
 * Optional scopeParams.lifecycle_view: 'current' | 'history' (#41).
 * Omitting lifecycle_view preserves the legacy all-active list for callers.
 */
export async function fetchFixedDeposits(scopeParams = null) {
  const params = withFdScopeParams({}, scopeParams);
  if (scopeParams?.lifecycle_view) {
    params.set('lifecycle_view', String(scopeParams.lifecycle_view));
  }
  return fetchWithHandling(`/fixed-deposits?${params.toString()}`);
}

/** GET /api/v1/fixed-deposits/{id}/detail — FD detail with schedule, actuals, FY summary */
export async function fetchFixedDepositDetail(fdId, query = {}) {
  const params = new URLSearchParams();
  if (query.financial_year) {
    params.set('financial_year', query.financial_year);
  }
  if (query.fy_start) {
    params.set('fy_start', query.fy_start);
  }
  if (query.fy_end) {
    params.set('fy_end', query.fy_end);
  }
  const qs = params.toString();
  return fetchWithHandling(`/fixed-deposits/${fdId}/detail${qs ? `?${qs}` : ''}`);
}

/** GET /api/v1/fixed-deposits/maturity-estimate — read-only maturity estimate preview */
export async function fetchFixedDepositMaturityEstimate({
  principal_amount,
  interest_rate_percent,
  interest_payout_frequency,
  investment_date,
  maturity_date,
}) {
  const params = new URLSearchParams({
    principal_amount: String(principal_amount),
    interest_rate_percent: String(interest_rate_percent),
    interest_payout_frequency,
    investment_date,
    maturity_date,
  });
  return fetchWithHandling(`/fixed-deposits/maturity-estimate?${params.toString()}`);
}

/** POST /api/v1/fixed-deposits */
export async function createFixedDeposit(payload) {
  const res = await fixedDepositRequestWithHandling('/fixed-deposits', {
    method: 'POST',
    body: payload,
  });
  invalidateDashboardSummaryCache();
  return res;
}

/** PUT /api/v1/fixed-deposits/{id} */
export async function updateFixedDeposit(id, payload) {
  return fetchWithHandling(`/fixed-deposits/${id}`, {
    method: 'PUT',
    body: JSON.stringify(payload),
  });
}

/** DELETE /api/v1/fixed-deposits/{id} — soft deactivate */
export async function deleteFixedDeposit(id) {
  return fetchWithHandling(`/fixed-deposits/${id}`, { method: 'DELETE' });
}

/** GET /api/v1/fixed-deposits/{id}/interest-payments */
export async function fetchFixedDepositInterestPayments(fdId) {
  return fetchWithHandling(`/fixed-deposits/${fdId}/interest-payments`);
}

/** POST /api/v1/fixed-deposits/{id}/interest-payments */
export async function createFixedDepositInterestPayment(fdId, payload) {
  return fetchWithHandling(`/fixed-deposits/${fdId}/interest-payments`, {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}

/** PATCH /api/v1/fixed-deposit-interest-payments/{payment_id} */
export async function updateFixedDepositInterestPayment(paymentId, payload) {
  return fixedDepositRequestWithHandling(`/fixed-deposit-interest-payments/${paymentId}`, {
    method: 'PATCH',
    body: payload,
  });
}

/** GET /api/v1/fixed-deposit-interest-payments/{payment_id} */
export async function fetchFixedDepositInterestPayment(paymentId) {
  return fetchWithHandling(`/fixed-deposit-interest-payments/${paymentId}`);
}

/** POST /api/v1/fixed-deposit-interest-payments/{payment_id}/reverse */
export async function reverseFixedDepositInterestPayment(paymentId, payload) {
  return fixedDepositRequestWithHandling(`/fixed-deposit-interest-payments/${paymentId}/reverse`, {
    method: 'POST',
    body: payload,
  });
}

/** POST /api/v1/fixed-deposits/{id}/cancel */
export async function cancelFixedDeposit(id, payload = {}) {
  return fetchWithHandling(`/fixed-deposits/${id}/cancel`, {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}

/** POST /api/v1/fixed-deposits/{id}/mark-matured */
export async function markFixedDepositMatured(fdId) {
  return fetchWithHandling(`/fixed-deposits/${fdId}/mark-matured`, { method: 'POST' });
}

/** POST /api/v1/fixed-deposits/{id}/settle */
export async function settleFixedDeposit(fdId, payload) {
  return fetchWithHandling(`/fixed-deposits/${fdId}/settle`, {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}

/** POST /api/v1/fixed-deposits/{id}/renew */
export async function renewFixedDeposit(fdId, payload) {
  return fetchWithHandling(`/fixed-deposits/${fdId}/renew`, {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}

/** GET /api/v1/fixed-deposits/{id}/settlements */
export async function fetchFixedDepositSettlements(fdId) {
  return fetchWithHandling(`/fixed-deposits/${fdId}/settlements`);
}

/** GET /api/v1/fixed-deposit-pending-payouts — scoped pending final payouts (#45).
 * Optional scopeParams.status: 'pending' (default) | 'confirmed' | 'all'.
 * Optional scopeParams.discrepancy_status: 'none' | 'open' | 'resolved' (#46).
 */
export async function fetchFixedDepositPendingPayouts(scopeParams = null) {
  const params = withFdScopeParams({}, scopeParams);
  if (scopeParams?.status) {
    params.set('status', String(scopeParams.status));
  }
  if (scopeParams?.discrepancy_status) {
    params.set('discrepancy_status', String(scopeParams.discrepancy_status));
  }
  return fetchWithHandling(`/fixed-deposit-pending-payouts?${params.toString()}`);
}

/** POST /api/v1/fixed-deposit-pending-payouts/{id}/confirm — records actual payout */
export async function confirmFixedDepositPendingPayout(pendingId, payload) {
  return fetchWithHandling(`/fixed-deposit-pending-payouts/${pendingId}/confirm`, {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}

/** POST /api/v1/fixed-deposit-pending-payouts/{id}/resolve-discrepancy — review metadata only (#46) */
export async function resolveFixedDepositPendingPayoutDiscrepancy(pendingId, comment) {
  return fetchWithHandling(
    `/fixed-deposit-pending-payouts/${pendingId}/resolve-discrepancy`,
    {
      method: 'POST',
      body: JSON.stringify({ comment }),
    }
  );
}

/** Build query params for FD interest report JSON/CSV endpoints. */
export function buildFixedDepositInterestReportParams(query = {}) {
  const params = new URLSearchParams();
  if (query.portfolio_id != null) {
    params.set('portfolio_id', String(query.portfolio_id));
  } else {
    params.set('portfolio_scope', query.portfolio_scope ?? 'all');
  }
  if (query.display_currency) {
    params.set('display_currency', String(query.display_currency));
  }
  if (query.start_date) params.set('start_date', query.start_date);
  if (query.end_date) params.set('end_date', query.end_date);
  if (query.group_by) params.set('group_by', query.group_by);
  return params;
}

function parseContentDispositionFilename(header) {
  if (!header) return null;
  const match = /filename="([^"]+)"/i.exec(header);
  return match ? match[1] : null;
}

/** GET /api/v1/reports/fixed-deposit-interest */
export async function fetchFixedDepositInterestReport(query = {}) {
  const params = buildFixedDepositInterestReportParams(query);
  return fetchWithHandling(`/reports/fixed-deposit-interest?${params.toString()}`);
}

/** GET /api/v1/reports/fixed-deposit-interest/export.csv — detail rows only. */
export async function exportFixedDepositInterestReportCsv(query = {}) {
  const params = buildFixedDepositInterestReportParams(query);
  params.delete('group_by');
  const response = await fetch(
    buildUrl(`/reports/fixed-deposit-interest/export.csv?${params.toString()}`),
    defaultFetchOptions()
  );
  if (response.status === 401) {
    invalidateDashboardSummaryCache();
    if (_onUnauthorized) _onUnauthorized();
  }
  if (!response.ok) {
    const errorData = await response.json().catch(() => ({}));
    const detail = errorData.detail;
    const message =
      typeof detail === 'string'
        ? detail
        : errorData.message || `Export failed (${response.status})`;
    throw new Error(message);
  }
  const blob = await response.blob();
  const filename =
    parseContentDispositionFilename(response.headers.get('Content-Disposition')) ||
    'fd-interest-tax.csv';
  return { blob, filename };
}

export function downloadBlobFile(blob, filename) {
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement('a');
  anchor.href = url;
  anchor.download = filename;
  anchor.click();
  URL.revokeObjectURL(url);
}

/** GET /api/v1/fixed-deposit-settlements/{settlement_id} */
export async function fetchFixedDepositSettlement(settlementId) {
  return fetchWithHandling(`/fixed-deposit-settlements/${settlementId}`);
}

export function fundCategoryRequest(schemeCode, method = 'GET', labels) {
  return fetchWithHandling(`/portfolio/fund-categories/${encodeURIComponent(schemeCode)}`, {
    method,
    ...(labels && { body: JSON.stringify(labels) }),
  });
}

export async function correctPendingMfRedemption(id, data) {
  const res = await transactionRequestWithHandling(`/transactions/pending-redemptions/${id}/correct`, {method: 'POST', body: data});
  invalidateDashboardSummaryCache();
  return res;
}

export async function searchStocks(query) {
  return fetchWithHandling(`/stocks/search?q=${encodeURIComponent(query)}`);
}

export async function previewStockPrice(data) {
  return transactionRequestWithHandling('/transactions/stock-price/preview', {method:'POST',body:data});
}

export async function fetchStockPriceReference(data) {
  return transactionRequestWithHandling('/transactions/stock-price/fetch', {method:'POST', body:data});
}

export async function acceptStockPriceException(id, data) {
  const result = await transactionRequestWithHandling(`/transactions/${id}/stock-price/exception`, {method:'POST', body:data});
  invalidateDashboardSummaryCache();
  return result;
}
