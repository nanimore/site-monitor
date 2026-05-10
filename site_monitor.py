# -*- coding: utf-8 -*-
"""
通用通知/公告网站监控脚本
- probe <url>      探测一个新站点的引擎与解析器
- register ...     把站点写入 registry.json
- test <url>       用注册表里已有配置抓一次（不做日期过滤）
- monitor [--days] 抓取所有已注册站点最近 N 天通知，输出 JSON
- list             列出已注册站点
- remove <url>     删除站点
"""

import argparse
import json
import logging
import logging.handlers
import os
import platform
import re
import socket
import subprocess
import sys
import time
import warnings
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import urljoin

# Windows 终端 UTF-8 输出
try:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
except Exception:
    pass

import requests
from bs4 import BeautifulSoup

warnings.filterwarnings("ignore")

# ---------- 路径与日志 ----------

SKILL_DIR = Path(__file__).resolve().parent
REGISTRY_PATH = SKILL_DIR / "registry.json"
LOG_DIR = SKILL_DIR / "logs"
LOG_PATH = LOG_DIR / "site-monitor.log"

LOG_DIR.mkdir(parents=True, exist_ok=True)

logger = logging.getLogger("site-monitor")
logger.setLevel(logging.INFO)
if not logger.handlers:
    handler = logging.handlers.RotatingFileHandler(
        LOG_PATH, maxBytes=1_000_000, backupCount=3, encoding="utf-8"
    )
    handler.setFormatter(logging.Formatter(
        "%(asctime)s %(levelname)s %(message)s", "%Y-%m-%d %H:%M:%S"
    ))
    logger.addHandler(handler)

# ---------- 常量 ----------

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
}

DATE_RE = re.compile(r"20\d{2}-\d{2}-\d{2}")

# ---------- 解析器 ----------

def parse_news_ul(soup, base_url):
    results = []
    for li in soup.select("ul.news_ul li"):
        a = li.find("a")
        span = li.find("span")
        if not a or not span:
            continue
        title = a.get("title") or a.get_text(strip=True)
        date_str = span.get_text(strip=True)
        href = a.get("href", "")
        if title and DATE_RE.match(date_str):
            results.append({"title": title, "url": urljoin(base_url, href), "date": date_str})
    return results


def parse_news_list(soup, base_url):
    results = []
    for a in soup.select("ul.news_list a[href]"):
        title_div = a.select_one("div.xbtt-2")
        date_div = a.select_one("div.time-13")
        if not title_div or not date_div:
            continue
        title = title_div.get_text(strip=True)
        date_str = date_div.get_text(strip=True)
        href = a.get("href", "")
        if title and DATE_RE.match(date_str):
            results.append({"title": title, "url": urljoin(base_url, href), "date": date_str})
    return results


def parse_article_list(soup, base_url):
    results = []
    for li in soup.select("li.list_item"):
        a = li.select_one("span.Article_Title a")
        date_span = li.select_one("span.Article_PublishDate")
        if not a or not date_span:
            continue
        title = a.get("title") or a.get_text(strip=True)
        date_str = date_span.get_text(strip=True)
        href = a.get("href", "")
        if title and DATE_RE.match(date_str):
            results.append({"title": title, "url": urljoin(base_url, href), "date": date_str})
    return results


def parse_table(soup, base_url):
    results = []
    for tr in soup.select("table tr"):
        a = tr.select_one("td a[title]")
        if not a:
            continue
        date_str = ""
        for td in tr.find_all("td"):
            text = td.get_text(strip=True)
            m = DATE_RE.search(text)
            if m:
                date_str = m.group()
                break
        if not date_str:
            continue
        title = a.get("title") or a.get_text(strip=True)
        href = a.get("href", "")
        if title:
            results.append({"title": title, "url": urljoin(base_url, href), "date": date_str})
    return results


def parse_custom(soup, base_url, selectors):
    """通用 CSS-selector 解析器。selectors 字段:
       container (必), title (必), title_attr, link,
       date (str 或 list[str], 多个时按 date_join 拼接),
       date_join (默认 '-'), date_regex"""
    results = []
    container_sel = selectors.get("container")
    title_sel = selectors.get("title")
    title_attr = selectors.get("title_attr")
    link_sel = selectors.get("link") or title_sel
    date_sel = selectors.get("date")
    date_join = selectors.get("date_join", "-")
    date_pattern = re.compile(selectors.get("date_regex") or DATE_RE.pattern)

    if not container_sel or not title_sel:
        return results

    for item in soup.select(container_sel):
        t_el = item.select_one(title_sel)
        if not t_el:
            continue
        title = (t_el.get(title_attr) if title_attr else None) or t_el.get_text(strip=True)
        if not title:
            continue

        link_el = item.select_one(link_sel) if link_sel else t_el
        href = (link_el.get("href") if link_el else "") or ""

        date_str = ""
        if date_sel:
            sels = date_sel if isinstance(date_sel, list) else [date_sel]
            parts = []
            for s in sels:
                d_el = item.select_one(s)
                if d_el:
                    parts.append(d_el.get_text(" ", strip=True))
            joined = date_join.join(p for p in parts if p)
            m = date_pattern.search(joined)
            if m:
                date_str = m.group()
        if not date_str:
            m = date_pattern.search(item.get_text(" ", strip=True))
            if m:
                date_str = m.group()
        if not date_str:
            continue

        results.append({"title": title, "url": urljoin(base_url, href), "date": date_str})
    return results


PARSERS = {
    "news_ul": parse_news_ul,
    "news_list": parse_news_list,
    "article_list": parse_article_list,
    "table": parse_table,
}

# ---------- 抓取引擎 ----------

def pick_debug_port(start=9333, end=9999):
    for port in range(start, end + 1):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                sock.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    raise RuntimeError(f"未找到可用的本地调试端口 ({start}-{end})")


def fetch_html_requests(url):
    resp = requests.get(url, headers=HEADERS, timeout=15, verify=False)
    resp.encoding = resp.apparent_encoding
    return resp.text


def fetch_html_drission(url):
    from DrissionPage import ChromiumPage, ChromiumOptions
    co = ChromiumOptions()
    co.set_local_port(pick_debug_port())
    co.set_argument("--disable-blink-features=AutomationControlled")
    page = ChromiumPage(co)
    try:
        page.get(url)
        page.wait(3)
        page.refresh()
        page.wait(3)
        html = page.html
        return html
    finally:
        try:
            page.quit()
        except Exception:
            pass


def fetch_drission_batch(sites):
    """批量抓取 drission 站点，复用同一个浏览器实例"""
    results = {}
    if not sites:
        return results
    try:
        from DrissionPage import ChromiumPage, ChromiumOptions
    except ImportError:
        print("[错误] DrissionPage 未安装，跳过反爬页面", file=sys.stderr)
        return {s["url"]: None for s in sites}

    try:
        co = ChromiumOptions()
        co.set_local_port(pick_debug_port())
        co.set_argument("--disable-blink-features=AutomationControlled")
        page = ChromiumPage(co)
        for site in sites:
            try:
                page.get(site["url"])
                page.wait(3)
                page.refresh()
                page.wait(3)
                html = page.html
                results[site["url"]] = html if html and len(html) >= 200 else None
            except Exception as e:
                logger.error("drission fetch fail %s: %s", site["url"], e)
                print(f"[drission 错误] {site.get('name', site['url'])}: {e}", file=sys.stderr)
                results[site["url"]] = None
        try:
            page.quit()
        except Exception:
            pass
    except Exception as e:
        logger.error("drission start fail: %s", e)
        print(f"[drission 启动错误] {e}", file=sys.stderr)
        for s in sites:
            results.setdefault(s["url"], None)
    return results

# ---------- 注册表 ----------

def load_registry():
    if not REGISTRY_PATH.exists():
        return {"sites": []}
    with open(REGISTRY_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def save_registry(reg):
    with open(REGISTRY_PATH, "w", encoding="utf-8") as f:
        json.dump(reg, f, ensure_ascii=False, indent=2)


def find_site(reg, url):
    for s in reg["sites"]:
        if s["url"] == url:
            return s
    return None

# ---------- 探测 ----------

def strip_scripts(html, limit=4000):
    soup = BeautifulSoup(html or "", "html.parser")
    for tag in soup(["script", "style", "noscript"]):
        tag.decompose()
    text = str(soup)
    return text[:limit]


def try_parsers(soup, base_url, min_items=3):
    for name, fn in PARSERS.items():
        try:
            items = fn(soup, base_url)
        except Exception as e:
            logger.warning("parser %s raised %s", name, e)
            continue
        if len(items) >= min_items:
            return name, items
    return None, []


def probe(url):
    title_hint = ""
    last_html = ""

    # 1) requests
    try:
        html = fetch_html_requests(url)
        if html and len(html) >= 200:
            last_html = html
            soup = BeautifulSoup(html, "html.parser")
            if soup.title and soup.title.string:
                title_hint = soup.title.string.strip()
            parser, items = try_parsers(soup, url)
            if parser:
                logger.info("probe ok url=%s engine=requests parser=%s items=%d",
                            url, parser, len(items))
                return {
                    "status": "ok",
                    "engine": "requests",
                    "parser": parser,
                    "name_hint": title_hint,
                    "sample": items[:3],
                }
    except Exception as e:
        logger.warning("probe requests fail %s: %s", url, e)
        print(f"[probe requests 失败] {e}", file=sys.stderr)

    # 2) drission
    try:
        html = fetch_html_drission(url)
        if html and len(html) >= 200:
            last_html = html
            soup = BeautifulSoup(html, "html.parser")
            if not title_hint and soup.title and soup.title.string:
                title_hint = soup.title.string.strip()
            parser, items = try_parsers(soup, url)
            if parser:
                logger.info("probe ok url=%s engine=drission parser=%s items=%d",
                            url, parser, len(items))
                return {
                    "status": "ok",
                    "engine": "drission",
                    "parser": parser,
                    "name_hint": title_hint,
                    "sample": items[:3],
                }
    except ImportError:
        print("[probe drission] DrissionPage 未安装", file=sys.stderr)
    except Exception as e:
        logger.warning("probe drission fail %s: %s", url, e)
        print(f"[probe drission 失败] {e}", file=sys.stderr)

    logger.info("probe needs_manual url=%s html_len=%d", url, len(last_html or ""))
    return {
        "status": "needs_manual",
        "name_hint": title_hint,
        "html_excerpt": strip_scripts(last_html or "", 4000),
    }

# ---------- 用注册条目抓取 ----------

def fetch_site(site, html=None):
    """根据 site 配置抓取并解析；可选传入预取 html（drission 批量用）"""
    if html is None:
        if site["engine"] == "requests":
            html = fetch_html_requests(site["url"])
        elif site["engine"] == "drission":
            html = fetch_html_drission(site["url"])
        else:
            return []

    if not html or len(html) < 200:
        return []

    soup = BeautifulSoup(html, "html.parser")
    if site["parser"] == "custom":
        return parse_custom(soup, site["url"], site.get("selectors") or {})
    fn = PARSERS.get(site["parser"])
    if not fn:
        return []
    return fn(soup, site["url"])


def filter_recent(notices, days):
    cutoff = datetime.now() - timedelta(days=days)
    out = []
    for n in notices:
        try:
            d = datetime.strptime(n["date"], "%Y-%m-%d")
            if d >= cutoff:
                out.append(n)
        except ValueError:
            continue
    return out

# ---------- 子命令 ----------

def cmd_probe(args):
    result = probe(args.url)
    print(json.dumps(result, ensure_ascii=False, indent=2))


def cmd_register(args):
    _precheck_required_or_die()
    reg = load_registry()
    site = {
        "url": args.url,
        "name": args.name or args.url,
        "engine": args.engine,
        "parser": args.parser,
        "default_days": args.days or 3,
        "added_at": datetime.now().isoformat(timespec="seconds"),
    }
    if args.parser == "custom":
        if not args.custom_selectors:
            print("[错误] parser=custom 必须提供 --custom-selectors", file=sys.stderr)
            sys.exit(2)
        site["selectors"] = json.loads(args.custom_selectors)

    existing = find_site(reg, args.url)
    if existing:
        reg["sites"] = [s for s in reg["sites"] if s["url"] != args.url]
    reg["sites"].append(site)
    save_registry(reg)

    logger.info("register url=%s engine=%s parser=%s name=%s%s",
                site["url"], site["engine"], site["parser"], site["name"],
                " (replaced)" if existing else "")
    print(json.dumps({"status": "ok", "site": site}, ensure_ascii=False, indent=2))


def cmd_test(args):
    reg = load_registry()
    site = find_site(reg, args.url)
    if not site:
        print(f"[错误] 注册表中没有 {args.url}", file=sys.stderr)
        sys.exit(2)
    try:
        items = fetch_site(site)
    except Exception as e:
        logger.error("test fail %s: %s", args.url, e)
        print(json.dumps({"status": "error", "error": str(e)}, ensure_ascii=False))
        sys.exit(1)
    logger.info("test url=%s items=%d", args.url, len(items))
    print(json.dumps({
        "status": "ok" if len(items) >= 3 else "low_yield",
        "count": len(items),
        "sample": items[:5],
    }, ensure_ascii=False, indent=2))


def cmd_monitor(args):
    reg = load_registry()
    days = args.days
    all_notices = []
    failed = []

    requests_sites = [s for s in reg["sites"] if s["engine"] == "requests"]
    drission_sites = [s for s in reg["sites"] if s["engine"] == "drission"]

    for site in requests_sites:
        try:
            notices = fetch_site(site)
            d = days if days is not None else site.get("default_days", 3)
            for n in filter_recent(notices, d):
                n["source"] = site["name"]
                all_notices.append(n)
            logger.info("monitor url=%s engine=requests items=%d", site["url"], len(notices))
        except Exception as e:
            logger.error("monitor fail %s: %s", site["url"], e)
            failed.append(site["name"])
            print(f"[requests 错误] {site['name']}: {e}", file=sys.stderr)

    if drission_sites:
        dr_html = fetch_drission_batch(drission_sites)
        for site in drission_sites:
            html = dr_html.get(site["url"])
            try:
                notices = fetch_site(site, html=html) if html else []
                d = days if days is not None else site.get("default_days", 3)
                for n in filter_recent(notices, d):
                    n["source"] = site["name"]
                    all_notices.append(n)
                logger.info("monitor url=%s engine=drission items=%d", site["url"], len(notices))
                if not notices:
                    failed.append(site["name"])
            except Exception as e:
                logger.error("monitor fail %s: %s", site["url"], e)
                failed.append(site["name"])
                print(f"[drission 解析错误] {site['name']}: {e}", file=sys.stderr)

    all_notices.sort(key=lambda x: x["date"], reverse=True)
    print(json.dumps(all_notices, ensure_ascii=False, indent=2))
    if failed:
        print(f"[未命中或失败] {', '.join(failed)}", file=sys.stderr)


def cmd_list(args):
    reg = load_registry()
    print(json.dumps(reg, ensure_ascii=False, indent=2))


def cmd_remove(args):
    reg = load_registry()
    before = len(reg["sites"])
    reg["sites"] = [s for s in reg["sites"] if s["url"] != args.url]
    save_registry(reg)
    removed = before - len(reg["sites"])
    logger.info("remove url=%s removed=%d", args.url, removed)
    print(json.dumps({"status": "ok", "removed": removed}, ensure_ascii=False))

# ---------- 环境自检 ----------

def _pkg_version(name):
    try:
        from importlib.metadata import version, PackageNotFoundError
    except ImportError:
        return None
    try:
        return version(name)
    except PackageNotFoundError:
        return None


def _check_chrome():
    try:
        from DrissionPage import ChromiumOptions
    except ImportError:
        return False, "DrissionPage 未安装"
    try:
        path = ChromiumOptions().browser_path
    except Exception as e:
        return False, f"获取浏览器路径失败: {e}"

    candidates = []
    if path:
        candidates.append(path)
    import shutil
    for name in ("chrome", "chrome.exe", "msedge", "msedge.exe"):
        resolved = shutil.which(name)
        if resolved:
            candidates.append(resolved)
    if os.name == "nt":
        pf = os.environ.get("ProgramFiles", r"C:\Program Files")
        pfx86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
        local = os.environ.get("LOCALAPPDATA", "")
        candidates += [
            os.path.join(pf, r"Google\Chrome\Application\chrome.exe"),
            os.path.join(pfx86, r"Google\Chrome\Application\chrome.exe"),
            os.path.join(local, r"Google\Chrome\Application\chrome.exe") if local else "",
            os.path.join(pf, r"Microsoft\Edge\Application\msedge.exe"),
            os.path.join(pfx86, r"Microsoft\Edge\Application\msedge.exe"),
        ]

    found = next((c for c in candidates if c and os.path.isabs(c) and os.path.exists(c)), None)
    if not found:
        return False, f"浏览器路径不存在: {path or '(空)'}"

    try:
        out = subprocess.run([found, "--version"], capture_output=True,
                             timeout=5, text=True, errors="ignore")
        ver = (out.stdout or out.stderr or "").strip().splitlines()[0] if (out.stdout or out.stderr) else ""
        return True, f"{found}{(' (' + ver + ')') if ver else ''}"
    except Exception as e:
        return True, f"{found} (version probe failed: {e})"


def _check_network():
    try:
        t0 = time.time()
        r = requests.get("https://www.baidu.com", headers=HEADERS,
                         timeout=5, verify=False)
        dt = time.time() - t0
        if r.status_code < 400:
            return True, f"https://www.baidu.com {r.status_code} in {dt:.2f}s"
        return False, f"https://www.baidu.com {r.status_code}"
    except Exception as e:
        return False, f"出站失败: {e}"


def _writable(path: Path):
    p = path if path.exists() else path.parent
    return os.access(str(p), os.W_OK)


def _run_checks():
    checks = []

    py = sys.version.split()[0]
    py_ok = sys.version_info >= (3, 9)
    checks.append({"name": "python", "ok": py_ok, "level": "required",
                   "detail": py if py_ok else f"{py} (需要 ≥3.9)"})

    for pkg in ("requests", "beautifulsoup4"):
        v = _pkg_version(pkg)
        checks.append({"name": pkg, "ok": v is not None, "level": "required",
                       "detail": v or "not installed"})

    checks.append({"name": "registry_writable",
                   "ok": _writable(REGISTRY_PATH), "level": "required",
                   "detail": str(REGISTRY_PATH.parent)})
    checks.append({"name": "log_writable",
                   "ok": _writable(LOG_PATH), "level": "required",
                   "detail": str(LOG_DIR)})

    dp = _pkg_version("DrissionPage")
    checks.append({"name": "DrissionPage", "ok": dp is not None, "level": "optional",
                   "detail": dp or "not installed"})

    chrome_ok, chrome_detail = _check_chrome()
    checks.append({"name": "chrome", "ok": chrome_ok, "level": "optional",
                   "detail": chrome_detail})

    net_ok, net_detail = _check_network()
    checks.append({"name": "network", "ok": net_ok, "level": "optional",
                   "detail": net_detail})

    errors = sum(1 for c in checks if not c["ok"] and c["level"] == "required")
    warns = sum(1 for c in checks if not c["ok"] and c["level"] == "optional")
    if errors:
        status = "error"
    elif warns:
        status = "warn"
    else:
        status = "ok"
    return status, checks, errors, warns


def cmd_doctor(args):
    status, checks, errors, warns = _run_checks()
    logger.info("doctor status=%s warns=%d errors=%d", status, warns, errors)
    print(json.dumps({"status": status, "checks": checks},
                     ensure_ascii=False, indent=2))


def _precheck_required_or_die():
    fails = []
    if _pkg_version("requests") is None:
        fails.append("requests 未安装 (pip install requests)")
    if _pkg_version("beautifulsoup4") is None:
        fails.append("beautifulsoup4 未安装 (pip install beautifulsoup4)")
    if not _writable(REGISTRY_PATH):
        fails.append(f"注册表目录不可写: {REGISTRY_PATH.parent}")
    if not _writable(LOG_PATH):
        fails.append(f"日志目录不可写: {LOG_DIR}")
    if fails:
        for f in fails:
            print(f"[环境错误] {f}", file=sys.stderr)
        sys.exit(2)

# ---------- 入口 ----------

def main():
    p = argparse.ArgumentParser(prog="site_monitor")
    sub = p.add_subparsers(dest="cmd", required=True)

    pp = sub.add_parser("probe"); pp.add_argument("url"); pp.set_defaults(func=cmd_probe)

    pr = sub.add_parser("register")
    pr.add_argument("url")
    pr.add_argument("--engine", required=True, choices=["requests", "drission"])
    pr.add_argument("--parser", required=True,
                    choices=["news_ul", "news_list", "article_list", "table", "custom"])
    pr.add_argument("--name")
    pr.add_argument("--days", type=int)
    pr.add_argument("--custom-selectors", help="JSON 字符串：parser=custom 时必填")
    pr.set_defaults(func=cmd_register)

    pt = sub.add_parser("test"); pt.add_argument("url"); pt.set_defaults(func=cmd_test)

    pm = sub.add_parser("monitor")
    pm.add_argument("--days", type=int, default=None)
    pm.set_defaults(func=cmd_monitor)

    pl = sub.add_parser("list"); pl.set_defaults(func=cmd_list)

    prm = sub.add_parser("remove"); prm.add_argument("url"); prm.set_defaults(func=cmd_remove)

    pd = sub.add_parser("doctor"); pd.set_defaults(func=cmd_doctor)

    args = p.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
