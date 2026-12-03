"""hermes-usage-credits: backend routes, mounted at /api/plugins/hermes-usage-credits/.

What it does
  GET /credits  One card per provider Hermes is logged in to: % left, reset times.
  GET /usage    Tokens, cost and sessions from Hermes' own session history.

Safety rules
  * Credentials never leave Hermes. Limits come from Hermes' own `hermes usage`
    command, run inside this process. The browser only receives numbers.
  * Credential labels (they can be email addresses) are never returned.
  * `hermes usage` reports per provider, not per pooled credential. If a provider
    has more than one credential we cannot prove which one the numbers belong to,
    so we show a warning and no numbers.

Set HERMES_USAGE_CREDITS_DEMO=1 to serve made-up sample data (for screenshots).
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from typing import Any, Callable, Optional

from fastapi import APIRouter

router = APIRouter()

USAGE_TIMEOUT_S = 90  # `hermes` is slow to start on some machines (16 to 87 s seen for `auth list`)
CACHE_TTL_S = 60
STATUS_OK = "ok"
STATUS_UNSUPPORTED = "unsupported"
STATUS_UNVERIFIED = "unverified"
STATUS_ERROR = "error"
STATUS_LIMITED = "limited"

# Runner: (args) -> (exit_code, stdout). Replaced in tests.
Runner = Callable[[list[str], int], tuple[int, str]]


# ---------------------------------------------------------------- hermes runner

def _hermes_argv() -> list[str]:
    exe = shutil.which("hermes")
    if exe:
        return [exe]
    return [sys.executable, "-m", "hermes_cli.main"]


def run_hermes(args: list[str], timeout: int = USAGE_TIMEOUT_S) -> tuple[int, str]:
    """Run a hermes subcommand. Returns (exit_code, stdout); exit_code -1 on timeout/launch failure."""
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        proc = subprocess.run(
            _hermes_argv() + args,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            creationflags=flags,
            stdin=subprocess.DEVNULL,
        )
    except (subprocess.TimeoutExpired, OSError):
        return -1, ""
    return proc.returncode, proc.stdout or ""


# ---------------------------------------------------------------- parsing

_AUTH_HEADER = re.compile(r"^(?P<provider>[A-Za-z0-9._-]+) \((?P<n>\d+) credentials?\):\s*$")


def parse_auth_list(text: str) -> dict[str, int]:
    """`hermes auth list` -> {provider: credential_count}. Labels are ignored on purpose."""
    found: dict[str, int] = {}
    for line in text.splitlines():
        m = _AUTH_HEADER.match(line.strip())
        if m:
            found[m.group("provider")] = int(m.group("n"))
    return found


_LIMITED = re.compile(r"rate-limited\s+(?P<why>[\w-]+)\s+\((?P<code>\d+)\)(?:\s+\((?P<left>[\w ]+?) left\))?")


def parse_auth_limited(text: str) -> dict[str, Optional[str]]:
    """Providers whose (only) login Hermes has marked rate-limited -> time left, e.g. "2h 52m".

    Hermes sets this flag itself after a 429. Labels are ignored on purpose.
    """
    found: dict[str, Optional[str]] = {}
    current = None
    for line in text.splitlines():
        m = _AUTH_HEADER.match(line.strip())
        if m:
            current = m.group("provider")
            continue
        lim = _LIMITED.search(line)
        if current and lim:
            found[current] = lim.group("left")
    return found


def _parse_iso(value: Any) -> Optional[float]:
    if not isinstance(value, str) or not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _clean_text(value: Any, limit: int = 200) -> Optional[str]:
    """Plain, short text only. Drops anything that looks like an email address."""
    if not isinstance(value, str):
        return None
    text = " ".join(value.split())
    if not text or "@" in text:
        return None
    return text[:limit]


# Why a provider shows no "% left", in plain words (same wording as opencode-credits).
NO_LIMIT_REASONS = {
    "xai-oauth": (
        "xAI's billing API only reports prepaid API credits, not a Grok subscription's "
        "allowance, so % left can't be read for a subscription."
    ),
}
NO_LIMIT_REASONS["xai"] = NO_LIMIT_REASONS["xai-oauth"]


def no_limit_reason(provider: str) -> str:
    return NO_LIMIT_REASONS.get(provider) or (
        "Hermes gave no limit data for this provider. It may not support it, or the "
        f"read failed. Check with: hermes usage --provider {provider}"
    )


def build_card(
    provider: str, credentials: int, code: int, stdout: str,
    *, account: Optional[str] = None, card_id: Optional[str] = None,
    login_label: Optional[str] = None, login_count: int = 1,
) -> dict[str, Any]:
    card: dict[str, Any] = {
        "provider": provider,
        "cardId": card_id or provider,
        "account": account,          # an email, when one is known for this login
        "loginLabel": login_label,   # "Login 2" when no email is known
        "loginCount": login_count,   # how many logins Hermes holds for this provider
        "status": STATUS_ERROR,
        "plan": None,
        "windows": [],
        "notes": [],
        "reason": None,
        "credentials": credentials,
    }
    if credentials > 1:
        card["status"] = STATUS_UNVERIFIED
        card["reason"] = (
            f"Hermes has {credentials} logins for this provider, and its usage "
            "command does not say which one the numbers belong to. Numbers hidden."
        )
        return card
    if code == -1:
        card["reason"] = "Hermes did not answer in time. Try again."
        return card
    if code != 0:
        card["status"] = STATUS_UNSUPPORTED
        card["reason"] = no_limit_reason(provider)
        return card
    try:
        data = json.loads(stdout)
    except ValueError:
        card["reason"] = "Hermes returned something this page could not read."
        return card
    if not isinstance(data, dict):
        card["reason"] = "Hermes returned something this page could not read."
        return card

    card["plan"] = _clean_text(data.get("plan"), 40)
    reason = _clean_text(data.get("unavailable_reason"))
    windows = []
    for w in data.get("windows") or []:
        if not isinstance(w, dict):
            continue
        used = w.get("used_percent")
        if not isinstance(used, (int, float)) or isinstance(used, bool):
            continue
        windows.append({
            "label": _clean_text(w.get("label"), 40) or "Limit",
            "pctLeft": round(max(0.0, min(100.0, 100.0 - float(used))), 1),
            "resetsAt": _parse_iso(w.get("resets_at")),
            "detail": _clean_text(w.get("detail")),
        })
    card["notes"] = [t for t in (_clean_text(d) for d in data.get("details") or []) if t][:3]
    if not windows:
        card["status"] = STATUS_UNSUPPORTED
        card["reason"] = reason or "Hermes returned no limit windows for this provider."
        return card
    card["status"] = STATUS_OK
    card["windows"] = windows
    return card


def build_limited_card(provider: str, left: Optional[str], **who: Any) -> dict[str, Any]:
    back = f" It should be back in about {left}." if left else ""
    card = build_card(provider, 1, 1, "", **who)
    card["status"] = STATUS_LIMITED
    card["reason"] = "Out of quota right now: Hermes marked this login as rate-limited (usage limit reached)." + back
    return card


def _lowest(card: dict[str, Any]) -> float:
    if card["status"] == STATUS_LIMITED:
        return -1.0  # most urgent: show first
    if card["status"] != STATUS_OK or not card["windows"]:
        return 1e9
    return min(w["pctLeft"] for w in card["windows"])


def sort_cards(cards: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Lowest % left first; providers without numbers go last, by name."""
    return sorted(cards, key=lambda c: (_lowest(c), c["provider"], c.get("cardId", "")))


# ---------------------------------------------------------------- credits

_cache: dict[str, Any] = {"at": 0.0, "value": None}
_lock: Optional[asyncio.Lock] = None


HERMES_RANGES = {"7d": 7, "30d": 30}
_PROVIDER_ALIAS = {"xai": "xai-oauth"}  # billing names that mean a login Hermes lists under another id


def hermes_usage_by_provider(rows: list[dict[str, Any]], now: Optional[float] = None) -> dict[str, Any]:
    """What Hermes itself used, per provider: {range: {provider: {sessions, tokens, costUsd}}} + totals."""
    out: dict[str, Any] = {}
    for label, days in HERMES_RANGES.items():
        agg = aggregate_usage(rows, days, now)
        per: dict[str, dict[str, Any]] = {}
        for p in agg["providers"]:
            name = _PROVIDER_ALIAS.get(p["provider"], p["provider"])
            cur = per.setdefault(name, {"sessions": 0, "tokens": 0, "costUsd": 0.0})
            cur["sessions"] += p["sessions"]
            cur["tokens"] += p["tokens"]
            cur["costUsd"] = round(cur["costUsd"] + p["costUsd"], 4)
        out[label] = {"providers": per, "totalTokens": agg["totals"]["tokens"]}
    return out


def attach_hermes_usage(cards: list[dict[str, Any]], rows: list[dict[str, Any]], now: Optional[float] = None) -> None:
    """Adds card["hermes"] = {range: {sessions, tokens, costUsd, sharePct}} to every card.

    sharePct is this provider's share of everything Hermes used in that range. It is
    Hermes' own recorded use, not an account limit, and the page labels it that way.
    """
    usage = hermes_usage_by_provider(rows, now)
    for c in cards:
        c["hermes"] = {}
        # Hermes records use per provider, not per login, so with several logins it is shared.
        c["hermesScope"] = "provider" if c.get("loginCount", 1) > 1 else "login"
        for label, block in usage.items():
            mine = block["providers"].get(c["provider"], {"sessions": 0, "tokens": 0, "costUsd": 0.0})
            total = block["totalTokens"]
            c["hermes"][label] = {
                **mine,
                "sharePct": round(100.0 * mine["tokens"] / total, 1) if total else 0.0,
            }


# ---------------------------------------------------------------- several logins on one provider
#
# `hermes usage` answers per provider, so with two logins it can't say which one a number
# belongs to. For those providers the backend reads each login on its own, with Hermes' own
# read-only per-credential reader (agent.account_usage.fetch_account_usage). The token is used
# inside that call only. It is never put on a card, in a log or in a response.

def _jwt_email(token: Any) -> Optional[str]:
    """The email claim of a JWT, unverified. Only the email is returned, never the token."""
    import base64

    if not isinstance(token, str) or token.count(".") < 2:
        return None
    try:
        body = token.split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
    except Exception:
        return None
    if not isinstance(claims, dict):
        return None
    profile = claims.get("https://api.openai.com/profile")
    for value in (claims.get("email"), profile.get("email") if isinstance(profile, dict) else None):
        if isinstance(value, str) and "@" in value:
            return value.strip()[:120]
    return None


def claude_code_email() -> Optional[str]:
    """The account Claude Code is signed in as (`claude auth status --json`), if it is installed."""
    exe = shutil.which("claude")
    if not exe:
        return None
    try:
        proc = subprocess.run(
            [exe, "auth", "status", "--json"], capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=10, stdin=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        email = json.loads(proc.stdout or "{}").get("email")
    except (OSError, ValueError, subprocess.TimeoutExpired, AttributeError):
        return None
    return email.strip()[:120] if isinstance(email, str) and "@" in email else None


def _epoch(value: Any) -> Optional[float]:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    return _parse_iso(value)


def _left_text(reset_epoch: Optional[float], now: float) -> Optional[str]:
    if reset_epoch is None or reset_epoch <= now:
        return None
    minutes = int((reset_epoch - now) // 60)
    h, m = divmod(max(1, minutes), 60)
    return f"{h // 24}d {h % 24}h" if h >= 48 else (f"{h}h {m}m" if h else f"{m}m")


def read_pool_logins(providers: list[str]) -> dict[str, list[dict[str, Any]]]:
    """Each login Hermes holds for these providers. `_token` stays inside this process."""
    from agent.credential_pool import load_pool

    claude_email: list[Optional[str]] = []
    out: dict[str, list[dict[str, Any]]] = {}
    for provider in providers:
        logins = []
        for index, entry in enumerate(load_pool(provider).entries(), start=1):
            label = getattr(entry, "label", "") or ""
            email = label.strip()[:120] if "@" in label else _jwt_email(getattr(entry, "access_token", None))
            if not email and provider == "anthropic" and getattr(entry, "source", "") == "claude_code":
                if not claude_email:
                    claude_email.append(claude_code_email())
                email = claude_email[0]
            logins.append({
                "id": str(entry.id), "index": index, "email": email, "source": str(entry.source),
                "status": getattr(entry, "last_status", None),
                "resetAt": getattr(entry, "last_error_reset_at", None),
                "base_url": getattr(entry, "base_url", None),
                "_token": getattr(entry, "runtime_api_key", "") or "",
            })
        out[provider] = logins
    return out


def fetch_login_usage(provider: str, login: dict[str, Any]) -> Optional[dict[str, Any]]:
    """One login's limits as the same JSON shape `hermes usage --json` prints, or None."""
    from agent.account_usage import fetch_account_usage

    if not login.get("_token"):
        return None
    snap = fetch_account_usage(
        provider, base_url=login.get("base_url"), api_key=login["_token"],
        read_only=True, identity_id=login["id"],
    )
    if snap is None:
        return None
    return {
        "plan": snap.plan,
        "unavailable_reason": snap.unavailable_reason,
        "details": list(snap.details),
        "windows": [
            {"label": w.label, "used_percent": w.used_percent, "detail": w.detail,
             "resets_at": w.reset_at.isoformat() if w.reset_at else None}
            for w in snap.windows
        ],
    }


_SOURCE_HINTS = (
    ("claude_code", "Claude Code login"),
    ("hermes_pkce", "Hermes login"),
    ("loopback_pkce", "browser login"),
    ("device_code", "device login"),
    ("env:", "environment key"),
)


def source_hint(source: Any) -> str:
    """A plain word for how a login was added. Never the raw source string."""
    text = str(source or "")
    return next((word for key, word in _SOURCE_HINTS if key in text), "manual login")


def flag_identical_logins(cards: list[dict[str, Any]]) -> None:
    """Two logins of one provider that return exactly the same limits are probably one account.

    Each login is read with its own token, so the numbers are right for each. But identical
    windows and reset times mean the page is showing the same account twice, and says so.
    """
    groups: dict[tuple, list[dict[str, Any]]] = {}
    for c in cards:
        if c["status"] == STATUS_OK and c["windows"] and c.get("loginCount", 1) > 1:
            sig = (c["provider"], tuple((w["label"], w["pctLeft"], round((w["resetsAt"] or 0) / 60)) for w in c["windows"]))
            groups.setdefault(sig, []).append(c)
    for same in groups.values():
        if len(same) < 2:
            continue
        for c in same:
            others = [o.get("account") or o.get("loginLabel") or "the other login" for o in same if o is not c]
            c["notes"] = [*c["notes"], f"Same limits as {', '.join(others)}. These logins are probably the same account."][:4]


def login_card(provider: str, login: dict[str, Any], count: int, fetch_usage: Callable, now: float) -> dict[str, Any]:
    email = login.get("email")
    who = {
        "account": email, "card_id": f"{provider}:{login['id']}", "login_count": count,
        "login_label": None if email else f"Login {login['index']} · {source_hint(login.get('source'))}",
    }
    reset = _epoch(login.get("resetAt"))
    if login.get("status") == "dead":
        card = build_card(provider, 1, 1, "", **who)
        card["status"] = STATUS_ERROR
        card["reason"] = f"Hermes marked this login as signed out. Sign in again with: hermes auth add {provider}"
        return card
    if login.get("status") == "exhausted" and (reset is None or reset > now):
        return build_limited_card(provider, _left_text(reset, now), **who)
    try:
        data = fetch_usage(provider, login)
    except Exception:
        return build_card(provider, 1, -1, "", **who)
    if data is None:
        return build_card(provider, 1, 1, "", **who)
    return build_card(provider, 1, 0, json.dumps(data), **who)


def read_pool_inventory() -> dict[str, list[dict[str, Any]]]:
    """Every login Hermes holds, by provider, read in-process (no slow `hermes auth list`)."""
    from agent.credential_pool import read_credential_pool

    pool = read_credential_pool(None)
    return read_pool_logins(sorted(k for k, v in pool.items() if isinstance(v, list) and v))


def collect_credits(
    runner: Runner = run_hermes,
    read_rows: Optional[Callable[[], list[dict[str, Any]]]] = None,
    read_inventory: Optional[Callable[[], dict[str, list[dict[str, Any]]]]] = None,
    fetch_usage: Optional[Callable[[str, dict[str, Any]], Optional[dict[str, Any]]]] = None,
) -> dict[str, Any]:
    """Blocking. Run it in a worker thread.

    Preferred path: read the login inventory in-process. A provider with one login is read with
    `hermes usage` (it refreshes an expired token); a provider with several is read login by
    login. If Hermes' internals can't be imported (older Hermes), fall back to the CLI only:
    `hermes auth list` for the counts, and a provider with several logins shows no numbers.
    """
    from concurrent.futures import ThreadPoolExecutor

    read_rows = read_rows or read_session_rows
    read_inventory = read_inventory or read_pool_inventory
    fetch_usage = fetch_usage or fetch_login_usage
    now = time.time()
    cards: list[dict[str, Any]] = []
    jobs: list[Callable[[], dict[str, Any]]] = []

    def cli_card(p: str, n: int, **who: Any) -> dict[str, Any]:
        c, out = runner(["usage", "--provider", p, "--json"], USAGE_TIMEOUT_S)
        return build_card(p, n, c, out, **who)

    try:
        inventory: Optional[dict[str, list[dict[str, Any]]]] = read_inventory()
    except Exception:
        inventory = None

    if inventory is not None:
        auth_ok = True
        for p, own in inventory.items():
            if len(own) > 1:
                jobs += [lambda p=p, lg=lg, k=len(own): login_card(p, lg, k, fetch_usage, now) for lg in own]
            elif len(own) == 1:
                lg = own[0]
                reset = _epoch(lg.get("resetAt"))
                who = {"account": lg.get("email")}
                if lg.get("status") == "exhausted" and (reset is None or reset > now):
                    cards.append(build_limited_card(p, _left_text(reset, now), **who))
                elif lg.get("status") == "dead":
                    cards.append(login_card(p, lg, 1, fetch_usage, now))
                else:
                    jobs.append(lambda p=p, who=who: cli_card(p, 1, **who))
    else:
        code, text = runner(["auth", "list"], USAGE_TIMEOUT_S)
        auth_ok = code == 0
        providers = parse_auth_list(text) if auth_ok else {}
        limited = parse_auth_limited(text) if auth_ok else {}
        for p, n in providers.items():
            if n > 1:  # can't read each login: never show numbers we can't tie to one
                cards.append(build_card(p, n, 0, ""))
            elif p in limited:
                cards.append(build_limited_card(p, limited[p]))
            else:
                jobs.append(lambda p=p, n=n: cli_card(p, n))
    # Parallel: each provider call takes several seconds.
    if jobs:
        with ThreadPoolExecutor(max_workers=min(8, len(jobs))) as pool:
            cards += [f.result() for f in [pool.submit(j) for j in jobs]]
    flag_identical_logins(cards)
    try:
        rows = read_rows()
        hermes_ok = True
    except Exception:  # history unreadable: limits still show, the usage bars say so
        rows, hermes_ok = [], False
    attach_hermes_usage(cards, rows)
    return {
        "source": "hermes",
        "fetchedAt": time.time(),
        "authOk": auth_ok,
        "hermesUsageOk": hermes_ok,
        "cards": sort_cards(cards),
    }


def demo_credits() -> dict[str, Any]:
    now = time.time()

    def ok(provider: str, windows: list, plan: Optional[str] = None, notes: tuple = (), **who: Any) -> dict[str, Any]:
        data = {"plan": plan, "details": list(notes), "unavailable_reason": None, "windows": [
            {"label": label, "used_percent": 100.0 - left, "detail": None,
             "resets_at": datetime.fromtimestamp(now + secs, tz=timezone.utc).isoformat() if secs else None}
            for label, left, secs in windows]}
        return build_card(provider, 1, 0, json.dumps(data), **who)

    # Made-up accounts on example.com. Nothing here is a real login.
    cards = [
        ok("anthropic", [("Current session", 12, 3000), ("Current week", 58, 4 * 86400)], "Max",
           account="work@example.com", card_id="anthropic:a1", login_count=2),
        ok("anthropic", [("Current session", 71, 14000), ("Current week", 84, 5 * 86400)], "Pro",
           account="personal@example.com", card_id="anthropic:a2", login_count=2),
        ok("openai-codex", [("Session", 64, 11000), ("Weekly", 72, 5 * 86400)], "Plus", ("You have 2 resets banked.",),
           account="team@example.com", card_id="openai-codex:c1", login_count=2),
        build_limited_card("openai-codex", "1h 20m", account="second@example.com", card_id="openai-codex:c2", login_count=2),
        ok("openrouter", [("Credits", 91, None)]),
        build_card("nous", 2, 0, ""),
        build_card("xai-oauth", 1, 1, ""),
    ]
    attach_hermes_usage(cards, _demo_rows(30, now), now)
    return {"source": "demo", "fetchedAt": now, "authOk": True, "hermesUsageOk": True, "cards": sort_cards(cards)}


@router.get("/credits")
async def get_credits(refresh: bool = False) -> dict[str, Any]:
    global _lock
    if os.environ.get("HERMES_USAGE_CREDITS_DEMO") == "1":
        return demo_credits()
    if _lock is None:
        _lock = asyncio.Lock()
    async with _lock:
        fresh = _cache["value"] is not None and (time.time() - _cache["at"]) < CACHE_TTL_S
        if refresh or not fresh:
            _cache["value"] = await asyncio.to_thread(collect_credits)
            _cache["at"] = time.time()
        return _cache["value"]


# ---------------------------------------------------------------- usage

RANGES = {"24h": 1, "7d": 7, "30d": 30}


def aggregate_usage(rows: list[dict[str, Any]], days: int, now: Optional[float] = None) -> dict[str, Any]:
    """rows: {started_at, billing_provider, input_tokens, output_tokens, estimated_cost_usd}."""
    now = time.time() if now is None else now
    cutoff = now - days * 86400
    by_provider: dict[str, dict[str, Any]] = {}
    by_day: dict[str, int] = {}
    totals = {"sessions": 0, "tokens": 0, "costUsd": 0.0}
    for r in rows:
        started = r.get("started_at")
        if not isinstance(started, (int, float)) or started < cutoff or started > now + 86400:
            continue
        tokens = int(r.get("input_tokens") or 0) + int(r.get("output_tokens") or 0)
        cost = float(r.get("estimated_cost_usd") or 0.0)
        name = r.get("billing_provider") or "unknown"
        p = by_provider.setdefault(name, {"provider": name, "sessions": 0, "tokens": 0, "costUsd": 0.0})
        p["sessions"] += 1
        p["tokens"] += tokens
        p["costUsd"] += cost
        day = datetime.fromtimestamp(started, tz=timezone.utc).strftime("%Y-%m-%d")
        by_day[day] = by_day.get(day, 0) + tokens
        totals["sessions"] += 1
        totals["tokens"] += tokens
        totals["costUsd"] += cost
    providers = sorted(by_provider.values(), key=lambda p: (-p["tokens"], p["provider"]))
    for p in providers:
        p["costUsd"] = round(p["costUsd"], 4)
    totals["costUsd"] = round(totals["costUsd"], 4)
    return {
        "days": days,
        "totals": totals,
        "providers": providers,
        "daily": [{"day": d, "tokens": t} for d, t in sorted(by_day.items())],
    }


def read_session_rows(max_rows: int = 5000) -> list[dict[str, Any]]:
    from persistence.conversation.sessions import SessionQuery, SessionWindow
    from persistence_assembly import open_persistence_reader, profile_scope

    query = SessionQuery(include_children=True, project_compression_tips=False)
    with open_persistence_reader(profile_scope().profile_dir) as store:
        entries = store.sessions.list_sessions(query, SessionWindow(limit=max_rows), compact_rows=True)
    rows = []
    for e in entries:
        s = e.session
        rows.append({
            "started_at": s.started_at,
            "billing_provider": s.billing_provider,
            "input_tokens": s.input_tokens,
            "output_tokens": s.output_tokens,
            "estimated_cost_usd": s.estimated_cost_usd,
        })
    return rows


def _demo_rows(days: int, now: float) -> list[dict[str, Any]]:
    names = ["anthropic", "openai-codex", "openrouter", "xai-oauth"]
    return [
        {"started_at": now - i * 28800 - 600, "billing_provider": names[i % 4],
         "input_tokens": 40000 + (i * 7919) % 90000, "output_tokens": 6000 + (i * 1237) % 20000,
         "estimated_cost_usd": 0.0 if i % 4 == 1 else 0.12 + (i % 5) * 0.07}
        for i in range(days * 3)
    ]


def demo_usage(days: int) -> dict[str, Any]:
    now = time.time()
    return aggregate_usage(_demo_rows(days, now), days, now)


@router.get("/usage")
def get_usage(range: str = "7d") -> dict[str, Any]:  # plain def: runs in a worker thread
    days = RANGES.get(range, 7)
    if os.environ.get("HERMES_USAGE_CREDITS_DEMO") == "1":
        out = demo_usage(days)
        out["range"] = range if range in RANGES else "7d"
        return out
    out = aggregate_usage(read_session_rows(), days)
    out["range"] = range if range in RANGES else "7d"
    return out
