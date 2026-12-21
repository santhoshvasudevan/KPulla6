async (page) => {
  const spec = SPEC_PLACEHOLDER;
  const origin = spec.origin;
  const backendOrigin = spec.backendOrigin;
  const timeoutMs = spec.timeoutMs || 20000;
  const pollMs = spec.pollMs || 25;
  const output = {
    route: spec.route,
    mode: spec.mode,
    repeat: spec.repeat,
    requests: [],
    readiness: {},
    error: null,
    lastDefaultReadyMs: null,
    clock: "inert-page performance.now",
    pollMs,
    context: null,
    early: null,
  };

  const tracked = new Map();
  let clockPage = null;
  let t0 = null;

  async function ensureClockPage() {
    if (clockPage && !clockPage.isClosed()) return clockPage;
    const context = page.context();
    clockPage = context.pages().find((candidate) => {
      if (candidate === page || candidate.isClosed()) return false;
      return candidate.url() === "about:blank" || candidate.url().startsWith("data:text/html");
    });
    if (!clockPage) {
      for (const candidate of context.pages()) {
        if (candidate === page || candidate.isClosed()) continue;
        try {
          if ((await candidate.title()) === "kpulla6-176-clock") {
            clockPage = candidate;
            return clockPage;
          }
        } catch (_err) {
          // Ignore pages that cannot report a title yet.
        }
      }
    }
    if (!clockPage) {
      clockPage = await context.newPage();
      await clockPage.setContent(
        "<!doctype html><title>kpulla6-176-clock</title><body>inert monotonic clock</body>"
      );
    }
    return clockPage;
  }

  async function nowMs() {
    const clock = await ensureClockPage();
    const now = await clock.evaluate(() => performance.now());
    return now - t0;
  }

  function allowedUrl(urlString) {
    if (
      urlString === "about:blank" ||
      urlString.startsWith("data:") ||
      urlString.startsWith("blob:")
    ) {
      return true;
    }
    try {
      const url = new URL(urlString);
      return url.origin === origin || url.origin === backendOrigin;
    } catch (_err) {
      return false;
    }
  }

  function classify(urlString) {
    const url = new URL(urlString);
    if (!url.pathname.startsWith("/api/v1/")) return null;
    const path = url.pathname.replace(/^\/api\/v1\//, "").replace(/\/$/, "");
    const query = url.searchParams;
    if (path === "fixed-deposit-pending-payouts" && query.get("discrepancy_status") === "open") {
      return "fixed-deposit-pending-payouts:discrepancies";
    }
    if (/^portfolio\/assets\/[^/]+$/.test(path)) return "portfolio/assets/:asset";
    if (/^analytics\/assets\/[^/]+\/performance-metrics$/.test(path)) {
      return "analytics/assets/:asset/performance-metrics";
    }
    if (/^fixed-deposits\/[^/]+\/detail$/.test(path)) return "fixed-deposits/:id/detail";
    return path;
  }

  function scopedOk(row, { requireScope = false, requireCurrency = false } = {}) {
    if (row.scope != null && row.scope !== "all") return false;
    if (row.currency != null && row.currency !== "EUR") return false;
    if (requireScope && row.scope !== "all") return false;
    if (requireCurrency && row.currency !== "EUR") return false;
    return true;
  }

  function successful(api, pred) {
    return output.requests.some(
      (row) =>
        row.api === api &&
        !row.failed &&
        row.status >= 200 &&
        row.status < 300 &&
        (!pred || pred(row))
    );
  }

  function requiredReads() {
    const reads = {};
    if (spec.route === "transactions") {
      reads.transactions = successful("transactions", (row) =>
        scopedOk(row, { requireScope: true, requireCurrency: true })
      );
      reads.filterOptions = successful("transactions/filter-options", (row) =>
        scopedOk(row, { requireScope: true })
      );
      reads.review = successful("transactions/review", (row) => scopedOk(row, { requireScope: true }));
      reads.coverage = successful("portfolio/reconciliation-report", (row) =>
        scopedOk(row, { requireScope: true, requireCurrency: true })
      );
    } else if (spec.route === "cash") {
      reads.overview = successful("cash/overview", (row) =>
        scopedOk(row, { requireScope: true, requireCurrency: true })
      );
      reads.ledger = successful("cash/ledger", (row) => scopedOk(row, { requireScope: true }));
    } else if (spec.route === "fixed-deposits") {
      reads.list = successful("fixed-deposits", (row) => scopedOk(row, { requireScope: true }));
      reads.pending = successful("fixed-deposit-pending-payouts", (row) =>
        scopedOk(row, { requireScope: true })
      );
      reads.discrepancies = successful("fixed-deposit-pending-payouts:discrepancies", (row) =>
        scopedOk(row, { requireScope: true })
      );
      reads.interest = successful("reports/fixed-deposit-interest", (row) =>
        scopedOk(row, { requireScope: true, requireCurrency: true })
      );
    } else if (spec.route === "settings") {
      reads.settings = successful("settings");
      reads.portfolios = successful("portfolios");
      reads.banks = successful("bank-accounts");
    } else if (spec.route === "asset-detail") {
      reads.detail = successful("portfolio/assets/:asset", (row) =>
        scopedOk(row, { requireScope: true, requireCurrency: true }) &&
        row.asset === spec.assetSymbol
      );
      reads.metric = successful("analytics/assets/:asset/performance-metrics", (row) =>
        scopedOk(row, { requireScope: true, requireCurrency: true }) &&
        row.asset === spec.assetSymbol &&
        (!row.range || row.range === "1Y")
      );
    } else if (spec.route === "fd-detail") {
      reads.detail = successful(
        "fixed-deposits/:id/detail",
        (row) => String(row.fdId) === String(spec.fdId)
      );
    }
    reads.ok = Object.values(reads).every(Boolean);
    return reads;
  }

  async function onRequest(request) {
    if (t0 == null) return;
    const api = classify(request.url());
    if (!api) return;
    const url = new URL(request.url());
    const row = {
      api,
      method: request.method(),
      startMs: await nowMs(),
      scope: url.searchParams.get("portfolio_scope") || undefined,
      currency: url.searchParams.get("display_currency") || undefined,
      range: url.searchParams.get("range") || undefined,
      asset: url.pathname.includes("/assets/")
        ? decodeURIComponent(url.pathname.split("/assets/")[1].split("/")[0])
        : undefined,
      fdId: (url.pathname.match(/\/fixed-deposits\/([^/]+)\/detail\/?$/) || [])[1],
    };
    tracked.set(request, row);
    output.requests.push(row);
  }
  const onResponse = (response) => {
    const row = tracked.get(response.request());
    if (row) row.status = response.status();
  };
  const onFinished = async (request) => {
    const row = tracked.get(request);
    if (row) row.endMs = await nowMs();
  };
  const onFailed = async (request) => {
    const row = tracked.get(request);
    if (row) {
      row.failed = true;
      row.endMs = await nowMs();
    }
  };

  await page.route("**/*", async (route) => {
    const url = route.request().url();
    if (!allowedUrl(url)) return route.abort();
    if (spec.failApi && url.includes(spec.failApi)) {
      return route.fulfill({
        status: 500,
        contentType: "application/json",
        body: JSON.stringify({ detail: "injected readiness failure" }),
      });
    }
    if (spec.delayApi && url.includes(spec.delayApi) && spec.delayMs) {
      await new Promise((resolve) => setTimeout(resolve, spec.delayMs));
    }
    return route.continue();
  });

  async function nativeClick(selector) {
    const handle = await page.$(selector);
    if (!handle) throw new Error(`missing click target ${selector}`);
    await handle.evaluate((el) => el.click());
  }

  async function waitForSelector(selector, ms) {
    await page.waitForSelector(selector, { timeout: ms });
  }

  async function settleSource() {
    if (spec.mode !== "warm") return;
    if (spec.route === "asset-detail") {
      await page.goto(`${origin}/assets`, { waitUntil: "domcontentloaded", timeout: 20000 });
      await waitForSelector(".assets-table__row-clickable", 20000);
      await page.waitForFunction(
        (symbol) =>
          [...document.querySelectorAll(".assets-table__row-clickable")].some((row) =>
            (row.textContent || "").includes(symbol)
          ),
        spec.assetSymbol,
        { timeout: 20000 }
      );
      return;
    }
    if (spec.route === "fd-detail") {
      await page.goto(`${origin}/fixed-deposits`, { waitUntil: "domcontentloaded", timeout: 20000 });
      await waitForSelector(
        `tr.fd-table__data-row--clickable[aria-label="View fixed deposit ${spec.fdInstitution} ${spec.fdAccount}"]`,
        20000
      );
      return;
    }
    const source = spec.warmSource || "/settings";
    await page.goto(`${origin}${source}`, { waitUntil: "domcontentloaded", timeout: 20000 });
    await waitForSelector('nav[aria-label="Main navigation"]', 20000);
    await page.waitForFunction(
      () => {
        const currency = document.querySelector("#sidebar-display-currency:not([disabled])");
        return Boolean(currency && currency.value);
      },
      { timeout: 20000 }
    );
    if (source === "/settings") {
      await waitForSelector("#settings-display #tax-rate", 20000);
    } else if (source === "/cash") {
      await waitForSelector(".cash-page__overview .ui-metric-card__value", 20000);
    } else if (source === "/transactions") {
      await waitForSelector(".transactions-page__ledger table.transactions-table tbody tr", 20000);
    } else if (source === "/fixed-deposits") {
      await waitForSelector("#fd-deposits table.fd-table tbody tr", 20000);
    } else if (source === "/dashboard") {
      await waitForSelector("#sidebar-portfolio-view:not([disabled])", 20000);
    }
  }

  function evaluateReadiness(reads) {
    return page.evaluate((input) => {
      const text = (selector) => (document.querySelector(selector)?.textContent || "").trim();
      const has = (selector) => Boolean(document.querySelector(selector));
      const count = (selector) => document.querySelectorAll(selector).length;
      const nonemptyValues = (selector) =>
        [...document.querySelectorAll(selector)].filter((el) => {
          const value = (el.textContent || "").trim();
          return value && value !== "—" && value !== "-";
        }).length;
      const loadingText = [
        "Loading transactions…",
        "Loading transaction review…",
        "Loading cash…",
        "Loading broker cash…",
        "Loading bank cash…",
        "Loading ledger…",
        "Loading fixed deposits…",
        "Loading interest report…",
        "Loading settings…",
        "Loading bank accounts…",
        "Loading asset details…",
        "Loading display settings…",
        "Loading Metric Sheet…",
        "Loading fixed deposit detail…",
      ];
      const bodyText = document.body ? document.body.innerText : "";
      const loading = loadingText.some((label) => bodyText.includes(label));
      const errors = [...document.querySelectorAll("main .ui-error-state, .ui-error-state")].filter(
        (el) => el.getClientRects().length
      ).length;
      const reviewError = bodyText.includes("Transaction review could not be loaded.");
      const path = location.pathname;
      const scope = document.querySelector("#sidebar-portfolio-view")?.value || "";
      const currency = document.querySelector("#sidebar-display-currency:not([disabled])")?.value || "";
      const sections = {};

      if (input.route === "transactions") {
        sections.header =
          path === "/transactions" &&
          text(".transactions-page .ui-page-header__title") === "Transactions" &&
          /\d+\s+records/.test(text(".transactions-page .ui-page-header__subtitle"));
        sections.cashAware = has(".transactions-page__cash-aware .cash-aware-status__message, .transactions-page__cash-aware");
        sections.filters =
          has(".transactions-page__filters") &&
          [...document.querySelectorAll("#txn-filter-portfolio option")].some((opt) =>
            (opt.textContent || "").includes("Default Portfolio")
          ) &&
          Boolean(input.reads.filterOptions);
        sections.ledger =
          count(".transactions-page__ledger table.transactions-table tbody tr") > 0 &&
          Boolean(input.reads.transactions);
        const review = document.querySelector("#transaction-review");
        const reviewStatus = review ? review.querySelector('[role="status"]') : null;
        const reviewCopy = reviewStatus ? (reviewStatus.textContent || "").trim() : "";
        sections.review =
          path === "/transactions" &&
          Boolean(review) &&
          Boolean(input.reads.review) &&
          reviewCopy !== "Loading transaction review…" &&
          reviewCopy !== "Transaction review could not be loaded." &&
          (reviewCopy === "No transactions require review." ||
            /transactions? requires? review/.test(reviewCopy));
        const coverage = document.querySelector("#contribution-coverage-review");
        const statusStrong = coverage
          ? (coverage.querySelector(".dashboard-reconciliation-panel__header strong")?.textContent || "").trim()
          : "";
        const revision = coverage
          ? (coverage.querySelector(".dashboard-reconciliation-panel__revision code")?.textContent || "").trim()
          : "";
        const coverageScope = coverage ? coverage.getAttribute("data-scope-key") || "" : "";
        sections.coverage =
          path === "/transactions" &&
          Boolean(coverage) &&
          Boolean(input.reads.coverage) &&
          coverageScope.includes('"portfolio_scope":"all"') &&
          coverageScope.includes('"display_currency":"EUR"') &&
          statusStrong &&
          statusStrong !== "Unknown" &&
          Boolean(revision);
      } else if (input.route === "cash") {
        sections.overview =
          nonemptyValues('.cash-page__overview[aria-label="Cash holdings overview"] .ui-metric-card__value') >= 3 &&
          Boolean(input.reads.overview);
        sections.cashAware = has(".cash-page__cash-aware");
        sections.broker = count(".cash-page__broker-cash table.cash-balances-table tbody tr") > 0;
        sections.bank = count(".cash-page__bank-cash table.cash-bank-table tbody tr") > 0;
        sections.ledger =
          count(".cash-page__ledger table.cash-ledger-table tbody tr") > 0 && Boolean(input.reads.ledger);
      } else if (input.route === "fixed-deposits") {
        sections.overview =
          nonemptyValues("#fd-overview .ui-metric-card__value") >= 4 && Boolean(input.reads.list);
        sections.holdings = [...document.querySelectorAll("#fd-deposits table.fd-table tbody tr.fd-table__data-row--clickable")].some(
          (row) => (row.textContent || "").includes(input.fdAccount)
        );
        sections.pendingEmpty =
          path === "/fixed-deposits" &&
          !loading &&
          sections.holdings &&
          Boolean(input.reads.pending) &&
          !has('[data-testid="fd-pending-payouts"]');
        sections.discrepanciesEmpty =
          path === "/fixed-deposits" &&
          !loading &&
          sections.holdings &&
          Boolean(input.reads.discrepancies) &&
          !has('[data-testid="fd-payout-discrepancies"]');
        sections.interest =
          has("#fd-interest-report .fd-interest-report__kpis") &&
          count("#fd-interest-report .fd-interest-report__table tbody tr") > 0 &&
          Boolean(input.reads.interest);
      } else if (input.route === "settings") {
        const tax = document.querySelector("#tax-rate");
        const display = document.querySelector("#display-currency");
        const dash = document.querySelector("#dashboard-default-portfolio");
        sections.display = Boolean(tax && tax.value && display && display.value === "EUR" && input.reads.settings);
        sections.dashboardDefault = Boolean(dash && !dash.disabled && dash.value === "all");
        sections.portfolios =
          count("#settings-portfolios table.portfolio-management__table tbody tr") > 0 &&
          Boolean(input.reads.portfolios);
        sections.banks =
          !bodyText.includes("Loading bank accounts…") &&
          count("#settings-bank-accounts table.bank-account-table tbody tr") > 0 &&
          Boolean(input.reads.banks);
        sections.sync = has("#settings-data-sync .settings-sync-note");
      } else if (input.route === "asset-detail") {
        const title = text("#asset-overview .ui-page-header__title");
        const subtitle = text("#asset-overview .ui-page-header__subtitle");
        sections.overview =
          path === `/assets/${input.assetSymbol}` &&
          title === input.assetSymbol &&
          subtitle.includes("All Portfolios") &&
          subtitle.includes("EUR") &&
          nonemptyValues(".asset-detail-kpi-grid .ui-metric-card__value") >= 4 &&
          Boolean(input.reads.detail);
        const metricCards = [...document.querySelectorAll("#asset-metrics .metric-sheet__cards .ui-metric-card__value")];
        const metricValues = metricCards.map((el) => (el.textContent || "").trim());
        sections.metric =
          Boolean(input.reads.metric) &&
          !bodyText.includes("Loading Metric Sheet…") &&
          metricCards.length >= 3 &&
          metricValues.some((value) => value && value !== "—" && value !== "-");
        sections.details = count("#asset-details .asset-detail__dl") >= 2;
        sections.transactions = count("#asset-transactions table.asset-detail-table tbody tr") > 0;
      } else if (input.route === "fd-detail") {
        const subtitle = text("#fd-detail-overview .ui-page-header__subtitle");
        sections.overview =
          path === `/fixed-deposits/${input.fdId}` &&
          subtitle.includes(input.fdAccount) &&
          nonemptyValues(".fd-detail-kpi-grid .ui-metric-card__value") >= 6 &&
          Boolean(input.reads.detail);
        const detailRows = [...document.querySelectorAll(".fd-detail-card .fd-detail__row")];
        sections.details = detailRows.some((row) => {
          const label = (row.querySelector(".fd-detail__row-label")?.textContent || "").trim();
          const value = (row.querySelector(".fd-detail__row-value")?.textContent || "").trim();
          return label === "Deposit account" && value.includes(input.fdAccount);
        });
        sections.schedule = count("#fd-detail-schedule table tbody tr") > 0;
        sections.calculation = has("#fd-detail-calculation .fd-detail__details-grid");
        sections.payoutEmpty =
          path === `/fixed-deposits/${input.fdId}` &&
          sections.overview &&
          sections.details &&
          Boolean(input.reads.detail) &&
          !has("#fd-detail-final-payout");
      }

      const landed =
        (input.route === "asset-detail" && path === `/assets/${input.assetSymbol}`) ||
        (input.route === "fd-detail" && path === `/fixed-deposits/${input.fdId}`) ||
        (input.route === "transactions" && path === "/transactions") ||
        (input.route === "cash" && path === "/cash") ||
        (input.route === "fixed-deposits" && path === "/fixed-deposits") ||
        (input.route === "settings" && path === "/settings");

      return {
        landed,
        login: path === "/login",
        loading,
        errors: errors + (reviewError ? 1 : 0),
        scope,
        currency,
        scrollY: window.scrollY,
        viewport: [window.innerWidth, window.innerHeight],
        sections,
        reads: input.reads,
        ready:
          landed &&
          !loading &&
          errors === 0 &&
          !reviewError &&
          scope === "all" &&
          currency === "EUR" &&
          window.scrollY === 0 &&
          Boolean(input.reads.ok) &&
          Object.keys(sections).length > 0 &&
          Object.values(sections).every(Boolean),
      };
    }, { ...spec, reads });
  }

  try {
    await ensureClockPage();
    await settleSource();
    page.on("request", onRequest);
    page.on("response", onResponse);
    page.on("requestfinished", onFinished);
    page.on("requestfailed", onFailed);
    t0 = await (await ensureClockPage()).evaluate(() => performance.now());
    const clockProbeStart = await nowMs();
    output.clockOverheadMs = (await nowMs()) - clockProbeStart;

    if (spec.mode === "fresh") {
      await page.goto(`${origin}${spec.path}`, { waitUntil: "commit", timeout: timeoutMs });
    } else if (spec.route === "asset-detail") {
      const clicked = await page.evaluate((symbol) => {
        const row = [...document.querySelectorAll(".assets-table__row-clickable")].find((el) =>
          (el.textContent || "").includes(symbol)
        );
        if (!row) return false;
        row.click();
        return true;
      }, spec.assetSymbol);
      if (!clicked) throw new Error("missing asset detail row");
    } else if (spec.route === "fd-detail") {
      await nativeClick(
        `tr.fd-table__data-row--clickable[aria-label="View fixed deposit ${spec.fdInstitution} ${spec.fdAccount}"]`
      );
    } else {
      await nativeClick(`nav[aria-label="Main navigation"] a[href="${spec.path}"]`);
    }

    while ((await nowMs()) < timeoutMs) {
      const reads = requiredReads();
      const snap = await evaluateReadiness(reads);
      output.context = {
        scope: snap.scope === "all" ? "all" : "other",
        currency: /^[A-Z]{3}$/.test(snap.currency) ? snap.currency : undefined,
        viewport: snap.viewport,
        scrollY: snap.scrollY,
        pathOk: snap.landed,
      };
      if (spec.probeAtMs && output.early == null && (await nowMs()) >= spec.probeAtMs) {
        output.early = {
          atMs: await nowMs(),
          ready: snap.ready,
          sections: snap.sections,
          reads,
        };
      }
      if (snap.login) {
        output.error = "login_required";
        break;
      }
      if (snap.errors) {
        output.error = "default_read_failed";
        output.sections = snap.sections;
        output.reads = reads;
        break;
      }
      if (snap.scrollY !== 0) {
        output.error = "scroll_not_zero";
        break;
      }
      const elapsed = await nowMs();
      for (const [key, ok] of Object.entries(snap.sections || {})) {
        if (ok && !output.readiness[key]) {
          output.readiness[key] = { state: "ready", ms: elapsed };
        }
      }
      if (snap.ready) {
        output.lastDefaultReadyMs = elapsed;
        output.sections = snap.sections;
        output.reads = reads;
        break;
      }
      await page.waitForTimeout(pollMs);
    }
    if (output.lastDefaultReadyMs == null && !output.error) {
      output.error = "readiness_timeout";
      const reads = requiredReads();
      output.sections = (await evaluateReadiness(reads)).sections;
      output.reads = reads;
    }
    const failed = output.requests.filter(
      (row) => row.failed || (row.status != null && (row.status < 200 || row.status >= 300))
    );
    if (!output.error && failed.length) {
      output.error = "required_get_failed";
      output.failedRequests = failed.map((row) => ({ api: row.api, status: row.status || null }));
    }
    const invalidScoped = output.requests.filter(
      (row) =>
        (row.scope != null && row.scope !== "all") || (row.currency != null && row.currency !== "EUR")
    );
    if (!output.error && invalidScoped.length) {
      output.error = "scoped_query_mismatch";
      output.invalidScoped = invalidScoped.map((row) => ({
        api: row.api,
        scope: row.scope || null,
        currency: row.currency || null,
      }));
    }
  } catch (err) {
    output.error = err && err.name ? err.name : "run_failed";
    output.errorMessage = String(err && err.message ? err.message : err).slice(0, 240);
  } finally {
    page.off("request", onRequest);
    page.off("response", onResponse);
    page.off("requestfinished", onFinished);
    page.off("requestfailed", onFailed);
    await page.unroute("**/*");
  }
  return output;
}
