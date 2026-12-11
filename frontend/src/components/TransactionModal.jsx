import StockPriceCheck from './StockPriceCheck';
import StockNamePicker from './StockNamePicker';
import { useState, useEffect, useRef } from 'react';
import { Link } from 'react-router-dom';
import {
  createTransaction,
  previewStockPrice,
  fetchStockPriceReference,
  createPendingMfPurchase,
  createPendingMfRedemption,
  updateTransaction,
  getCachedMutualFundNav,
  searchMutualFundSchemes,
  listOwnedMutualFundFolios,
  fetchMissingMutualFundNav,
  previewProvisionalMutualFundNav,
  previewMutualFundAmount,
  createCashDeposit,
  createCashWithdrawal,
  ApiError,
  futureImpactFromApiError,
} from '../api';
import { Button, StatusBadge } from './ui';
import {
  navReviewBadgeStatus,
  navReviewLabel,
  navVerificationBadgeStatus,
  navVerificationLabel,
} from '../utils/transactionDisplay';
import CashEntryFormFields, { emptyCashForm } from './CashEntryFormFields';
import CashShortfallDisplay from './CashShortfallDisplay';
import CashFutureImpactDisplay, {
  TRANSACTION_FUTURE_IMPACT_INTRO,
  TRANSACTION_FUTURE_IMPACT_HELPER,
} from './CashFutureImpactDisplay';
import PurchaseShortfallAction from './PurchaseShortfallAction';
import './CashFutureImpactDisplay.css';
import { buildShortfallDepositPayload } from '../utils/purchaseShortfallHelpers';
import './TransactionModal.css';
import { usePortfolio } from '../portfolioContext';

const NAV_FETCH_MESSAGES = {
  fetching: 'Fetching NAV from MFAPI...',
  fetched: 'Fetched NAV from MFAPI for this exact date.',
  cache_hit: 'NAV was already cached for this exact date.',
  date_unavailable: 'MFAPI has no NAV for this exact date.',
  timeout: 'MFAPI timed out.',
  provider_failure: 'MFAPI fetch failed.',
  in_flight: 'A fetch for this NAV is already in progress.',
  cooldown: 'A recent fetch for this NAV failed.',
  request_error: 'NAV fetch request failed.',
};

const PROVISIONAL_FETCH_OUTCOMES = new Set(['date_unavailable', 'timeout', 'provider_failure', 'cooldown']);

const AMOUNT_DIRECTION = {
  exact: 'matches the transaction value',
  payment_above_value: 'payment is above the transaction value',
  payment_below_value: 'payment is below the transaction value',
  proceeds_above_value: 'proceeds are above the transaction value',
  proceeds_below_value: 'proceeds are below the transaction value',
};

function amountPreviewKey(form, schemeCode, canonicalNav = '') {
  return [
    form.type,
    schemeCode,
    form.nav_date,
    form.investment_date,
    form.units_allotted,
    form.paid_value,
    String(form.statement_nav ?? '').trim(),
    canonicalNav,
  ].join('|');
}

function navsMatch(left, right) {
  const a = String(left ?? '');
  const b = String(right ?? '');
  if (!isUsableNav(a) || !isUsableNav(b)) return false;
  return Number(a) === Number(b);
}

const emptyProvisional = (nav = '') => ({ nav, confirmNav: false, confirmPaid: false });

const isUsableNav = (nav) => typeof nav === 'string' && Number.isFinite(Number(nav)) && Number(nav) > 0;

const PARTIAL_PURCHASE_WARNING =
  'Cash deposit was created, but the purchase could not be recorded. Please review and try again.';

const STOCK_TYPES = ['BUY', 'SELL', 'DIVIDEND', 'STOCK_SPLIT'];
const MF_TYPES = ['BUY', 'SELL'];

function emptyStockForm(portfolioId = '') {
  return {
    portfolio_id: portfolioId,
    asset_symbol: '',
    stock_session: 'REGULAR',
    date: new Date().toISOString().split('T')[0],
    type: 'BUY',
    quantity: '',
    price_per_share: '',
    currency: 'EUR',
    fees: '0',
    actual_cash_received: '',
    settlement_note: '',
    dividend_gross: '',
    dividend_tax_withheld: '',
    split_from: '',
    split_to: '',
  };
}

function emptyMutualFundForm(portfolioId = '') {
  return {
    portfolio_id: portfolioId,
    scheme_code: '',
    scheme_name: '',
    folio_number: '',
    type: 'BUY',
    investment_date: new Date().toISOString().split('T')[0],
    nav_date: new Date().toISOString().split('T')[0],
    nav: '',
    units_allotted: '',
    paid_value: '',
    market_value: '',
    statement_nav: '',
    currency: 'INR',
    fees: '',
    actual_cash_received: '',
    settlement_note: '',
    fund_house: '',
    scheme_type: '',
    scheme_category: '',
    direct_or_regular: '',
    growth_or_idcw: '',
  };
}

function withoutSchemeIdentity(form) {
  return {
    ...form,
    scheme_code: '',
    scheme_name: '',
    fund_house: '',
    scheme_type: '',
    scheme_category: '',
    direct_or_regular: '',
    growth_or_idcw: '',
  };
}

function folioOptionLabel(row) {
  if (row?.same_portfolio === true) return 'This portfolio';
  const name = String(row?.portfolio_name || '').trim() || 'Another portfolio';
  return `Elsewhere · ${name}`;
}

function stockFormFromTransaction(txn) {
  return {
    portfolio_id: txn.portfolio_id != null ? String(txn.portfolio_id) : '',
    asset_symbol: txn.asset_symbol,
    stock_session: txn.stock_session || 'UNKNOWN',
    date: txn.date,
    type: txn.type,
    quantity: String(txn.quantity ?? ''),
    price_per_share: String(txn.price_per_share ?? ''),
    currency: txn.currency,
    fees: String(txn.fees ?? '0'),
    actual_cash_received:
      txn.actual_cash_received != null ? String(txn.actual_cash_received) : '',
    settlement_note: txn.settlement_note || '',
    dividend_gross: txn.dividend_gross != null ? String(txn.dividend_gross) : '',
    dividend_tax_withheld:
      txn.dividend_tax_withheld != null ? String(txn.dividend_tax_withheld) : '',
    split_from: txn.split_from?.toString() || '',
    split_to: txn.split_to?.toString() || '',
  };
}

function mutualFundFormFromTransaction(txn) {
  return {
    portfolio_id: txn.portfolio_id != null ? String(txn.portfolio_id) : '',
    scheme_code: txn.scheme_code || txn.asset_symbol || '',
    scheme_name: txn.scheme_name || '',
    folio_number: txn.folio_number || '',
    type: txn.type,
    investment_date: txn.investment_date || txn.date || '',
    nav_date: txn.nav_date || txn.date || '',
    nav: String(txn.nav ?? txn.price_per_share ?? ''),
    units_allotted: String(txn.units_allotted ?? txn.quantity ?? ''),
    paid_value: String(txn.paid_value ?? ''),
    market_value: String(txn.market_value ?? ''),
    statement_nav: txn.statement_nav != null ? String(txn.statement_nav) : '',
    currency: txn.currency || 'INR',
    fees: txn.fees != null ? String(txn.fees) : '',
    actual_cash_received:
      txn.actual_cash_received != null ? String(txn.actual_cash_received) : '',
    settlement_note: txn.settlement_note || '',
    fund_house: txn.fund_house || '',
    scheme_type: txn.scheme_type || '',
    scheme_category: txn.scheme_category || '',
    direct_or_regular: txn.direct_or_regular || '',
    growth_or_idcw: txn.growth_or_idcw || '',
  };
}

function parseOptionalNumber(value) {
  if (value === '' || value == null) return undefined;
  const n = parseFloat(value);
  return Number.isNaN(n) ? undefined : n;
}

function previewStockCalculatedProceeds(form) {
  const qty = parseFloat(form.quantity);
  const price = parseFloat(form.price_per_share);
  const fees = parseFloat(form.fees || 0);
  if (Number.isNaN(qty) || Number.isNaN(price)) return null;
  const feeValue = Number.isNaN(fees) ? 0 : fees;
  const proceeds = qty * price - feeValue;
  return proceeds > 0 ? proceeds : null;
}

function previewMfCalculatedProceeds(form) {
  const paid = parseFloat(form.paid_value);
  const units = parseFloat(form.units_allotted);
  const nav = parseFloat(form.nav);
  const fees = parseFloat(form.fees || 0);
  if (!Number.isNaN(paid) && paid > 0) return paid;
  if (Number.isNaN(units) || Number.isNaN(nav)) return null;
  const feeValue = Number.isNaN(fees) ? 0 : fees;
  const proceeds = units * nav - feeValue;
  return proceeds > 0 ? proceeds : null;
}

function previewTaxWithheld(calculated, actualRaw) {
  if (calculated == null || actualRaw === '' || actualRaw == null) return null;
  const actual = parseFloat(actualRaw);
  if (Number.isNaN(actual) || actual <= 0) return null;
  const withheld = calculated - actual;
  return withheld > 0 ? withheld : 0;
}

function previewTaxReleased(calculated, actualRaw) {
  if (calculated == null || actualRaw === '' || actualRaw == null) return null;
  const actual = parseFloat(actualRaw);
  if (Number.isNaN(actual) || actual <= 0) return null;
  const released = actual - calculated;
  return released > 0 ? released : 0;
}

function appendSellSettlementFields(payload, form) {
  const actual = parseOptionalNumber(form.actual_cash_received);
  if (actual !== undefined) payload.actual_cash_received = actual;
  const note = String(form.settlement_note ?? '').trim();
  if (note) payload.settlement_note = note;
  return payload;
}

function validateMutualFundForm(form) {
  if (!String(form.scheme_code ?? '').trim() || !String(form.scheme_name ?? '').trim()) {
    return 'Select a scheme';
  }
  const required = [
    ['folio_number', 'Folio number'],
    ['investment_date', 'Investment date'],
    ['nav_date', 'NAV date'],
    ['nav', 'NAV'],
    ['units_allotted', 'Units allotted'],
    ['paid_value', 'Paid value'],
    ['market_value', 'Market value'],
  ];
  for (const [key, label] of required) {
    if (!String(form[key] ?? '').trim()) return `${label} is required`;
  }
  const nav = parseFloat(form.nav);
  const units = parseFloat(form.units_allotted);
  const paid = parseFloat(form.paid_value);
  const market = parseFloat(form.market_value);
  if (!(nav > 0)) return 'NAV must be greater than 0';
  if (!(units > 0)) return 'Units allotted must be greater than 0';
  if (Number.isNaN(paid) || paid < 0) return 'Paid value must be zero or positive';
  if (Number.isNaN(market) || market < 0) return 'Market value must be zero or positive';
  return null;
}

function previewDividendNet(form) {
  const gross = parseFloat(form.dividend_gross);
  const taxRaw = form.dividend_tax_withheld === '' ? 0 : parseFloat(form.dividend_tax_withheld);
  if (Number.isNaN(gross) || gross <= 0) return null;
  const tax = Number.isNaN(taxRaw) ? 0 : taxRaw;
  if (tax < 0 || tax > gross) return null;
  return { gross, tax, net: gross - tax, currency: (form.currency || '').trim() };
}

function buildStockPayload(formData) {
  const isStockSplit = formData.type === 'STOCK_SPLIT';
  const isDividend = formData.type === 'DIVIDEND';
  const payload = {
    asset_symbol: formData.asset_symbol,
    ...(['BUY','SELL'].includes(formData.type) ? {stock_session:formData.stock_session || 'REGULAR'} : {}),
    ...(formData.stock_asset_id ? {stock_asset_id: formData.stock_asset_id} : {}),
    ...(formData.stock_manual_identity ? {stock_manual_identity: formData.stock_manual_identity} : {}),
    date: formData.date,
    type: formData.type,
    currency: formData.currency,
    portfolio_id: formData.portfolio_id ? Number(formData.portfolio_id) : null,
    quantity: isStockSplit || isDividend ? 0 : parseFloat(formData.quantity),
    price_per_share: isStockSplit || isDividend ? 0 : parseFloat(formData.price_per_share),
    fees: isStockSplit || isDividend ? 0 : parseFloat(formData.fees || 0),
    split_from: isStockSplit ? parseFloat(formData.split_from) : null,
    split_to: isStockSplit ? parseFloat(formData.split_to) : null,
  };
  if (isDividend) {
    payload.dividend_gross = parseFloat(formData.dividend_gross);
    const tax = formData.dividend_tax_withheld === '' ? 0 : parseFloat(formData.dividend_tax_withheld);
    payload.dividend_tax_withheld = Number.isNaN(tax) ? 0 : tax;
    const note = String(formData.settlement_note ?? '').trim();
    if (note) payload.settlement_note = note;
  }
  if (formData.type === 'SELL') {
    appendSellSettlementFields(payload, formData);
  }
  return payload;
}

function buildMutualFundPayload(formData) {
  const payload = {
    asset_type: 'MUTUAL_FUND',
    scheme_code: formData.scheme_code.trim(),
    scheme_name: formData.scheme_name.trim(),
    folio_number: formData.folio_number.trim(),
    type: formData.type,
    investment_date: formData.investment_date,
    nav_date: formData.nav_date,
    nav: parseFloat(formData.nav),
    units_allotted: parseFloat(formData.units_allotted),
    paid_value: parseFloat(formData.paid_value),
    market_value: parseFloat(formData.market_value),
    currency: formData.currency || 'INR',
    portfolio_id: formData.portfolio_id ? Number(formData.portfolio_id) : null,
  };
  const fees = parseOptionalNumber(formData.fees);
  if (fees !== undefined) payload.fees = fees;
  const optionalStrings = [
    'fund_house',
    'scheme_type',
    'scheme_category',
    'direct_or_regular',
    'growth_or_idcw',
  ];
  for (const key of optionalStrings) {
    const v = String(formData[key] ?? '').trim();
    if (v) payload[key] = v;
  }
  if (formData.type === 'SELL') {
    appendSellSettlementFields(payload, formData);
  }
  return payload;
}

function buildCashWritePayload(form, portfolioId) {
  return {
    portfolio_id: portfolioId,
    date: form.date,
    currency: form.currency,
    amount: parseFloat(form.amount),
    note: form.note || '',
    source_of_funds: form.source_of_funds || '',
  };
}

function shortfallFromApiError(err) {
  if (
    !(err instanceof ApiError) ||
    err.required == null ||
    err.available == null ||
    err.shortfall == null
  ) {
    return null;
  }
  return {
    required: err.required,
    available: err.available,
    shortfall: err.shortfall,
    currency: err.currency,
  };
}

export default function TransactionModal({ isOpen, onClose, onSuccess, initialData }) {
  const isEditing = !!initialData;
  const { portfolios, selectedPortfolioMode, selectedPortfolioId } = usePortfolio();
  const activePortfolios = (portfolios || []).filter((p) => p && p.is_active);
  const defaultPortfolioId = activePortfolios.find((p) => p.is_default)?.id ?? null;
  const isAllScope = selectedPortfolioMode === 'all';
  const requirePortfolioPick = isAllScope;

  const [recordType, setRecordType] = useState('STOCK');
  const [cashAction, setCashAction] = useState('deposit');
  const [stockForm, setStockForm] = useState(emptyStockForm());
  const [stockSelection, setStockSelection] = useState(null);
  const [stockManual, setStockManual] = useState(false);
  const [stockManualName, setStockManualName] = useState('');
  const [stockManualListing, setStockManualListing] = useState('');
  const [stockManualReason, setStockManualReason] = useState('');
  const [stockPricePreview,setStockPricePreview] = useState(null);
  const stockPriceGeneration = useRef(0);
  const [stockFetch, setStockFetch] = useState(null);
  const activeStockPriceKey = useRef(null);
  const [mfForm, setMfForm] = useState(emptyMutualFundForm());
  const [schemeQuery, setSchemeQuery] = useState('');
  const [schemeQueryDirty, setSchemeQueryDirty] = useState(false);
  const [schemeBound, setSchemeBound] = useState(false);
  const [schemeMatches, setSchemeMatches] = useState([]);
  const [schemeListOpen, setSchemeListOpen] = useState(false);
  const [schemeSearchStatus, setSchemeSearchStatus] = useState('idle');
  const [schemeTruncated, setSchemeTruncated] = useState(false);
  const [schemeActiveIndex, setSchemeActiveIndex] = useState(-1);
  const schemeSearchGen = useRef(0);
  const schemeContextGen = useRef(0);
  const schemeQueryRef = useRef('');
  const [folioSuggestions, setFolioSuggestions] = useState([]);
  const [folioListOpen, setFolioListOpen] = useState(false);
  const [folioSuggestStatus, setFolioSuggestStatus] = useState('idle');
  const [folioTruncated, setFolioTruncated] = useState(false);
  const [folioActiveIndex, setFolioActiveIndex] = useState(-1);
  const folioSuggestGen = useRef(0);
  const folioOriginRef = useRef(null);
  const folioContextRef = useRef('');
  const [navLookup, setNavLookup] = useState(null);
  const [navRetry, setNavRetry] = useState(0);
  const [navConfirmed, setNavConfirmed] = useState(false);
  const [navFetch, setNavFetch] = useState(null);
  const [provisional, setProvisional] = useState(emptyProvisional());
  const [provisionalPreview, setProvisionalPreview] = useState(null);
  const [amountPreview, setAmountPreview] = useState(null);
  const [amountClass, setAmountClass] = useState('');
  const navDateTouchedRef = useRef(false);
  const amountGen = useRef(0);
  const amountPreviewRef = useRef(null);
  const canonicalNavRef = useRef('');
  const amountPendingRef = useRef(null);
  const [clockMs, setClockMs] = useState(() => Date.now());
  const navIdentity = useRef('');
  const navFetchInFlight = useRef('');
  const navFetchRequestId = useRef(0);
  const [cashForm, setCashForm] = useState(emptyCashForm());

  const [error, setError] = useState('');
  const [partialWarning, setPartialWarning] = useState('');
  const [shortfall, setShortfall] = useState(null);
  const [pendingAssetSubmit, setPendingAssetSubmit] = useState(null);
  const [shortfallDeposit, setShortfallDeposit] = useState({ source_of_funds: '', note: '' });
  const [futureImpact, setFutureImpact] = useState(null);
  const [submitting, setSubmitting] = useState(false);
  const [addAndContinueLoading, setAddAndContinueLoading] = useState(false);
  const addAndContinueInFlight = useRef(false);
  const pendingRequestIdRef = useRef('');
  const redemptionRequestIdRef = useRef('');
  const [redemptionSettlement, setRedemptionSettlement] = useState('AWAITING');
  const [statementNet, setStatementNet] = useState('');
  const [receiptAmount, setReceiptAmount] = useState('');
  const [receiptDate, setReceiptDate] = useState('');

  useEffect(() => {
    if (!isOpen) return;
    pendingRequestIdRef.current = crypto.randomUUID();
    redemptionRequestIdRef.current = crypto.randomUUID();
    setStockSelection(initialData?.stock_identity ? {...initialData.stock_identity} : null);
    setStockManual(false);setStockManualName('');setStockManualListing('');setStockManualReason('');
    setRedemptionSettlement('AWAITING');
    setStatementNet('');
    setReceiptAmount('');
    setReceiptDate('');
    const suggested =
      selectedPortfolioMode === 'portfolio' && selectedPortfolioId != null
        ? String(selectedPortfolioId)
        : defaultPortfolioId != null
          ? String(defaultPortfolioId)
          : '';

    const cashPortfolioDefault =
      selectedPortfolioMode === 'portfolio' && selectedPortfolioId != null
        ? String(selectedPortfolioId)
        : selectedPortfolioMode === 'all'
          ? ''
          : suggested;

    if (initialData?.asset_type === 'MUTUAL_FUND') {
      setRecordType('MUTUAL_FUND');
      setMfForm(mutualFundFormFromTransaction(initialData));
      setStockForm(emptyStockForm(suggested));
    } else if (initialData) {
      setRecordType('STOCK');
      setStockForm(stockFormFromTransaction(initialData));
      setMfForm(emptyMutualFundForm(suggested));
    } else {
      setRecordType('STOCK');
      setStockForm(emptyStockForm(suggested));
      setMfForm(emptyMutualFundForm(suggested));
      setCashForm(emptyCashForm(cashPortfolioDefault));
      setCashAction('deposit');
    }
    setError('');
    setNavLookup(null);
    setNavFetch(null);
    setNavConfirmed(false);
    setProvisional(emptyProvisional(
      initialData?.nav_source === 'PROVISIONAL_USER' ? String(initialData.nav ?? '') : ''
    ));
    setProvisionalPreview(null);
    setAmountPreview(null);
    amountPreviewRef.current = null;
    amountPendingRef.current = null;
    amountGen.current += 1;
    canonicalNavRef.current = '';
    navDateTouchedRef.current = initialData?.asset_type === 'MUTUAL_FUND';
    setAmountClass(
      initialData?.asset_type === 'MUTUAL_FUND' ? (initialData.amount_difference_class || '') : ''
    );
    setPartialWarning('');
    setShortfall(null);
    setFutureImpact(null);
    setPendingAssetSubmit(null);
    setShortfallDeposit({ source_of_funds: '', note: '' });
    setAddAndContinueLoading(false);
    addAndContinueInFlight.current = false;
    schemeSearchGen.current += 1;
    schemeContextGen.current += 1;
    setSchemeMatches([]);
    setSchemeListOpen(false);
    setSchemeSearchStatus('idle');
    setSchemeTruncated(false);
    setSchemeActiveIndex(-1);
    setSchemeQueryDirty(false);
    folioSuggestGen.current += 1;
    folioOriginRef.current = initialData?.asset_type === 'MUTUAL_FUND' && initialData.folio_number
      ? 'record'
      : null;
    setFolioSuggestions([]);
    setFolioListOpen(false);
    setFolioSuggestStatus('idle');
    setFolioTruncated(false);
    setFolioActiveIndex(-1);
    if (initialData?.asset_type === 'MUTUAL_FUND') {
      setSchemeQuery(initialData.scheme_name || '');
      setSchemeBound(Boolean(initialData.scheme_code || initialData.asset_symbol));
    } else {
      setSchemeQuery('');
      setSchemeBound(false);
    }
  }, [isOpen, initialData, selectedPortfolioMode, selectedPortfolioId, defaultPortfolioId]);

  schemeQueryRef.current = schemeQuery;
  const schemeCode = (schemeBound ? mfForm.scheme_code : '').trim();
  const navDate = mfForm.nav_date;
  const folioPortfolioId = String(mfForm.portfolio_id || '');
  folioContextRef.current = schemeCode && folioPortfolioId ? `${schemeCode}|${folioPortfolioId}` : '';
  useEffect(() => {
    if (!isOpen || recordType !== 'MUTUAL_FUND' || !schemeQueryDirty) return undefined;
    const normalized = schemeQuery.trim().replace(/\s+/g, ' ');
    const context = schemeContextGen.current;
    if (normalized.length < 3) {
      schemeSearchGen.current += 1;
      setSchemeMatches([]);
      setSchemeListOpen(false);
      setSchemeSearchStatus('short');
      setSchemeTruncated(false);
      setSchemeActiveIndex(-1);
      return undefined;
    }
    const generation = schemeSearchGen.current + 1;
    schemeSearchGen.current = generation;
    const controller = new AbortController();
    setSchemeSearchStatus('loading');
    setSchemeListOpen(true);
    searchMutualFundSchemes(normalized, { signal: controller.signal }).then(
      (result) => {
        if (generation !== schemeSearchGen.current || context !== schemeContextGen.current) return;
        const current = schemeQueryRef.current.trim().replace(/\s+/g, ' ');
        if (current !== normalized) return;
        setSchemeMatches(Array.isArray(result?.results) ? result.results : []);
        setSchemeTruncated(Boolean(result?.truncated));
        setSchemeSearchStatus('ready');
        setSchemeListOpen(true);
        setSchemeActiveIndex(-1);
      },
      (err) => {
        if (generation !== schemeSearchGen.current || context !== schemeContextGen.current) return;
        if (err?.name === 'AbortError') return;
        setSchemeMatches([]);
        setSchemeTruncated(false);
        setSchemeSearchStatus('error');
        setSchemeListOpen(true);
        setSchemeActiveIndex(-1);
      },
    );
    return () => controller.abort();
  }, [isOpen, recordType, schemeQuery, schemeQueryDirty]);
  useEffect(() => {
    if (!isOpen || recordType !== 'MUTUAL_FUND' || !schemeCode || !folioPortfolioId) {
      folioSuggestGen.current += 1;
      setFolioSuggestions([]);
      setFolioListOpen(false);
      setFolioSuggestStatus('idle');
      setFolioTruncated(false);
      setFolioActiveIndex(-1);
      return undefined;
    }
    const generation = folioSuggestGen.current + 1;
    folioSuggestGen.current = generation;
    const context = `${schemeCode}|${folioPortfolioId}`;
    const controller = new AbortController();
    setFolioSuggestStatus('loading');
    listOwnedMutualFundFolios(schemeCode, folioPortfolioId, { signal: controller.signal }).then(
      (result) => {
        if (generation !== folioSuggestGen.current) return;
        const returned = `${result?.scheme_code ?? ''}|${result?.portfolio_id ?? ''}`;
        if (returned !== context || returned !== folioContextRef.current) return;
        const rows = Array.isArray(result?.results) ? result.results : [];
        setFolioSuggestions(rows.filter((row) => typeof row?.folio_number === 'string'));
        setFolioTruncated(Boolean(result?.truncated));
        setFolioSuggestStatus('ready');
        setFolioActiveIndex(-1);
      },
      (err) => {
        if (generation !== folioSuggestGen.current) return;
        if (`${schemeCode}|${folioPortfolioId}` !== folioContextRef.current) return;
        if (err?.name === 'AbortError') return;
        setFolioSuggestions([]);
        setFolioTruncated(false);
        setFolioSuggestStatus('error');
        setFolioActiveIndex(-1);
      },
    );
    return () => controller.abort();
  }, [isOpen, recordType, schemeCode, folioPortfolioId]);
  useEffect(() => {
    if (!isOpen || recordType !== 'MUTUAL_FUND' || !schemeCode || !navDate) return;
    let active = true;
    setNavConfirmed(false);
    setNavLookup({ schemeCode, navDate, status: 'loading' });
    getCachedMutualFundNav(schemeCode, navDate).then(
      (result) => {
        if (!active) return;
        const matches = String(result?.scheme_code) === schemeCode && result?.nav_date === navDate;
        const available = matches && result.status === 'available' && isUsableNav(result.nav);
        setNavLookup({
          schemeCode, navDate,
          status: available ? 'available' : matches && result.status === 'missing' ? 'missing' : 'error',
          nav: available ? result.nav : '',
        });
      },
      () => {
        if (active) setNavLookup({ schemeCode, navDate, status: 'error' });
      }
    );
    return () => { active = false; };
  }, [isOpen, recordType, schemeCode, navDate, navRetry, initialData,
    selectedPortfolioMode, selectedPortfolioId, defaultPortfolioId]);

  useEffect(() => {
    navIdentity.current = `${schemeCode}|${navDate}`;
  }, [schemeCode, navDate]);

  const canonicalCachedNav = navLookup?.schemeCode === schemeCode && navLookup?.navDate === navDate
    && navLookup?.status === 'available' && isUsableNav(navLookup.nav)
    ? String(navLookup.nav) : '';
  const cachedForPreview = Boolean(canonicalCachedNav);
  useEffect(() => {
    if (!canonicalCachedNav) {
      canonicalNavRef.current = '';
      return;
    }
    if (canonicalNavRef.current && !navsMatch(canonicalNavRef.current, canonicalCachedNav)) {
      setAmountClass('');
    }
    canonicalNavRef.current = canonicalCachedNav;
  }, [canonicalCachedNav]);
  useEffect(() => {
    const units = mfForm.units_allotted;
    const paid = mfForm.paid_value;
    const statement = String(mfForm.statement_nav ?? '').trim();
    if (!isOpen || recordType !== 'MUTUAL_FUND' || !cachedForPreview || !schemeCode || !navDate
      || !String(units).trim() || !String(paid).trim()) {
      amountGen.current += 1;
      amountPreviewRef.current = null;
      amountPendingRef.current = null;
      setAmountPreview(null);
      return undefined;
    }
    const generation = amountGen.current + 1;
    amountGen.current = generation;
    const key = amountPreviewKey(mfForm, schemeCode, canonicalCachedNav);
    const loading = { key, status: 'loading' };
    amountPreviewRef.current = loading;
    setAmountPreview(loading);
    let active = true;
    const promise = previewMutualFundAmount({
      schemeCode,
      navDate,
      investmentDate: mfForm.investment_date,
      units,
      paidValue: paid,
      type: mfForm.type,
      statementNav: statement,
    }).then(
      (result) => {
        if (!active || generation !== amountGen.current) return;
        const sameSelection = String(result?.scheme_code) === schemeCode
          && result?.nav_date === navDate
          && result?.investment_date === mfForm.investment_date
          && result?.fees_inferred === false;
        if (sameSelection && result.status === 'available'
          && !navsMatch(result.nav, canonicalCachedNav)) {
          setAmountClass('');
          const failed = {
            key,
            status: 'error',
            message: 'Cached NAV changed. Preview the amount again.',
          };
          amountPreviewRef.current = failed;
          setAmountPreview(failed);
          return;
        }
        const ready = sameSelection && result.status === 'available'
          ? {
              key,
              status: 'ready',
              nav: String(result.nav),
              marketValue: result.market_value,
              difference: result.difference,
              direction: result.direction,
              chargeAmount: result.charge_amount,
              classificationRequired: Boolean(result.classification_required),
              statementConflict: Boolean(result.statement_conflict),
              feesInferred: false,
            }
          : {
              key,
              status: 'error',
              message: result?.status === 'missing'
                ? 'No cached NAV for this exact date.'
                : 'Transaction value preview failed.',
            };
        if (!ready.classificationRequired) setAmountClass('');
        amountPreviewRef.current = ready;
        setAmountPreview(ready);
      },
      () => {
        if (!active || generation !== amountGen.current) return;
        const failed = { key, status: 'error', message: 'Transaction value preview failed.' };
        amountPreviewRef.current = failed;
        setAmountPreview(failed);
      },
    );
    amountPendingRef.current = { key, promise };
    return () => { active = false; };
  }, [
    isOpen, recordType, cachedForPreview, canonicalCachedNav, schemeCode, navDate, mfForm,
  ]);

  const navRetryUntil = navFetch?.retryUntil;
  useEffect(() => {
    if (!navRetryUntil) return undefined;
    const id = setInterval(() => {
      const now = Date.now();
      setClockMs(now);
      if (now >= navRetryUntil) clearInterval(id);
    }, 250);
    return () => clearInterval(id);
  }, [navRetryUntil]);

  const stockPriceKey = JSON.stringify([isOpen,recordType,stockSelection?.asset_id || stockForm.stock_asset_id || null,
    stockForm.asset_symbol,stockForm.date,stockForm.currency,stockForm.price_per_share,stockForm.type,stockForm.stock_session]);
  activeStockPriceKey.current = stockPriceKey;
  const stockPriceCheck = stockPricePreview?.key === stockPriceKey ? stockPricePreview.check : null;
  useEffect(() => {
    const gen=++stockPriceGeneration.current;
    setStockFetch(null);
    if (!isOpen || recordType !== 'STOCK' || !['BUY','SELL'].includes(stockForm.type)
        || !String(stockForm.price_per_share ?? '').trim() || !stockForm.date) return undefined;
    let cancelled=false;
    const timer=setTimeout(() => {
      previewStockPrice({stock_asset_id:stockSelection?.asset_id || stockForm.stock_asset_id || null,
        date:stockForm.date,currency:stockForm.currency,price_per_share:stockForm.price_per_share,
        stock_session:stockForm.stock_session || 'REGULAR'})
        .then(check => {if(!cancelled && gen===stockPriceGeneration.current)setStockPricePreview({key:stockPriceKey,check});})
        .catch(() => {if(!cancelled && gen===stockPriceGeneration.current)setStockPricePreview({key:stockPriceKey,check:{status:'unavailable',reason:'Price reference lookup failed. You can save the statement price for review.',recorded_price:stockForm.price_per_share}});});
    },150);
    return () => {cancelled=true;clearTimeout(timer);};
  },[stockPriceKey]);

  const fetchStockReference = async () => {
    const key = stockPriceKey;
    const generation = ++stockPriceGeneration.current;
    const body = {stock_asset_id: stockSelection?.asset_id || stockForm.stock_asset_id,
      date:stockForm.date,currency:stockForm.currency,price_per_share:stockForm.price_per_share,
      stock_session:stockForm.stock_session || 'REGULAR'};
    setStockFetch({key, busy:true, message:'Fetching price reference…'});
    try {
      const result = await fetchStockPriceReference(body);
      if(activeStockPriceKey.current !== key || stockPriceGeneration.current !== generation) return;
      setClockMs(Date.now());
      setStockFetch({key, busy:false, message:({cache_hit:'A reference is already cached.',fetched:'Reference fetched. Compatibility is shown below.',date_unavailable:'No reference published for this date.',provider_failure:'Provider request failed.',in_flight:'A request is already in progress.',cooldown:'Please wait before retrying.',superseded:'A newer request replaced this fetch.'})[result.outcome] || 'Reference unavailable',
        retryUntil:Date.now() + (result.retry_after_seconds || 0)*1000});
      const check = await previewStockPrice(body);
      if(activeStockPriceKey.current === key && stockPriceGeneration.current === generation) setStockPricePreview({key,check});
    } catch (error) {
      if(activeStockPriceKey.current === key && stockPriceGeneration.current === generation) setStockFetch({key,busy:false,message:error.message || 'Price fetch failed. Retry is available.'});
    }
  };

  const stockRetryUntil = stockFetch?.key === stockPriceKey ? stockFetch.retryUntil : null;
  useEffect(() => {
    if (!stockRetryUntil) return undefined;
    const timer = setInterval(() => setClockMs(Date.now()), 250);
    return () => clearInterval(timer);
  }, [stockRetryUntil]);

  if (!isOpen) return null;

  const isCash = recordType === 'CASH';
  const isMutualFund = recordType === 'MUTUAL_FUND';
  const lookupStatus = navLookup?.schemeCode === schemeCode && navLookup?.navDate === navDate
    ? navLookup.status : 'loading';
  const cachedNav = lookupStatus === 'available' ? navLookup.nav : '';
  const originalNav = initialData?.nav ?? initialData?.price_per_share;
  const needsNavConfirmation = isMutualFund && isEditing && cachedNav !== '' &&
    Number(originalNav) !== Number(cachedNav);
  const currentNavFetch = navFetch?.schemeCode === schemeCode && navFetch?.navDate === navDate
    ? navFetch : null;
  const provisionalAttemptId = currentNavFetch && PROVISIONAL_FETCH_OUTCOMES.has(currentNavFetch.status)
    ? currentNavFetch.attemptId : null;
  const savedProvisional = isEditing && initialData?.nav_source === 'PROVISIONAL_USER';
  const editingProvisional = savedProvisional && initialData?.type === mfForm.type &&
    String(initialData?.scheme_code ?? '') === schemeCode && initialData?.nav_date === navDate;
  const isMfSell = mfForm.type === 'SELL';
  const provisionalMode = isMutualFund && lookupStatus === 'missing' &&
    (Boolean(provisionalAttemptId) || editingProvisional);
  const provisionalKey = [mfForm.type, schemeCode, navDate, provisional.nav, mfForm.units_allotted,
    provisionalAttemptId ?? '',
    ...(isMfSell ? [mfForm.paid_value, mfForm.fees, mfForm.actual_cash_received] : [])].join('|');
  const currentPreview = provisionalPreview?.key === provisionalKey ? provisionalPreview : null;
  const provisionalMarketValue = currentPreview?.status === 'ready' ? currentPreview.marketValue : '';
  const provisionalReady = provisionalMode && provisionalMarketValue !== '' &&
    provisional.confirmNav && provisional.confirmPaid;
  const effectiveMfForm = provisionalMode
    ? { ...mfForm, nav: provisional.nav, market_value: provisionalMarketValue }
    : { ...mfForm, nav: cachedNav };
  const navBlocked = isMutualFund && (provisionalMode
    ? !provisionalReady
    : (!cachedNav || (needsNavConfirmation && !navConfirmed)));
  const navFetchWaitSeconds = currentNavFetch?.retryUntil
    ? Math.max(0, Math.ceil((currentNavFetch.retryUntil - clockMs) / 1000)) : 0;
  const navFetching = currentNavFetch?.status === 'fetching';

  const handleFetchMissingNav = async () => {
    const requestScheme = schemeCode;
    const requestDate = navDate;
    const identity = `${requestScheme}|${requestDate}`;
    if (navFetchInFlight.current === identity) return;
    navFetchInFlight.current = identity;
    const requestId = navFetchRequestId.current + 1;
    navFetchRequestId.current = requestId;
    setNavFetch({ schemeCode: requestScheme, navDate: requestDate, status: 'fetching', requestId });
    const settle = (next) => setNavFetch((prev) => (prev?.requestId === requestId ? next : prev));
    try {
      const result = await fetchMissingMutualFundNav(requestScheme, requestDate);
      if (navIdentity.current !== identity) {
        settle(null);
        return;
      }
      const matches = String(result?.scheme_code) === requestScheme && result?.nav_date === requestDate;
      const outcome = matches && NAV_FETCH_MESSAGES[result.outcome] ? result.outcome : 'request_error';
      const retryAfter = Number(result?.retry_after_seconds);
      const now = Date.now();
      setClockMs(now);
      settle({
        schemeCode: requestScheme,
        navDate: requestDate,
        requestId,
        status: outcome,
        attemptId: matches ? result.attempt_id ?? null : null,
        retryUntil: matches && retryAfter > 0 ? now + retryAfter * 1000 : null,
      });
      if ((outcome === 'fetched' || outcome === 'cache_hit') &&
        result.status === 'available' && isUsableNav(result.nav)) {
        setNavConfirmed(false);
        setNavLookup({ schemeCode: requestScheme, navDate: requestDate, status: 'available', nav: result.nav });
      }
    } catch {
      settle(navIdentity.current === identity
        ? { schemeCode: requestScheme, navDate: requestDate, requestId, status: 'request_error' }
        : null);
    } finally {
      if (navFetchInFlight.current === identity) navFetchInFlight.current = '';
    }
  };

  const handleProvisionalPreview = async () => {
    const key = provisionalKey;
    setProvisionalPreview({ key, status: 'loading' });
    try {
      const result = await previewProvisionalMutualFundNav({
        schemeCode,
        navDate,
        provisionalNav: provisional.nav,
        unitsAllotted: mfForm.units_allotted,
        attemptId: provisionalAttemptId,
        transactionId: provisionalAttemptId ? null : initialData?.id,
        type: mfForm.type,
        ...(isMfSell ? {
          paidValue: mfForm.paid_value,
          fees: mfForm.fees,
          actualCashReceived: mfForm.actual_cash_received,
        } : {}),
      });
      const matches = String(result?.scheme_code) === schemeCode && result?.nav_date === navDate &&
        typeof result?.market_value === 'string';
      setProvisionalPreview((prev) => (prev?.key !== key ? prev : matches
        ? {
            key,
            status: 'ready',
            marketValue: result.market_value,
            calculatedProceeds: result.calculated_proceeds ?? null,
            taxWithheld: result.tax_withheld ?? null,
            taxReleased: result.tax_released ?? null,
          }
        : { key, status: 'error', message: 'Market value preview failed.' }));
    } catch (err) {
      setProvisionalPreview((prev) => (prev?.key !== key ? prev
        : { key, status: 'error', message: err.message || 'Market value preview failed.' }));
    }
  };

  const readFreshAmountPreview = () => {
    const preview = amountPreviewRef.current;
    if (preview?.status === 'ready'
      && preview.key === amountPreviewKey(mfForm, schemeCode, canonicalCachedNav)
      && navsMatch(preview.nav, canonicalCachedNav)
      && preview.feesInferred === false) return preview;
    return null;
  };

  const buildMfSubmitPayload = () => {
    const payload = buildMutualFundPayload(effectiveMfForm);
    const statement = String(mfForm.statement_nav ?? '').trim();
    const freshAmountPreview = readFreshAmountPreview();
    if (statement) payload.statement_nav = statement;
    if (!provisionalMode && freshAmountPreview && amountClass) {
      payload.amount_difference_class = amountClass;
      if (amountClass === 'charges' && freshAmountPreview.chargeAmount) {
        payload.fees = freshAmountPreview.chargeAmount;
      } else if (payload.fees === undefined) {
        payload.fees = '0';
      }
    }
    if (!provisionalMode) return payload;
    payload.provisional_nav = provisional.nav;
    if (provisionalAttemptId) payload.provisional_attempt_id = provisionalAttemptId;
    payload.confirm_provisional_nav = provisional.confirmNav;
    payload.confirm_paid_value = provisional.confirmPaid;
    return payload;
  };

  const handleStockChange = (e) => {
    const { name, value } = e.target;
    setStockForm((prev) => ({ ...prev, [name]: value }));
  };

  const handleMfChange = (e) => {
    const { name, value } = e.target;
    if (name === 'nav') return;
    if (name === 'investment_date') {
      const followNavDate = !navDateTouchedRef.current;
      setAmountClass('');
      if (followNavDate) {
        setProvisional((prev) => ({ ...prev, confirmNav: false, confirmPaid: false }));
        setNavConfirmed(false);
        setShortfall(null);
        setPendingAssetSubmit(null);
      }
      setMfForm((prev) => (followNavDate
        ? { ...prev, investment_date: value, nav_date: value }
        : { ...prev, investment_date: value }));
      return;
    }
    if (name === 'nav_date') navDateTouchedRef.current = true;
    if (name === 'scheme_code' || name === 'nav_date' || name === 'type') {
      setProvisional((prev) => ({ ...prev, confirmNav: false, confirmPaid: false }));
    }
    if (name === 'scheme_code' || name === 'nav_date') {
      setNavConfirmed(false);
      setShortfall(null);
      setPendingAssetSubmit(null);
    }
    if (name === 'portfolio_id' && String(mfForm.portfolio_id) !== String(value)) {
      const origin = folioOriginRef.current;
      if (origin === 'suggestion' || origin === 'record') {
        folioOriginRef.current = null;
        setFolioListOpen(false);
        setFolioActiveIndex(-1);
        setMfForm((prev) => ({ ...prev, portfolio_id: value, folio_number: '' }));
        return;
      }
    }
    if (name === 'units_allotted' || name === 'paid_value' || name === 'type'
      || name === 'nav_date' || name === 'statement_nav') {
      setAmountClass('');
    }
    if (name === 'folio_number') {
      folioOriginRef.current = value ? 'typed' : null;
      setFolioActiveIndex(-1);
      if (schemeCode && mfForm.portfolio_id) setFolioListOpen(true);
    }
    setMfForm((prev) => ({ ...prev, [name]: value }));
  };

  const handleCashFieldChange = (field, value) => {
    setCashForm((prev) => ({ ...prev, [field]: value }));
  };

  const dropSchemeBinding = () => {
    schemeSearchGen.current += 1;
    schemeContextGen.current += 1;
    folioSuggestGen.current += 1;
    folioOriginRef.current = null;
    setSchemeQuery('');
    setSchemeQueryDirty(false);
    setSchemeBound(false);
    setSchemeMatches([]);
    setSchemeListOpen(false);
    setSchemeSearchStatus('idle');
    setSchemeTruncated(false);
    setSchemeActiveIndex(-1);
    setFolioSuggestions([]);
    setFolioListOpen(false);
    setFolioSuggestStatus('idle');
    setFolioTruncated(false);
    setFolioActiveIndex(-1);
    setMfForm((prev) => ({ ...withoutSchemeIdentity(prev), folio_number: '' }));
    setProvisional((prev) => ({ ...prev, confirmNav: false, confirmPaid: false }));
    setNavConfirmed(false);
    setShortfall(null);
    setPendingAssetSubmit(null);
  };

  const commitScheme = (scheme) => {
    if (!scheme?.scheme_code || !scheme?.scheme_name) return;
    schemeSearchGen.current += 1;
    setSchemeQuery(scheme.scheme_name);
    setSchemeQueryDirty(false);
    setSchemeBound(true);
    setSchemeListOpen(false);
    setSchemeActiveIndex(-1);
    setSchemeMatches([]);
    setSchemeSearchStatus('idle');
    setFolioListOpen(false);
    setFolioActiveIndex(-1);
    const schemeChanged = Boolean(mfForm.scheme_code) && mfForm.scheme_code !== scheme.scheme_code;
    if (schemeChanged) {
      folioSuggestGen.current += 1;
      folioOriginRef.current = null;
    }
    setMfForm((prev) => ({
      ...prev,
      scheme_code: scheme.scheme_code,
      scheme_name: scheme.scheme_name,
      fund_house: scheme.fund_house || '',
      scheme_type: scheme.scheme_type || '',
      scheme_category: scheme.scheme_category || '',
      direct_or_regular: scheme.direct_or_regular || '',
      growth_or_idcw: scheme.growth_or_idcw || '',
      folio_number: schemeChanged ? '' : prev.folio_number,
    }));
    setProvisional((prev) => ({ ...prev, confirmNav: false, confirmPaid: false }));
    setNavConfirmed(false);
    setShortfall(null);
    setPendingAssetSubmit(null);
  };

  const handleSchemeQueryChange = (event) => {
    setSchemeQuery(event.target.value);
    setSchemeQueryDirty(true);
    setSchemeBound(false);
    setSchemeActiveIndex(-1);
    setFolioListOpen(false);
    setFolioActiveIndex(-1);
    const schemeLeft = Boolean(String(mfForm.scheme_code || '').trim());
    if (schemeLeft) {
      folioSuggestGen.current += 1;
      folioOriginRef.current = null;
    }
    setMfForm((prev) => ({
      ...withoutSchemeIdentity(prev),
      folio_number: schemeLeft ? '' : prev.folio_number,
    }));
    setProvisional((prev) => ({ ...prev, confirmNav: false, confirmPaid: false }));
    setNavConfirmed(false);
    setShortfall(null);
    setPendingAssetSubmit(null);
  };

  const handleSchemeNameKeyDown = (event) => {
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      if (!schemeMatches.length) return;
      event.preventDefault();
      setSchemeListOpen(true);
      setSchemeActiveIndex((current) => {
        if (event.key === 'ArrowDown') {
          if (current < 0) return 0;
          return Math.min(current + 1, schemeMatches.length - 1);
        }
        if (current < 0) return 0;
        return Math.max(current - 1, 0);
      });
      return;
    }
    if (event.key === 'Enter' && schemeListOpen) {
      event.preventDefault();
      const scheme = schemeMatches[schemeActiveIndex];
      if (scheme) commitScheme(scheme);
      return;
    }
    if (event.key === 'Escape' && schemeListOpen) {
      event.preventDefault();
      event.stopPropagation();
      setSchemeListOpen(false);
      setSchemeActiveIndex(-1);
    }
  };

  const visibleFolios = folioSuggestions.filter((row) => {
    const needle = mfForm.folio_number;
    return needle === '' || row.folio_number.startsWith(needle);
  });

  const commitFolio = (row) => {
    if (typeof row?.folio_number !== 'string' || row.folio_number === '') return;
    folioOriginRef.current = 'suggestion';
    setFolioListOpen(false);
    setFolioActiveIndex(-1);
    setMfForm((prev) => ({ ...prev, folio_number: row.folio_number }));
  };

  const handleFolioKeyDown = (event) => {
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      if (!visibleFolios.length) return;
      event.preventDefault();
      setFolioListOpen(true);
      setFolioActiveIndex((current) => {
        if (event.key === 'ArrowDown') {
          if (current < 0) return 0;
          return Math.min(current + 1, visibleFolios.length - 1);
        }
        if (current < 0) return 0;
        return Math.max(current - 1, 0);
      });
      return;
    }
    if (event.key === 'Enter' && folioListOpen && folioActiveIndex >= 0) {
      event.preventDefault();
      const row = visibleFolios[folioActiveIndex];
      if (row) commitFolio(row);
      return;
    }
    if (event.key === 'Escape' && folioListOpen) {
      event.preventDefault();
      event.stopPropagation();
      setFolioListOpen(false);
      setFolioActiveIndex(-1);
    }
  };

  const handleRecordTypeChange = (e) => {
    if (isEditing) return;
    const next = e.target.value;
    setRecordType(next);
    if (next !== 'MUTUAL_FUND') dropSchemeBinding();
    const portfolioId =
      next === 'MUTUAL_FUND'
        ? mfForm.portfolio_id
        : next === 'CASH'
          ? cashForm.portfolio_id
          : stockForm.portfolio_id;
    const shared = portfolioId || stockForm.portfolio_id || mfForm.portfolio_id || cashForm.portfolio_id;
    if (next === 'MUTUAL_FUND' && !mfForm.portfolio_id) {
      setMfForm((prev) => ({ ...prev, portfolio_id: shared }));
    }
    if (next === 'STOCK' && !stockForm.portfolio_id) {
      setStockForm((prev) => ({ ...prev, portfolio_id: shared }));
    }
    if (next === 'CASH') {
      setCashForm((prev) => ({
        ...prev,
        portfolio_id:
          prev.portfolio_id || (requirePortfolioPick ? '' : shared),
      }));
    }
  };

  const resolveCashPortfolioId = () => {
    if (requirePortfolioPick) {
      return Number(cashForm.portfolio_id);
    }
    if (cashForm.portfolio_id) {
      return Number(cashForm.portfolio_id);
    }
    if (activePortfolios.length === 1) {
      return activePortfolios[0].id;
    }
    return NaN;
  };

  const isAssetBuy =
    !isCash &&
    ((isMutualFund && mfForm.type === 'BUY') || (!isMutualFund && stockForm.type === 'BUY'));

  const showPurchaseShortfallAction =
    shortfall && isAssetBuy && pendingAssetSubmit != null;

  const busy = submitting || addAndContinueLoading;

  const storeBuyShortfall = (apiShortfall, assetSubmit) => {
    setError('Insufficient cash balance for purchase.');
    setPartialWarning('');
    setFutureImpact(null);
    setShortfall(apiShortfall);
    setPendingAssetSubmit(assetSubmit);
  };

  const canSavePendingPurchase =
    isMutualFund &&
    !isEditing &&
    mfForm.type === 'BUY' &&
    mfForm.scheme_code &&
    String(mfForm.folio_number || '').trim() &&
    mfForm.investment_date &&
    Number(mfForm.paid_value) > 0 &&
    (!String(mfForm.nav || '').trim() || !String(mfForm.units_allotted || '').trim());

  const canSavePendingRedemption = isMutualFund && !isEditing && mfForm.type === 'SELL'
    && mfForm.scheme_code && String(mfForm.folio_number || '').trim()
    && mfForm.nav_date && Number(mfForm.units_allotted) > 0;

  const handleSaveRedemption = async () => {
    setError('');
    setSubmitting(true);
    try {
      await createPendingMfRedemption({
        portfolio_id: Number(mfForm.portfolio_id),
        scheme_code: mfForm.scheme_code,
        scheme_name: mfForm.scheme_name,
        folio_number: mfForm.folio_number,
        execution_date: mfForm.nav_date,
        units: mfForm.units_allotted,
        settlement: redemptionSettlement,
        statement_net_receivable: redemptionSettlement === 'AWAITING' ? statementNet || null : null,
        receipt_amount: redemptionSettlement === 'RECEIVED' ? receiptAmount : null,
        receipt_date: redemptionSettlement === 'RECEIVED' ? receiptDate : null,
        client_request_id: redemptionRequestIdRef.current,
      });
      onSuccess?.({ kind: 'mutual_fund', message: 'Executed redemption recorded for review.' });
      onClose();
    } catch (err) {
      setError(err.message || 'Save failed');
    } finally {
      setSubmitting(false);
    }
  };

  const handleSavePending = async () => {
    setError('');
    setPartialWarning('');
    setShortfall(null);
    setFutureImpact(null);
    setSubmitting(true);
    try {
      const portfolioId = Number(mfForm.portfolio_id);
      if (!portfolioId) {
        setError('Select a portfolio.');
        return;
      }
      await createPendingMfPurchase({
        portfolio_id: portfolioId,
        scheme_code: mfForm.scheme_code,
        scheme_name: mfForm.scheme_name,
        folio_number: mfForm.folio_number,
        investment_date: mfForm.investment_date,
        nav_date: mfForm.nav_date || null,
        paid_value: mfForm.paid_value,
        currency: 'INR',
        client_request_id: pendingRequestIdRef.current,
      });
      onSuccess?.({ kind: 'mutual_fund', message: 'Pending purchase recorded.' });
      onClose();
    } catch (err) {
      setError(err.message || 'Save failed');
    } finally {
      setSubmitting(false);
    }
  };

  const stockSubmitPayload = () => buildStockPayload(stockManual ? {...stockForm, stock_manual_identity: {
    company_name:stockManualName,listing:stockManualListing,currency:stockForm.currency,reason:stockManualReason,
  }} : stockForm);

  const handleSubmit = async (e) => {
    e.preventDefault();
    if (navBlocked) return;
    setError('');
    setPartialWarning('');
    setShortfall(null);
    setFutureImpact(null);
    setPendingAssetSubmit(null);
    setSubmitting(true);

    try {
      if (isCash) {
        const portfolioId = resolveCashPortfolioId();
        if (!portfolioId || Number.isNaN(portfolioId)) {
          setError('Select a portfolio.');
          setSubmitting(false);
          return;
        }
        const amount = parseFloat(cashForm.amount);
        if (!cashForm.amount || Number.isNaN(amount) || amount <= 0) {
          setError('Enter an amount greater than zero.');
          setSubmitting(false);
          return;
        }
        const payload = buildCashWritePayload(cashForm, portfolioId);
        if (cashAction === 'deposit') {
          await createCashDeposit(payload);
          onSuccess?.({ kind: 'cash', message: 'Deposit recorded.' });
        } else {
          await createCashWithdrawal(payload);
          onSuccess?.({ kind: 'cash', message: 'Withdrawal recorded.' });
        }
      } else if (isMutualFund) {
        const pendingAmount = amountPendingRef.current;
        if (pendingAmount?.key === amountPreviewKey(mfForm, schemeCode, canonicalCachedNav)) {
          await pendingAmount.promise;
        }
        const freshAmount = readFreshAmountPreview();
        const previewRequired = !provisionalMode && Boolean(canonicalCachedNav)
          && String(mfForm.units_allotted ?? '').trim()
          && String(mfForm.paid_value ?? '').trim();
        const validationError = validateMutualFundForm(effectiveMfForm) ||
          (provisionalMode && !String(mfForm.fees ?? '').trim()
            ? 'Fees are required with a provisional NAV (enter 0 if none).' : null) ||
          (previewRequired && !freshAmount
            ? 'Preview the transaction value again before saving.' : null) ||
          (!provisionalMode && freshAmount?.classificationRequired && !amountClass
            ? 'Classify the payment difference before saving.' : null) ||
          (!provisionalMode && amountClass === 'charges' && freshAmount && !freshAmount.chargeAmount
            ? 'A negative difference is not stored as a fee.' : null);
        if (validationError) {
          setError(validationError);
          setSubmitting(false);
          return;
        }
        const payload = buildMfSubmitPayload();
        if (isEditing) {
          await updateTransaction(initialData.id, payload);
        } else {
          await createTransaction(payload);
        }
        onSuccess?.({ kind: 'asset' });
      } else {
        if (!isEditing && !stockSelection && !stockManual) {
          setError('Select a stock from the search results or use advanced manual identity entry.');
          return;
        }
        if (!isEditing && stockManual && (!stockManualName.trim() || !stockManualListing.trim() || !stockManualReason.trim())) {
          setError('Manual identity requires company name, listing, quote currency and a review reason.');
          return;
        }
        const isStockSplit = stockForm.type === 'STOCK_SPLIT';
        const isDividend = stockForm.type === 'DIVIDEND';
        if (isDividend) {
          const dividendPreview = previewDividendNet(stockForm);
          if (!dividendPreview) {
            setError('Enter a gross dividend greater than zero. Tax withheld cannot exceed it.');
            setSubmitting(false);
            return;
          }
        }
        if (isStockSplit) {
          const splitFrom = parseFloat(stockForm.split_from);
          const splitTo = parseFloat(stockForm.split_to);
          if (!(splitFrom > 0) || !(splitTo > 0)) {
            setError('split_from and split_to must be greater than 0');
            setSubmitting(false);
            return;
          }
        }
        const payload = stockSubmitPayload();
        if (isEditing) {
          await updateTransaction(initialData.id, payload);
        } else {
          await createTransaction(payload);
        }
        onSuccess?.({ kind: 'asset' });
      }
      onClose();
    } catch (err) {
      const apiShortfall = shortfallFromApiError(err);
      if (apiShortfall && isCash && cashAction === 'withdrawal') {
        setError('Insufficient cash balance for withdrawal.');
        setShortfall(apiShortfall);
      } else if (apiShortfall && isAssetBuy) {
        const assetSubmit = isMutualFund
          ? {
              mode: isEditing ? 'update' : 'create',
              transactionId: initialData?.id,
              payload: buildMfSubmitPayload(),
              isMutualFund: true,
            }
          : {
              mode: isEditing ? 'update' : 'create',
              transactionId: initialData?.id,
              payload: stockSubmitPayload(),
              isMutualFund: false,
            };
        storeBuyShortfall(apiShortfall, assetSubmit);
      } else {
        const impact = futureImpactFromApiError(err);
        if (impact) {
          setFutureImpact(impact);
          setError('');
        } else {
          setError(err.message || 'Save failed');
        }
      }
    } finally {
      setSubmitting(false);
    }
  };

  const retryAssetSubmit = async (pending) => {
    if (pending.mode === 'update') {
      await updateTransaction(pending.transactionId, pending.payload);
    } else {
      await createTransaction(pending.payload);
    }
  };

  const handleAddMissingCashAndContinue = async () => {
    if (navBlocked) return;
    if (addAndContinueInFlight.current || !shortfall || !pendingAssetSubmit) return;
    addAndContinueInFlight.current = true;
    setAddAndContinueLoading(true);
    setError('');
    setPartialWarning('');

    const form = pendingAssetSubmit.isMutualFund ? mfForm : stockForm;
    const depositPayload = buildShortfallDepositPayload(
      shortfall,
      form,
      pendingAssetSubmit.isMutualFund,
      {
        sourceOfFunds: shortfallDeposit.source_of_funds,
        note: shortfallDeposit.note,
      }
    );

    try {
      await createCashDeposit(depositPayload);
    } catch (err) {
      setError(err.message || 'Cash deposit failed');
      addAndContinueInFlight.current = false;
      setAddAndContinueLoading(false);
      return;
    }

    try {
      await retryAssetSubmit(pendingAssetSubmit);
      onSuccess?.({
        kind: 'asset',
        message: 'Cash deposit added and purchase recorded.',
      });
      onClose();
    } catch (err) {
      const apiShortfall = shortfallFromApiError(err);
      setPartialWarning(PARTIAL_PURCHASE_WARNING);
      if (apiShortfall) {
        setError('Insufficient cash balance for purchase.');
        setShortfall(apiShortfall);
        setPendingAssetSubmit(pendingAssetSubmit);
      } else {
        const detail = err.detail || err.message;
        setError(detail ? String(detail) : 'Purchase could not be recorded.');
      }
    } finally {
      addAndContinueInFlight.current = false;
      setAddAndContinueLoading(false);
    }
  };

  const navStatus = initialData?.nav_verification_status;
  const navMessage = initialData?.nav_verification_message;

  const stockSellPreview =
    !isMutualFund && stockForm.type === 'SELL'
      ? {
          calculated: previewStockCalculatedProceeds(stockForm),
          withheld: previewTaxWithheld(
            previewStockCalculatedProceeds(stockForm),
            stockForm.actual_cash_received
          ),
          released: previewTaxReleased(
            previewStockCalculatedProceeds(stockForm),
            stockForm.actual_cash_received
          ),
          currency: stockForm.currency,
        }
      : null;

  const serverAmount = (value) => (value == null ? null : Number(value));
  const mfSellPreview =
    isMutualFund && mfForm.type === 'SELL' && provisionalMode
      ? {
          calculated: currentPreview?.status === 'ready'
            ? serverAmount(currentPreview.calculatedProceeds) : null,
          withheld: currentPreview?.status === 'ready' ? serverAmount(currentPreview.taxWithheld) : null,
          released: currentPreview?.status === 'ready' ? serverAmount(currentPreview.taxReleased) : null,
          currency: mfForm.currency,
        }
      : isMutualFund && mfForm.type === 'SELL'
      ? {
          calculated: previewMfCalculatedProceeds(effectiveMfForm),
          withheld: previewTaxWithheld(
            previewMfCalculatedProceeds(effectiveMfForm),
            mfForm.actual_cash_received
          ),
          released: previewTaxReleased(
            previewMfCalculatedProceeds(effectiveMfForm),
            mfForm.actual_cash_received
          ),
          currency: mfForm.currency,
        }
      : null;

  const submitLabel = submitting
    ? 'Saving...'
    : addAndContinueLoading
      ? 'Saving...'
      : isCash
      ? cashAction === 'deposit'
        ? 'Record deposit'
        : 'Record withdrawal'
      : 'Save';

  return (
    <div className="modal-overlay">
      <div className={`modal-content${isMutualFund ? ' modal-content--wide' : ''}`}>
        <h3>{isEditing ? 'Edit Transaction' : 'Add Transaction'}</h3>
        {partialWarning ? <div className="modal-warning">{partialWarning}</div> : null}
        {error && <div className="modal-error">{error}</div>}

        <form className="modal-form" onSubmit={handleSubmit}>
          <div className="form-group">
            <label>Record type</label>
            <select
              aria-label="record type"
              name="record_type"
              value={recordType}
              onChange={handleRecordTypeChange}
              disabled={isEditing}
            >
              <option value="CASH">Cash</option>
              <option value="STOCK">Stock</option>
              <option value="MUTUAL_FUND">Mutual Fund</option>
            </select>
          </div>

          {isCash ? (
            <>
              <p className="modal-form__hint">
                Cash entries can be edited from the Cash page.
              </p>
              <CashEntryFormFields
                form={cashForm}
                onFieldChange={handleCashFieldChange}
                cashAction={cashAction}
                onCashActionChange={setCashAction}
                showActionSelector
                activePortfolios={activePortfolios}
                requirePortfolioPick={requirePortfolioPick}
                shortfall={shortfall}
                idPrefix="txn-modal-cash"
              />
            </>
          ) : (
            <>
              <div className="form-group">
                <label>Portfolio</label>
                <select
                  aria-label="portfolio"
                  name="portfolio_id"
                  value={isMutualFund ? mfForm.portfolio_id : stockForm.portfolio_id}
                  onChange={isMutualFund ? handleMfChange : handleStockChange}
                  required
                >
                  {activePortfolios.map((p) => (
                    <option key={p.id} value={String(p.id)}>
                      {p.name}
                    </option>
                  ))}
                </select>
              </div>

              {isMutualFund ? (
                <>
                  {isEditing && navStatus ? (
                    <div className="modal-nav-status">
                      <StatusBadge
                        status={navVerificationBadgeStatus(navStatus)}
                        label={navVerificationLabel(navStatus)}
                      />
                      {initialData?.nav_provisional ? (
                        <StatusBadge status="warning" label="Provisional NAV (unverified)" />
                      ) : null}
                      {navReviewLabel(initialData) ? (
                        <StatusBadge
                          status={navReviewBadgeStatus(initialData)}
                          label={navReviewLabel(initialData)}
                        />
                      ) : null}
                      {navMessage ? (
                        <p className="modal-nav-status__message">{navMessage}</p>
                      ) : null}
                      {initialData?.nav_review?.reviewable ? (
                        <p className="modal-nav-status__message" role="note">
                          Cached provider NAV for this date: {initialData.nav_review.cached_nav}.
                          Recorded NAV, units, fees, paid value and settlements stay unchanged
                          unless you save an edit.
                        </p>
                      ) : null}
                    </div>
                  ) : null}

                  <div className="form-row">
                    <div className="form-group scheme-search">
                      <label htmlFor="mf-scheme-name">Scheme name</label>
                      <input
                        id="mf-scheme-name"
                        type="text"
                        name="scheme_name"
                        role="combobox"
                        aria-autocomplete="list"
                        aria-expanded={schemeListOpen}
                        aria-controls="mf-scheme-listbox"
                        aria-activedescendant={
                          schemeActiveIndex >= 0 ? `mf-scheme-option-${schemeActiveIndex}` : undefined
                        }
                        value={schemeQuery}
                        onChange={handleSchemeQueryChange}
                        onKeyDown={handleSchemeNameKeyDown}
                        autoComplete="off"
                        required
                      />
                      <p className="modal-form__hint">
                        {schemeBound
                          ? 'Scheme code is filled from the selected scheme.'
                          : 'Type at least 3 characters, then select a scheme. The code cannot be typed.'}
                      </p>
                      {schemeListOpen ? (
                        <div
                          className="scheme-search__panel"
                          id="mf-scheme-listbox"
                          role="listbox"
                          aria-label="Stored schemes"
                        >
                          {schemeSearchStatus === 'loading' ? (
                            <p role="status">Searching stored schemes.</p>
                          ) : null}
                          {schemeSearchStatus === 'error' ? (
                            <p role="status">Scheme search failed.</p>
                          ) : null}
                          {schemeSearchStatus === 'ready' && schemeMatches.length === 0 ? (
                            <p role="status">No stored schemes match.</p>
                          ) : null}
                          {schemeTruncated ? (
                            <p role="status">Showing the closest stored schemes.</p>
                          ) : null}
                          {schemeMatches.length > 0 ? (
                            <ul className="scheme-search__options">
                              {schemeMatches.map((scheme, index) => (
                                <li key={scheme.scheme_code}>
                                  <button
                                    type="button"
                                    role="option"
                                    id={`mf-scheme-option-${index}`}
                                    aria-selected={index === schemeActiveIndex}
                                    className="scheme-search__option"
                                    onMouseDown={(event) => event.preventDefault()}
                                    onClick={() => commitScheme(scheme)}
                                  >
                                    <span>{scheme.scheme_name}</span>
                                    <span className="scheme-search__meta">
                                      {[scheme.direct_or_regular, scheme.growth_or_idcw, scheme.fund_house]
                                        .filter(Boolean)
                                        .join(' · ') || 'Plan and option not stored'}
                                      {' · '}
                                      <span className="scheme-search__code">{scheme.scheme_code}</span>
                                    </span>
                                  </button>
                                </li>
                              ))}
                            </ul>
                          ) : null}
                        </div>
                      ) : null}
                    </div>
                    <div className="form-group">
                      <label htmlFor="mf-scheme-code">Scheme code</label>
                      <input
                        id="mf-scheme-code"
                        type="text"
                        name="scheme_code"
                        value={schemeCode}
                        readOnly
                        aria-readonly="true"
                        required
                      />
                    </div>
                  </div>

                  <div className="form-row">
                    <div className="form-group scheme-search">
                      <label htmlFor="mf-folio-number">Folio number</label>
                      <input
                        id="mf-folio-number"
                        type="text"
                        name="folio_number"
                        role="combobox"
                        aria-autocomplete="list"
                        aria-expanded={folioListOpen}
                        aria-controls="mf-folio-listbox"
                        aria-activedescendant={
                          folioActiveIndex >= 0 ? `mf-folio-option-${folioActiveIndex}` : undefined
                        }
                        value={mfForm.folio_number}
                        onChange={handleMfChange}
                        onFocus={() => {
                          if (schemeCode && mfForm.portfolio_id) setFolioListOpen(true);
                        }}
                        onKeyDown={handleFolioKeyDown}
                        autoComplete="off"
                        required
                      />
                      <p className="modal-form__hint">
                        Choose an owned folio or type a new number. A number from another portfolio fills this field only.
                      </p>
                      {folioListOpen ? (
                        <div
                          className="scheme-search__panel"
                          id="mf-folio-listbox"
                          role="listbox"
                          aria-label="Owned folios"
                        >
                          {folioSuggestStatus === 'loading' ? (
                            <p role="status">Loading owned folios.</p>
                          ) : null}
                          {folioSuggestStatus === 'error' ? (
                            <p role="status">Owned folios could not be loaded. The number you type is still saved as entered.</p>
                          ) : null}
                          {folioSuggestStatus === 'ready' && visibleFolios.length === 0 && mfForm.folio_number === '' ? (
                            <p role="status">No owned folio for this scheme. Type a new number.</p>
                          ) : null}
                          {folioSuggestStatus === 'ready' && visibleFolios.length === 0 && mfForm.folio_number !== '' ? (
                            <p role="status">This number is saved as a new folio.</p>
                          ) : null}
                          {folioTruncated ? (
                            <p role="status">Showing the first owned folio numbers. A number you type is saved as entered.</p>
                          ) : null}
                          {visibleFolios.length > 0 ? (
                            <ul className="scheme-search__options">
                              {visibleFolios.map((row, index) => (
                                <li key={`${row.portfolio_id}:${row.folio_number}`}>
                                  <button
                                    type="button"
                                    role="option"
                                    id={`mf-folio-option-${index}`}
                                    aria-selected={index === folioActiveIndex}
                                    className="scheme-search__option"
                                    onMouseDown={(event) => event.preventDefault()}
                                    onClick={() => commitFolio(row)}
                                  >
                                    <span className="scheme-search__code">{row.folio_number}</span>
                                    <span className="scheme-search__meta">{folioOptionLabel(row)}</span>
                                  </button>
                                </li>
                              ))}
                            </ul>
                          ) : null}
                        </div>
                      ) : null}
                    </div>
                    <div className="form-group">
                      <label>Type</label>
                      <select name="type" value={mfForm.type} onChange={handleMfChange} required>
                        {MF_TYPES.map((t) => (
                          <option key={t} value={t}>
                            {t}
                          </option>
                        ))}
                      </select>
                    </div>
                  </div>

                  <div className="form-row">
                    <div className="form-group">
                      <label>Investment date</label>
                      <input
                        type="date"
                        name="investment_date"
                        value={mfForm.investment_date}
                        onChange={handleMfChange}
                        required
                      />
                    </div>
                    <div className="form-group">
                      <label>NAV date</label>
                      <input
                        type="date"
                        name="nav_date"
                        value={mfForm.nav_date}
                        onChange={handleMfChange}
                        required
                      />
                    </div>
                  </div>

                  <div className="form-row">
                    <div className="form-group">
                      <label htmlFor="cached-mf-nav">NAV</label>
                      <input
                        type="number"
                        step="any"
                        name="nav"
                        id="cached-mf-nav"
                        value={cachedNav}
                        readOnly
                        required
                      />
                      <label htmlFor="statement-mf-nav">Statement NAV</label>
                      <input
                        type="number"
                        step="any"
                        name="statement_nav"
                        id="statement-mf-nav"
                        value={mfForm.statement_nav}
                        onChange={handleMfChange}
                      />
                      <p className="modal-form__hint">
                        Optional. A different statement NAV is kept for review and is not written to the NAV cache.
                      </p>
                      <p role="status" className="modal-form__hint">
                        {!schemeCode || !navDate ? 'Select a scheme and NAV date.' :
                          lookupStatus === 'loading' ? 'Loading cached NAV...' :
                          lookupStatus === 'missing' ? 'No cached NAV for this exact date.' :
                          lookupStatus === 'error' ? 'Cached NAV lookup failed.' : 'Cached NAV available.'}
                      </p>
                      {(lookupStatus === 'missing' || lookupStatus === 'error') && (
                        <Button type="button" variant="secondary" onClick={() => setNavRetry((n) => n + 1)}>
                          Retry NAV lookup
                        </Button>
                      )}
                      {lookupStatus === 'missing' && (
                        <Button type="button" variant="secondary" onClick={handleFetchMissingNav}
                          disabled={busy || navFetching || navFetchWaitSeconds > 0}>
                          Fetch missing NAV
                        </Button>
                      )}
                      {currentNavFetch && (
                        <p className="modal-form__hint" aria-live="polite">
                          {NAV_FETCH_MESSAGES[currentNavFetch.status]}
                          {navFetchWaitSeconds > 0 && ` Try again in ${navFetchWaitSeconds}s.`}
                        </p>
                      )}
                      {provisionalMode && (
                        <div className="modal-provisional-nav" role="group"
                          aria-label="Provisional NAV entry">
                          <StatusBadge status="warning" label="Provisional NAV (unverified)" />
                          <label htmlFor="provisional-mf-nav">Provisional NAV</label>
                          <input
                            type="number"
                            step="any"
                            id="provisional-mf-nav"
                            name="provisional_nav"
                            value={provisional.nav}
                            onChange={(e) => setProvisional((prev) => ({ ...prev, nav: e.target.value }))}
                          />
                          <Button type="button" variant="secondary" onClick={handleProvisionalPreview}
                            disabled={busy || !provisional.nav || !mfForm.units_allotted ||
                              currentPreview?.status === 'loading'}>
                            Get market value
                          </Button>
                          <p className="modal-form__hint" aria-live="polite">
                            {currentPreview?.status === 'loading' ? 'Calculating market value...' :
                              currentPreview?.status === 'ready'
                                ? `Market value from server: ${currentPreview.marketValue} INR (unverified).` :
                                currentPreview?.status === 'error' ? currentPreview.message :
                                  'Enter the NAV from your statement, then get the market value.'}
                          </p>
                          <label>
                            <input type="checkbox" checked={provisional.confirmNav}
                              onChange={(e) => setProvisional((prev) => ({ ...prev, confirmNav: e.target.checked }))} />
                            This NAV is provisional and unverified; it is not added to the NAV cache.
                          </label>
                          <label>
                            <input type="checkbox" checked={provisional.confirmPaid}
                              onChange={(e) => setProvisional((prev) => ({ ...prev, confirmPaid: e.target.checked }))} />
                            {isMfSell
                              ? 'Paid value is the actual redemption proceeds (0 to use units × NAV − fees).'
                              : 'Paid value is the actual amount I paid.'}
                          </label>
                        </div>
                      )}
                      {savedProvisional && cachedNav !== '' && (
                        <p className="modal-form__hint" role="note">
                          Cached NAV is now available; saving replaces the provisional NAV with the cached NAV.
                        </p>
                      )}
                      {needsNavConfirmation && (
                        <label>
                          <input type="checkbox" checked={navConfirmed}
                            onChange={(e) => setNavConfirmed(e.target.checked)} />
                          Apply cached NAV {cachedNav} instead of original NAV {originalNav ?? 'unavailable'}
                        </label>
                      )}
                    </div>
                    <div className="form-group">
                      <label>Units allotted</label>
                      <input
                        type="number"
                        step="any"
                        name="units_allotted"
                        value={mfForm.units_allotted}
                        onChange={handleMfChange}
                        required
                      />
                    </div>
                  </div>

                  <div className="form-row">
                    <div className="form-group">
                      <label>Paid value</label>
                      <input
                        type="number"
                        step="any"
                        name="paid_value"
                        value={mfForm.paid_value}
                        onChange={handleMfChange}
                        required
                      />
                    </div>
                    <div className="form-group">
                      <label>Market value</label>
                      <input
                        type="number"
                        step="any"
                        name="market_value"
                        value={provisionalMode ? provisionalMarketValue : mfForm.market_value}
                        onChange={handleMfChange}
                        readOnly={provisionalMode}
                        required
                      />
                    </div>
                  </div>
                  {isMutualFund && !provisionalMode && amountPreview?.status === 'ready' ? (
                    <div className="form-group" role="status">
                      <p>
                        Transaction value on {navDate}: {amountPreview.marketValue} INR.
                        This is the NAV date amount, not the current holding value.
                        {' '}
                        {AMOUNT_DIRECTION[amountPreview.direction] || 'Payment difference'}
                        {': '}
                        {amountPreview.difference} INR.
                      </p>
                      {amountPreview.statementConflict ? (
                        <p>
                          Cached NAV stays on this transaction. The statement NAV is kept for review
                          and is not written to the NAV cache.
                        </p>
                      ) : null}
                      {amountPreview.classificationRequired ? (
                        <fieldset>
                          <legend>Classify this difference</legend>
                          {[
                            ['charges', 'Charges'],
                            ['tax', 'Tax'],
                            ['rounding', 'Rounding'],
                            ['unresolved', 'Unresolved'],
                          ].map(([value, label]) => (
                            <label key={value}>
                              <input
                                type="radio"
                                name="amount_difference_class"
                                value={value}
                                checked={amountClass === value}
                                disabled={value === 'charges' && !amountPreview.chargeAmount}
                                onChange={() => setAmountClass(value)}
                              />
                              {label}
                            </label>
                          ))}
                          {!amountPreview.chargeAmount ? (
                            <p>A negative difference is not stored as a fee.</p>
                          ) : null}
                        </fieldset>
                      ) : null}
                    </div>
                  ) : null}
                  {isMutualFund && !provisionalMode && amountPreview?.status === 'loading' ? (
                    <p role="status">Calculating transaction value...</p>
                  ) : null}
                  {isMutualFund && !provisionalMode && amountPreview?.status === 'error' ? (
                    <p role="status">{amountPreview.message}</p>
                  ) : null}
                  {provisionalMode ? (
                    <p className="modal-form__hint">
                      Fees are not inferred from an unverified NAV.
                    </p>
                  ) : null}

                  <div className="form-row">
                    <div className="form-group">
                      <label>Currency</label>
                      <input
                        type="text"
                        name="currency"
                        value={mfForm.currency}
                        onChange={handleMfChange}
                        required
                      />
                    </div>
                    <div className="form-group">
                      <label>{provisionalMode ? 'Fees' : 'Fees (optional)'}</label>
                      <input
                        type="number"
                        step="any"
                        name="fees"
                        value={mfForm.fees}
                        onChange={handleMfChange}
                        required={provisionalMode}
                      />
                    </div>
                  </div>

                  {mfForm.type === 'SELL' ? (
                    <div className="modal-sell-settlement">
                      {mfSellPreview?.calculated != null ? (
                        <p className="modal-sell-settlement__preview">
                          {provisionalMode ? 'Calculated proceeds from server' : 'Calculated proceeds'}:{' '}
                          {mfSellPreview.calculated.toFixed(2)}{' '}
                          {mfSellPreview.currency}
                        </p>
                      ) : null}
                      <div className="form-group">
                        <label>Actual cash received</label>
                        <input
                          type="number"
                          step="any"
                          name="actual_cash_received"
                          value={mfForm.actual_cash_received}
                          onChange={handleMfChange}
                        />
                        <p className="modal-form__hint">
                          Leave empty to use calculated proceeds. A higher amount records
                          released withheld tax.
                        </p>
                      </div>
                      {mfSellPreview?.withheld != null && mfSellPreview.withheld > 0 ? (
                        <p className="modal-sell-settlement__withheld">
                          Tax withheld / broker adjustment: {mfSellPreview.withheld.toFixed(2)}{' '}
                          {mfSellPreview.currency}
                        </p>
                      ) : null}
                      {mfSellPreview?.released != null && mfSellPreview.released > 0 ? (
                        <p className="modal-sell-settlement__withheld">
                          Withheld tax released: {mfSellPreview.released.toFixed(2)}{' '}
                          {mfSellPreview.currency}
                        </p>
                      ) : null}
                      <div className="form-group">
                        <label>Settlement note / tax note</label>
                        <input
                          type="text"
                          name="settlement_note"
                          value={mfForm.settlement_note}
                          onChange={handleMfChange}
                        />
                      </div>
                    </div>
                  ) : null}

                  {!isEditing && mfForm.type === 'SELL' ? (
                    <fieldset>
                      <legend>Executed redemption with pending details</legend>
                      <p>Only record an already executed redemption. Known units leave the folio on the NAV date above. This does not place an order.</p>
                      <label>Proceeds status
                        <select aria-label="Redemption proceeds status" value={redemptionSettlement} onChange={(e) => setRedemptionSettlement(e.target.value)}>
                          <option value="AWAITING">Awaiting payment</option>
                          <option value="RECEIVED">Payment received</option>
                        </select>
                      </label>
                      {redemptionSettlement === 'AWAITING' ? (
                        <label>Statement net receivable (optional)
                          <input aria-label="Statement net receivable" value={statementNet} onChange={(e) => setStatementNet(e.target.value)} />
                        </label>
                      ) : <>
                        <label>Actual receipt amount
                          <input aria-label="Redemption receipt amount" value={receiptAmount} onChange={(e) => setReceiptAmount(e.target.value)} />
                        </label>
                        <label>Receipt date
                          <input type="date" aria-label="Redemption receipt date" value={receiptDate} onChange={(e) => setReceiptDate(e.target.value)} />
                        </label>
                      </>}
                      <p>Awaited money is not spendable cash. Missing NAV stays unverified until reviewed in Transactions.</p>
                    </fieldset>
                  ) : null}

                  <details className="modal-mf-optional">
                    <summary>Optional scheme metadata</summary>
                    <div className="form-row">
                      <div className="form-group">
                        <label>Fund house</label>
                        <input
                          type="text"
                          name="fund_house"
                          value={mfForm.fund_house}
                          onChange={handleMfChange}
                        />
                      </div>
                      <div className="form-group">
                        <label>Scheme type</label>
                        <input
                          type="text"
                          name="scheme_type"
                          value={mfForm.scheme_type}
                          onChange={handleMfChange}
                        />
                      </div>
                    </div>
                    <div className="form-row">
                      <div className="form-group">
                        <label>Scheme category</label>
                        <input
                          type="text"
                          name="scheme_category"
                          value={mfForm.scheme_category}
                          onChange={handleMfChange}
                        />
                      </div>
                      <div className="form-group">
                        <label>Direct or regular</label>
                        <input
                          type="text"
                          name="direct_or_regular"
                          value={mfForm.direct_or_regular}
                          onChange={handleMfChange}
                        />
                      </div>
                    </div>
                    <div className="form-group">
                      <label>Growth or IDCW</label>
                      <input
                        type="text"
                        name="growth_or_idcw"
                        value={mfForm.growth_or_idcw}
                        onChange={handleMfChange}
                      />
                    </div>
                  </details>
                </>
              ) : (
                <>
                  <div className="form-row">
                    <div className="form-group">
                      <StockNamePicker value={stockForm.asset_symbol} selected={stockSelection} disabled={isEditing} manual={stockManual}
                        onQueryChange={value => {setStockSelection(null);setStockForm(p => ({...p,asset_symbol:value,stock_asset_id:null}));}}
                        onSelect={row => {setStockSelection(row);setStockForm(p => ({...p,asset_symbol:row.symbol,stock_asset_id:row.asset_id,currency:row.currency}));}} />
                      {!isEditing ? <>
                        <label><input type="checkbox" checked={stockManual} onChange={e => {setStockManual(e.target.checked);setStockSelection(null);setStockForm(p=>({...p,asset_symbol:'',stock_asset_id:null}));}} />Advanced manual identity entry</label>
                        {stockManual ? <>
                          <label>Statement company name<input aria-label="Statement company name" value={stockManualName} onChange={e=>setStockManualName(e.target.value)} /></label>
                          <label>Statement listing<input aria-label="Statement listing" value={stockManualListing} onChange={e=>setStockManualListing(e.target.value)} /></label>
                          <label>Identity review reason<input aria-label="Identity review reason" value={stockManualReason} onChange={e=>setStockManualReason(e.target.value)} /></label>
                          <p>The currency below is the statement quote currency. This private identity will require review and will not create a shared catalog entry.</p>
                        </> : null}
                      </> : null}
                    </div>
                    <div className="form-group">
                      <label>Date</label>
                      <input
                        type="date"
                        name="date"
                        value={stockForm.date}
                        onChange={handleStockChange}
                        required
                      />
                    </div>
                  </div>

                  <div className="form-row">
                    <div className="form-group">
                      <label>Type</label>
                      <select name="type" value={stockForm.type} onChange={handleStockChange} required>
                        {STOCK_TYPES.map((t) => (
                          <option key={t} value={t}>
                            {t}
                          </option>
                        ))}
                      </select>
                    </div>
                    <div className="form-group">
                      <label>Currency</label>
                      <input
                        type="text"
                        name="currency"
                        value={stockForm.currency}
                        onChange={handleStockChange}
                        required={stockForm.type !== 'STOCK_SPLIT'}
                        disabled={stockForm.type === 'STOCK_SPLIT'}
                      />
                    </div>
                  </div>

                  <div className="modal-form__hint modal-form__hint--callout">
                    <strong>Corporate actions:</strong> use STOCK_SPLIT only when the same ticker
                    changes by a split ratio. For bonus shares, spin-offs, demergers, or a new
                    ticker allocated because you held another company, record the received ticker as
                    a BUY with Price / Share set to 0 and Fees set to 0.
                  </div>

                  {stockForm.type === 'DIVIDEND' && (
                    <div className="modal-sell-settlement">
                      <div className="form-row">
                        <div className="form-group">
                          <label>Gross dividend</label>
                          <input
                            type="number"
                            step="any"
                            name="dividend_gross"
                            value={stockForm.dividend_gross}
                            onChange={handleStockChange}
                            required
                          />
                        </div>
                        <div className="form-group">
                          <label>Tax withheld</label>
                          <input
                            type="number"
                            step="any"
                            name="dividend_tax_withheld"
                            value={stockForm.dividend_tax_withheld}
                            onChange={handleStockChange}
                          />
                          <p className="modal-form__hint">Leave empty when the broker withheld no tax.</p>
                        </div>
                      </div>
                      {previewDividendNet(stockForm) ? (
                        <p className="modal-sell-settlement__preview">
                          Net cash: {previewDividendNet(stockForm).net.toFixed(2)}{' '}
                          {previewDividendNet(stockForm).currency}
                        </p>
                      ) : null}
                      <div className="form-group">
                        <label>Note</label>
                        <input
                          type="text"
                          name="settlement_note"
                          value={stockForm.settlement_note}
                          onChange={handleStockChange}
                        />
                      </div>
                    </div>
                  )}

                  {stockForm.type !== 'STOCK_SPLIT' && stockForm.type !== 'DIVIDEND' && (
                    <>
                      <div className="form-row">
                        <div className="form-group">
                          <label>Quantity</label>
                          <input
                            type="number"
                            step="any"
                            name="quantity"
                            value={stockForm.quantity}
                            onChange={handleStockChange}
                            required
                          />
                        </div>
                        <div className="form-group">
                          <label>Price / Share</label>
                          <input
                            type="number"
                            step="any"
                            name="price_per_share"
                            value={stockForm.price_per_share}
                            onChange={handleStockChange}
                            required
                          />
                        </div>
                      </div>
                      <div className="form-group">
                        <label>Fees</label>
                        <input
                          type="number"
                          step="any"
                          name="fees"
                          value={stockForm.fees}
                          onChange={handleStockChange}
                          required
                        />
                      </div>
                      {['BUY','SELL'].includes(stockForm.type) ? <>
                        <div className="form-group">
                          <label htmlFor="stock-execution-session">Execution session</label>
                          <select id="stock-execution-session" aria-label="Stock execution session" name="stock_session" value={stockForm.stock_session || 'REGULAR'} onChange={handleStockChange}>
                            <option value="REGULAR">Regular session</option><option value="EXTENDED">Extended session</option><option value="UNKNOWN">Unknown session</option>
                          </select>
                        </div>
                        <StockPriceCheck check={stockPriceCheck} />
                        {stockPriceCheck?.status === 'unavailable' && (stockSelection?.asset_id || stockForm.stock_asset_id) ? <button type="button"
                          disabled={stockFetch?.key === stockPriceKey && (stockFetch.busy || stockFetch.retryUntil > clockMs)}
                          onClick={fetchStockReference}>Fetch missing price reference</button> : null}
                        {stockFetch?.key === stockPriceKey ? <p role="status">{stockFetch.message}{stockFetch.retryUntil > clockMs ? ` · Retry in ${Math.ceil((stockFetch.retryUntil-clockMs)/1000)} seconds.` : ''}</p> : null}
                      </> : null}
                      {stockForm.type === 'SELL' ? (
                        <div className="modal-sell-settlement">
                          {stockSellPreview?.calculated != null ? (
                            <p className="modal-sell-settlement__preview">
                              Calculated proceeds: {stockSellPreview.calculated.toFixed(2)}{' '}
                              {stockSellPreview.currency}
                            </p>
                          ) : null}
                          <div className="form-group">
                            <label>Actual cash received</label>
                            <input
                              type="number"
                              step="any"
                              name="actual_cash_received"
                              value={stockForm.actual_cash_received}
                              onChange={handleStockChange}
                            />
                            <p className="modal-form__hint">
                              Leave empty to use calculated proceeds. A higher amount records
                              released withheld tax.
                            </p>
                          </div>
                          {stockSellPreview?.withheld != null &&
                          stockSellPreview.withheld > 0 ? (
                            <p className="modal-sell-settlement__withheld">
                              Tax withheld / broker adjustment:{' '}
                              {stockSellPreview.withheld.toFixed(2)} {stockSellPreview.currency}
                            </p>
                          ) : null}
                          {stockSellPreview?.released != null &&
                          stockSellPreview.released > 0 ? (
                            <p className="modal-sell-settlement__withheld">
                              Withheld tax released: {stockSellPreview.released.toFixed(2)}{' '}
                              {stockSellPreview.currency}
                            </p>
                          ) : null}
                          <div className="form-group">
                            <label>Settlement note / tax note</label>
                            <input
                              type="text"
                              name="settlement_note"
                              value={stockForm.settlement_note}
                              onChange={handleStockChange}
                            />
                          </div>
                        </div>
                      ) : null}
                    </>
                  )}

                  {stockForm.type === 'STOCK_SPLIT' && (
                    <div className="form-row">
                      <div className="form-group">
                        <label>split_from</label>
                        <input
                          type="number"
                          step="any"
                          name="split_from"
                          value={stockForm.split_from}
                          onChange={handleStockChange}
                          required
                        />
                      </div>
                      <div className="form-group">
                        <label>split_to</label>
                        <input
                          type="number"
                          step="any"
                          name="split_to"
                          value={stockForm.split_to}
                          onChange={handleStockChange}
                          required
                        />
                      </div>
                    </div>
                  )}
                </>
              )}

              {futureImpact && !isCash ? (
                <CashFutureImpactDisplay
                  impact={futureImpact}
                  intro={TRANSACTION_FUTURE_IMPACT_INTRO}
                  helperText={TRANSACTION_FUTURE_IMPACT_HELPER}
                />
              ) : null}

              {shortfall && !isCash ? (
                <>
                  <CashShortfallDisplay
                    shortfall={shortfall}
                    variant={isAssetBuy ? 'purchase' : undefined}
                  />
                  {showPurchaseShortfallAction ? (
                    <PurchaseShortfallAction
                      shortfall={shortfall}
                      sourceOfFunds={shortfallDeposit.source_of_funds}
                      note={shortfallDeposit.note}
                      onSourceOfFundsChange={(value) =>
                        setShortfallDeposit((prev) => ({ ...prev, source_of_funds: value }))
                      }
                      onNoteChange={(value) =>
                        setShortfallDeposit((prev) => ({ ...prev, note: value }))
                      }
                      onConfirm={handleAddMissingCashAndContinue}
                      loading={addAndContinueLoading}
                      disabled={busy || navBlocked}
                    />
                  ) : null}
                  <p className="modal-form__hint">
                    <Link to="/cash">Open Cash page</Link>
                  </p>
                </>
              ) : null}
            </>
          )}

          <div className="modal-actions">
            <Button type="button" variant="secondary" onClick={onClose} disabled={busy}>
              Cancel
            </Button>
            {canSavePendingRedemption ? (
              <Button type="button" variant="secondary" disabled={busy} onClick={handleSaveRedemption}>
                Record executed redemption
              </Button>
            ) : null}
            {canSavePendingPurchase ? (
              <Button
                type="button"
                variant="secondary"
                disabled={busy}
                onClick={handleSavePending}
              >
                Save pending purchase
              </Button>
            ) : null}
            <Button type="submit" variant="primary" disabled={busy || navBlocked}>
              {submitLabel}
            </Button>
          </div>
        </form>
      </div>
    </div>
  );
}
