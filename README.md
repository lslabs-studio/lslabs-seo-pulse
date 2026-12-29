# SEO Pulse

[繁體中文](README.zh-TW.md) · [Product page](https://lslabs.tw/en/seo-pulse/) · [Releases](https://github.com/lslabs-studio/lslabs-seo-pulse/releases) · [MIT](LICENSE)

**Did Google Search clicks drop this week?** Ask in your AI client. SEO Pulse checks whether both weeks have enough data, shows the numbers and suggests what to investigate first.

SEO Pulse is a read-only [MCP](https://modelcontextprotocol.io/) server for Google Search Console and Google Analytics 4 (GA4). It runs locally and makes no calls to a model API.

![SEO Pulse compares 70 clicks with 28, then withholds the percentage when the next date has no data.](docs/checkup.gif)

*English replay of two sample tool calls. The server's answer templates and Markdown reports use Traditional Chinese.* [Still image](docs/checkup.png)

## Install in one line

With [uv](https://docs.astral.sh/uv/getting-started/installation/) on your PATH, run **one** command for your client. It registers the server locally. On first launch, `uvx` downloads v0.5.0 and its dependencies. The default sample needs no Google account or API key.

**Codex CLI**

```sh
codex mcp add seo-pulse -- uvx --from https://github.com/lslabs-studio/lslabs-seo-pulse/archive/v0.5.0.zip seo-pulse
```

**Claude Code**

```sh
claude mcp add seo-pulse -- uvx --from https://github.com/lslabs-studio/lslabs-seo-pulse/archive/v0.5.0.zip seo-pulse
```

<details>
<summary>Claude Desktop or another stdio client</summary>

Merge this entry into your MCP configuration. For Claude Desktop, use `%APPDATA%\Claude\claude_desktop_config.json` on Windows or `~/Library/Application Support/Claude/claude_desktop_config.json` on macOS. If your app cannot find `uvx`, use its absolute path.

```json
{
  "mcpServers": {
    "seo-pulse": {
      "command": "uvx",
      "args": ["--from", "https://github.com/lslabs-studio/lslabs-seo-pulse/archive/v0.5.0.zip", "seo-pulse"]
    }
  }
}
```

</details>

## Try it on example.com

Restart your client, then ask these questions in the same conversation.

> Using the sample data, did Google Search clicks drop in the week ending October 11, 2026? What should I check first?

Both weeks have seven days. Clicks fell **60%**, from 70 to 28. Impressions fell from 700 to 420. Start with the pages that lost the most impressions, then check rankings for their queries.

> What if the week ends on October 12 instead?

Search Console returned only six days for the second week. SEO Pulse shows **64 and 24 observed clicks** and leaves the percentage blank until October 12 is available.

## Connect your own site

1. Enable the Search Console, Google Analytics Data and Google Analytics Admin APIs in your Google Cloud project. Create a Desktop OAuth client and save its JSON file outside the repository.
2. Set `SEO_PULSE_GOOGLE_CLIENT_SECRET` to the absolute path of that file. Run `uvx --from "seo-pulse-mcp[google] @ https://github.com/lslabs-studio/lslabs-seo-pulse/archive/v0.5.0.zip" seo-pulse auth` and approve read-only access for both services.
3. Edit the server entry above. Replace the URL argument with `seo-pulse-mcp[google] @ https://github.com/lslabs-studio/lslabs-seo-pulse/archive/v0.5.0.zip`. Set the following environment variables in the client, using your own values, then restart it.

| Variable | Example |
| --- | --- |
| `SEO_PULSE_CONNECTOR` | `google` |
| `SEO_PULSE_GSC_SITE_URL` | `sc-domain:example.com` |
| `SEO_PULSE_PRODUCTION_HOSTS` | `example.com,www.example.com` |
| `SEO_PULSE_GA4_PROPERTY_ID` | `123456789` (numeric property ID) |

The local server stores tokens under `~/.config/seo-pulse/tokens/` by default. Your AI client receives query results. Review its data policy before sharing site data.

## What else can I ask?

| Question | Tool |
| --- | --- |
| Which traffic channel changed most? | `ga4_compare_weeks` |
| Did fewer Google organic visits mean fewer orders? | `website_checkup` with `google_outcomes` compares sessions and key events. Verify orders in your store. |
| What needs attention this week? | `weekly_report` returns JSON or a Traditional Chinese Markdown report with [14 diagnostic rules](docs/rules.md). |

For a source checkout, run `uv sync --locked --all-extras` with Python 3.10+ and `uv run python -m cases` to replay the [offline cases](cases/README.md). On Windows you can also run `.venv\Scripts\python.exe -m cases`.

[Tool contract](tool-contract.json) · [Hosting guide](docs/hosting.md) · [LS-Labs](https://lslabs.tw/)
