# site-monitor

通用通知/公告类网站监控 skill — 为 [Claude Code](https://docs.claude.com/en/docs/claude-code)、 Codex等设计。

丢一个列表页 URL 进来，自动探测抓取方式与解析器，存入注册表；之后定期拉取最近 N 天的新条目。

## 功能

- **自动探测**：内置 4 个解析器（`news_ul` / `news_list` / `article_list` / `table`） × 2 个抓取引擎（`requests` / `DrissionPage`），添加站点时自动尝试组合，命中即写入注册表。
- **自定义选择器兜底**：内置解析器都失败时，脚本回传一段 HTML 摘要，由 Claude 看页面结构后写自定义 CSS 选择器（container / title / link / date），最多迭代 3 轮。
- **反爬支持**：`requests` 拿不到内容时自动回退到基于 CDP 的 `DrissionPage` 真实浏览器抓取。
- **日期分组日期切片**：监控时按 `default_days`（默认 3 天）过滤，支持运行时 `- days: N` 覆盖。
- **环境自检**：`/site-monitor doctor` 一键检查 Python 包、浏览器、出站网络、目录写权限。
- **滚动日志**：所有 probe / register / monitor / test 操作写入 `logs/site-monitor.log`（1 MB × 3 份）。

## 目录结构

```
site-monitor/
├── README.md            # 本文件
├── SKILL.md             # Claude Code skill 工作流
├── site_monitor.py      # 探测/监控/管理注册表的 CLI 脚本
├── registry.json        # 站点清单 + 每站点的引擎/解析器配置（运行时增删）
└── logs/
    └── site-monitor.log # 滚动日志（首次运行自动创建）
```

## 安装

1. 克隆或复制本目录到 Claude Code 的 skills 路径下：
   - Windows: `%USERPROFILE%\.claude\skills\site-monitor\`
   - macOS / Linux: `~/.claude/skills/site-monitor/`

2. 安装 Python 依赖：

   ```bash
   pip install requests beautifulsoup4
   # 可选：反爬站点抓取
   pip install DrissionPage
   ```

3. 自检：

   ```bash
   python -X utf8 site_monitor.py doctor
   ```

   或在 Claude Code 里直接 `/site-monitor doctor`。

## 环境要求

| 项 | 必备 | 说明 |
|---|---|---|
| Python ≥ 3.9 | ✅ | 标准 CPython |
| `requests` | ✅ | HTTP 抓取 |
| `beautifulsoup4` | ✅ | HTML 解析 |
| 注册表/日志目录可写 | ✅ | 首次运行自动建子目录 |
| `DrissionPage` | ⚠️ 可选 | 反爬站点必装 |
| Chrome / Edge | ⚠️ 可选 | 配合 DrissionPage 使用 |
| 出站网络 | ⚠️ 可选 | 普通使用必备，离线只能跑 doctor |

`add` 命令会自动校验必备项，缺失则中止；可选项缺失时降级（普通站点仍可用）。

## 使用

### 添加站点

```
/site-monitor add https://zs.njust.edu.cn/3558/list.htm
```

工作流：
1. 脚本探测引擎 + 解析器（先 requests，后 drission）。
2. 命中 ≥3 条带日期条目 → Claude 确认站点中文名后写入注册表。
3. 若全部内置解析器失败 → Claude 读 HTML 摘要写自定义选择器，跑 `test` 验证，失败则调整再试，最多 3 轮。

### 监控

```
/site-monitor monitor
/site-monitor monitor - days: 7
```

输出按 `source` 分组的 Markdown，每条有标题、日期、跳转链接。

### 列表 / 删除 / 自检

```
/site-monitor list
/site-monitor remove https://zs.njust.edu.cn/3558/list.htm
/site-monitor doctor
```

## 直接调用 CLI

不通过 Claude Code 也可以直接跑：

```bash
python -X utf8 site_monitor.py probe <url>
python -X utf8 site_monitor.py register <url> --engine requests --parser news_ul --name "示例站"
python -X utf8 site_monitor.py register <url> --engine requests --parser custom \
    --name "示例站" --custom-selectors '{"container":"ul.x li","title":"a","date":"span"}'
python -X utf8 site_monitor.py test <url>
python -X utf8 site_monitor.py monitor [--days N]
python -X utf8 site_monitor.py list
python -X utf8 site_monitor.py remove <url>
python -X utf8 site_monitor.py doctor
```

`stdout` 始终是 JSON，进度/警告走 `stderr` + 日志文件。

## 自定义选择器格式

`parser=custom` 时通过 `--custom-selectors '<json>'` 传入：

```json
{
  "container": "ul.news_list li.news",
  "title": "div.news_title a",
  "title_attr": "title",
  "link": "div.news_title a",
  "date": ["div.news_year", "div.news_time"],
  "date_join": "-",
  "date_regex": "20\\d{2}-\\d{2}-\\d{2}"
}
```

字段说明：

| 字段 | 必填 | 说明 |
|---|---|---|
| `container` | ✅ | 每条记录的容器选择器 |
| `title` | ✅ | 标题元素选择器 |
| `title_attr` |  | 取属性而非文本（如 `title`） |
| `link` |  | 链接元素选择器，缺省回退到 `title` |
| `date` |  | 日期元素选择器，可以是字符串或数组（多段日期拼接） |
| `date_join` |  | 多段日期连接符，默认 `-` |
| `date_regex` |  | 日期正则，默认 `20\d{2}-\d{2}-\d{2}` |

## 注册表格式

`registry.json` 示例：

```json
{
  "sites": [
    {
      "url": "https://zs.njust.edu.cn/3558/list.htm",
      "name": "南理工钟声网-学术动态",
      "engine": "requests",
      "parser": "custom",
      "default_days": 3,
      "added_at": "2026-05-09T16:51:50",
      "selectors": {
        "container": "ul.news_list li.news",
        "title": "div.news_title a",
        "title_attr": "title",
        "link": "div.news_title a",
        "date": ["div.news_year", "div.news_time"],
        "date_join": "-"
      }
    }
  ]
}
```

不要手工编辑 — 一律走 `register` / `remove` 子命令以保证日志一致。

## 不做的事

- 不做调度（cron / 定时唤醒）；只按需运行。如需定时，外接 OS 计划任务或在 Claude Code 里用 `CronCreate`。
- 不做去重 / 已读追踪；每次都返回时间窗内全部条目。
- 不做外部推送；如需推到飞书等渠道，串接 [feishu-claude-code](https://github.com/joewongjc/feishu-claude-code) 或自定义 skill。
- 不支持需要登录的页面。

## 故障排查

- **`add` 直接报"环境错误"** — 跑 `doctor` 看必备项；通常是 `pip install requests beautifulsoup4` 没装。
- **反爬站点 probe 失败** — 装 `DrissionPage` 和 Chrome；再不行就用自定义选择器走 `--engine drission --parser custom`。
- **监控空结果** — 跑 `python -X utf8 site_monitor.py test <url>` 看是否仍能解析；可能页面改版，需要重新 `add`。
- **日志膨胀** — `RotatingFileHandler` 已配 1 MB × 3 份滚动；不会无限增长。

## License

MIT
