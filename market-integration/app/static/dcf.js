/*
 * The stock page's DCF view over GET /dcf/{symbol}: an earnings
 * discounted cash flow value of one share, and how it moves with the
 * assumptions.
 *
 *   const dcf = Dcf.mount(root, { symbol: "MTNGH" });
 *   dcf.show();     // when the view opens (loads on first show)
 *   dcf.hide();
 *
 * Four cards:
 *   - Value: value per share against the price, and how much of it is
 *     the next few years and how much the terminal value.
 *   - Assumptions: every input, with where its default came from. A
 *     change asks the server again (one formula, app/company/dcf.py);
 *     Reset goes back to the defaults.
 *   - Projection: each explicit year's EPS, discount factor and present
 *     value, then the terminal value.
 *   - Sensitivity: value per share over discount rate x terminal
 *     growth, tinted by how far each is above or below the price.
 *
 * Everything is in cedis whatever the page's display currency, as the
 * company's financials are. Styles itself with the page's colour
 * variables.
 */
(function () {
  "use strict";

  const RETRY_MS = 3000;
  const DEBOUNCE_MS = 350;
  // Sign colours, as the Seasonality and Description views'.
  const UP = "26, 164, 134";
  const DOWN = "229, 103, 90";
  // A sensitivity cell is fully tinted this far (percent) from the price.
  const TINT_AT = 50;

  const FIELDS = [
    { key: "equity_risk_premium", label: "Equity risk premium", unit: "%", step: 0.5 },
    { key: "discount_rate", label: "Discount rate (cost of equity)", unit: "%", step: 0.5 },
    { key: "growth", label: "EPS growth, explicit years", unit: "%", step: 1 },
    { key: "terminal_growth", label: "Terminal growth", unit: "%", step: 0.5 },
    { key: "years", label: "Explicit years", unit: "yrs", step: 1 },
  ];

  const CSS = `
  .dcf-note { font-size: 12px; color: var(--ink-faint); margin: 0 0 14px; line-height: 1.55; }
  .dcf-msg { padding: 28px 4px; font-size: 13px; color: var(--ink-faint); }
  .dcf-grid { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); gap: 16px; }
  @media (max-width: 980px) { .dcf-grid { grid-template-columns: minmax(0, 1fr); } }
  .dcf-value { display: flex; align-items: baseline; gap: 12px; flex-wrap: wrap; }
  .dcf-value .big { font-size: 30px; font-weight: 600; color: var(--ink); font-variant-numeric: tabular-nums; }
  .dcf-value .up { color: rgb(${UP}); font-weight: 600; }
  .dcf-value .down { color: rgb(${DOWN}); font-weight: 600; }
  .dcf-sub { font-size: 12.5px; color: var(--ink-soft); margin: 6px 0 0; }
  .dcf-reason { font-size: 14px; color: var(--ink-soft); margin: 4px 0 0; }
  .dcf-bridge { margin: 16px 0 0; }
  .dcf-bar { display: flex; height: 10px; border-radius: 5px; overflow: hidden; background: var(--panel-strong); }
  .dcf-bar span:first-child { background: var(--teal); }
  .dcf-bar span:last-child { background: var(--ink-faint); }
  .dcf-rows { margin: 10px 0 0; font-size: 12.5px; }
  .dcf-row { display: flex; justify-content: space-between; gap: 12px; padding: 4px 0; color: var(--ink-soft); }
  .dcf-row span:last-child { color: var(--ink); font-variant-numeric: tabular-nums; }
  .dcf-row.total { border-top: 1px solid var(--line); margin-top: 4px; padding-top: 7px; }
  .dcf-row.total span { color: var(--ink); font-weight: 600; }
  .dcf-key { display: inline-block; width: 9px; height: 9px; border-radius: 2px; margin-right: 6px; }
  .dcf-warn {
    font-size: 12px; color: var(--gold); background: var(--gold-bg); border-radius: 6px;
    padding: 7px 9px; margin: 12px 0 0; line-height: 1.5;
  }
  .dcf-form { display: grid; gap: 10px; }
  .dcf-field { display: grid; grid-template-columns: minmax(0, 1fr) 110px; gap: 4px 12px; align-items: center; }
  .dcf-field label { font-size: 12.5px; color: var(--ink); }
  .dcf-field .hint { grid-column: 1 / -1; font-size: 11.5px; color: var(--ink-faint); line-height: 1.45; }
  .dcf-field .hint.set { color: var(--gold); }
  .dcf-input { display: flex; align-items: center; gap: 6px; }
  .dcf-input input {
    width: 100%; font: inherit; font-size: 13px; font-variant-numeric: tabular-nums; text-align: right;
    color: var(--ink); background: var(--bg); border: 1px solid var(--line); border-radius: 6px; padding: 5px 7px;
  }
  .dcf-input input:focus-visible { outline: 2px solid var(--teal); outline-offset: 0; }
  .dcf-input input[aria-invalid="true"] { border-color: var(--red); }
  .dcf-input .unit { font-size: 11.5px; color: var(--ink-faint); width: 22px; }
  .dcf-actions { display: flex; align-items: center; gap: 12px; margin-top: 4px; }
  .dcf-actions button {
    font: inherit; font-size: 12px; font-weight: 600; color: var(--ink-soft); cursor: pointer;
    background: transparent; border: 1px solid var(--line); border-radius: 6px; padding: 5px 11px;
  }
  .dcf-actions button:hover:not(:disabled) { color: var(--ink); background: var(--panel-strong); }
  .dcf-actions button:disabled { opacity: 0.45; cursor: default; }
  .dcf-actions button:focus-visible { outline: 2px solid var(--teal); outline-offset: 1px; }
  .dcf-error { font-size: 12px; color: var(--red); }
  .dcf-table-wrap { overflow-x: auto; }
  .dcf-table { width: 100%; border-collapse: collapse; font-size: 12.5px; font-variant-numeric: tabular-nums; }
  .dcf-table th { font-weight: 600; color: var(--ink-faint); font-size: 11px; padding: 5px 8px; text-align: right; }
  .dcf-table td { padding: 5px 8px; text-align: right; color: var(--ink); border-top: 1px solid var(--line); }
  .dcf-table th:first-child, .dcf-table td:first-child { text-align: left; }
  .dcf-table tr.terminal td { color: var(--ink-soft); }
  .dcf-sens { border-collapse: separate; border-spacing: 2px; }
  .dcf-sens td { border-top: 0; border-radius: 4px; }
  .dcf-sens td.base { outline: 2px solid var(--teal); outline-offset: -2px; font-weight: 600; }
  .dcf-sens td.na { color: var(--ink-faint); }
  .dcf-sens th.side { text-align: left; color: var(--ink-soft); }
  .dcf-axis { font-size: 11px; color: var(--ink-faint); margin: 0 0 6px; }
  .dcf-grid + .dcf-grid { margin-top: 16px; }
  `;

  function el(tag, cls, text) {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    return e;
  }

  function money(v, digits) {
    if (v == null) return "—";
    return "GH₵" + Number(v).toLocaleString(undefined, {
      minimumFractionDigits: digits == null ? 2 : digits, maximumFractionDigits: digits == null ? 2 : digits,
    });
  }

  function rate(v, digits) {
    if (v == null) return "—";
    return Number(v).toFixed(digits == null ? 2 : digits) + "%";
  }

  function signed(v) {
    if (v == null) return "—";
    const s = Math.abs(v).toFixed(1);
    if (Number(s) === 0) return "0.0%";
    return (v > 0 ? "+" : "−") + s + "%";
  }

  function fmtDate(iso) {
    if (!iso) return "";
    const d = new Date(iso.length > 10 ? iso : iso + "T00:00:00Z");
    return d.toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" });
  }

  function card(title) {
    const c = el("section", "card");
    c.appendChild(el("h2", "card-title", title));
    return c;
  }

  function row(label, value, cls) {
    const r = el("div", "dcf-row" + (cls ? " " + cls : ""));
    r.appendChild(typeof label === "string" ? el("span", null, label) : label);
    r.appendChild(el("span", null, value));
    return r;
  }

  // ------------------------------------------------------------ component

  function mount(root, options) {
    if (!document.getElementById("dcf-css")) {
      const style = document.createElement("style");
      style.id = "dcf-css";
      style.textContent = CSS;
      document.head.appendChild(style);
    }
    const symbol = options.symbol;

    let data = null;      // the last good response
    let loading = false;
    let visible = false;
    let overrides = {};   // what the user has set, by query parameter
    let error = null;     // a 422's message, shown by the form
    let seq = 0;          // drops responses older than the latest ask
    let timer = null;
    const inputs = {};
    let focusKey = null;

    function message(text) {
      root.textContent = "";
      root.appendChild(el("p", "dcf-msg", text));
    }

    function query() {
      const q = new URLSearchParams();
      Object.keys(overrides).forEach(function (k) { q.set(k, overrides[k]); });
      const s = q.toString();
      return "/dcf/" + encodeURIComponent(symbol) + (s ? "?" + s : "");
    }

    function load() {
      if (loading && !data) return;  // the first load is already on its way
      loading = true;
      const mine = ++seq;
      fetch(query())
        .then(function (res) {
          if (res.status === 422) {
            return res.json().then(function (body) {
              const d = body.detail;
              return Promise.reject({ invalid: typeof d === "string" ? d : "Those assumptions don't give a value." });
            });
          }
          return res.ok ? res.json() : Promise.reject(new Error("HTTP " + res.status));
        })
        .then(function (body) {
          if (mine !== seq) return;
          loading = false;
          data = body;
          error = null;
          if (visible) render();
        })
        .catch(function (e) {
          if (mine !== seq) return;
          loading = false;
          if (e && e.invalid) {
            error = e.invalid;
            if (visible && data) render(); else if (visible) message(error);
            return;
          }
          if (visible && !data) message("Couldn't load the DCF. Retrying…");
          setTimeout(function () { if (visible) load(); }, RETRY_MS);
        });
    }

    function show() {
      visible = true;
      if (!data) { message("Loading the DCF…"); load(); return; }
      render();
    }

    function hide() { visible = false; }

    function changed(key, raw) {
      const n = raw.trim() === "" ? null : Number(raw);
      if (n == null) delete overrides[key];
      else if (!isFinite(n)) return;
      else overrides[key] = key === "years" ? Math.round(n) : n;
      clearTimeout(timer);
      timer = setTimeout(load, DEBOUNCE_MS);
    }

    function reset() {
      overrides = {};
      error = null;
      clearTimeout(timer);
      load();
    }

    // -------------------------------------------------------- layout

    function render() {
      // Keep the caret where it was across a re-render while typing.
      const active = document.activeElement;
      focusKey = null;
      Object.keys(inputs).forEach(function (k) { if (inputs[k] === active) focusKey = k; });
      const caret = focusKey ? [active.selectionStart, active.selectionEnd, active.value] : null;

      root.textContent = "";
      const d = data;
      root.appendChild(el("p", "dcf-note",
        "An earnings DCF in cedis: the latest EPS grown for a few years, then for ever, and discounted " +
        "at the cost of equity. The company files have no cash flow statement, so EPS stands in for free " +
        "cash flow to equity. That assumes all earnings could be paid out, which flatters companies " +
        "that must reinvest to grow."));

      const top = el("div", "dcf-grid");
      top.appendChild(valueCard(d));
      // No EPS to value: no assumption would help, so leave the form out.
      // A missing risk-free rate is the one gap the form can fill.
      if (d.value != null || d.assumptions.discount_rate.value == null) top.appendChild(assumptionsCard(d));
      root.appendChild(top);

      if (d.value != null) {
        const bottom = el("div", "dcf-grid");
        bottom.appendChild(projectionCard(d));
        bottom.appendChild(sensitivityCard(d));
        root.appendChild(bottom);
      }

      if (focusKey && inputs[focusKey]) {
        const input = inputs[focusKey];
        input.value = caret[2];
        input.focus();
        try { input.setSelectionRange(caret[0], caret[1]); } catch (e) { /* number inputs don't have one */ }
      }
    }

    function valueCard(d) {
      const c = card("Value per share");
      if (d.value == null) {
        c.appendChild(el("p", "dcf-reason", "No DCF value: " + d.reason.replace(/\beps\b/g, "EPS") + "."));
        if (d.base.eps != null) {
          c.appendChild(el("p", "dcf-sub", "Latest EPS " + money(d.base.eps, 4) + " (FY" + d.base.fiscal_year + ")."));
        }
        return c;
      }
      const v = el("div", "dcf-value");
      v.appendChild(el("span", "big", money(d.value)));
      if (d.upside != null) {
        v.appendChild(el("span", d.upside >= 0 ? "up" : "down",
          signed(d.upside) + (d.upside >= 0 ? " upside" : " downside")));
      }
      c.appendChild(v);
      const price = d.price.value != null
        ? "Price " + money(d.price.value) + ", " + d.price.formula + (d.price.inputs_as_of.price ? ", " + fmtDate(d.price.inputs_as_of.price) : "")
        : "No price yet, so no upside.";
      c.appendChild(el("p", "dcf-sub", price));
      c.appendChild(el("p", "dcf-sub",
        "From FY" + d.base.fiscal_year + " EPS of " + money(d.base.eps, 4) +
        (d.base.source ? " (" + d.base.source + ")" : "") + "."));

      const bridge = el("div", "dcf-bridge");
      const share = d.terminal.share_of_value;
      const bar = el("div", "dcf-bar");
      bar.setAttribute("role", "img");
      bar.setAttribute("aria-label", "Terminal value is " + rate(share, 0) + " of the value");
      const a = el("span"); a.style.width = (100 - share) + "%";
      const b = el("span"); b.style.width = share + "%";
      bar.appendChild(a); bar.appendChild(b);
      bridge.appendChild(bar);

      const rows = el("div", "dcf-rows");
      const k1 = el("span"); const s1 = el("span", "dcf-key"); s1.style.background = "var(--teal)";
      k1.appendChild(s1); k1.appendChild(document.createTextNode("Years 1–" + d.assumptions.years.value + ", present value"));
      const k2 = el("span"); const s2 = el("span", "dcf-key"); s2.style.background = "var(--ink-faint)";
      k2.appendChild(s2); k2.appendChild(document.createTextNode("Terminal value, present value (" + rate(share, 0) + ")"));
      rows.appendChild(row(k1, money(d.explicit_present_value)));
      rows.appendChild(row(k2, money(d.terminal.present_value)));
      rows.appendChild(row("Value per share", money(d.value), "total"));
      bridge.appendChild(rows);
      c.appendChild(bridge);

      if (d.terminal_share_warning) {
        c.appendChild(el("p", "dcf-warn",
          "Most of this value is the terminal value, so it rests on the terminal growth and discount " +
          "rate more than on the next few years. See the sensitivity table."));
      }
      return c;
    }

    function hintFor(key, a) {
      const rf = a.risk_free_rate;
      switch (key) {
        case "equity_risk_premium":
          return a.discount_rate.overridden
            ? "Not used: you set the discount rate."
            : "Mature-market premium; Ghana's country risk is already in the cedi yield. Default " + rate(a.equity_risk_premium.default, 1) + ".";
        case "discount_rate":
          if (a.discount_rate.overridden) return "Set by you.";
          return rf.value == null
            ? "No risk-free rate (" + rf.reason + "). Set one here."
            : "GoG 10-year yield " + rate(rf.value) + " (fitted curve, " + fmtDate(rf.curve_date) + ") + premium.";
        case "growth": {
          const g = a.growth;
          if (g.historical == null) return "No historical growth (" + g.historical_reason + "), so " + rate(g.default, 0) + ".";
          return "EPS grew " + rate(g.historical, 1) + " a year, FY" + g.from_year + "–FY" + g.to_year +
            (g.capped ? "; held at " + rate(g.default, 0) + "." : ".");
        }
        case "terminal_growth":
          return "Long-run nominal cedi growth, for ever. Must be below the discount rate. Default " + rate(a.terminal_growth.default, 1) + ".";
        case "years":
          return "Years at the explicit growth rate before the terminal value. Default " + a.years.default + ", up to " + a.years.max + ".";
      }
      return "";
    }

    function assumptionsCard(d) {
      const c = card("Assumptions");
      const a = d.assumptions;
      const form = el("div", "dcf-form");
      FIELDS.forEach(function (f) {
        const field = el("div", "dcf-field");
        const id = "dcf-" + f.key;
        const label = el("label", null, f.label);
        label.htmlFor = id;
        const wrap = el("div", "dcf-input");
        const input = document.createElement("input");
        input.type = "number";
        input.id = id;
        input.step = String(f.step);
        if (f.key === "years") { input.min = "1"; input.max = String(a.years.max); }
        const current = Object.prototype.hasOwnProperty.call(overrides, f.key) ? overrides[f.key] : a[f.key].value;
        input.value = current == null ? "" : String(f.key === "years" ? current : Number(Number(current).toFixed(2)));
        input.disabled = f.key === "equity_risk_premium" && a.discount_rate.overridden;
        if (error && Object.prototype.hasOwnProperty.call(overrides, f.key)) input.setAttribute("aria-invalid", "true");
        input.addEventListener("input", function () { changed(f.key, input.value); });
        inputs[f.key] = input;
        wrap.appendChild(input);
        wrap.appendChild(el("span", "unit", f.unit));
        const hint = el("div", "hint" + (a[f.key].overridden ? " set" : ""), hintFor(f.key, a));
        hint.id = id + "-hint";
        input.setAttribute("aria-describedby", hint.id);
        field.appendChild(label);
        field.appendChild(wrap);
        field.appendChild(hint);
        form.appendChild(field);
      });
      const actions = el("div", "dcf-actions");
      const btn = el("button", null, "Reset to defaults");
      btn.type = "button";
      btn.disabled = !Object.keys(overrides).length;
      btn.addEventListener("click", reset);
      actions.appendChild(btn);
      if (error) {
        const e = el("span", "dcf-error", error);
        e.setAttribute("role", "alert");
        actions.appendChild(e);
      }
      form.appendChild(actions);
      c.appendChild(form);
      return c;
    }

    function projectionCard(d) {
      const c = card("Projection");
      const wrap = el("div", "dcf-table-wrap");
      const t = el("table", "dcf-table");
      const head = el("tr");
      ["Year", "EPS", "Discount factor", "Present value"].forEach(function (h) { head.appendChild(el("th", null, h)); });
      const thead = el("thead"); thead.appendChild(head); t.appendChild(thead);
      const body = el("tbody");
      const fy = d.base.fiscal_year;
      d.projections.forEach(function (p) {
        const r = el("tr");
        r.appendChild(el("td", null, "FY" + (fy + p.year)));
        r.appendChild(el("td", null, money(p.eps, 4)));
        r.appendChild(el("td", null, p.discount_factor.toFixed(4)));
        r.appendChild(el("td", null, money(p.present_value, 4)));
        body.appendChild(r);
      });
      const last = d.projections[d.projections.length - 1];
      const tr = el("tr", "terminal");
      tr.appendChild(el("td", null, "Terminal"));
      tr.appendChild(el("td", null, money(d.terminal.value, 4)));
      tr.appendChild(el("td", null, last.discount_factor.toFixed(4)));
      tr.appendChild(el("td", null, money(d.terminal.present_value, 4)));
      body.appendChild(tr);
      t.appendChild(body);
      wrap.appendChild(t);
      c.appendChild(wrap);
      c.appendChild(el("p", "dcf-sub",
        "Terminal value = FY" + (fy + last.year) + " EPS × (1 + " + rate(d.assumptions.terminal_growth.value, 1) +
        ") ÷ (" + rate(d.assumptions.discount_rate.value) + " − " + rate(d.assumptions.terminal_growth.value, 1) + ")."));
      return c;
    }

    function sensitivityCard(d) {
      const c = card("Sensitivity");
      const s = d.sensitivity;
      const price = d.price.value;
      c.appendChild(el("p", "dcf-axis",
        "Value per share. Discount rate down the side, terminal growth across" +
        (price != null ? "; green above the price, red below." : ".")));
      const wrap = el("div", "dcf-table-wrap");
      const t = el("table", "dcf-table dcf-sens");
      const head = el("tr");
      head.appendChild(el("th", null, ""));
      s.terminal_growths.forEach(function (g) { head.appendChild(el("th", null, rate(g, 1))); });
      const thead = el("thead"); thead.appendChild(head); t.appendChild(thead);
      const body = el("tbody");
      const mid = Math.floor(s.discount_rates.length / 2);
      s.discount_rates.forEach(function (r, i) {
        const tr = el("tr");
        tr.appendChild(el("th", "side", rate(r, 1)));
        s.values[i].forEach(function (v, j) {
          const td = el("td", v == null ? "na" : null, v == null ? "—" : money(v));
          if (i === mid && j === Math.floor(s.terminal_growths.length / 2)) td.classList.add("base");
          if (v != null && price) {
            const diff = (v / price - 1) * 100;
            const alpha = Math.min(Math.abs(diff) / TINT_AT, 1) * 0.42;
            td.style.background = "rgba(" + (diff >= 0 ? UP : DOWN) + ", " + alpha.toFixed(3) + ")";
            td.title = signed(diff) + " against the price";
          }
          tr.appendChild(td);
        });
        body.appendChild(tr);
      });
      t.appendChild(body);
      wrap.appendChild(t);
      c.appendChild(wrap);
      return c;
    }

    return { show: show, hide: hide };
  }

  window.Dcf = { mount: mount };
})();
