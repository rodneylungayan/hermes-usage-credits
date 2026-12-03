# hermes-usage-credits

See how much is left on each AI account your [Hermes Agent](https://github.com/NousResearch/hermes-agent) is logged in to, right inside the Hermes web dashboard.

- **Limits tab:** one card per login, with the account email, % left and reset times. Lowest first.
- **Used by Hermes:** on every card, a bar and totals from Hermes' own session history. This is also what a provider with no limit data (Grok) shows. A login Hermes has marked rate-limited shows as "out of quota" with the time left.
- **Usage tab:** sessions, tokens and estimated cost for 24h, 7d and 30d, from Hermes' own session history.
- **Header pill:** the lowest % left, always visible. Click it to open the tab.
- **`hermes credits`:** the same numbers in the terminal (`--json` for raw output).

![Limits tab, sample data](docs/limits.png)
![Usage tab, sample data](docs/usage.png)

*Screenshots use made-up sample data.*

## Install

Needs Hermes Agent 0.23 or newer. Tested on native Windows.

```bash
git clone https://github.com/rodneylungayan/hermes-usage-credits ~/.hermes/plugins/hermes-usage-credits
hermes plugins enable hermes-usage-credits
hermes dashboard
```

On Windows, Hermes' home may be `%LOCALAPPDATA%\hermes` instead of `~/.hermes`. Put the folder in `<your Hermes home>\plugins\`. Open the dashboard and look for **Credits** in the menu.

### Install it for every profile you use

Plugins are per profile. `hermes plugins enable` only affects the profile it runs in, and each profile has its own `plugins` folder. If the page shows `404 {"detail":"Plugin not found"}`, the profile the app or dashboard is running as doesn't have the plugin. Run both commands for that profile:

```bash
hermes --profile <name> plugins install rodneylungayan/hermes-usage-credits
hermes --profile <name> plugins enable hermes-usage-credits
```

To see which profile Hermes Desktop is using, look in `desktop.log` for `primary=local/<name>`.

Limits also differ by profile, because each profile has its own logins. A provider with two logins in one profile shows as `unverified` with no numbers, while the same provider can show numbers in another profile that has one login.

### Desktop app

The Hermes Desktop page ships in the same repo. After installing:

1. Restart the gateway so it loads the plugin: `hermes gateway restart`.
2. Open Hermes Desktop, press `Ctrl+K` and run **Reload desktop plugins** (or restart the app).
3. Turn on **Usage Credits** in Capabilities → Plugins. A **Credits** row and a "% left" chip appear.

## Rules it follows

1. **No guessing.** A number is shown only if it can be tied to the account. `hermes usage` reports per provider, not per saved login, so a provider with **one** login is read with `hermes usage`. A provider with **several** logins is read **login by login** with Hermes' own read-only per-login reader, and each login gets its own card. If Hermes can't read the logins one by one (an older Hermes), the card shows a warning and **no numbers**.
2. **One card per login, with the email.** Two logins on one provider, such as a work and a personal account, each get a card with their own bars. The email comes from the login itself (an email label, or the email inside a Codex token, or `claude auth status` for the Claude Code login). If no email is known the card says how the login was added, for example "Login 1 · Hermes login". If two logins return exactly the same limits, both cards say they are probably the same account.
3. **Credentials stay inside Hermes.** Tokens are used inside the backend and are never returned, logged or sent to the browser. The page only gets numbers and the account email.
4. **Say why when there is nothing.** Each card has a status: `ok`, `limited` (Hermes marked the login out of quota), `unsupported`, `unverified` or `error`, with a plain reason. Providers with no limit data still show what Hermes itself used.

### Grok / xAI

xAI's billing API only reports prepaid API credits, not a Grok subscription's allowance, and Hermes has no xAI limit reader. So a Grok card says "% left can't be read" and shows **Used by Hermes**: a bar of Hermes' own recorded use of that provider (a share of everything Hermes used in 7 days, plus 30-day totals). It is recorded use, never an account limit.

## How it works

```
Browser tab  ->  /api/plugins/hermes-usage-credits/credits  ->  login inventory, read in-process (fast)
                                                              ->  one login:   hermes usage --provider X --json
                                                              ->  2+ logins:   Hermes' per-login reader, one call each
                                                              (all in parallel; falls back to `hermes auth list` on older Hermes)
             ->  /api/plugins/hermes-usage-credits/usage    ->  Hermes session history (read-only)
```

- Results are cached for 60 seconds. The first load takes about 10 to 15 seconds because each provider is asked live.
- The dashboard login protects both routes.
- `% left = 100 - used_percent`.

## Limits to know about

- Providers Hermes can't read limits for (Grok / xAI, and some OAuth logins) show as `unsupported`.
- "Used by Hermes" is recorded per provider, not per login. With several logins on one provider the bar covers all of them and says so.
- A per-login read never refreshes a token. If a login's token has expired and Hermes hasn't used it lately, its card can show an error until Hermes next uses it.
- Usage covers the default Hermes profile.
- Cost is Hermes' own estimate, not a bill.
- This is a dashboard plugin. It does not add a native desktop page yet.

## Develop

```bash
# backend tests (use the Python that runs Hermes; needs fastapi)
python -m unittest discover -s tests -v
# frontend helper tests
node --test
# live check against your own Hermes (prints the JSON the page receives)
python scripts/smoke.py <path-to-hermes-agent>
# sample data for screenshots
HERMES_USAGE_CREDITS_DEMO=1 hermes dashboard
```

The frontend is one plain file, `dashboard/dist/index.js`. There is no build step.

## Support

If it saves you time: [buymeacoffee.com/rodneylungayan](https://buymeacoffee.com/rodneylungayan)

## Licence

MIT. See [LICENSE](LICENSE).
