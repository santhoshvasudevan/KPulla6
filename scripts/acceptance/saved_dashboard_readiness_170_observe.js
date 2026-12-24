async (page) => {
  const spec = SPEC_PLACEHOLDER;
  const origin = spec.origin;
  const timeoutMs = spec.timeoutMs || 20000;
  const pollMs = spec.pollMs || 25;
  const output = {
    mode: spec.mode,
    sample: spec.sample,
    scenario: spec.scenario || "unchanged",
    requests: [],
    lastSavedReadyMs: null,
    lastCurrentReadyMs: null,
    savedMilestone: spec.noSaved ? "n/a" : null,
    scrollY: null,
    freshness: null,
    error: null,
    clock: "inert-page performance.now",
    competing: [],
    reads: {},
    early: null,
    healthCoverage: false,
    healthReview: false,
    valueText: "",
    sawUpdating: false,
    documentId: null,
    documentPreserved: null,
    warmActivation: spec.mode === "warm" ? "in-app-click" : "fresh-document",
    pairVersion: null,
    groups: {},
    commitHttp: null,
    nav: null,
    clockMarks: null,
  };

  const tracked = new Map();
  let clockPage = null;
  let t0 = null;
  let pairPayload = null;

  async function ensureClockPage() {
    if (clockPage && !clockPage.isClosed()) return clockPage;
    const context = page.context();
    clockPage = context.pages().find((candidate) => {
      if (candidate === page || candidate.isClosed()) return false;
      return candidate.url() === "about:blank" || candidate.url().startsWith("data:text/html");
    });
    if (!clockPage) {
      clockPage = await context.newPage();
      await clockPage.setContent(
        "<!doctype html><title>kpulla6-170-clock</title><body>inert monotonic clock</body>"
      );
    }
    return clockPage;
  }

  async function nowMs() {
    const clock = await ensureClockPage();
    const now = await clock.evaluate(() => performance.now());
    return now - t0;
  }

  function classify(urlString) {
    try {
      const url = new URL(urlString);
      if (!url.pathname.startsWith("/api/v1/")) return null;
      return url.pathname.replace(/^\/api\/v1\//, "").replace(/\/$/, "");
    } catch (_err) {
      return null;
    }
  }

  function pairApi(api) {
    return api === "portfolio/dashboard-valuation-pair" || api === "portfolio/dashboard-valuation-pair/check";
  }

  await page.route("**/api/v1/**", async (route) => {
    const url = route.request().url();
    if (spec.failApi && url.includes(spec.failApi)) {
      await route.fulfill({
        status: 500,
        contentType: "application/json",
        body: JSON.stringify({ detail: "injected failure" }),
      });
      return;
    }
    if (spec.delayApi && url.includes(spec.delayApi) && spec.delayMs) {
      await new Promise((resolve) => setTimeout(resolve, spec.delayMs));
    }
    if (spec.dropGroup && url.includes("/portfolio/dashboard-valuation-pair")) {
      const response = await route.fetch();
      let body = {};
      try {
        body = await response.json();
      } catch (_err) {
        body = {};
      }
      if (body && typeof body === "object") {
        body[spec.dropGroup] = spec.malformedGroup
          ? { status: "saved", freshness: "current", payload: { broken: true } }
          : { status: "unavailable" };
      }
      await route.fulfill({
        status: response.status(),
        headers: response.headers(),
        contentType: "application/json",
        body: JSON.stringify(body),
      });
      return;
    }
    if (spec.stalePair && url.includes("/portfolio/dashboard-valuation-pair")) {
      const response = await route.fetch();
      let body = {};
      try {
        body = await response.json();
      } catch (_err) {
        body = {};
      }
      if (body && body.status === "saved") {
        body.freshness = "current";
        body.version = spec.staleVersion || 1;
        for (const key of [
          "metric_sheet",
          "allocation_history",
          "net_contributions",
          "reconciliation",
          "transaction_review",
        ]) {
          if (body[key] && body[key].status === "saved") {
            body[key].freshness = "current";
            body[key].version = spec.staleVersion || 1;
          }
        }
      }
      await route.fulfill({
        status: response.status(),
        headers: response.headers(),
        contentType: "application/json",
        body: JSON.stringify(body),
      });
      return;
    }
    await route.continue();
  });

  page.on("request", (request) => {
    if (t0 == null) return;
    const api = classify(request.url());
    if (!api) return;
    const parsed = new URL(request.url());
    const row = {
      api,
      method: request.method(),
      status: 0,
      failed: false,
      scope: parsed.searchParams.get("portfolio_scope"),
      currency: parsed.searchParams.get("display_currency"),
      body: null,
    };
    tracked.set(request, row);
    output.requests.push(row);
  });
  page.on("response", async (response) => {
    const row = tracked.get(response.request());
    if (!row) return;
    row.status = response.status();
    row.failed = response.status() >= 400;
    if (pairApi(row.api) && !row.failed) {
      try {
        row.body = await response.json();
        pairPayload = row.body;
      } catch (_err) {
        row.body = null;
      }
    }
  });
  page.on("requestfailed", (request) => {
    const row = tracked.get(request);
    if (row) row.failed = true;
  });

  async function stampDocument() {
    return page.evaluate(() => {
      if (!window.__kpulla170Doc) {
        window.__kpulla170Doc = `doc-${Date.now()}-${Math.random()}`;
      }
      return window.__kpulla170Doc;
    });
  }

  if (spec.prepareWarmOnly) {
    await page.goto(`${origin}${spec.warmSource || "/settings"}`, {
      waitUntil: "domcontentloaded",
    });
    await page.waitForSelector("#sidebar-display-currency:not([disabled])", { timeout: 20000 });
    const documentId = await stampDocument();
    return { prepared: true, documentId, path: new URL(page.url()).pathname };
  }

  const postCommit = Boolean(spec.commitThenNavigate || spec.commitThenClick);
  if (spec.mode === "warm") {
    if (!spec.warmPrepared) {
      await page.goto(`${origin}${spec.warmSource || "/settings"}`, {
        waitUntil: "domcontentloaded",
      });
      await page.waitForSelector("#sidebar-display-currency:not([disabled])", { timeout: 20000 });
    }
    output.documentId = await stampDocument();
  } else if (postCommit) {
    const current = page.url();
    if (!current.startsWith(origin)) {
      await page.goto(`${origin}${spec.path || "/dashboard"}`, { waitUntil: "domcontentloaded" });
      await page.waitForSelector("#sidebar-display-currency:not([disabled])", { timeout: 20000 });
    }
  } else {
    await page.goto("about:blank");
  }

  const clock = await ensureClockPage();
  if (postCommit) {
    const postStartClock = await clock.evaluate(() => performance.now());
    const postStartWall = Date.now();
    const commitHttp = await page.evaluate(async (body) => {
      const csrf = document.cookie.split("; ").find((row) => row.startsWith("csrftoken="));
      const token = csrf ? csrf.split("=")[1] : "";
      const started = Date.now();
      const startedPerf = performance.now();
      const response = await fetch("/api/v1/transactions", {
        method: "POST",
        credentials: "include",
        headers: { "Content-Type": "application/json", "X-CSRFToken": token },
        body: JSON.stringify(body),
      });
      const text = await response.text();
      return {
        started,
        finished: Date.now(),
        startedPerf,
        finishedPerf: performance.now(),
        status: response.status,
        text: text.slice(0, 300),
      };
    }, spec.commitPayload);
    const postEndClock = await clock.evaluate(() => performance.now());
    output.commitHttp = {
      ...commitHttp,
      startedClock: postStartClock,
      finishedClock: postEndClock,
      startedWall: postStartWall,
      finishedWall: Date.now(),
    };
    if (commitHttp.status !== 201) {
      output.error = "covered commit failed";
      return output;
    }
  }

  t0 = await clock.evaluate(() => performance.now());
  output.nav = {
    wall: Date.now(),
    monotonic: t0,
    clock: "inert-page performance.now",
  };
  if (postCommit && output.commitHttp && output.commitHttp.finishedClock != null) {
    output.clockMarks = {
      postStartClock: output.commitHttp.startedClock,
      postEndClock: output.commitHttp.finishedClock,
      navStartClock: t0,
      httpConfirmToNavigationMs: t0 - output.commitHttp.finishedClock,
      postStartToNavigationMs: t0 - output.commitHttp.startedClock,
    };
  }
  if (spec.mode === "warm") {
    await page.click('a[href="/dashboard"]');
    await page.waitForURL("**/dashboard", { timeout: 20000 });
    const afterId = await page.evaluate(() => window.__kpulla170Doc || null);
    output.documentPreserved = afterId === output.documentId;
    if (!output.documentPreserved) {
      output.error = "warm navigation replaced the document";
    }
  } else {
    await page.goto(`${origin}${spec.path || "/dashboard"}`, { waitUntil: "domcontentloaded" });
    output.documentId = await stampDocument();
    output.documentPreserved = false;
  }

  function successful(api) {
    return output.requests.some(
      (row) =>
        row.api === api &&
        !row.failed &&
        row.status >= 200 &&
        row.status < 300 &&
        (row.scope == null || row.scope === "all") &&
        (row.currency == null || String(row.currency).toUpperCase() === "EUR")
    );
  }

  function latestPair() {
    const rows = output.requests.filter((row) => pairApi(row.api) && row.body);
    return rows.length ? rows[rows.length - 1].body : pairPayload;
  }

  function groupSaved(pair, key, freshnessOk) {
    const group = pair && pair[key];
    return Boolean(
      group &&
        group.status === "saved" &&
        group.payload &&
        typeof group.payload === "object" &&
        Number(group.version) === Number(pair.version) &&
        freshnessOk(group.freshness)
    );
  }

  const deadline = Date.now() + timeoutMs;
  let probed = false;
  while (Date.now() < deadline) {
    const state = await page.evaluate(() => {
      const text = document.body ? document.body.innerText : "";
      const value = document.querySelector('[aria-label="Current portfolio value"]');
      const pending = text.includes("Current value pending") || text.includes("Net contributions pending");
      const savedNote = document.querySelector(".dashboard-saved-pair-note");
      const freshnessText = savedNote ? savedNote.textContent : "";
      const net = document.querySelector(".dashboard-net-contributions-value");
      const health = document.querySelector("#dashboard-health");
      const metric = document.querySelector("[data-testid='dashboard-metric-sheet-anchor']");
      const alloc = document.querySelector("[data-testid='dashboard-allocation-history-anchor']");
      const chart = document.querySelector("#dashboard-performance");
      const kpi = document.querySelector("[data-testid='dashboard-kpi-strip']");
      const error = text.includes("Error loading dashboard");
      const healthText = health ? health.innerText : "";
      const currency = document.querySelector("#sidebar-display-currency");
      const scope = document.querySelector("#sidebar-portfolio-view");
      const marker = (node) => ({
        ready: node ? node.getAttribute("data-dashboard-ready") === "true" : false,
        provenance: node ? node.getAttribute("data-dashboard-provenance") || "" : "",
        freshness: node ? node.getAttribute("data-dashboard-freshness") || "" : "",
        version: node ? node.getAttribute("data-dashboard-version") || "" : "",
        scope: node ? node.getAttribute("data-dashboard-scope") || "" : "",
        currency: node ? node.getAttribute("data-dashboard-currency") || "" : "",
      });
      return {
        scrollY: window.scrollY,
        valueText: value ? value.innerText : "",
        pending,
        freshnessText,
        netText: net ? net.innerText : "",
        healthText,
        metricReady: Boolean(metric && metric.getAttribute("data-dashboard-ready") === "true"),
        allocReady: Boolean(alloc && alloc.getAttribute("data-dashboard-ready") === "true"),
        chartReady: Boolean(chart && chart.getAttribute("data-dashboard-ready") === "true"),
        summaryReady: Boolean(value && value.getAttribute("data-dashboard-ready") === "true"),
        netReady: Boolean(kpi && kpi.getAttribute("data-dashboard-ready") === "true"),
        healthReady: Boolean(health && health.getAttribute("data-dashboard-ready") === "true"),
        coverageReady: health ? health.getAttribute("data-health-coverage") === "ready" : false,
        reviewReady: health ? health.getAttribute("data-health-review") === "ready" : false,
        markers: {
          summary: marker(value),
          net: marker(kpi),
          health: marker(health),
          metric: marker(metric),
          allocation: marker(alloc),
          chart: marker(chart),
        },
        scopeValue: scope ? scope.value : "",
        currencyValue: currency ? currency.value : "",
        error,
        updating: freshnessText.includes("Updating"),
        failed: freshnessText.includes("failed"),
        current: freshnessText.includes("Saved result. Current."),
        savedOlder: freshnessText.includes("Not established current"),
        coverage: /Contribution coverage/i.test(healthText),
        review: /transaction[s]? require review|Transaction review/i.test(healthText),
        healthSettled: Boolean(healthText) && !/Loading/i.test(healthText),
        shell: !text.includes("Portfolio Overview"),
      };
    });
    output.scrollY = state.scrollY;
    output.freshness = state.freshnessText;
    output.healthCoverage = state.coverage;
    output.healthReview = state.review;
    output.valueText = state.valueText;
    if (state.updating) output.sawUpdating = true;
    const elapsed = await nowMs();
    if (spec.probeAtMs && !probed && elapsed >= spec.probeAtMs) {
      probed = true;
      output.early = {
        elapsedMs: elapsed,
        savedReady: output.lastSavedReadyMs != null,
        currentReady: output.lastCurrentReadyMs != null,
        pending: state.pending,
        shell: state.shell,
      };
    }
    const setupReady =
      state.scopeValue === "all" &&
      state.currencyValue === "EUR" &&
      (spec.mode === "warm" ||
        (successful("settings") && successful("portfolios") && successful("benchmarks/indices")));
    const pair = latestPair();
    const pairSaved =
      pair &&
      pair.status === "saved" &&
      pair.portfolio_scope === "all" &&
      String(pair.display_currency || "").toUpperCase() === "EUR";
    output.pairVersion = pairSaved ? pair.version : null;
    const savedFresh = (freshness) =>
      freshness === "current" || freshness === "updating" || freshness === "saved_not_established_current";
    const currentFresh = (freshness) => freshness === "current";
    const groupsSaved = Boolean(
      pairSaved &&
        groupSaved(pair, "metric_sheet", savedFresh) &&
        groupSaved(pair, "allocation_history", savedFresh) &&
        groupSaved(pair, "net_contributions", savedFresh) &&
        groupSaved(pair, "reconciliation", savedFresh) &&
        groupSaved(pair, "transaction_review", savedFresh)
    );
    const groupsCurrent = Boolean(
      pairSaved &&
        groupSaved(pair, "metric_sheet", currentFresh) &&
        groupSaved(pair, "allocation_history", currentFresh) &&
        groupSaved(pair, "net_contributions", currentFresh) &&
        groupSaved(pair, "reconciliation", currentFresh) &&
        groupSaved(pair, "transaction_review", currentFresh)
    );
    output.groups = {
      pairSaved,
      groupsSaved,
      groupsCurrent,
      metric: pair && pair.metric_sheet ? pair.metric_sheet.status : null,
      allocation: pair && pair.allocation_history ? pair.allocation_history.status : null,
      net: pair && pair.net_contributions ? pair.net_contributions.status : null,
      reconciliation: pair && pair.reconciliation ? pair.reconciliation.status : null,
      review: pair && pair.transaction_review ? pair.transaction_review.status : null,
    };
    const independent = {
      summary: successful("portfolio/summary"),
      performance: successful("portfolio/performance"),
      net: successful("portfolio/net-contributions"),
      reconciliation: successful("portfolio/reconciliation-report"),
      review: successful("transactions/review"),
      metric: successful("analytics/performance-metrics"),
      allocation: successful("portfolio/allocation-history"),
    };
    output.reads = {
      setupReady,
      pairSaved,
      independent,
    };
    const rendered =
      state.scrollY === 0 &&
      !state.error &&
      !state.pending &&
      !state.shell &&
      setupReady &&
      state.summaryReady &&
      state.chartReady &&
      state.netReady &&
      state.healthReady &&
      state.coverageReady &&
      state.reviewReady &&
      state.metricReady &&
      state.allocReady &&
      state.valueText &&
      !state.valueText.includes("pending") &&
      state.netText &&
      !state.netText.includes("pending") &&
      state.healthSettled &&
      state.markers.summary.scope === "all" &&
      state.markers.summary.currency === "EUR";
    const savedMarkers =
      state.markers.summary.provenance === "saved" &&
      state.markers.chart.provenance === "saved" &&
      state.markers.net.provenance === "saved" &&
      state.markers.health.provenance === "saved" &&
      state.markers.metric.provenance === "saved" &&
      state.markers.allocation.provenance === "saved";
    const versionOk =
      spec.minPairVersion == null ||
      (pairSaved && Number(pair.version) >= Number(spec.minPairVersion));
    const savedReady =
      rendered &&
      !spec.noSaved &&
      groupsSaved &&
      savedMarkers &&
      versionOk &&
      !state.failed &&
      (state.current || state.updating || state.savedOlder);
    if (savedReady && output.lastSavedReadyMs == null) {
      output.lastSavedReadyMs = elapsed;
      output.savedMilestone = elapsed;
    }
    const sectionCurrent = (marker, savedOk, independentOk) => {
      if (!marker.ready) return false;
      if (marker.provenance === "saved") return Boolean(savedOk && marker.freshness === "current");
      if (marker.provenance === "independent") return Boolean(independentOk);
      return false;
    };
    const independentCurrent =
      !state.freshnessText &&
      rendered &&
      sectionCurrent(state.markers.summary, false, independent.summary) &&
      sectionCurrent(state.markers.chart, false, independent.performance) &&
      sectionCurrent(state.markers.net, false, independent.net) &&
      sectionCurrent(state.markers.health, false, independent.reconciliation && independent.review) &&
      sectionCurrent(state.markers.metric, false, independent.metric) &&
      sectionCurrent(state.markers.allocation, false, independent.allocation);
    const mixedCurrent =
      rendered &&
      pairSaved &&
      versionOk &&
      sectionCurrent(
        state.markers.summary,
        pair.freshness === "current",
        independent.summary
      ) &&
      sectionCurrent(state.markers.chart, pair.freshness === "current", independent.performance) &&
      sectionCurrent(
        state.markers.net,
        groupSaved(pair, "net_contributions", currentFresh),
        independent.net
      ) &&
      sectionCurrent(
        state.markers.health,
        groupSaved(pair, "reconciliation", currentFresh) &&
          groupSaved(pair, "transaction_review", currentFresh),
        independent.reconciliation && independent.review
      ) &&
      sectionCurrent(
        state.markers.metric,
        groupSaved(pair, "metric_sheet", currentFresh),
        independent.metric
      ) &&
      sectionCurrent(
        state.markers.allocation,
        groupSaved(pair, "allocation_history", currentFresh),
        independent.allocation
      );
    const currentReady =
      rendered &&
      !state.updating &&
      !state.failed &&
      !state.savedOlder &&
      ((state.current && groupsCurrent && savedMarkers && versionOk) ||
        independentCurrent ||
        mixedCurrent);
    if (currentReady && output.lastCurrentReadyMs == null) {
      output.lastCurrentReadyMs = elapsed;
      if (spec.noSaved) output.savedMilestone = "n/a";
      break;
    }
    await page.waitForTimeout(pollMs);
  }
  output.competing = output.requests
    .filter((row) =>
      [
        "portfolio/summary",
        "portfolio/performance",
        "portfolio/net-contributions",
        "portfolio/reconciliation-report",
        "transactions/review",
        "analytics/performance-metrics",
        "portfolio/allocation-history",
      ].includes(row.api)
    )
    .map((row) => row.api);
  if (output.lastCurrentReadyMs == null) {
    output.error = output.error || "required default sections did not become current";
  }
  if (!spec.noSaved && output.lastSavedReadyMs == null && !spec.failApi && !spec.dropGroup && !spec.stalePair) {
    output.savedError = "saved default sections did not become ready";
  }
  if (spec.noSaved) output.savedMilestone = "n/a";
  return output;
}
