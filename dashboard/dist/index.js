/* hermes-usage-credits: dashboard tab + header pill. Plain IIFE, no build step. */
(function () {
  "use strict";

  // ---------- pure helpers (also used by the node tests) ----------

  function tone(pctLeft) {
    if (pctLeft < 10) return "low";
    if (pctLeft < 30) return "mid";
    return "ok";
  }

  function formatReset(resetsAt, nowSec) {
    if (typeof resetsAt !== "number") return "";
    var s = Math.round(resetsAt - nowSec);
    if (s <= 0) return "resetting now";
    var m = Math.floor(s / 60);
    if (m < 60) return "resets in " + Math.max(1, m) + "m";
    var h = Math.floor(m / 60);
    if (h < 48) return "resets in " + h + "h " + (m % 60) + "m";
    var d = Math.floor(h / 24);
    return "resets in " + d + "d " + (h % 24) + "h";
  }

  function formatTokens(n) {
    if (n >= 1e6) return (n / 1e6).toFixed(1) + "M";
    if (n >= 1e3) return (n / 1e3).toFixed(1) + "k";
    return String(n);
  }

  function formatCost(usd) {
    return "$" + usd.toFixed(2);
  }

  function providerLabel(id) {
    var names = {
      anthropic: "Claude (Anthropic)",
      "openai-codex": "ChatGPT (Codex)",
      openrouter: "OpenRouter",
      nous: "Nous Portal",
      "xai-oauth": "xAI (Grok)",
      zai: "Z.AI",
      unknown: "Unknown provider"
    };
    return names[id] || id;
  }

  // The email when Hermes knows it, else "Login 2". Only shown when a provider has several logins
  // or an email is known; a single anonymous login stays unlabelled.
  function accountText(c) {
    if (c.account) return c.account;
    return c.loginCount > 1 && c.loginLabel ? c.loginLabel : "";
  }

  function lowestLeft(cards) {
    var best = null;
    (cards || []).forEach(function (c) {
      if (c.status !== "ok") return;
      (c.windows || []).forEach(function (w) {
        if (best === null || w.pctLeft < best.pctLeft) best = { provider: c.provider, pctLeft: w.pctLeft, label: w.label };
      });
    });
    return best;
  }

  // What Hermes itself used for one provider, from its own session history. This is recorded
  // use, not an account limit, so the bar is a share of all Hermes use, never "% left".
  function hermesSummary(h) {
    if (!h || !h["7d"] || !h["30d"]) return null;
    var w = h["7d"], m = h["30d"];
    if (m.tokens === 0) return { empty: true, barPct: 0, line7: "", line30: "" };
    return {
      empty: false,
      barPct: w.tokens > 0 ? Math.max(2, w.sharePct) : 0,
      line7: w.sharePct + "% of Hermes use · " + w.sessions + " sessions · " + formatTokens(w.tokens) + " tokens · " + formatCost(w.costUsd),
      line30: "30 days: " + m.sessions + " sessions · " + formatTokens(m.tokens) + " tokens · " + formatCost(m.costUsd)
    };
  }

  var exported = { accountText: accountText, hermesSummary: hermesSummary, tone: tone, formatReset: formatReset, formatTokens: formatTokens, formatCost: formatCost, lowestLeft: lowestLeft, providerLabel: providerLabel };
  if (typeof module !== "undefined" && module.exports) module.exports = exported;

  var SDK = typeof window !== "undefined" ? window.__HERMES_PLUGIN_SDK__ : null;
  if (!SDK) return; // loaded by node for tests

  // ---------- UI ----------

  var React = SDK.React;
  var h = React.createElement;
  var useState = SDK.hooks.useState;
  var useEffect = SDK.hooks.useEffect;
  var useCallback = SDK.hooks.useCallback;
  var C = SDK.components;
  var BASE = "/api/plugins/hermes-usage-credits";

  function useData(path) {
    var st = useState({ loading: true, data: null, error: null });
    var state = st[0], setState = st[1];
    var load = useCallback(function (extra) {
      setState(function (s) { return { loading: true, data: s.data, error: null }; });
      SDK.fetchJSON(BASE + path + (extra || ""))
        .then(function (data) { setState({ loading: false, data: data, error: null }); })
        .catch(function (err) { setState({ loading: false, data: null, error: String(err && err.message ? err.message : err) }); });
    }, [path]);
    useEffect(function () { load(); }, [path]);
    return [state, load];
  }

  function Bar(props) {
    var w = props.w, now = Date.now() / 1000;
    return h("div", { className: "huc-row" },
      h("div", { className: "huc-row-top" },
        h("span", { className: "huc-label" }, w.label),
        h("span", { className: "huc-pct huc-" + tone(w.pctLeft) }, Math.round(w.pctLeft) + "% left")),
      h("div", { className: "huc-track" },
        h("div", { className: "huc-fill huc-bg-" + tone(w.pctLeft), style: { width: Math.max(2, w.pctLeft) + "%" } })),
      w.resetsAt ? h("div", { className: "huc-reset" }, formatReset(w.resetsAt, now)) : null);
  }

  function HermesUse(props) {
    var s = hermesSummary(props.card.hermes);
    if (!props.ok) return h("div", { className: "huc-hermes huc-hint" }, "Hermes session history could not be read.");
    if (!s) return null;
    return h("div", { className: "huc-hermes" },
      h("div", { className: "huc-row-top" },
        h("span", { className: "huc-label" }, "Used by Hermes · 7 days" + (props.card.hermesScope === "provider" ? " · all logins on this provider" : "")),
        h("span", { className: "huc-hint" }, s.empty ? "none recorded" : "")),
      h("div", { className: "huc-track" },
        h("div", { className: "huc-fill huc-bg-hermes", style: { width: s.barPct + "%" } })),
      s.empty
        ? h("div", { className: "huc-reset" }, "No Hermes sessions recorded for this provider in the last 30 days.")
        : [h("div", { key: "a", className: "huc-reset" }, s.line7), h("div", { key: "b", className: "huc-reset" }, s.line30)]);
  }

  function Card(props) {
    var c = props.card;
    return h("div", { className: "huc-card" },
      h("div", { className: "huc-card-head" },
        h("div", { className: "huc-who" },
          h("span", { className: "huc-title" }, providerLabel(c.provider)),
          accountText(c) ? h("span", { className: "huc-account" }, accountText(c)) : null),
        c.plan ? h("span", { className: "huc-plan" }, c.plan) : null),
      c.status === "ok"
        ? c.windows.map(function (w, i) { return h(Bar, { key: i, w: w }); })
        : h("div", { className: "huc-warn huc-warn-" + c.status }, c.reason || "No data."),
      c.status === "ok" && c.notes && c.notes.length
        ? h("div", { className: "huc-notes" }, c.notes.join(" ")) : null,
      h(HermesUse, { card: c, ok: props.hermesOk }));
  }

  function Limits() {
    var res = useData("/credits");
    var state = res[0], load = res[1];
    var d = state.data;
    return h("div", null,
      h("div", { className: "huc-toolbar" },
        h("span", { className: "huc-hint" }, "Numbers come from the logins Hermes holds, not from other tools on this PC."),
        h(C.Button, { onClick: function () { load("?refresh=true"); }, disabled: state.loading }, state.loading ? "Loading..." : "Refresh")),
      state.error ? h("div", { className: "huc-warn huc-warn-error" }, "Could not load: " + state.error) : null,
      d && d.source === "demo" ? h("div", { className: "huc-demo" }, "Sample data. Not a real account.") : null,
      d && d.authOk === false ? h("div", { className: "huc-warn huc-warn-error" }, "Could not read the Hermes login list. Run `hermes auth list` to check.") : null,
      !d && state.loading ? h("div", { className: "huc-hint" }, "Asking each provider. This takes about 10 to 15 seconds the first time.") : null,
      d && d.cards && d.cards.length === 0 && d.authOk ? h("div", { className: "huc-hint" }, "No logins found. Add one with `hermes auth add`.") : null,
      h("div", { className: "huc-grid" }, ((d && d.cards) || []).map(function (c) { return h(Card, { key: c.cardId || c.provider, card: c, hermesOk: !d || d.hermesUsageOk !== false }); })));
  }

  function Usage() {
    var rs = useState("7d");
    var range = rs[0], setRange = rs[1];
    var res = useData("/usage?range=" + range);
    var state = res[0];
    var d = state.data;
    var ranges = ["24h", "7d", "30d"];
    var maxDaily = 1;
    if (d) d.daily.forEach(function (x) { if (x.tokens > maxDaily) maxDaily = x.tokens; });
    return h("div", null,
      h("div", { className: "huc-toolbar" },
        h("div", { className: "huc-ranges" }, ranges.map(function (r) {
          return h("button", { key: r, className: "huc-range" + (r === range ? " huc-range-on" : ""), onClick: function () { setRange(r); } }, r);
        })),
        h("span", { className: "huc-hint" }, "From Hermes' own session history. Cost is Hermes' estimate.")),
      state.error ? h("div", { className: "huc-warn huc-warn-error" }, "Could not load: " + state.error) : null,
      d ? h("div", null,
        h("div", { className: "huc-stats" },
          h("div", { className: "huc-stat" }, h("div", { className: "huc-stat-n" }, d.totals.sessions), h("div", { className: "huc-stat-l" }, "sessions")),
          h("div", { className: "huc-stat" }, h("div", { className: "huc-stat-n" }, formatTokens(d.totals.tokens)), h("div", { className: "huc-stat-l" }, "tokens")),
          h("div", { className: "huc-stat" }, h("div", { className: "huc-stat-n" }, formatCost(d.totals.costUsd)), h("div", { className: "huc-stat-l" }, "est. cost"))),
        d.totals.sessions === 0 ? h("div", { className: "huc-hint" }, "No sessions in this range.") : null,
        d.daily.length ? h("div", { className: "huc-chart" }, d.daily.map(function (x) {
          return h("div", { key: x.day, className: "huc-col", title: x.day + ": " + formatTokens(x.tokens) + " tokens" },
            h("div", { className: "huc-colbar", style: { height: Math.max(3, (x.tokens / maxDaily) * 100) + "%" } }),
            h("div", { className: "huc-colday" }, x.day.slice(5)));
        })) : null,
        d.providers.length ? h("table", { className: "huc-table" },
          h("thead", null, h("tr", null, ["Provider", "Sessions", "Tokens", "Est. cost"].map(function (t) { return h("th", { key: t }, t); }))),
          h("tbody", null, d.providers.map(function (p) {
            return h("tr", { key: p.provider },
              h("td", null, providerLabel(p.provider)), h("td", null, p.sessions), h("td", null, formatTokens(p.tokens)), h("td", null, formatCost(p.costUsd)));
          }))) : null) : (state.loading ? h("div", { className: "huc-hint" }, "Loading...") : null));
  }

  function Page() {
    var ts = useState("limits");
    var tab = ts[0], setTab = ts[1];
    return h("div", { className: "huc-page" },
      h("div", { className: "huc-tabs" },
        [["limits", "Limits"], ["usage", "Usage"]].map(function (t) {
          return h("button", { key: t[0], className: "huc-tab" + (tab === t[0] ? " huc-tab-on" : ""), onClick: function () { setTab(t[0]); } }, t[1]);
        })),
      tab === "limits" ? h(Limits) : h(Usage));
  }

  function Pill() {
    var st = useState(null);
    var low = st[0], setLow = st[1];
    useEffect(function () {
      var alive = true;
      SDK.fetchJSON(BASE + "/credits").then(function (d) { if (alive) setLow(lowestLeft(d.cards)); }).catch(function () {});
      return function () { alive = false; };
    }, []);
    if (!low) return null;
    return h("a", { href: "/credits", className: "huc-pill huc-pill-" + tone(low.pctLeft), title: providerLabel(low.provider) + ": " + low.label },
      Math.round(low.pctLeft) + "% left");
  }

  window.__HERMES_PLUGINS__.register("hermes-usage-credits", Page);
  if (window.__HERMES_PLUGINS__.registerSlot) window.__HERMES_PLUGINS__.registerSlot("hermes-usage-credits", "header-right", Pill);
})();
