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


def _no_inventory():
    raise ImportError("Hermes internals unavailable")  # forces the CLI-only fallback


def _collect(runner, read_rows=lambda: [], read_inventory=_no_inventory, fetch_usage=None):
    """Tests never read the real Hermes session history or credential pool unless they pass fakes."""
    return _real_collect(runner, read_rows, read_inventory, fetch_usage)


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


TWO_LOGINS_AUTH = """anthropic (2 credentials):
  #1  sample-a oauth   id=aaa111 priority=0 sample <-
  #2  sample-b oauth   id=bbb222 priority=1 sample
"""

SECRET = "sk-secret-token-should-never-appear"


def login(cid, index, email=None, status=None, reset=None):
    return {"id": cid, "index": index, "email": email, "source": "manual", "status": status,
            "resetAt": reset, "base_url": None, "_token": SECRET}


def usage_json(session_left, week_left, plan="Max"):
    return {"plan": plan, "details": [], "unavailable_reason": None, "windows": [
        {"label": "Current session", "used_percent": 100 - session_left, "resets_at": "2026-12-02T05:00:00+00:00", "detail": None},
        {"label": "Current week", "used_percent": 100 - week_left, "resets_at": "2026-12-04T05:00:00+00:00", "detail": None}]}


class SeveralLogins(unittest.TestCase):
    def run_collect(self, logins, fetch, usage=None):
        return api.collect_credits(fake_runner(usage or {}), read_inventory=lambda: {"anthropic": logins}, fetch_usage=fetch)

    def test_two_logins_two_cards_with_emails_and_bars(self):
        data = {"aaa111": usage_json(12, 58), "bbb222": usage_json(71, 84, "Pro")}
        out = self.run_collect([login("aaa111", 1, "work@example.com"), login("bbb222", 2, "me@example.com")],
                               lambda p, lg: data[lg["id"]])
        cards = out["cards"]
        self.assertEqual([c["account"] for c in cards], ["work@example.com", "me@example.com"])  # lowest % left first
        self.assertEqual([c["status"] for c in cards], ["ok", "ok"])
        self.assertEqual([w["pctLeft"] for w in cards[0]["windows"]], [12.0, 58.0])
        self.assertEqual([w["pctLeft"] for w in cards[1]["windows"]], [71.0, 84.0])
        self.assertEqual({c["cardId"] for c in cards}, {"anthropic:aaa111", "anthropic:bbb222"})
        self.assertTrue(all(c["loginCount"] == 2 for c in cards))

    def test_each_login_is_read_with_its_own_credential(self):
        seen = []
        self.run_collect([login("aaa111", 1, "a@example.com"), login("bbb222", 2, "b@example.com")],
                         lambda p, lg: seen.append(lg["id"]) or usage_json(50, 50))
        self.assertEqual(sorted(seen), ["aaa111", "bbb222"])

    def test_token_never_reaches_the_response(self):
        out = self.run_collect([login("aaa111", 1, "a@example.com"), login("bbb222", 2)], lambda p, lg: usage_json(40, 40))
        self.assertNotIn(SECRET, json.dumps(out))
        self.assertNotIn("_token", json.dumps(out))

    def test_no_email_falls_back_to_login_number_not_the_raw_label(self):
        out = self.run_collect([login("aaa111", 1, "a@example.com"), login("bbb222", 2, None)], lambda p, lg: usage_json(40, 40))
        second = next(c for c in out["cards"] if c["cardId"] == "anthropic:bbb222")
        self.assertIsNone(second["account"])
        self.assertEqual(second["loginLabel"], "Login 2 · manual login")
        self.assertNotIn("sample-b", json.dumps(out))

    def test_source_hints_are_plain_words_not_raw_sources(self):
        self.assertEqual(api.source_hint("claude_code"), "Claude Code login")
        self.assertEqual(api.source_hint("manual:hermes_pkce"), "Hermes login")
        self.assertEqual(api.source_hint("manual:loopback_pkce"), "browser login")
        self.assertEqual(api.source_hint("weird:thing"), "manual login")
        self.assertEqual(api.source_hint(None), "manual login")

    def test_identical_limits_on_two_logins_are_flagged_as_probably_one_account(self):
        out = self.run_collect([login("aaa111", 1, "a@example.com"), login("bbb222", 2, None)], lambda p, lg: usage_json(77, 40))
        for c in out["cards"]:
            self.assertTrue(any("probably the same account" in n for n in c["notes"]), c["notes"])
        a = next(c for c in out["cards"] if c["account"] == "a@example.com")
        self.assertIn("Login 2", a["notes"][0])

    def test_different_limits_are_not_flagged(self):
        data = {"aaa111": usage_json(12, 58), "bbb222": usage_json(71, 84)}
        out = self.run_collect([login("aaa111", 1, "a@example.com"), login("bbb222", 2, "b@example.com")], lambda p, lg: data[lg["id"]])
        self.assertTrue(all(not c["notes"] for c in out["cards"]))

    def test_exhausted_login_is_limited_with_time_left(self):
        reset = time.time() + 3 * 3600 + 120
        out = self.run_collect([login("aaa111", 1, "a@example.com", "exhausted", reset), login("bbb222", 2, "b@example.com")],
                               lambda p, lg: usage_json(40, 40))
        first = out["cards"][0]
        self.assertEqual((first["status"], first["account"]), ("limited", "a@example.com"))
        self.assertIn("3h", first["reason"])
        self.assertEqual(first["windows"], [])

    def test_exhausted_but_already_reset_is_read_normally(self):
        out = self.run_collect([login("aaa111", 1, "a@example.com", "exhausted", time.time() - 60), login("bbb222", 2, "b@example.com")],
                               lambda p, lg: usage_json(40, 40))
        self.assertEqual({c["status"] for c in out["cards"]}, {"ok"})

    def test_dead_login_asks_for_sign_in(self):
        out = self.run_collect([login("aaa111", 1, "a@example.com", "dead"), login("bbb222", 2, "b@example.com")],
                               lambda p, lg: usage_json(40, 40))
        dead = next(c for c in out["cards"] if c["account"] == "a@example.com")
        self.assertEqual(dead["status"], "error")
        self.assertIn("hermes auth add anthropic", dead["reason"])

    def test_one_login_failing_does_not_hide_the_other(self):
        def fetch(p, lg):
            if lg["id"] == "aaa111":
                raise RuntimeError("boom")
            return usage_json(40, 40)
        out = self.run_collect([login("aaa111", 1, "a@example.com"), login("bbb222", 2, "b@example.com")], fetch)
        self.assertEqual({c["account"]: c["status"] for c in out["cards"]}, {"a@example.com": "error", "b@example.com": "ok"})

    def test_provider_without_a_reader_is_unsupported_per_login(self):
        out = self.run_collect([login("aaa111", 1, "a@example.com"), login("bbb222", 2, "b@example.com")], lambda p, lg: None)
        self.assertEqual({c["status"] for c in out["cards"]}, {"unsupported"})

    def test_unreadable_pool_falls_back_to_cli_and_shows_no_numbers_for_two_logins(self):
        out = api.collect_credits(fake_runner({}, auth=TWO_LOGINS_AUTH), read_inventory=_no_inventory)
        self.assertEqual([(c["status"], c["windows"]) for c in out["cards"]], [("unverified", [])])

    def test_inventory_path_never_runs_the_slow_auth_list(self):
        run = fake_runner({"anthropic": (0, USAGE_OK)})
        api.collect_credits(run, read_inventory=lambda: {"anthropic": [login("aaa111", 1, "a@example.com")]})
        self.assertNotIn(["auth", "list"], run.calls)

    def test_one_login_uses_hermes_usage_and_shows_its_email(self):
        out = self.run_collect([login("aaa111", 1, "solo@example.com")], lambda p, lg: self.fail("not per-login"),
                               usage={"anthropic": (0, USAGE_OK)})
        (card,) = out["cards"]
        self.assertEqual((card["status"], card["account"], card["loginCount"]), ("ok", "solo@example.com", 1))
        self.assertEqual([w["pctLeft"] for w in card["windows"]], [74.0, 63.0])

    def test_one_exhausted_login_is_limited_without_calling_hermes_usage(self):
        run = fake_runner({})
        out = api.collect_credits(run, read_inventory=lambda: {
            "openai-codex": [login("ccc333", 1, "solo@example.com", "exhausted", time.time() + 2 * 3600 + 60)]})
        (card,) = out["cards"]
        self.assertEqual((card["status"], card["account"]), ("limited", "solo@example.com"))
        self.assertIn("2h", card["reason"])
        self.assertFalse([a for a in run.calls if a[0] == "usage"])

    def test_no_logins_at_all(self):
        out = api.collect_credits(fake_runner({}), read_inventory=lambda: {})
        self.assertEqual((out["cards"], out["authOk"]), ([], True))

    def test_hermes_use_is_marked_provider_wide_with_several_logins(self):
        out = self.run_collect([login("aaa111", 1, "a@example.com"), login("bbb222", 2, "b@example.com")], lambda p, lg: usage_json(40, 40))
        self.assertEqual({c["hermesScope"] for c in out["cards"]}, {"provider"})
        single = api.collect_credits(fake_runner({"anthropic": (0, USAGE_OK)}))
        self.assertEqual(next(c for c in single["cards"] if c["provider"] == "anthropic")["hermesScope"], "login")


class Emails(unittest.TestCase):
    def jwt(self, claims):
        import base64
        enc = lambda d: base64.urlsafe_b64encode(json.dumps(d).encode()).decode().rstrip("=")
        return f"{enc({'alg': 'none'})}.{enc(claims)}.sig"

    def test_email_claims(self):
        self.assertEqual(api._jwt_email(self.jwt({"email": "a@example.com"})), "a@example.com")
        self.assertEqual(api._jwt_email(self.jwt({"https://api.openai.com/profile": {"email": "b@example.com"}})), "b@example.com")

    def test_not_an_email_or_not_a_jwt(self):
        self.assertIsNone(api._jwt_email(self.jwt({"email": "nope"})))
        self.assertIsNone(api._jwt_email("not-a-jwt"))
        self.assertIsNone(api._jwt_email(None))


class Xai(unittest.TestCase):
    def test_reason_matches_opencode_and_has_no_numbers(self):
        c = api.build_card("xai-oauth", 1, 1, "")
        self.assertEqual(c["status"], "unsupported")
        self.assertEqual(c["windows"], [])
        self.assertIn("prepaid API credits, not a Grok subscription's allowance", c["reason"])

    def test_other_providers_keep_the_generic_reason(self):
        self.assertIn("hermes usage --provider nous", api.build_card("nous", 1, 1, "")["reason"])


class Demo(unittest.TestCase):
    def test_demo_uses_only_made_up_emails(self):
        accounts = [c["account"] for c in api.demo_credits()["cards"] if c["account"]]
        self.assertGreaterEqual(len(accounts), 4)
        self.assertTrue(all(a.endswith("@example.com") for a in accounts))

    def test_demo_shows_two_logins_for_a_provider_and_an_xai_bar(self):
        cards = api.demo_credits()["cards"]
        self.assertEqual(sum(1 for c in cards if c["provider"] == "anthropic"), 2)
        xai = next(c for c in cards if c["provider"] == "xai-oauth")
        self.assertEqual(xai["windows"], [])
        self.assertGreater(xai["hermes"]["7d"]["tokens"], 0)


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
