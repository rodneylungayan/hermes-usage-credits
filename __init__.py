"""hermes-usage-credits: adds `hermes credits` (the same numbers as the dashboard tab).

The dashboard tab lives in dashboard/. This file only wires the CLI command, and it
reuses dashboard/plugin_api.py so the terminal and the browser always agree.
"""
from __future__ import annotations

import importlib.util
import time
from pathlib import Path


def _load_core():
    path = Path(__file__).resolve().parent / "dashboard" / "plugin_api.py"
    spec = importlib.util.spec_from_file_location("hermes_usage_credits_core", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _reset_text(resets_at, now):
    if not resets_at:
        return ""
    s = int(resets_at - now)
    if s <= 0:
        return "resetting now"
    m = s // 60
    if m < 60:
        return f"resets in {max(1, m)}m"
    h = m // 60
    if h < 48:
        return f"resets in {h}h {m % 60}m"
    return f"resets in {h // 24}d {h % 24}h"


def render(data: dict) -> str:
    now = time.time()
    lines: list[str] = []
    if not data.get("authOk", True):
        return "Could not read the Hermes login list. Run `hermes auth list` to check."
    if not data["cards"]:
        return "No logins found. Add one with `hermes auth add`."
    for c in data["cards"]:
        who = c.get("account") or (c.get("loginLabel") if c.get("loginCount", 1) > 1 else None)
        head = c["provider"] + (f" - {who}" if who else "") + (f" ({c['plan']})" if c.get("plan") else "")
        lines.append(head)
        if c["status"] == "ok":
            for w in c["windows"]:
                lines.append(f"  {w['label']:<18} {w['pctLeft']:5.0f}% left   {_reset_text(w.get('resetsAt'), now)}".rstrip())
            for n in c.get("notes", []):
                lines.append(f"  note: {n}")
        else:
            lines.append(f"  [{c['status']}] {c['reason']}")
        h = c.get("hermes") or {}
        if not data.get("hermesUsageOk", True):
            lines.append("  used by Hermes: session history could not be read")
        elif h.get("30d", {}).get("tokens"):
            w, m = h["7d"], h["30d"]
            lines.append(f"  used by Hermes (7d): {w['sharePct']}% of Hermes use, {w['sessions']} sessions, {w['tokens']:,} tokens, ${w['costUsd']:.2f}")
            lines.append(f"  used by Hermes (30d): {m['sessions']} sessions, {m['tokens']:,} tokens, ${m['costUsd']:.2f}")
        elif h:
            lines.append("  used by Hermes: none recorded in the last 30 days")
        lines.append("")
    return "\n".join(lines).rstrip()


def _setup(parser):
    parser.add_argument("--json", action="store_true", help="Print the raw JSON the dashboard receives")


def _handle(args):
    import json

    core = _load_core()
    data = core.collect_credits()
    print(json.dumps(data, indent=2) if getattr(args, "json", False) else render(data))


def register(ctx):
    ctx.register_cli_command(
        name="credits",
        help="Show how much is left on each connected AI account",
        description="Reads limits through `hermes usage` for every provider Hermes is logged in to. "
        "Providers with more than one login are shown without numbers (the account can't be proven).",
        setup_fn=_setup,
        handler_fn=_handle,
    )
