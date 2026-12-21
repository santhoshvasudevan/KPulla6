import { createContext, useContext, useEffect, useMemo, useState, useCallback, useRef } from 'react';
import { fetchPortfolios, getSettings, updateSettings, invalidateDashboardSummaryCache } from './api';
import { displayCurrencyForPortfolio } from './utils/displayCurrency';

export { DISPLAY_CURRENCY_CHOICES } from './utils/displayCurrency';

const PortfolioContext = createContext(null);

function preferenceFromSettings(settings) {
  const scope = settings?.dashboard_default_scope === 'portfolio' ? 'portfolio' : 'all';
  const portfolioId =
    scope === 'portfolio' && settings?.dashboard_default_portfolio_id != null
      ? Number(settings.dashboard_default_portfolio_id)
      : null;
  if (scope === 'portfolio' && Number.isFinite(portfolioId)) {
    return { scope: 'portfolio', id: portfolioId };
  }
  return { scope: 'all', id: null };
}

export function PortfolioProvider({
  children,
  initialPortfolios = null,
  initialSelection = null,
  initialDisplayCurrency = 'EUR',
  disableFetch = false,
}) {
  const [portfolios, setPortfolios] = useState(Array.isArray(initialPortfolios) ? initialPortfolios : []);
  const [portfoliosError, setPortfoliosError] = useState('');
  const [portfoliosLoaded, setPortfoliosLoaded] = useState(
    disableFetch || Array.isArray(initialPortfolios)
  );

  // Default selection = All Portfolios (virtual)
  const [selectedPortfolioMode, setSelectedPortfolioMode] = useState(initialSelection?.mode || 'all'); // 'all' | 'portfolio'
  const [selectedPortfolioId, setSelectedPortfolioId] = useState(initialSelection?.id ?? null);
  const [selectedPortfolioName, setSelectedPortfolioName] = useState(initialSelection?.name || 'All Portfolios');

  const [settingsLoaded, setSettingsLoaded] = useState(disableFetch);
  const [settingsError, setSettingsError] = useState('');
  const [selectedDisplayCurrency, setSelectedDisplayCurrency] = useState(
    disableFetch ? String(initialDisplayCurrency || 'EUR').toUpperCase() : null
  );
  const [dashboardScopeReady, setDashboardScopeReady] = useState(disableFetch);
  const [dashboardScopeError, setDashboardScopeError] = useState('');
  const dashboardPreferenceRef = useRef({ scope: 'all', id: null });
  const [dashboardDefaultScope, setDashboardDefaultScope] = useState('all');
  const [dashboardDefaultPortfolioId, setDashboardDefaultPortfolioId] = useState(null);
  const dashboardDefaultAppliedRef = useRef(disableFetch);
  const settingsSaveGenerationRef = useRef(0);

  useEffect(() => {
    if (disableFetch) return;
    let cancelled = false;
    fetchPortfolios()
      .then((rows) => {
        if (cancelled) return;
        setPortfolios(Array.isArray(rows) ? rows : []);
        setPortfoliosError('');
        setPortfoliosLoaded(true);
      })
      .catch((e) => {
        if (cancelled) return;
        setPortfolios([]);
        setPortfoliosError(e?.message || 'Failed to load portfolios');
        setPortfoliosLoaded(true);
      });
    return () => {
      cancelled = true;
    };
  }, [disableFetch]);

  useEffect(() => {
    if (disableFetch) return;
    let cancelled = false;
    const saveGenerationAtStart = settingsSaveGenerationRef.current;
    getSettings()
      .then((s) => {
        if (cancelled) return;
        if (settingsSaveGenerationRef.current !== saveGenerationAtStart) return;
        const c = String(s?.display_currency || 'EUR').toUpperCase();
        const preference = preferenceFromSettings(s);
        dashboardPreferenceRef.current = preference;
        setDashboardDefaultScope(preference.scope);
        setDashboardDefaultPortfolioId(preference.id);
        setSelectedDisplayCurrency(c || 'EUR');
        setSettingsError('');
        setSettingsLoaded(true);
      })
      .catch((e) => {
        if (cancelled) return;
        if (settingsSaveGenerationRef.current !== saveGenerationAtStart) return;
        setSettingsError(e?.message || 'Failed to load settings');
        setSelectedDisplayCurrency('EUR');
        setSettingsLoaded(true);
      });
    return () => {
      cancelled = true;
    };
  }, [disableFetch]);

  const setDisplayCurrency = useCallback(async (nextCurrency) => {
    const c = String(nextCurrency || 'EUR').toUpperCase();
    await updateSettings({ display_currency: c });
    invalidateDashboardSummaryCache();
    setSelectedDisplayCurrency(c);
  }, []);

  const applySavedSettings = useCallback((saved) => {
    if (!saved) return;
    settingsSaveGenerationRef.current += 1;
    const nextPreference = preferenceFromSettings(saved);
    const previous = dashboardPreferenceRef.current;
    const preferenceChanged =
      previous.scope !== nextPreference.scope || previous.id !== nextPreference.id;
    dashboardPreferenceRef.current = nextPreference;
    setDashboardDefaultScope(nextPreference.scope);
    setDashboardDefaultPortfolioId(nextPreference.id);
    if (saved.display_currency) {
      setSelectedDisplayCurrency(String(saved.display_currency).toUpperCase());
    }
    setSettingsError('');
    setSettingsLoaded(true);
    setDashboardScopeError('');
    invalidateDashboardSummaryCache();
    if (preferenceChanged) {
      dashboardDefaultAppliedRef.current = false;
      setDashboardScopeReady(false);
    }
  }, []);

  const reloadPortfolios = useCallback(async () => {
    try {
      const rows = await fetchPortfolios();
      const list = Array.isArray(rows) ? rows : [];
      setPortfolios(list);
      setPortfoliosError('');
      setPortfoliosLoaded(true);

      if (selectedPortfolioMode === 'portfolio' && selectedPortfolioId != null) {
        const match = list.find((p) => p.id === selectedPortfolioId && p.is_active);
        if (match) {
          setSelectedPortfolioName(match.name);
        } else {
          setSelectedPortfolioMode('all');
          setSelectedPortfolioId(null);
          setSelectedPortfolioName('All Portfolios');
        }
      }
      return list;
    } catch (e) {
      setPortfolios([]);
      setPortfoliosError(e?.message || 'Failed to load portfolios');
      setPortfoliosLoaded(true);
      throw e;
    }
  }, [selectedPortfolioMode, selectedPortfolioId]);

  const selectPortfolio = useCallback(
    async (id, name, options = {}) => {
      setSelectedPortfolioMode('portfolio');
      setSelectedPortfolioId(id);
      setSelectedPortfolioName(name || '');
      const portfolio =
        options.portfolio || portfolios.find((p) => p.id === id) || null;
      const nextCurrency = displayCurrencyForPortfolio(portfolio);
      if (
        nextCurrency &&
        settingsLoaded &&
        nextCurrency !== selectedDisplayCurrency
      ) {
        await setDisplayCurrency(nextCurrency);
      }
    },
    [portfolios, settingsLoaded, selectedDisplayCurrency, setDisplayCurrency]
  );

  const selectAllPortfolios = useCallback(() => {
    setSelectedPortfolioMode('all');
    setSelectedPortfolioId(null);
    setSelectedPortfolioName('All Portfolios');
  }, []);

  const applyPortfolioViewSelection = useCallback(
    async (selection) => {
      if (selection.mode === 'all') {
        selectAllPortfolios();
        return;
      }
      await selectPortfolio(selection.id, selection.name, {
        portfolio: selection.portfolio,
      });
    },
    [selectAllPortfolios, selectPortfolio]
  );

  const ensureDashboardDefaultApplied = useCallback(() => {
    if (dashboardDefaultAppliedRef.current) {
      setDashboardScopeReady(true);
      return;
    }
    if (settingsError) return;
    if (!settingsLoaded || !portfoliosLoaded) return;

    const preference = dashboardPreferenceRef.current;
    let nextMode = 'all';
    let nextId = null;
    let nextName = 'All Portfolios';
    if (preference.scope === 'portfolio' && preference.id != null) {
      if (portfoliosError) {
        setDashboardScopeError(portfoliosError);
        setDashboardScopeReady(false);
        return;
      }
      const match = (portfolios || []).find(
        (p) => p && Number(p.id) === Number(preference.id) && p.is_active
      );
      if (match) {
        nextMode = 'portfolio';
        nextId = match.id;
        nextName = match.name;
      }
    }

    setSelectedPortfolioMode(nextMode);
    setSelectedPortfolioId(nextId);
    setSelectedPortfolioName(nextName);
    setDashboardScopeError('');
    dashboardDefaultAppliedRef.current = true;
    setDashboardScopeReady(true);
  }, [
    settingsError,
    settingsLoaded,
    portfoliosLoaded,
    portfoliosError,
    portfolios,
  ]);

  const selectorOptions = useMemo(() => {
    const real = (portfolios || []).filter((p) => p && p.is_active);
    return [
      { mode: 'all', id: null, name: 'All Portfolios' },
      ...real.map((p) => ({ mode: 'portfolio', id: p.id, name: p.name })),
    ];
  }, [portfolios]);

  const apiQuery = useMemo(() => {
    if (!settingsLoaded || !selectedDisplayCurrency) return null;
    if (selectedPortfolioMode === 'portfolio' && selectedPortfolioId != null) {
      return { portfolio_id: selectedPortfolioId, display_currency: selectedDisplayCurrency };
    }
    return { portfolio_scope: 'all', display_currency: selectedDisplayCurrency };
  }, [settingsLoaded, selectedPortfolioMode, selectedPortfolioId, selectedDisplayCurrency]);

  const value = useMemo(
    () => ({
      portfolios,
      portfoliosError,
      portfoliosLoaded,
      selectorOptions,
      selectedPortfolioMode,
      selectedPortfolioId,
      selectedPortfolioName,
      selectedDisplayCurrency,
      settingsLoaded,
      settingsError,
      dashboardScopeReady,
      dashboardScopeError,
      dashboardDefaultScope,
      dashboardDefaultPortfolioId,
      setDisplayCurrency,
      applySavedSettings,
      reloadPortfolios,
      selectPortfolio,
      selectAllPortfolios,
      applyPortfolioViewSelection,
      ensureDashboardDefaultApplied,
      setSelectedPortfolioMode,
      setSelectedPortfolioId,
      setSelectedPortfolioName,
      apiQuery,
    }),
    [
      portfolios,
      portfoliosError,
      portfoliosLoaded,
      selectorOptions,
      selectedPortfolioMode,
      selectedPortfolioId,
      selectedPortfolioName,
      selectedDisplayCurrency,
      settingsLoaded,
      settingsError,
      dashboardScopeReady,
      dashboardScopeError,
      dashboardDefaultScope,
      dashboardDefaultPortfolioId,
      setDisplayCurrency,
      applySavedSettings,
      reloadPortfolios,
      selectPortfolio,
      selectAllPortfolios,
      applyPortfolioViewSelection,
      ensureDashboardDefaultApplied,
      apiQuery,
    ]
  );

  return <PortfolioContext.Provider value={value}>{children}</PortfolioContext.Provider>;
}

export function usePortfolio() {
  const ctx = useContext(PortfolioContext);
  if (!ctx) throw new Error('usePortfolio must be used within PortfolioProvider');
  return ctx;
}
