# SEO Pulse

[繁體中文](README.zh-TW.md) · [Product page](https://lslabs.tw/en/seo-pulse/) · [Releases](https://github.com/lslabs-studio/lslabs-seo-pulse/releases) · [MIT](LICENSE)

**Did Search clicks drop, or did a day go missing?** SEO Pulse checks the reporting dates before it calculates a change. It uses property totals from Google Search Console and checks GA4 data quality and production hosts before comparing traffic or key events.

Run it locally as a read-only [MCP](https://modelcontextprotocol.io/) server or try the built-in sample in a terminal. The server itself calls no model API.

![Example with 70 and 28 clicks, then an incomplete week with no percentage.](docs/checkup.gif)

*Two sample calls, replayed in English. [Still image](docs/checkup.png)*

## Try this checkout

Use [uv](https://docs.astral.sh/uv/getting-started/installation/) in the project root with Python 3.10 or later. The first run downloads dependencies. The default connector uses synthetic data for example.com. No Google account or AI client is needed.

```sh
uv run --locked seo-pulse sample --language en
```

| Sample end date | What the server can say |
| --- | --- |
| `2026-10-11` | Both weeks have seven days. Clicks fell **60%**, from 70 to 28. Impressions fell from 700 to 420. Check pages that lost impressions and then their query rankings. |
| `2026-10-12` | Only six days came back for the second week. The server shows **64 and 24 observed clicks**, names the missing day and withholds the percentage. |

Run `uv run --locked python -m cases` from source to replay [eight offline cases](cases/README.md). Seven run the reporting code. One checks an arithmetic example. These cases do not measure model quality or Google API reliability.

## Connect an AI client

This guide describes the source checkout (0.6.1, unreleased). The [v0.5.0 source archive](https://github.com/lslabs-studio/lslabs-seo-pulse/archive/v0.5.0.zip) predates the English output, query limits and GA4 scoring fixes. No PyPI installation is required.

Replace the project path below with the absolute path to this checkout. Register **one** server. Restart your client and ask “Using the sample data, did Search clicks drop in the week ending October 11, 2026?”

```sh
codex mcp add seo-pulse --env SEO_PULSE_LANGUAGE=en --env SEO_PULSE_CONNECTOR=fixture -- uv run --locked --project "/path/to/lslabs-seo-pulse" seo-pulse
```

```sh
claude mcp add seo-pulse --env SEO_PULSE_LANGUAGE=en --env SEO_PULSE_CONNECTOR=fixture -- uv run --locked --project "/path/to/lslabs-seo-pulse" seo-pulse
```

<details>
<summary>Claude Desktop or another stdio client</summary>

Merge this entry into the client's configuration. Claude Desktop uses `%APPDATA%\Claude\claude_desktop_config.json` on Windows or `~/Library/Application Support/Claude/claude_desktop_config.json` on macOS. Use forward slashes for Windows paths in JSON. If the app cannot find `uv`, use its absolute path.

```json
{
  "mcpServers": {
    "seo-pulse": {
      "command": "uv",
      "args": ["run", "--locked", "--project", "/path/to/lslabs-seo-pulse", "seo-pulse"],
      "env": {
        "SEO_PULSE_CONNECTOR": "fixture",
        "SEO_PULSE_LANGUAGE": "en",
        "SEO_PULSE_BRANDING": "off"
      }
    }
  }
}
```

</details>

`SEO_PULSE_LANGUAGE=en` selects English for tool instructions, titles, descriptions, checkups and reports. The default is `zh-TW`. Original search terms stay intact. Some administrative errors and the hosting guide are in Traditional Chinese. `SEO_PULSE_BRANDING=off` removes the linked attribution from reports and the website and icon from MCP server metadata. The default is `on`. Hosted OAuth and landing pages are separate.

## Connect your own site

1. Enable the Search Console, Google Analytics Data and Google Analytics Admin APIs in your Google Cloud project. Save the Desktop OAuth client JSON outside this repository.
2. Set `SEO_PULSE_GOOGLE_CLIENT_SECRET` to its absolute path in your terminal. From the project root run `uv run --locked --extra google seo-pulse auth` and approve read-only access.
3. In the client configuration insert `"--extra", "google"` immediately before the final `"seo-pulse"` argument. Set the variables below to your real values in that client, then restart it.

| Variable | Value |
| --- | --- |
| `SEO_PULSE_CONNECTOR` | `google` |
| `SEO_PULSE_GSC_SITE_URL` | The exact property, e.g. `sc-domain:your-site.org` |
| `SEO_PULSE_PRODUCTION_HOSTS` | The production hostnames, e.g. `your-site.org,www.your-site.org` |
| `SEO_PULSE_GA4_PROPERTY_ID` | Numeric property ID, e.g. `123456789` |

Tokens are stored under `~/.config/seo-pulse/tokens/` by default. Protect this directory and your OS account. Your AI client receives query results. Review its data policy before connecting a real site.

## Reading the results

| Question | Tool and limits |
| --- | --- |
| Can I report this change? | `website_checkup` checks adjacent 7- or 28-day periods. Keep the requested end date. |
| Which channel changed most? | `ga4_compare_weeks` provides `channel_sessions` before clipping its preview. Compare only when `channels_comparable` is true. |
| Did fewer visits mean fewer orders? | `website_checkup` with `google_outcomes` compares organic sessions and key events. Confirm orders in your store. |
| What should I investigate? | `weekly_report` returns structured JSON or Markdown. Its [14 rules](docs/rules.md) distinguish missing evidence from a passed check. GA4 impact uses the change in sessions or key events. |

The detail tools reject sites and property IDs outside the sample while the fixture connector is active. The comparison tools label their fixture results. Plain row lists have no source label. Keep the `fake` flag from the site and property lists.

GSC page and query rows can omit traffic. Only the unfiltered date query gives property totals. Missing dates are unknown. For `gsc_compare_weeks`, check `gsc_comparable` and pass each period's `data_quality` to `detect_anomalies`. Comparing details can require one extra query to check property dates. A GA4 report with sampling, thresholds, unknown quality or incompatible time zones can describe observations but cannot establish a weekly change.

A missing channel is distinct from a row with zero sessions. Duplicate dimension keys during retrieval make the result incomplete. Pages can change between reads even if no duplicate appears.

Each Google detail query can read up to 50,000 rows locally or 5,000 when hosted, before host filtering. Set `SEO_PULSE_MAX_ROWS` to 1–100,000. Date-only GSC controls reserve at least 56 rows. Pagination stops after eight pages or before starting another page after 20 seconds. The socket or RPC timeout is 10 seconds. A report can make several queries.

MCP detail lists are capped at 200 rows, comparisons at 100 per period. Long values can reduce those counts. The application checks a 64 KiB UTF-8 JSON budget before MCP framing. Oversized plain lists fail with guidance. Use `ga4_report(include_metadata=true)` or a weekly comparison for marked previews. Check `truncated` and `data_quality`. Never sum a clipped preview.

## Verify a change

```sh
uv sync --locked --all-extras
uv run --no-sync python -m pytest -q
uv run --no-sync python scripts/generate_tool_contract.py --check
uv run --no-sync python scripts/smoke_stdio_client.py
```

On Windows the project interpreter is `.venv\Scripts\python.exe`. For the minimal suite use `uv sync --locked --extra test` and run pytest. Tests use fixtures and local transports. Google adapter tests need the `google` extra. A live Firestore check requires explicit opt-in. The stdio check exercises both local plugin launchers using the MCP SDK. It does not install a plugin in a client.

[Tool contract](tool-contract.json) · [Hosting guide](docs/hosting.md) · [LS-Labs](https://lslabs.tw/)
