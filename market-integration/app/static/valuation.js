/*
 * The stock page's FCF and WACC panel (#dcf, #102) over /valuation/{symbol}:
 * fair value per share from five years of free cash flow and a terminal
 * value, discounted at the WACC, next to the market price.
 *
 *   const v = Valuation.mount(root, { symbol: "MTNGH", fallback: { root: el, view: Dcf.mount(el, ...) } });
 *   v.show();   // when the view opens (loads on first show)
 *   v.hide();
 *
 * Layout:
 *   - Headline cards: market price, fair value per share (and how far
 *     it is from the price), WACC with the cost of equity, and the
 *     terminal value's share of enterprise value.
 *   - Assumptions: every input with its source under it and - / + to
 *     step it; typing works too. A change POSTs the overrides and
 *     redraws without a reload; Reset to defaults clears them.
 *   - Free cash flow projection: each year's FCF, discount factor and
 *     present value, then the terminal value.
 *   - Sensitivity: fair value per share over WACC x terminal growth,
 *     green at or above the price and red below; the centre is the
 *     current case.
 *
 * A company with no cash flow figures in its file (`missing` non-empty)
 * gets the earnings DCF (`fallback`) instead, with a line saying why.
 * Everything is in cedis whatever the page's display currency.
 */
(function () {
  "use strict";

  const RETRY_MS = 3000;
  const DEBOUNCE_MS = 300;

  const FIELDS = [
    { key: "risk_free_rate", label: "Risk-free rate", unit: "%", step: 0.5, digits: 1 },
    { key: "beta", label: "Beta", unit: "", step: 0.05, digits: 2 },
    { key: "market_risk_premium", label: "Market risk premium", unit: "%", step: 0.5, digits: 1 },
    { key: "cost_of_debt", label: "Cost of debt", unit: "%", step: 0.5, digits: 1 },
    { key: "tax_rate", label: "Tax rate", unit: "%", step: 1, digits: 0 },
    { key: "equity_weight", label: "Equity weight", unit: "%", step: 5, digits: 0 },
    { key: "growth", label: "FCF growth, years 1 to 5", unit: "%", step: 1, digits: 0 },
    { key: "terminal_growth", label: "Terminal growth", unit: "%", step: 0.5, digits: 1 },
  ];
  const LIMITS = {
    risk_free_rate: [0, 100], beta: [-5, 10], market_risk_premium: [0, 50], cost_of_debt: [0, 100],
    tax_rate: [0, 99], equity_weight: [0, 100], growth: [-99, 100], terminal_growth: [-99, 50],
  };

  const CSS = `
  .val-msg { padding: 28px 4px; font-size: 13px; color: var(--ink-faint); }
  .val-fallback { font-size: 12.5px; color: var(--ink-soft); background: var(--panel); border: 1px solid var(--line);
    border-radius: 8px; padding: 10px 12px; margin: 0 0 16px; line-height: 1.55; }
  .val-kpis { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 16px; margin: 0 0 16px; }
  @media (max-width: 980px) { .val-kpis { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
  .val-kpi { background: var(--panel); border: 1px solid var(--line); border-radius: 10px; padding: 14px 16px; }
  .val-kpi.hero { border-color: var(--teal); background: var(--panel-strong); }
  .val-kpi .k { font-size: 11px; letter-spacing: 0.06em; text-transform: uppercase; color: var(--ink-soft); }
  .val-kpi .v { font-size: 26px; font-weight: 600; margin: 6px 0 4px; font-variant-numeric: tabular-nums; color: var(--ink); }
  .val-kpi .s { font-size: 12px; color: var(--ink-faint); }
  .val-kpi .s.up { color: var(--green); }
  .val-kpi .s.down { color: var(--red); }
  .val-grid { display: grid; grid-template-columns: minmax(0, 0.9fr) minmax(0, 1fr); gap: 16px; align-items: start; }
  @media (max-width: 980px) { .val-grid { grid-template-columns: minmax(0, 1fr); } }
  .val-col { display: grid; gap: 16px; }
  .val-head { display: flex; justify-content: space-between; align-items: baseline; gap: 12px; }
  .val-reset { font: inherit; font-size: 12.5px; color: var(--gold); background: none; border: 0; cursor: pointer; padding: 2px 4px; }
  .val-reset:disabled { color: var(--ink-faint); cursor: default; }
  .val-reset:focus-visible { outline: 2px solid var(--teal); outline-offset: 1px; border-radius: 4px; }
  .val-row { display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: 12px; align-items: center;
    padding: 10px 0; border-top: 1px solid var(--line); }
  .val-row .name { font-size: 13px; color: var(--ink); }
  .val-row .src { font-size: 11.5px; color: var(--ink-faint); margin-top: 2px; line-height: 1.45; }
  .val-row .src.set { color: var(--gold); }
  .val-row .src.open { color: var(--gold); }
  .val-step { display: flex; align-items: center; gap: 6px; }
  .val-step button { width: 30px; height: 30px; font: inherit; font-size: 15px; color: var(--ink-soft); cursor: pointer;
    background: var(--bg); border: 1px solid var(--line); border-radius: 6px; }
  .val-step button:hover:not(:disabled) { color: var(--ink); background: var(--panel-strong); }
  .val-step button:disabled { opacity: 0.4; cursor: default; }
  .val-step button:focus-visible, .val-step input:focus-visible { outline: 2px solid var(--teal); outline-offset: 0; }
  .val-step input { width: 64px; font: inherit; font-size: 13px; text-align: center; font-variant-numeric: tabular-nums;
    color: var(--ink); background: transparent; border: 1px solid transparent; border-radius: 6px; padding: 5px 2px; }
  .val-step input:hover { border-color: var(--line); }
  .val-step input.set { color: var(--gold); }
  .val-table { width: 100%; border-collapse: collapse; font-size: 12.5px; font-variant-numeric: tabular-nums; }
  .val-table th { font-weight: 600; color: var(--ink-soft); font-size: 11.5px; padding: 6px 8px; text-align: right; }
  .val-table td { padding: 7px 8px; text-align: right; color: var(--ink); border-top: 1px solid var(--line); }
  .val-table th:first-child, .val-table td:first-child { text-align: left; }
  .val-table tr.terminal td { color: var(--ink-soft); }
  .val-table td.up { color: var(--green); }
  .val-table td.down { color: var(--red); }
  .val-table td.base { background: var(--gold-bg); color: var(--gold); font-weight: 600; }
  .val-table td.na { color: var(--ink-faint); }
  .val-note { font-size: 12px; color: var(--ink-faint); margin: 10px 0 0; line-height: 1.55; }
  .val-reason { font-size: 13px; color: var(--ink-soft); margin: 4px 0 0; }
  .val-error { font-size: 12px; color: var(--red); margin: 8px 0 0; }
  `;

  function el(tag, cls, text) {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    return e;
  }

  function ghs(v) { return v == null ? "—" : "GHS " + Number(v).toFixed(2); }
  function pct(v, d) { return v == null ? "—" : Number(v).toFixed(d == null ? 2 : d) + "%"; }
  function signed(v) { return (v >= 0 ? "+" : "−") + Math.abs(v).toFixed(1) + "%"; }

  // Amounts in billions, or millions for a small company.
  function scaleFor(base) {
    const big = Math.abs(base.free_cash_flow || 0) >= 1e9 || Math.abs(base.total_debt || 0) >= 1e9;
    return big ? { div: 1e9, unit: "bn" } : { div: 1e6, unit: "m" };
  }

  function card(title) {
    const c = el("section", "card");
    c.appendChild(el("h2", "card-title", title));
    return c;
  }

  function mount(root, options) {
    if (!document.getElementById("val-css")) {
      const style = document.createElement("style");
      style.id = "val-css";
      style.textContent = CSS;
      document.head.appendChild(style);
    }
    const symbol = options.symbol;
    const fallback = options.fallback;

    let data = null;
    let visible = false;
    let overrides = {};
    let error = null;
    let seq = 0;
    let timer = null;
    let focusKey = null;
    const inputs = {};

    function message(text) {
      root.textContent = "";
      root.appendChild(el("p", "val-msg", text));
    }

    function load() {
      const mine = ++seq;
      const has = Object.keys(overrides).length > 0;
      const url = "/valuation/" + encodeURIComponent(symbol);
      const req = has
        ? fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(overrides) })
        : fetch(url);
      req.then(function (res) {
        if (res.status === 422) return Promise.reject({ invalid: "That value is out of range." });
        return res.ok ? res.json() : Promise.reject(new Error("HTTP " + res.status));
      }).then(function (body) {
        if (mine !== seq) return;
        data = body;
        error = null;
        if (visible) render();
      }).catch(function (e) {
        if (mine !== seq) return;
        if (e && e.invalid) { error = e.invalid; if (visible && data) render(); return; }
        if (visible && !data) message("Couldn't load the valuation. Retrying…");
        setTimeout(function () { if (visible && !data) load(); }, RETRY_MS);
      });
    }

    function usingFallback() {
      return data && data.missing.length > 0 && fallback;
    }

    function show() {
      visible = true;
      if (!data) { message("Loading the valuation…"); load(); return; }
      render();
    }

    function hide() {
      visible = false;
      if (fallback) fallback.view.hide();
    }

    function set(key, value) {
      if (value == null) delete overrides[key]; else overrides[key] = value;
      clearTimeout(timer);
      timer = setTimeout(load, DEBOUNCE_MS);
    }

    function clamp(key, v) {
      const lim = LIMITS[key];
      return Math.min(Math.max(v, lim[0]), lim[1]);
    }

    function current(key) {
      if (Object.prototype.hasOwnProperty.call(overrides, key)) return overrides[key];
      return data.inputs[key].value;
    }

    // ---------------------------------------------------------- layout

    function render() {
      const active = document.activeElement;
      focusKey = null;
      Object.keys(inputs).forEach(function (k) { if (inputs[k] === active) focusKey = k; });
      const caret = focusKey ? active.value : null;

      root.textContent = "";
      if (usingFallback()) {
        const names = data.missing.map(function (m) { return m.replace(/_/g, " "); }).join(", ");
        root.appendChild(el("p", "val-fallback",
          "No cash flow data for this company yet (missing: " + names + "), so this is the earnings DCF. " +
          "The free cash flow and WACC valuation appears once its file has free cash flow, debt and cash."));
        fallback.root.hidden = false;
        fallback.view.show();
        return;
      }
      if (fallback) { fallback.root.hidden = true; fallback.view.hide(); }

      root.appendChild(kpis(data));
      const grid = el("div", "val-grid");
      grid.appendChild(assumptions(data));
      const right = el("div", "val-col");
      right.appendChild(projection(data));
      right.appendChild(sensitivityCard(data));
      grid.appendChild(right);
      root.appendChild(grid);

      if (focusKey && inputs[focusKey]) {
        inputs[focusKey].value = caret;
        inputs[focusKey].focus();
      }
    }

    function kpi(label, value, sub, cls, subCls) {
      const k = el("div", "val-kpi" + (cls ? " " + cls : ""));
      k.appendChild(el("div", "k", label));
      k.appendChild(el("div", "v", value));
      k.appendChild(el("div", "s" + (subCls ? " " + subCls : ""), sub));
      return k;
    }

    function kpis(d) {
      const row = el("div", "val-kpis");
      row.appendChild(kpi("Market price", ghs(d.price.value), d.price.value != null ? d.price.formula : "no price yet"));
      const fv = d.value == null
        ? kpi("Fair value per share", "n/a", d.reason, "hero")
        : kpi("Fair value per share", ghs(d.value),
          d.upside == null ? "no price to compare" : signed(d.upside) + " vs market price", "hero",
          d.upside == null ? null : (d.upside >= 0 ? "up" : "down"));
      row.appendChild(fv);
      row.appendChild(kpi("WACC", pct(d.wacc.value), d.cost_of_equity.value != null
        ? "Cost of equity " + pct(d.cost_of_equity.value) : (d.wacc.reason || "")));
      const share = d.terminal ? d.terminal.share_of_enterprise_value : null;
      row.appendChild(kpi("Terminal value share", pct(share, 0), "of enterprise value"));
      return row;
    }

    function sourceLine(key, i) {
      if (i.overridden) {
        const dflt = i.default == null ? "none" : Number(i.default).toFixed(2).replace(/\.?0+$/, "");
        return { text: "Set by you; default " + dflt + (key === "beta" ? "" : (i.default == null ? "" : "%")), cls: "set" };
      }
      if (i.value == null && i.reason) return { text: i.source + " (" + i.reason + ")", cls: "" };
      return { text: i.source, cls: i.open_decision ? "open" : "" };
    }

    function assumptions(d) {
      const c = el("section", "card");
      const head = el("div", "val-head");
      head.appendChild(el("h2", "card-title", "Assumptions"));
      const reset = el("button", "val-reset", "Reset to defaults");
      reset.type = "button";
      reset.disabled = !Object.keys(overrides).length;
      reset.addEventListener("click", function () { overrides = {}; error = null; clearTimeout(timer); load(); });
      head.appendChild(reset);
      c.appendChild(head);

      FIELDS.forEach(function (f) {
        const i = d.inputs[f.key];
        const r = el("div", "val-row");
        const left = el("div");
        const id = "val-" + f.key;
        const name = el("label", "name", f.label);
        name.htmlFor = id;
        left.appendChild(name);
        const s = sourceLine(f.key, i);
        const src = el("div", "src" + (s.cls ? " " + s.cls : ""), s.text);
        src.id = id + "-src";
        left.appendChild(src);
        r.appendChild(left);

        const step = el("div", "val-step");
        const value = current(f.key);
        const minus = el("button", null, "−");
        const plus = el("button", null, "+");
        minus.type = plus.type = "button";
        minus.setAttribute("aria-label", "Lower " + f.label.toLowerCase());
        plus.setAttribute("aria-label", "Raise " + f.label.toLowerCase());
        minus.disabled = plus.disabled = value == null;
        const input = document.createElement("input");
        input.id = id;
        input.inputMode = "decimal";
        input.value = value == null ? "" : Number(value).toFixed(f.digits) + f.unit;
        input.placeholder = "—";
        input.setAttribute("aria-describedby", src.id);
        if (i.overridden) input.className = "set";
        input.addEventListener("input", function () {
          const raw = input.value.replace(/[%\s]/g, "");
          if (raw === "") { set(f.key, null); return; }
          const n = Number(raw);
          if (isFinite(n)) set(f.key, clamp(f.key, n));
        });
        function bump(dir) {
          const base = current(f.key);
          if (base == null) return;
          const next = clamp(f.key, Math.round((base + dir * f.step) / f.step) * f.step);
          set(f.key, Number(next.toFixed(4)));
          input.value = Number(next).toFixed(f.digits) + f.unit;
          input.className = "set";
        }
        minus.addEventListener("click", function () { bump(-1); });
        plus.addEventListener("click", function () { bump(1); });
        inputs[f.key] = input;
        step.appendChild(minus);
        step.appendChild(input);
        step.appendChild(plus);
        r.appendChild(step);
        c.appendChild(r);
      });
      if (error) {
        const e = el("p", "val-error", error);
        e.setAttribute("role", "alert");
        c.appendChild(e);
      }
      return c;
    }

    function projection(d) {
      const sc = scaleFor(d.base);
      const c = card("Free cash flow projection, GHS " + sc.unit);
      if (d.value == null) {
        c.appendChild(el("p", "val-reason", "No projection: " + d.reason + "."));
        return c;
      }
      const t = el("table", "val-table");
      const head = el("tr");
      ["Year", "FCF", "Discount factor", "Present value"].forEach(function (h) { head.appendChild(el("th", null, h)); });
      const thead = el("thead"); thead.appendChild(head); t.appendChild(thead);
      const body = el("tbody");
      function line(label, fcf, factor, pv, cls) {
        const r = el("tr", cls);
        r.appendChild(el("td", null, label));
        r.appendChild(el("td", null, (fcf / sc.div).toFixed(2)));
        r.appendChild(el("td", null, factor.toFixed(3)));
        r.appendChild(el("td", null, (pv / sc.div).toFixed(2)));
        body.appendChild(r);
      }
      d.projections.forEach(function (p) { line(String(p.fiscal_year), p.free_cash_flow, p.discount_factor, p.present_value); });
      line("Terminal", d.terminal.value, d.terminal.discount_factor, d.terminal.present_value, "terminal");
      t.appendChild(body);
      c.appendChild(t);
      const b = d.base;
      const nc = b.net_cash;
      c.appendChild(el("p", "val-note",
        "Equity value = enterprise value " + (nc >= 0 ? "+ net cash" : "− net debt") + " of GHS " +
        (Math.abs(nc) / sc.div).toFixed(1) + " " + sc.unit + ", over " + (b.shares_outstanding / 1e9).toFixed(2) +
        " bn shares. Base FCF of GHS " + (b.free_cash_flow / sc.div).toFixed(1) + " " + sc.unit +
        " from FY" + b.fiscal_year + (b.sources.free_cash_flow ? " (" + b.sources.free_cash_flow + ")" : "") + "."));
      return c;
    }

    function sensitivityCard(d) {
      const c = card("Fair value sensitivity, GHS per share");
      if (!d.sensitivity) {
        c.appendChild(el("p", "val-reason", "No sensitivity: " + d.reason + "."));
        return c;
      }
      const s = d.sensitivity;
      const price = d.price.value;
      c.appendChild(el("p", "val-note", "Rows: WACC. Columns: terminal growth. The centre cell is the current case" +
        (price != null ? "; green at or above the market price, red below." : ".")));
      const t = el("table", "val-table");
      const head = el("tr");
      head.appendChild(el("th", null, "WACC"));
      s.terminal_growths.forEach(function (g) { head.appendChild(el("th", null, "g " + pct(g, 1))); });
      const thead = el("thead"); thead.appendChild(head); t.appendChild(thead);
      const body = el("tbody");
      const mid = Math.floor(s.waccs.length / 2);
      s.waccs.forEach(function (r, i) {
        const tr = el("tr");
        tr.appendChild(el("td", null, pct(r, 1)));
        s.values[i].forEach(function (v, j) {
          let cls = v == null ? "na" : (price == null ? null : (v >= price ? "up" : "down"));
          if (i === mid && j === Math.floor(s.terminal_growths.length / 2)) cls = "base";
          tr.appendChild(el("td", cls, v == null ? "—" : v.toFixed(2)));
        });
        body.appendChild(tr);
      });
      t.appendChild(body);
      c.appendChild(t);
      return c;
    }

    return { show: show, hide: hide };
  }

  window.Valuation = { mount: mount };
})();
