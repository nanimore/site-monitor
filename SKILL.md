---
name: site-monitor
description: 监控通知/公告类网站。用户给一个列表页 URL，自动探测抓取方式与解析器并存入注册表；之后定期拉取最近 N 天的新条目。Use when user says "监控网站", "添加网站监控", "site monitor", "/site-monitor", or asks to track notifications/announcements from a website list page.
argument-hint: [add <url> | remove <url> | list | monitor [- days: N] | doctor]
allowed-tools: Bash(*), Read, Write, Edit
---

# Site Monitor — 通用通知网站监控

User input: **$ARGUMENTS**

## Constants

- **SCRIPT** — `C:\Users\26350\.claude\skills\site-monitor\site_monitor.py`
- **REGISTRY** — `C:\Users\26350\.claude\skills\site-monitor\registry.json`
- **LOG** — `C:\Users\26350\.claude\skills\site-monitor\logs\site-monitor.log`
- **DEFAULT_DAYS = 3**

All scripts must be invoked with `python -X utf8 SCRIPT ...`.

## Prerequisites

最低要求（缺则 `add` 直接失败）：
- Python ≥ 3.9，已装 `requests` 和 `beautifulsoup4`（`pip install requests beautifulsoup4`）
- `REGISTRY` 与 `LOG` 所在目录可写

可选（缺则反爬站点不能用，普通 `requests` 站点不受影响）：
- `pip install DrissionPage` + 本地 Chrome / Edge
- 出站网络可达目标 URL

随时可跑 `/site-monitor doctor` 一键检查全部项。`add` 流程会自动校验"最低要求"四项，缺则直接退出。

## Workflow

### Step 0: Parse `$ARGUMENTS`

Identify the subcommand from `$ARGUMENTS`:

- starts with `add ` + URL → **Add flow**
- starts with `remove ` + URL → **Remove flow**
- equals `list` → **List flow**
- equals `doctor` → **Doctor flow**
- starts with `monitor` (or empty) → **Monitor flow**

Optional directives:
- `- days: N` — override the time window for monitor

### Add flow — `/site-monitor add <url>`

#### A0. 自动自检

脚本在 `register` 阶段会自动校验必备项（`requests` / `beautifulsoup4` / 目录可写），缺失则报错退出，注册表不会被改写。这里**不需要额外命令**；如果用户首次使用或刚换环境，建议先手动跑 `/site-monitor doctor` 看完整状态（含 DrissionPage / 网络）。

#### A1. Auto-probe

```bash
python -X utf8 SCRIPT probe <url>
```

The script tries `requests` engine + 4 built-in parsers (`news_ul`, `news_list`, `article_list`, `table`). If no parser yields ≥3 dated items, it falls back to `DrissionPage` and tries again. Output is JSON:

- `{"status":"ok", "engine":"...", "parser":"...", "name_hint":"...", "sample":[...]}` → go to **A2**
- `{"status":"needs_manual", "name_hint":"...", "html_excerpt":"..."}` → go to **A3**

#### A2. Register (auto-detected case)

Show the user the 3 sample items and the inferred `name_hint`. Ask the user (terse) whether the name hint is ok or if they want a custom name. Then:

```bash
python -X utf8 SCRIPT register <url> --engine <engine> --parser <parser> --name "<name>"
```

Confirm the response shows `status: ok`. Done.

#### A3. Manual selectors (fallback, iterative — max 3 rounds)

The script could not auto-detect a parser. The JSON contains `html_excerpt` (≤4 KB, scripts/styles stripped). Read it carefully and propose CSS selectors:

```json
{
  "container": "ul.xxx li",
  "title": "a",
  "title_attr": "title",
  "link": "a",
  "date": "span",
  "date_regex": "20\\d{2}-\\d{2}-\\d{2}"
}
```

Rules for selectors:
- `container` and `title` are required.
- `title_attr` (e.g., `"title"`) is optional — when omitted the parser uses the element's text.
- `link` defaults to `title` if omitted.
- `date` selects a sub-element holding the date. **It can also be an array of selectors** when the date is split across multiple elements (e.g., year + day in different divs); their texts are joined with `date_join` (default `"-"`) before the regex runs. If `date` is omitted entirely, the parser scans the whole container text.
- `date_regex` defaults to `20\d{2}-\d{2}-\d{2}`. Override only when the site uses a different format.

Then register tentatively:

```bash
python -X utf8 SCRIPT register <url> --engine <engine_from_probe> --parser custom \
    --name "<name>" --custom-selectors '<json>'
```

If the probe returned `needs_manual` from `requests` only (drission errored or wasn't tried), default `--engine` to `requests`. If `requests` clearly failed (the html_excerpt is empty/anti-bot), use `drission`.

Verify:

```bash
python -X utf8 SCRIPT test <url>
```

- `status: ok` (count ≥ 3) → done.
- `status: low_yield` or `error` → adjust selectors and re-register, up to **3 rounds total**.
- After 3 failed rounds, `remove <url>` from the registry, show the user the html_excerpt + your last attempt, and ask them to point you to the right elements. Stop iterating.

### Monitor flow — `/site-monitor monitor [- days: N]`

```bash
python -X utf8 SCRIPT monitor [--days N]
```

(`N` defaults to 3; only pass `--days` when the user supplied `- days:` in `$ARGUMENTS`.)

The script outputs a JSON array on stdout. Each entry has `title`, `url`, `date`, `source`. Group by `source` and render:

```
### <source name>
- **<title>** (YYYY-MM-DD) [链接](<url>)
```

If the JSON array is empty, output `最近 N 天暂无新通知。`

If stderr contains `[未命中或失败]`, append a one-line note at the end listing those sources.

### List flow — `/site-monitor list`

```bash
python -X utf8 SCRIPT list
```

Pretty-print the sites: name, url, engine, parser, default_days. Skip the `selectors` blob unless the user asks for details.

### Remove flow — `/site-monitor remove <url>`

```bash
python -X utf8 SCRIPT remove <url>
```

Confirm `removed: 1`. If `removed: 0`, tell the user the URL was not in the registry.

### Doctor flow — `/site-monitor doctor`

```bash
python -X utf8 SCRIPT doctor
```

按 `checks` 数组依次渲染，每行一个组件 + 版本/路径：
- `ok=true` → ✅
- `ok=false, level=optional` → ⚠️
- `ok=false, level=required` → ❌

最后给一句结论：
- `status=ok` → `环境就绪`
- `status=warn` → `必备项就绪；以下可选组件缺失会限制反爬站点抓取：<list>`
- `status=error` → `❌ 环境不达标，请先解决：<list>`，并给出修复命令（如 `pip install requests beautifulsoup4`）。

## Key Rules

- `stdout` of the script is reserved for JSON. Never `tee` or interleave human-language output into the same stream.
- All probe/register/monitor/test events are logged to LOG (rotated at 1 MB × 3). On any failure, suggest the user inspect that file.
- The `requests` engine is preferred — only fall back to `drission` after `requests` fails. This is already handled inside `probe`; do not re-implement it from the skill.
- Never edit `REGISTRY` by hand from this skill — always go through the script's `register` / `remove` so logging stays consistent.
- Do not loop forever on `needs_manual`. **3 selector iterations max**, then stop and ask the user.
- The skill does **not** dedupe across runs and does **not** notify externally. To push results to Feishu, chain with `/feishu-notify`.
- This skill is independent from `/njust`. Do not migrate the 14 NJUST sites here unless the user explicitly asks.
