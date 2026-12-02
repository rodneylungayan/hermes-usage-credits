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

USAGE_TIMEOUT_S = 30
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


def build_card(provider: str, credentials: int, code: int, stdout: str) -> dict[str, Any]:
    card: dict[str, Any] = {
        "provider": provider,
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
        card["reason"] = (
            "Hermes gave no limit data for this provider. It may not support it, or the "
            f"read failed. Check with: hermes usage --provider {provider}"
        )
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


def build_limited_card(provider: str, left: Optional[str]) -> dict[str, Any]:
    back = f" It should be back in about {left}." if left else ""
    return {
        "provider": provider, "status": STATUS_LIMITED, "plan": None, "windows": [], "notes": [],
        "credentials": 1,
        "reason": "Out of quota right now: Hermes marked this login as rate-limited (usage limit reached)." + back,
    }


def _lowest(card: dict[str, Any]) -> float:
    if card["status"] == STATUS_LIMITED:
        return -1.0  # most urgent: show first
    if card["status"] != STATUS_OK or not card["windows"]:
        return 1e9
    return min(w["pctLeft"] for w in card["windows"])


def sort_cards(cards: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Lowest % left first; providers without numbers go last, by name."""
    return sorted(cards, key=lambda c: (_lowest(c), c["provider"]))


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
        for label, block in usage.items():
            mine = block["providers"].get(c["provider"], {"sessions": 0, "tokens": 0, "costUsd": 0.0})
            total = block["totalTokens"]
            c["hermes"][label] = {
                **mine,
                "sharePct": round(100.0 * mine["tokens"] / total, 1) if total else 0.0,
            }


def collect_credits(runner: Runner = run_hermes, read_rows: Callable[[], list[dict[str, Any]]] = None) -> dict[str, Any]:
    """Blocking. Run it in a worker thread."""
    read_rows = read_rows or read_session_rows
    code, text = runner(["auth", "list"], USAGE_TIMEOUT_S)
    providers = parse_auth_list(text) if code == 0 else {}
    limited = parse_auth_limited(text) if code == 0 else {}
    cards: list[dict[str, Any]] = []
    todo = {p: n for p, n in providers.items() if n == 1 and p not in limited}
    for p, n in providers.items():
        if n != 1:
            cards.append(build_card(p, n, 0, ""))
        elif p in limited:
            cards.append(build_limited_card(p, limited[p]))
    # Parallel fetch: each call takes several seconds.
    from concurrent.futures import ThreadPoolExecutor

    if todo:
        with ThreadPoolExecutor(max_workers=min(8, len(todo))) as pool:
            futures = {
                p: pool.submit(runner, ["usage", "--provider", p, "--json"], USAGE_TIMEOUT_S)
                for p in todo
            }
            for p, fut in futures.items():
                c, out = fut.result()
                cards.append(build_card(p, todo[p], c, out))
    try:
        rows = read_rows()
        hermes_ok = True
    except Exception:  # history unreadable: limits still show, the usage bars say so
        rows, hermes_ok = [], False
    attach_hermes_usage(cards, rows)
    return {
        "source": "hermes",
        "fetchedAt": time.time(),
        "authOk": code == 0,
        "hermesUsageOk": hermes_ok,
        "cards": sort_cards(cards),
    }


def demo_credits() -> dict[str, Any]:
    now = time.time()
    cards = [
        {"provider": "anthropic", "status": STATUS_OK, "plan": "Max", "credentials": 1, "reason": None,
         "notes": [], "windows": [
             {"label": "Current session", "pctLeft": 12.0, "resetsAt": now + 3000, "detail": None},
             {"label": "Current week", "pctLeft": 58.0, "resetsAt": now + 4 * 86400, "detail": None}]},
        {"provider": "openai-codex", "status": STATUS_OK, "plan": "Plus", "credentials": 1, "reason": None,
         "notes": ["You have 2 resets banked."], "windows": [
             {"label": "Session", "pctLeft": 64.0, "resetsAt": now + 11000, "detail": None},
             {"label": "Weekly", "pctLeft": 72.0, "resetsAt": now + 5 * 86400, "detail": None}]},
        {"provider": "openrouter", "status": STATUS_OK, "plan": None, "credentials": 1, "reason": None,
         "notes": [], "windows": [{"label": "Credits", "pctLeft": 91.0, "resetsAt": None, "detail": None}]},
        {"provider": "nous", "status": STATUS_UNVERIFIED, "plan": None, "credentials": 2, "windows": [], "notes": [],
         "reason": "Hermes has 2 logins for this provider, and its usage command does not say which one the numbers belong to. Numbers hidden."},
        {"provider": "xai-oauth", "status": STATUS_UNSUPPORTED, "plan": None, "credentials": 1, "windows": [], "notes": [],
         "reason": "Hermes gave no limit data for this provider. It may not support it, or the read failed. Check with: hermes usage --provider xai-oauth"},
        build_limited_card("zai", "1h 20m"),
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
