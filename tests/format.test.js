// Run: node --test tests/
const test = require("node:test");
const assert = require("node:assert");
const f = require("../dashboard/dist/index.js");

test("tone thresholds", () => {
  assert.equal(f.tone(5), "low");
  assert.equal(f.tone(10), "mid");
  assert.equal(f.tone(29.9), "mid");
  assert.equal(f.tone(30), "ok");
});

test("formatReset", () => {
  assert.equal(f.formatReset(null, 1000), "");
  assert.equal(f.formatReset(990, 1000), "resetting now");
  assert.equal(f.formatReset(1000 + 30, 1000), "resets in 1m");
  assert.equal(f.formatReset(1000 + 3 * 3600 + 20 * 60, 1000), "resets in 3h 20m");
  assert.equal(f.formatReset(1000 + 4 * 86400 + 5 * 3600, 1000), "resets in 4d 5h");
});

test("formatTokens and formatCost", () => {
  assert.equal(f.formatTokens(950), "950");
  assert.equal(f.formatTokens(70954), "71.0k");
  assert.equal(f.formatTokens(2500000), "2.5M");
  assert.equal(f.formatCost(5.5624), "$5.56");
});

test("accountText: email first, then Login N only when there are several logins", () => {
  assert.equal(f.accountText({ account: "a@example.com", loginCount: 2 }), "a@example.com");
  assert.equal(f.accountText({ account: null, loginLabel: "Login 2", loginCount: 2 }), "Login 2");
  assert.equal(f.accountText({ account: null, loginLabel: "Login 1", loginCount: 1 }), "");
  assert.equal(f.accountText({ loginCount: 1 }), "");
});

test("hermesSummary", () => {
  assert.equal(f.hermesSummary(null), null);
  const none = { "7d": { tokens: 0, sessions: 0, costUsd: 0, sharePct: 0 }, "30d": { tokens: 0, sessions: 0, costUsd: 0, sharePct: 0 } };
  assert.deepEqual(f.hermesSummary(none), { empty: true, barPct: 0, line7: "", line30: "" });
  const some = { "7d": { tokens: 200, sessions: 1, costUsd: 0, sharePct: 20 }, "30d": { tokens: 1800, sessions: 3, costUsd: 1.5, sharePct: 40 } };
  const s = f.hermesSummary(some);
  assert.equal(s.empty, false);
  assert.equal(s.barPct, 20);
  assert.match(s.line7, /20% of Hermes use/);
  assert.match(s.line30, /30 days: 3 sessions/);
  // tiny share still shows a sliver; zero use in 7d shows none
  assert.equal(f.hermesSummary({ ...some, "7d": { tokens: 5, sessions: 1, costUsd: 0, sharePct: 0.3 } }).barPct, 2);
  assert.equal(f.hermesSummary({ ...some, "7d": { tokens: 0, sessions: 0, costUsd: 0, sharePct: 0 } }).barPct, 0);
});

test("lowestLeft ignores cards without numbers", () => {
  const cards = [
    { provider: "a", status: "unverified", windows: [] },
    { provider: "b", status: "ok", windows: [{ label: "x", pctLeft: 40 }, { label: "y", pctLeft: 12 }] },
    { provider: "c", status: "ok", windows: [{ label: "z", pctLeft: 60 }] },
  ];
  assert.deepEqual(f.lowestLeft(cards), { provider: "b", pctLeft: 12, label: "y" });
  assert.equal(f.lowestLeft([{ provider: "a", status: "error", windows: [] }]), null);
});
