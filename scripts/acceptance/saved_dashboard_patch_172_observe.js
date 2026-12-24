async (page) => {
  const spec = SPEC_PLACEHOLDER;
  const origin = spec.origin;
  const output = {
    mode: spec.mode,
    checks: [],
    independentPerformanceReads: 0,
    linkedReads: 0,
    pairReads: 0,
    error: null,
  };
  const pending = [];

  const onResponse = (response) => {
    pending.push((async () => {
    const url = response.url();
    if (url.includes("/api/v1/portfolio/performance")) {
      output.independentPerformanceReads += 1;
    }
    if (url.includes("/api/v1/portfolio/dashboard-linked-range")) {
      output.linkedReads += 1;
    }
    if (url.includes("/api/v1/portfolio/dashboard-valuation-pair?") || url.endsWith("/api/v1/portfolio/dashboard-valuation-pair")) {
      output.pairReads += 1;
    }
    if (!url.includes("/api/v1/portfolio/dashboard-valuation-pair/check")) return;
    let body = null;
    let text = "";
    try {
      text = await response.text();
      body = JSON.parse(text);
    } catch (err) {
      body = null;
    }
    const request = response.request();
    const patch = body && body.performance_patch;
    output.checks.push({
      status: response.status(),
      requestBytes: (request.postData() || "").length,
      responseBytes: text.length,
      contentLength: response.headers()["content-length"] || null,
      delivery: body && body.delivery,
      fallbackReason: body && body.fallback_reason,
      version: body && body.version,
      heldVersion: body && body.held_version,
      hasPerformance: Boolean(body && body.performance != null),
      hasPatch: Boolean(patch),
      patchBytes: patch ? JSON.stringify(patch).length : null,
      operationCount: patch && Array.isArray(patch.operations) ? patch.operations.length : null,
      linkedDelivery: body && body.linked_range ? body.linked_range.delivery || null : null,
      linkedFallback: body && body.linked_range ? body.linked_range.fallback_reason || null : null,
      linkedHasPerformance: Boolean(body && body.linked_range && body.linked_range.performance != null),
      linkedHasPatch: Boolean(body && body.linked_range && body.linked_range.performance_patch),
      acceptPatch: (() => {
        try {
          return JSON.parse(request.postData() || "{}").accept_patch === true;
        } catch (err) {
          return false;
        }
      })(),
      body,
    });
    })());
  };
  page.on("response", onResponse);

  const readUi = async () => page.evaluate(() => {
    const chart = document.getElementById("dashboard-performance");
    const value = document.querySelector("[aria-label='Current portfolio value']");
    const latest = document.querySelector("[aria-label='Chart latest value']");
    return {
      version: chart ? chart.getAttribute("data-dashboard-version") : null,
      delivery: chart ? chart.getAttribute("data-dashboard-delivery") : null,
      provenance: chart ? chart.getAttribute("data-dashboard-provenance") : null,
      freshness: chart ? chart.getAttribute("data-dashboard-freshness") : null,
      ready: chart ? chart.getAttribute("data-dashboard-ready") : null,
      currentValue: value ? value.textContent : null,
      chartLatest: latest ? latest.textContent : null,
      scrollY: window.scrollY,
      path: window.location.pathname,
    };
  });

  try {
    if (spec.range && spec.range !== "1Y") {
      await page.goto(`${origin}/dashboard`, { waitUntil: "domcontentloaded", timeout: 20000 });
      await page.waitForSelector("#dashboard-performance[data-dashboard-ready='true']", { timeout: 20000 });
      await page.getByRole("group", { name: "performance-time-range" }).getByRole("button", { name: spec.range }).evaluate((node) => node.click());
      await page.waitForSelector("#dashboard-performance[data-dashboard-ready='true']", { timeout: 20000 });
    } else {
      await page.goto(`${origin}/dashboard`, { waitUntil: "domcontentloaded", timeout: 20000 });
      await page.waitForSelector("#dashboard-performance[data-dashboard-ready='true']", { timeout: 20000 });
    }
    output.before = await readUi();
    output.base = await page.evaluate(async (range) => {
      const pair = await fetch("/api/v1/portfolio/dashboard-valuation-pair?portfolio_scope=all&display_currency=EUR&metric=value&range=1Y", { credentials: "include" }).then((response) => response.json());
      const linked = range === "1Y"
        ? null
        : await fetch(`/api/v1/portfolio/dashboard-linked-range?portfolio_scope=all&display_currency=EUR&metric=value&range=${range}`, { credentials: "include" }).then((response) => response.json());
      return {
        version: pair.version,
        performance: pair.performance,
        linkedPerformance: linked ? linked.performance : null,
      };
    }, spec.range || "1Y");
    if (spec.mode === "probe") {
      output.probe = await page.evaluate(async (probe) => {
        const csrf = document.cookie.split("; ").find((row) => row.startsWith("csrftoken="));
        const token = csrf ? csrf.split("=")[1] : "";
        const post = async (body) => {
          const response = await fetch("/api/v1/portfolio/dashboard-valuation-pair/check", {
            method: "POST",
            credentials: "include",
            headers: { "Content-Type": "application/json", "X-CSRFToken": token },
            body: JSON.stringify(body),
          });
          const text = await response.text();
          return { status: response.status, bytes: text.length, body: JSON.parse(text) };
        };
        const get = async (path) => {
          const response = await fetch(path, { credentials: "include" });
          const text = await response.text();
          return { status: response.status, bytes: text.length, body: JSON.parse(text) };
        };
        const base = {
          portfolio_scope: "all",
          display_currency: "EUR",
          metric: "value",
          range: "1Y",
        };
        const pair = await get("/api/v1/portfolio/dashboard-valuation-pair?portfolio_scope=all&display_currency=EUR&metric=value&range=1Y");
        const linked = await get(`/api/v1/portfolio/dashboard-linked-range?portfolio_scope=all&display_currency=EUR&metric=value&range=${probe.linkedRange}`);
        const independent = await get(`/api/v1/portfolio/performance?portfolio_scope=all&display_currency=EUR&metric=value&range=${probe.range}`);
        const fullCheck = await post({ ...base, held_version: probe.heldVersion, linked_range: probe.range });
        const patchCheck = await post({
          ...base,
          held_version: probe.heldVersion,
          linked_range: probe.range,
          accept_patch: true,
          held_payload_format: 1,
          held_range: probe.range,
        });
        const missing = await post({
          ...base,
          held_version: probe.missingVersion,
          linked_range: "1Y",
          accept_patch: true,
          held_payload_format: 1,
          held_range: "1Y",
        });
        const wrongFormat = await post({
          ...base,
          held_version: probe.heldVersion,
          linked_range: "1Y",
          accept_patch: true,
          held_payload_format: 9,
          held_range: "1Y",
        });
        return {
          pair,
          linked,
          independent,
          fullCheck,
          patchCheck,
          missing,
          wrongFormat,
        };
      }, spec.probe);
      output.after = await readUi();
      return output;
    }

    const commit = await page.evaluate(async (body) => {
      const csrf = document.cookie.split("; ").find((row) => row.startsWith("csrftoken="));
      const token = csrf ? csrf.split("=")[1] : "";
      const response = await fetch("/api/v1/transactions", {
        method: "POST",
        credentials: "include",
        headers: { "Content-Type": "application/json", "X-CSRFToken": token },
        body: JSON.stringify(body),
      });
      return { status: response.status, text: (await response.text()).slice(0, 240) };
    }, spec.commitPayload);
    output.commit = commit;
    if (commit.status !== 201) {
      output.error = "covered commit failed";
      return output;
    }

    const deadline = Date.now() + (spec.timeoutMs || 12000);
    let after = output.before;
    while (Date.now() < deadline) {
      after = await readUi();
      const versionMoved = after.version && output.before.version && after.version !== output.before.version;
      const valueMoved = after.currentValue && after.currentValue !== output.before.currentValue;
      const chartMoved = after.chartLatest && after.chartLatest !== output.before.chartLatest;
      const sawDelivery = output.checks.some((row) => row.delivery === "patch" || row.delivery === "full");
      if (versionMoved && valueMoved && chartMoved && sawDelivery) break;
      await page.waitForTimeout(100);
    }
    output.after = after;
    output.matched = Boolean(
      after.version
      && output.before.version
      && after.version !== output.before.version
      && after.currentValue !== output.before.currentValue
      && after.chartLatest !== output.before.chartLatest
    );
    if (!output.matched) output.error = "saved chart did not apply the new version";
    return output;
  } catch (err) {
    output.error = String(err && err.message ? err.message : err);
    output.after = await readUi().catch(() => null);
    return output;
  } finally {
    page.off("response", onResponse);
    await Promise.all(pending);
  }
}
