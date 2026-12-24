async (page) => {
  const spec = SPEC_PLACEHOLDER;
  const origin = spec.origin;
  const timeoutMs = spec.timeoutMs || 20000;
  const pollMs = spec.pollMs || 25;
  const output = {
    mode: "range-click",
    target: spec.target,
    fromRange: spec.fromRange || null,
    sample: spec.sample,
    requests: [],
    lastSavedReadyMs: null,
    lastCurrentReadyMs: null,
    savedMilestone: null,
    scrollY: null,
    freshness: null,
    error: null,
    clock: "inert-page performance.now",
    chart: null,
    metric: null,
    selectedRange: null,
    metricTitle: null,
    usedIndependentFallback: false,
    clickMonotonic: null,
    scrollYAfterClick: null,
  };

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
      clockPage = await context.newPage();
      await clockPage.setContent(
        "<!doctype html><title>kpulla6-171-clock</title><body>inert monotonic clock</body>"
      );
    }
    return clockPage;
  }

  async function nowMs() {
    const clock = await ensureClockPage();
    const now = await clock.evaluate(() => performance.now());
    return now - t0;
  }

  page.on("request", (request) => {
    const url = request.url();
    if (!url.includes("/api/")) return;
    output.requests.push({
      method: request.method(),
      path: new URL(url).pathname + new URL(url).search,
    });
  });

  if (!page.url().startsWith(origin)) {
    await page.goto(origin + "/dashboard", { waitUntil: "domcontentloaded", timeout: timeoutMs });
  }

  const rangeGroup = page.getByRole("group", { name: "performance-time-range" });
  await rangeGroup.waitFor({ timeout: timeoutMs });
  const clock = await ensureClockPage();
  t0 = await clock.evaluate(() => performance.now());
  const button = rangeGroup.getByRole("button", { name: spec.target, exact: true });
  // Below-fold default sections count at scrollY 0. A Playwright scroll-into-view
  // would move the page even though the range change itself does not require it.
  await button.evaluate((node) => node.click());
  output.clickMonotonic = 0;
  output.scrollYAfterClick = await page.evaluate(() => window.scrollY);

  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    const state = await page.evaluate((target) => {
      const chart = document.querySelector("#dashboard-performance");
      const metric = document.querySelector("[data-testid='dashboard-metric-sheet-anchor']");
      const savedNote = document.querySelector(".dashboard-saved-pair-note");
      const buttons = Array.from(document.querySelectorAll('[aria-label="performance-time-range"] button'));
      const active = buttons.find((node) => node.getAttribute("aria-pressed") === "true");
      const title = document.body ? document.body.innerText : "";
      const marker = (node) => ({
        ready: node ? node.getAttribute("data-dashboard-ready") === "true" : false,
        provenance: node ? node.getAttribute("data-dashboard-provenance") || "" : "",
        freshness: node ? node.getAttribute("data-dashboard-freshness") || "" : "",
      });
      return {
        scrollY: window.scrollY,
        chart: marker(chart),
        metric: marker(metric),
        freshnessText: savedNote ? savedNote.textContent : "",
        selectedRange: active ? active.textContent.trim() : "",
        metricHasRange: title.includes("Quantitative Statistics · " + target),
        current: Boolean(savedNote && savedNote.textContent.includes("Saved result. Current.")),
        savedOlder: Boolean(savedNote && savedNote.textContent.includes("Not established current")),
        target,
      };
    }, spec.target);
    output.scrollY = state.scrollY;
    output.freshness = state.freshnessText;
    output.chart = state.chart;
    output.metric = state.metric;
    output.selectedRange = state.selectedRange;
    output.metricTitle = state.metricHasRange;
    const elapsed = await nowMs();
    const rangeOk = state.selectedRange === spec.target && state.metricHasRange;
    const savedReady = Boolean(
      rangeOk &&
        state.scrollY === 0 &&
        state.chart.ready &&
        state.metric.ready &&
        state.chart.provenance === "saved" &&
        state.metric.provenance === "saved"
    );
    const independentReady = Boolean(
      rangeOk &&
        state.scrollY === 0 &&
        state.chart.ready &&
        state.metric.ready &&
        state.chart.provenance === "independent" &&
        state.metric.provenance === "independent"
    );
    if (savedReady && output.lastSavedReadyMs == null) {
      output.lastSavedReadyMs = elapsed;
      output.savedMilestone = elapsed / 1000;
    }
    if (independentReady) {
      output.usedIndependentFallback = true;
    }
    const currentReady = Boolean(
      rangeOk &&
        state.scrollY === 0 &&
        state.chart.ready &&
        state.metric.ready &&
        (state.current || (independentReady && !spec.requireSaved))
    );
    if (savedReady && state.current && output.lastCurrentReadyMs == null) {
      output.lastCurrentReadyMs = elapsed;
    } else if (currentReady && output.lastCurrentReadyMs == null && !spec.requireSaved) {
      output.lastCurrentReadyMs = elapsed;
    }
    if (output.lastSavedReadyMs != null && output.lastCurrentReadyMs != null) {
      break;
    }
    if (!spec.requireSaved && independentReady && output.lastCurrentReadyMs != null) {
      break;
    }
    await page.waitForTimeout(pollMs);
  }

  if (output.lastSavedReadyMs == null) {
    output.savedMilestone = spec.requireSaved ? null : "n/a";
    if (spec.requireSaved) {
      output.error = output.error || "saved linked range not rendered";
    }
  }
  if (output.lastCurrentReadyMs == null) {
    output.error = output.error || "current linked range not rendered";
  }
  if (spec.requireSaved && output.usedIndependentFallback && output.lastSavedReadyMs == null) {
    output.error = output.error || "independent fallback is not a saved pass";
  }
  return output;
}
