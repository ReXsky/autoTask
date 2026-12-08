#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
GitHub AI 热度日报抓取器

四个口径各取 10 条（用户 2026-11 确认口径）：
  1. Trending 当日 star 增量   —— github.com/trending?since=daily，AI 相关过滤，按 stars today 降序
  2. 近期新晋爆发仓库          —— Search API: 近 30 天创建 + AI 关键词，按 stars 降序
  3. AI 仓库总 star 排行       —— Search API: topic:llm / topic:ai，按累计 stars 降序
  4. Trending + 热门讨论混合   —— 7 条 Trending 次热项目 + 3 条高讨论度 AI Issue/Discussion

用法:
    python3 github_ai_brief.py              # 输出终端简报 + JSON 落盘
    python3 github_ai_brief.py --json       # 只输出 JSON
    python3 github_ai_brief.py --no-cache   # 忽略当日缓存重新抓取
"""

import argparse
import concurrent.futures
import html
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CACHE_DIR = os.path.join(BASE_DIR, "cache")

# AI 相关判定：name / description / topics 任一命中
AI_PATTERN = re.compile(
    r"(?i)("
    r"artificial[\s-]?intelligence|\bai\b|\bagi\b|\bllms?\b|\bgpt|\bchatgpt|\bcopilot"
    r"|machine[\s-]?learning|deep[\s-]?learning|neural|transformer|diffusion|attention"
    r"|\brag\b|retrieval[\s-]augmented|\bmcp\b|model[\s-]context[\s-]protocol"
    r"|agentic|\bagents?\b|inference|fine[\s-]?tun|embedding|vector[\s-]?(db|database|store)"
    r"|openai|anthropic|claude|gemini|llama|qwen|deepseek|mistral|huggingface"
    r"|multimodal|prompt[\s-]?engineering|vlm|stable[\s-]?diffusion|whisper|sora"
    r"|copilot|codegen|coding[\s-]?agent|autonomous"
    r"|大模型|人工智能|智能体|机器学习|深度学习"
    r")"
)


# --------------------------------------------------------------------------- #
# HTTP
# --------------------------------------------------------------------------- #
def fetch(url, timeout=20, accept=None, retries=3):
    """带指数退避重试的 GET，返回 bytes；失败返回 None。

    本机到 github.com / api.github.com 存在间歇性 SSL 握手超时与 EOF，
    单次失败的噪音很大，因此这里必须多试几次（实测第 3 次才成功的比例不低）。
    """
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(url, headers={
                "User-Agent": UA,
                "Accept": accept or "text/html,application/json,*/*",
                "Accept-Encoding": "gzip, deflate",
                "Accept-Language": "en-US,en;q=0.9",
            })
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read()
                if resp.headers.get("Content-Encoding") == "gzip":
                    import gzip
                    raw = gzip.decompress(raw)
                return raw
        except urllib.error.HTTPError as exc:
            # 403/429 = 限流；不重试，直接放弃并提示
            if exc.code in (403, 429):
                print(f"  [rate-limit] {url} -> HTTP {exc.code}", file=sys.stderr)
                return None
            if attempt == retries:
                print(f"  [warn] fetch failed: {url} -> {exc}", file=sys.stderr)
                return None
            time.sleep(2 * (attempt + 1))
        except Exception as exc:  # noqa: BLE001
            if attempt == retries:
                print(f"  [warn] fetch failed: {url} -> {exc}", file=sys.stderr)
                return None
            time.sleep(2 * (attempt + 1))
    return None


def fetch_json(url):
    raw = fetch(url, accept="application/vnd.github+json")
    if not raw:
        return None
    try:
        return json.loads(raw.decode("utf-8", "ignore"))
    except json.JSONDecodeError:
        return None


# --------------------------------------------------------------------------- #
# 口径 1 / 4：GitHub Trending 页面解析
# --------------------------------------------------------------------------- #
def _text(fragment):
    return html.unescape(re.sub(r"<[^>]+>", "", fragment or "")).strip()


def parse_trending(period="daily", lang_slug=""):
    """返回 [{'repo','url','desc','stars_total','stars_period','lang','topics'}]"""
    url = f"https://github.com/trending/{lang_slug}?since={period}"
    raw = fetch(url)
    if not raw:
        return []
    page = raw.decode("utf-8", "ignore")

    items = []
    for block in re.findall(r'<article class="Box-row">(.*?)</article>', page, re.S):
        # 仓库全名：第一个指向 /owner/repo 的链接
        m = re.search(r'href="/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)"', block)
        if not m:
            continue
        repo = m.group(1)
        # 排除 sponsors / topics 等非仓库路径
        if repo.split("/")[0] in {"sponsors", "topics", "trending", "collections", "explore"}:
            continue

        desc_m = re.search(r'<p class="col-9[^"]*"[^>]*>(.*?)</p>', block, re.S)
        desc = _text(desc_m.group(1)) if desc_m else ""

        # "1,234 stars today" / "1,234 stars this week"
        sp = re.search(r'([\d,]+)\s*stars?\s+(?:today|this\s+week|this\s+month)', block)
        stars_period = int(sp.group(1).replace(",", "")) if sp else 0

        # 语言
        lang_m = re.search(r'itemprop="programmingLanguage">([^<]+)<', block)
        lang = _text(lang_m.group(1)) if lang_m else ""

        # 总 star：形如 <a href="/owner/repo/stargazers" ...> 12,345 </a>
        st = re.search(r'href="/[^"]*/stargazers"[^>]*>\s*(?:<svg.*?</svg>)?\s*([\d,]+)\s*</a>', block, re.S)
        stars_total = int(st.group(1).replace(",", "")) if st else 0

        items.append({
            "repo": repo,
            "url": f"https://github.com/{repo}",
            "desc": desc,
            "stars_period": stars_period,
            "stars_total": stars_total,
            "lang": lang,
            "source": f"trending/{period}",
        })
    return items


def is_ai(item):
    blob = " ".join([
        item.get("repo", ""),
        item.get("desc", ""),
        " ".join(item.get("topics", []) or []),
    ])
    return bool(AI_PATTERN.search(blob))


# --------------------------------------------------------------------------- #
# 口径 2 / 3：Search API
# --------------------------------------------------------------------------- #
def search_repos(query, sort="stars", per_page=50):
    url = (
        "https://api.github.com/search/repositories"
        f"?q={urllib.parse.quote(query)}&sort={sort}&order=desc&per_page={per_page}"
    )
    data = fetch_json(url)
    if not data or "items" not in data:
        return []
    out = []
    for it in data["items"]:
        out.append({
            "repo": it.get("full_name", ""),
            "url": it.get("html_url", ""),
            "desc": (it.get("description") or "").strip(),
            "stars_total": it.get("stargazers_count", 0),
            "forks": it.get("forks_count", 0),
            "lang": it.get("language") or "",
            "topics": it.get("topics", []) or [],
            "created_at": (it.get("created_at") or "")[:10],
            "pushed_at": (it.get("pushed_at") or "")[:10],
            "open_issues": it.get("open_issues_count", 0),
            "source": "search",
        })
    return out


def search_hot_issues(limit=3):
    """取近 30 天 GitHub 上「反应最多」的 AI 相关 issue。

    ⚠ 口径踩坑：GitHub search 的 sort=comments 会被 bot 聊天室刷满
    （2500 评论上限的 coordination/queue 类 issue），完全无信息量。
    必须用 sort=reactions + reactions:>N 过滤，才是人类真实讨论热度。
    """
    since = (datetime.now(timezone.utc) - timedelta(days=30)).strftime("%Y-%m-%d")
    q = f"is:issue reactions:>50 created:>{since}"
    url = (
        "https://api.github.com/search/issues"
        f"?q={urllib.parse.quote(q)}&sort=reactions&order=desc&per_page=30"
    )
    data = fetch_json(url)
    if not data or "items" not in data:
        return []

    noise = re.compile(
        r"(?i)(kustomization|flux-system|renovate|dependabot|flux-health|"
        r"monitor\s+checks|\blampOS\b|coordination|message\s+board|discussion\s+room|"
        r"bump\s+\S+\s+from|chore\(deps\)|nightly\s+build|cve-20\d\d)"
    )
    out = []
    for it in data["items"]:
        repo = (it.get("repository_url") or "").replace("https://api.github.com/repos/", "")
        title = (it.get("title") or "").strip()
        if noise.search(title) or noise.search(repo):
            continue
        if not AI_PATTERN.search(f"{repo} {title}"):
            continue
        out.append({
            "title": title,
            "url": it.get("html_url", ""),
            "repo": repo,
            "comments": it.get("comments", 0),
            "reactions": (it.get("reactions") or {}).get("total_count", 0),
            "created_at": (it.get("created_at") or "")[:10],
            "body": re.sub(r"\s+", " ", (it.get("body") or ""))[:160],
        })

    # 同一仓库最多 2 条，保证结论来自不同项目
    picked, per_repo = [], {}
    for x in out:
        if per_repo.get(x["repo"], 0) >= 2:
            continue
        per_repo[x["repo"]] = per_repo.get(x["repo"], 0) + 1
        picked.append(x)
        if len(picked) >= limit:
            break
    return picked


# --------------------------------------------------------------------------- #
# 四个口径
# --------------------------------------------------------------------------- #
def build_sections():
    sections = {}

    # ---- 口径 1：Trending 当日 star 增量 ----
    # AI 集中在 TypeScript / Python / Go / Rust 等语言榜，日榜全站页通常只有 10~20 条，
    # 因此按「全站日榜 → 语言日榜 → 全站周榜」逐级扩池，直到凑够 10 条 AI 项目。
    print("[1/4] Trending 日榜 ...", file=sys.stderr)
    pool, seen = [], set()

    def _absorb(items):
        for x in items:
            if x["repo"] in seen or not is_ai(x):
                continue
            seen.add(x["repo"])
            pool.append(x)

    # 并发抓全站 + 各语言日榜（串行会超时）
    slugs = ["", "typescript", "python", "go", "rust", "javascript"]
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as ex:
        for items in ex.map(parse_trending, ["daily"] * len(slugs), slugs):
            _absorb(items)

    if len(pool) < 10:
        _absorb(parse_trending("weekly"))

    pool.sort(key=lambda x: x["stars_period"], reverse=True)
    sections["trending_daily"] = pool[:10]

    # ---- 口径 2：近期新晋爆发 ----
    print("[2/4] 新晋爆发仓库 ...", file=sys.stderr)
    cutoff = (datetime.now(timezone.utc) - timedelta(days=30)).strftime("%Y-%m-%d")
    fresh = search_repos(f"created:>{cutoff} stars:>50")
    fresh = [x for x in fresh if is_ai(x)]
    fresh.sort(key=lambda x: x["stars_total"], reverse=True)
    sections["rising"] = fresh[:10]
    time.sleep(2)

    # ---- 口径 3：AI 仓库总 star 排行 ----
    # 未认证 Search API 只有 10 次/分钟，这里最多只打 2 次，其余口径共用配额。
    print("[3/4] 总 star 排行 ...", file=sys.stderr)
    merged, seen3 = [], set()
    for topic in ("llm", "ai"):
        for x in search_repos(f"topic:{topic} stars:>5000", per_page=60):
            if x["repo"] in seen3:
                continue
            seen3.add(x["repo"])
            merged.append(x)
        time.sleep(3)
    merged = [x for x in merged if is_ai(x)]
    merged.sort(key=lambda x: x["stars_total"], reverse=True)
    sections["top_stars"] = merged[:10]

    # ---- 口径 4：Trending 之外的次热项目 + 生态内高讨论度 Issue ----
    # 与口径 1 去重：从池子里取排名 11 之后的项目，避免两节完全重复。
    print("[4/4] 混合视角 ...", file=sys.stderr)
    top10 = {p["repo"] for p in sections["trending_daily"]}
    projects = [x for x in pool if x["repo"] not in top10][:7]
    # 池子不够就用周榜补充
    if len(projects) < 7:
        _absorb(parse_trending("weekly"))
        pool.sort(key=lambda x: x["stars_period"], reverse=True)
        extra = [x for x in pool if x["repo"] not in top10
                 and x["repo"] not in {p["repo"] for p in projects}]
        projects += extra[: 7 - len(projects)]

    # 讨论只从「AI 生态头部仓库」里搜，避免 CI / 运维流水账污染
    # 讨论从全站「反应最多」的 AI issue 里取，避免只盯少数仓库导致话题单一
    discussions = search_hot_issues(limit=3)

    sections["mixed"] = {"projects": projects, "discussions": discussions}
    return sections


# --------------------------------------------------------------------------- #
# 输出
# --------------------------------------------------------------------------- #
def fmt_stars(n):
    if n >= 1000:
        return f"{n / 1000:.1f}k"
    return str(n)


def short_desc(x, limit=120):
    """每个仓库在简报里都要体现「作用」：优先用 description，空则退回 topics，再退回 "-"。"""
    raw = (x.get("desc") or "").strip()
    if not raw:
        topics = [t for t in (x.get("topics") or []) if t]
        raw = "，".join(topics)
    raw = re.sub(r"\s+", " ", raw).replace("|", "\\|").strip()
    if not raw:
        return "-"
    if len(raw) > limit:
        raw = raw[:limit].rsplit(" ", 1)[0].rstrip(" ,，、|") + "…"
    return raw


def render(sections, day):
    L = []
    L.append(f"# GitHub AI 热度简报 · {day}")
    L.append("")
    L.append("> 四个口径各 10 条，共 40 条。star 数据为抓取时刻快照。")
    L.append("")

    L.append("## 一、Trending 当日 star 增量 Top 10")
    L.append("")
    L.append("| # | 仓库 | 简介 | 今日 +star | 累计 | 语言 |")
    L.append("|---|------|------|-----------|------|------|")
    for i, x in enumerate(sections["trending_daily"], 1):
        desc = short_desc(x)
        L.append(f"| {i} | [{x['repo']}]({x['url']}) | {desc} | +{x['stars_period']} | {fmt_stars(x['stars_total'])} | {x['lang'] or '-'} |")
    L.append("")

    L.append("## 二、近期新晋爆发 Top 10（近 30 天创建）")
    L.append("")
    L.append("| # | 仓库 | 简介 | star | 创建 | 语言 |")
    L.append("|---|------|------|------|------|------|")
    for i, x in enumerate(sections["rising"], 1):
        desc = short_desc(x)
        L.append(f"| {i} | [{x['repo']}]({x['url']}) | {desc} | {fmt_stars(x['stars_total'])} | {x['created_at']} | {x['lang'] or '-'} |")
    L.append("")

    L.append("## 三、AI 仓库总 star 排行 Top 10")
    L.append("")
    L.append("| # | 仓库 | 简介 | 总 star | fork | 语言 |")
    L.append("|---|------|------|---------|------|------|")
    for i, x in enumerate(sections["top_stars"], 1):
        desc = short_desc(x)
        L.append(f"| {i} | [{x['repo']}]({x['url']}) | {desc} | {fmt_stars(x['stars_total'])} | {fmt_stars(x.get('forks', 0))} | {x['lang'] or '-'} |")
    L.append("")

    L.append("## 四、Trending + 热门讨论混合")
    L.append("")
    L.append("### 4.1 项目（7 条）")
    L.append("")
    L.append("| # | 仓库 | 简介 | 今日 +star | 语言 |")
    L.append("|---|------|------|-----------|------|")
    for i, x in enumerate(sections["mixed"]["projects"], 1):
        desc = short_desc(x)
        L.append(f"| {i} | [{x['repo']}]({x['url']}) | {desc} | +{x['stars_period']} | {x['lang'] or '-'} |")
    L.append("")
    L.append("### 4.2 高讨论度 AI Issue（3 条 · 按 reactions 排序）")
    L.append("")
    if not sections["mixed"]["discussions"]:
        L.append("_本次抓取未取到符合条件的讨论（GitHub 接口限流或当日无高热度 issue）。_")
        L.append("")
    for i, d in enumerate(sections["mixed"]["discussions"], 1):
        react = f" · {d['reactions']} reactions" if d.get("reactions") else ""
        L.append(f"{i}. **{d['title'][:100]}** — `{d['repo']}` · {d['comments']} 评论{react} · {d['created_at']}")
        L.append(f"   {d['url']}")
        if d.get("body"):
            L.append(f"   > {d['body'][:140]}")
    L.append("")

    # 统计
    total = (
        len(sections["trending_daily"]) + len(sections["rising"])
        + len(sections["top_stars"]) + len(sections["mixed"]["projects"])
        + len(sections["mixed"]["discussions"])
    )
    L.append(f"---\n共 {total} 条 · 抓取时间 {datetime.now().strftime('%Y-%m-%d %H:%M')}")
    return "\n".join(L)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--no-cache", action="store_true")
    ap.add_argument("--out-dir", default=BASE_DIR)
    args = ap.parse_args()

    day = datetime.now().strftime("%Y-%m-%d")
    os.makedirs(CACHE_DIR, exist_ok=True)
    cache_file = os.path.join(CACHE_DIR, f"{day}.json")

    if os.path.exists(cache_file) and not args.no_cache:
        with open(cache_file, encoding="utf-8") as f:
            sections = json.load(f)
    else:
        sections = build_sections()

        # 空结果保护：某口径抓空时保留旧缓存对应段（如果有）
        prev = {}
        for name in sorted(os.listdir(CACHE_DIR), reverse=True):
            if name.endswith(".json") and name != f"{day}.json":
                try:
                    with open(os.path.join(CACHE_DIR, name), encoding="utf-8") as f:
                        prev = json.load(f)
                    break
                except Exception:  # noqa: BLE001
                    pass
        for k, v in sections.items():
            if not v and k in prev:
                sections[k] = prev[k]
                print(f"  [fallback] {k} 为空，复用上次缓存", file=sys.stderr)

        with open(cache_file, "w", encoding="utf-8") as f:
            json.dump(sections, f, ensure_ascii=False, indent=2)

    if args.json:
        print(json.dumps(sections, ensure_ascii=False, indent=2))
    else:
        md = render(sections, day)
        out = os.path.join(args.out_dir, f"github-ai-brief-{day}.md")
        with open(out, "w", encoding="utf-8") as f:
            f.write(md)
        print(md)
        print(f"\n[saved] {out}", file=sys.stderr)


if __name__ == "__main__":
    main()
