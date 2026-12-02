"""Live smoke test: run the real backend against the real Hermes on this machine.

Run with the Python that runs Hermes (it must be able to import hermes_cli, fastapi):
    python scripts/smoke.py [path-to-hermes-agent]
Prints the same JSON the dashboard receives. No credentials are printed.
"""
import importlib.util
import json
import pathlib
import sys
import time

here = pathlib.Path(__file__).resolve().parent.parent
if len(sys.argv) > 1:
    sys.path.insert(0, sys.argv[1])

spec = importlib.util.spec_from_file_location("plugin_api", here / "dashboard" / "plugin_api.py")
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

t = time.time()
credits = mod.collect_credits()
print(f"credits: {time.time() - t:.1f}s")
print(json.dumps(credits, indent=1))
print(json.dumps(mod.get_usage("30d"), indent=1))
