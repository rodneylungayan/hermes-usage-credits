"""Backend tests. Run with the Python that runs Hermes (needs fastapi):
    python -m unittest discover -s tests -v
No real accounts are touched: the hermes runner is mocked.
"""
import importlib.util
import json
import pathlib
import time
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("plugin_api", ROOT / "dashboard" / "plugin_api.py")
api = importlib.util.module_from_spec(spec)
spec.loader.exec_module(api)

_real_collect = api.collect_credits


def _collect(runner, read_rows=lambda: []):
    """Tests never read the real Hermes session history unless they pass rows."""
    return _real_collect(runner, read_rows)


api.collect_credits = _collect

AUTH_LIST = """anthropic (1 credentials):
  #1  sample-login-a       oauth   id=aaa111 priority=0 sample <-

nous (1 credentials):
  #1  someone@example.com oauth   id=bbb222 priority=0 sample <-

openai-codex (2 credentials):
  #1  first   oauth   id=111111 priority=0 x <-
  #2  second  oauth   id=222222 priority=1 x

xai-oauth (1 credentials):
  #1  sample-login-b       oauth   id=ccc333 priority=0 sample <-
"""

USAGE_OK = json.dumps({
    "provider": "anthropic", "plan": "Max", "unavailable_reason": None,
    "windows": [
        {"label": "Current session", "used_percent": 26.0, "resets_at": "2026-12-02T05:00:00+00:00", "detail": None},
        {"label": "Current week", "used_percent": 37.0, "resets_at": "2026-12-04T05:00:00+00:00", "detail": None},
    ],
    "details": ["Banked resets: 2", "contact me@example.com"],
})


def fake_runner(usage_by_provider, auth=AUTH_LIST):
    calls = []

    def run(args, timeout):
        calls.append(args)
        if args[:2] == ["auth", "list"]:
            return 0, auth
        if args[0] == "usage":
            return usage_by_provider.get(args[2], (1, ""))
        return 1, ""

    run.calls = calls
    return run


class ParseAuth(unittest.TestCase):
    def test_counts_per_provider(self):
        self.assertEqual(api.parse_auth_list(AUTH_LIST),
                         {"anthropic": 1, "nous": 1, "openai-codex": 2, "xai-oauth": 1})

    def test_empty(self):
        self.assertEqual(api.parse_auth_list(""), {})


LIMITED_AUTH = """openai-codex (1 credentials):
  #1  sample-login-a oauth   id=aaa111 priority=0 loopback_pkce rate-limited usage_limit_reached (429) (2h 52m left)

anthropic (1 credentials):
  #1  sample-login-b oauth   id=bbb222 priority=0 sample <-
"""


class RateLimited(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(api.parse_auth_limited(LIMITED_AUTH), {"openai-codex": "2h 52m"})
        self.assertEqual(api.parse_auth_limited(AUTH_LIST), {})

    def test_limited_card_has_no_numbers_and_is_first(self):
        run = fake_runner({"anthropic": (0, USAGE_OK)}, auth=LIMITED_AUTH)
        out = api.collect_credits(run)
        first = out["cards"][0]
        self.assertEqual(first["provider"], "openai-codex")
        self.assertEqual(first["status"], "limited")
        self.assertEqual(first["windows"], [])
        self.assertIn("2h 52m", first["reason"])
        # No pointless usage call for a login Hermes already marked as out of quota.
        self.assertNotIn("openai-codex", [a[2] for a in run.calls if a[0] == "usage"])

    def test_limited_output_has_no_label(self):
        out = json.dumps(api.collect_credits(fake_runner({}, auth=LIMITED_AUTH)))
        for secret in ("sample-login-a", "aaa111", "sample-login-b"):
            self.assertNotIn(secret, out)


class BuildCard(unittest.TestCase):
    def test_ok_converts_used_to_left(self):
        c = api.build_card("anthropic", 1, 0, USAGE_OK)
        self.assertEqual(c["status"], "ok")
        self.assertEqual([w["pctLeft"] for w in c["windows"]], [74.0, 63.0])
        self.assertEqual(c["plan"], "Max")
        self.assertIsInstance(c["windows"][0]["resetsAt"], float)

    def test_notes_drop_email_like_text(self):
        c = api.build_card("anthropic", 1, 0, USAGE_OK)
        self.assertEqual(c["notes"], ["Banked resets: 2"])

    def test_percent_is_clamped(self):
        bad = json.dumps({"windows": [{"label": "x", "used_percent": 140}, {"label": "y", "used_percent": -5}]})
        c = api.build_card("p", 1, 0, bad)
        self.assertEqual([w["pctLeft"] for w in c["windows"]], [0.0, 100.0])

    def test_multiple_credentials_show_no_numbers(self):
        c = api.build_card("openai-codex", 2, 0, USAGE_OK)
        self.assertEqual(c["status"], "unverified")
        self.assertEqual(c["windows"], [])
        self.assertIsNone(c["plan"])

    def test_exit_1_is_unsupported_not_zero(self):
        c = api.build_card("nous", 1, 1, "")
        self.assertEqual(c["status"], "unsupported")
        self.assertEqual(c["windows"], [])

    def test_timeout_is_error(self):
        self.assertEqual(api.build_card("p", 1, -1, "")["status"], "error")

    def test_garbage_is_error(self):
        self.assertEqual(api.build_card("p", 1, 0, "not json")["status"], "error")
        self.assertEqual(api.build_card("p", 1, 0, "[]")["status"], "error")

    def test_unavailable_reason_is_shown(self):
        out = json.dumps({"windows": [], "unavailable_reason": "Plan has no limits"})
        c = api.build_card("p", 1, 0, out)
        self.assertEqual(c["status"], "unsupported")
        self.assertEqual(c["reason"], "Plan has no limits")


class CollectCredits(unittest.TestCase):
    def test_end_to_end_with_mock(self):
        run = fake_runner({"anthropic": (0, USAGE_OK)})
        out = api.collect_credits(run)
        by = {c["provider"]: c for c in out["cards"]}
        self.assertEqual(by["anthropic"]["status"], "ok")
        self.assertEqual(by["openai-codex"]["status"], "unverified")
        self.assertEqual(by["nous"]["status"], "unsupported")
        # Providers with two logins are never queried: no number can be tied to one.
        queried = [a[2] for a in run.calls if a[0] == "usage"]
        self.assertNotIn("openai-codex", queried)
        self.assertEqual(out["cards"][0]["provider"], "anthropic")  # cards with numbers first

    def test_no_label_or_email_leaks_into_output(self):
        out = json.dumps(api.collect_credits(fake_runner({"anthropic": (0, USAGE_OK)})))
        for secret in ("someone@example.com", "me@example.com", "aaa111", "sample-login-a", "first", "second"):
            self.assertNotIn(secret, out)

    def test_auth_list_failure(self):
        def run(args, timeout):
            return 1, ""
        out = api.collect_credits(run)
        self.assertFalse(out["authOk"])
        self.assertEqual(out["cards"], [])


NOW2 = 1_800_000_000.0


def hrows():
    day = 86400
    return [
        {"started_at": NOW2 - 3600, "billing_provider": "anthropic", "input_tokens": 600, "output_tokens": 200, "estimated_cost_usd": 0.5},
        {"started_at": NOW2 - 2 * day, "billing_provider": "xai", "input_tokens": 150, "output_tokens": 50, "estimated_cost_usd": None},
        {"started_at": NOW2 - 20 * day, "billing_provider": "anthropic", "input_tokens": 900, "output_tokens": 100, "estimated_cost_usd": 1.0},
    ]


class HermesUsage(unittest.TestCase):
    def cards(self):
        return [{"provider": "anthropic"}, {"provider": "xai-oauth"}, {"provider": "nous"}]

    def test_attaches_use_and_share(self):
        cards = self.cards()
        api.attach_hermes_usage(cards, hrows(), NOW2)
        a, x, n = (c["hermes"] for c in cards)
        self.assertEqual(a["7d"], {"sessions": 1, "tokens": 800, "costUsd": 0.5, "sharePct": 80.0})
        self.assertEqual(a["30d"]["tokens"], 1800)  # includes the 20-day-old session
        self.assertEqual(x["7d"]["tokens"], 200)    # "xai" billing name maps to the xai-oauth login
        self.assertEqual(x["7d"]["sharePct"], 20.0)
        self.assertEqual(n["7d"], {"sessions": 0, "tokens": 0, "costUsd": 0.0, "sharePct": 0.0})

    def test_no_history_gives_zero_not_error(self):
        cards = self.cards()
        api.attach_hermes_usage(cards, [], NOW2)
        self.assertEqual(cards[0]["hermes"]["7d"]["sharePct"], 0.0)

    def test_collect_includes_hermes_use_on_cards_without_limits(self):
        out = api.collect_credits(fake_runner({"anthropic": (0, USAGE_OK)}), read_rows=lambda: [
            {"started_at": time.time() - 60, "billing_provider": "xai-oauth", "input_tokens": 10, "output_tokens": 5, "estimated_cost_usd": 0.0}])
        by = {c["provider"]: c for c in out["cards"]}
        self.assertEqual(by["xai-oauth"]["status"], "unsupported")
        self.assertEqual(by["xai-oauth"]["hermes"]["7d"]["tokens"], 15)
        self.assertTrue(out["hermesUsageOk"])

    def test_unreadable_history_keeps_limits(self):
        def boom():
            raise RuntimeError("db locked")
        out = api.collect_credits(fake_runner({"anthropic": (0, USAGE_OK)}), read_rows=boom)
        self.assertFalse(out["hermesUsageOk"])
        self.assertEqual({c["provider"]: c["status"] for c in out["cards"]}["anthropic"], "ok")
        self.assertEqual(out["cards"][0]["hermes"]["7d"]["tokens"], 0)


class Sorting(unittest.TestCase):
    def test_lowest_left_first_then_no_data(self):
        def ok(name, left):
            return {"provider": name, "status": "ok", "windows": [{"pctLeft": left}]}
        cards = [
            {"provider": "z", "status": "unsupported", "windows": []},
            ok("b", 60.0), ok("a", 12.0),
        ]
        self.assertEqual([c["provider"] for c in api.sort_cards(cards)], ["a", "b", "z"])


class Usage(unittest.TestCase):
    NOW = 1_800_000_000.0

    def rows(self):
        day = 86400
        return [
            {"started_at": self.NOW - 3600, "billing_provider": "anthropic", "input_tokens": 1000, "output_tokens": 500, "estimated_cost_usd": 0.5},
            {"started_at": self.NOW - 2 * day, "billing_provider": "anthropic", "input_tokens": 200, "output_tokens": 100, "estimated_cost_usd": None},
            {"started_at": self.NOW - 10 * day, "billing_provider": None, "input_tokens": 50, "output_tokens": 50, "estimated_cost_usd": 0.1},
            {"started_at": self.NOW - 40 * day, "billing_provider": "openrouter", "input_tokens": 9, "output_tokens": 9, "estimated_cost_usd": 9.0},
        ]

    def test_24h(self):
        u = api.aggregate_usage(self.rows(), 1, self.NOW)
        self.assertEqual(u["totals"], {"sessions": 1, "tokens": 1500, "costUsd": 0.5})

    def test_7d_and_30d(self):
        self.assertEqual(api.aggregate_usage(self.rows(), 7, self.NOW)["totals"]["sessions"], 2)
        u = api.aggregate_usage(self.rows(), 30, self.NOW)
        self.assertEqual(u["totals"]["sessions"], 3)
        self.assertEqual({p["provider"] for p in u["providers"]}, {"anthropic", "unknown"})
        self.assertEqual(u["providers"][0]["provider"], "anthropic")  # most tokens first

    def test_bad_rows_are_skipped(self):
        u = api.aggregate_usage([{"started_at": None}, {"started_at": self.NOW + 10 * 86400}], 30, self.NOW)
        self.assertEqual(u["totals"]["sessions"], 0)


if __name__ == "__main__":
    unittest.main()
