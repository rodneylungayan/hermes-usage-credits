# hermes-usage-credits

See how much is left on each AI account your [Hermes Agent](https://github.com/NousResearch/hermes-agent) is logged in to, right inside the Hermes web dashboard.

- **Limits tab:** one card per provider, with % left and reset times. Lowest first. A login Hermes has marked rate-limited shows as "out of quota" with the time left.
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

## Rules it follows

1. **No guessing.** A number is shown only if it can be tied to the account. `hermes usage` reports per provider, not per saved login. If a provider has more than one login, the card shows a warning and **no numbers**.
2. **Credentials stay inside Hermes.** The backend runs Hermes' own `hermes usage` command. The browser only gets numbers. Login labels (which can be email addresses) are never sent.
3. **Say why when there is nothing.** Each card has a status: `ok`, `unsupported`, `unverified` or `error`, with a plain reason.

## How it works

```
Browser tab  ->  /api/plugins/hermes-usage-credits/credits  ->  hermes auth list
                                                              ->  hermes usage --provider X --json   (in parallel, 30 s timeout)
             ->  /api/plugins/hermes-usage-credits/usage    ->  Hermes session history (read-only)
```

- Results are cached for 60 seconds. The first load takes about 10 to 15 seconds because each provider is asked live.
- The dashboard login protects both routes.
- `% left = 100 - used_percent`.

## Limits to know about

- Providers Hermes can't read limits for (for example some OAuth logins) show as `unsupported`.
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
