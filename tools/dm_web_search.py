#!/usr/bin/env python
"""Bing 网页搜索，给值守遇到不认识的梗/黑话时用。

用法：
  dm_web_search.py "稳如老狗 梗"
  dm_web_search.py "uu 网络用语" --limit 5
  dm_web_search.py "yyds 是什么梗" --learn --term "yyds"

只读搜索，不登录、不发消息。输出 JSON：ok/query/results[title,snippet,url]。
加 --learn 时把结果写进 memes-learned.json，下次 dm_memes search 直接命中。
"""
from __future__ import annotations

import argparse
import html
import json
import re
import urllib.parse
import urllib.request


def _get(url: str) -> str:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/124.0 Safari/537.36",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        },
    )
    with urllib.request.urlopen(req, timeout=20) as r:
        raw = r.read()
    for enc in ("utf-8", "gb18030", "latin-1"):
        try:
            return raw.decode(enc)
        except Exception:
            continue
    return raw.decode("utf-8", "ignore")


def _text(s: str) -> str:
    s = re.sub(r"<script.*?</script>", " ", s, flags=re.S | re.I)
    s = re.sub(r"<style.*?</style>", " ", s, flags=re.S | re.I)
    s = re.sub(r"<[^>]+>", " ", s)
    return re.sub(r"\s+", " ", html.unescape(s)).strip()


def bing(query: str, limit: int) -> list[dict]:
    url = "https://www.bing.com/search?q=" + urllib.parse.quote(query) + "&setlang=zh-CN&mkt=zh-CN&cc=CN"
    page = _get(url)
    blocks = re.findall(r'<li class="b_algo".*?</li>', page, flags=re.S | re.I)
    out = []
    for b in blocks:
        m = re.search(r"<h2[^>]*>.*?<a[^>]+href=\"([^\"]+)\"[^>]*>(.*?)</a>", b, flags=re.S | re.I)
        if not m:
            continue
        href = html.unescape(m.group(1))
        title = _text(m.group(2))
        p = re.search(r"<p[^>]*>(.*?)</p>", b, flags=re.S | re.I)
        snippet = _text(p.group(1)) if p else ""
        if title:
            out.append({"title": title[:120], "snippet": snippet[:400], "url": href[:300]})
        if len(out) >= limit:
            break
    return out


def duck(query: str, limit: int) -> list[dict]:
    url = "https://html.duckduckgo.com/html/?q=" + urllib.parse.quote(query)
    page = _get(url)
    out = []
    for m in re.finditer(r'<a rel="nofollow" class="result__a" href="([^"]+)">(.*?)</a>.*?<a class="result__snippet"[^>]*>(.*?)</a>', page, flags=re.S | re.I):
        out.append({"title": _text(m.group(2))[:120], "snippet": _text(m.group(3))[:400], "url": html.unescape(m.group(1))[:300]})
        if len(out) >= limit:
            break
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("query")
    ap.add_argument("--limit", type=int, default=5)
    ap.add_argument("--learn", action="store_true", help="把这次查到的梗写进 memes-learned.json")
    ap.add_argument("--term", default="", help="写库时的梗名；不传就从 query 推断")
    ap.add_argument("--summary", default="", help="写库摘要；不传取搜索结果")
    ap.add_argument("--usage", default="", help="写库用法")
    ap.add_argument("--aliases", default="")
    ap.add_argument("--tags", default="网页查梗")
    ap.add_argument("--polarity", choices=["褒义", "中性", "贬义"], default="中性", help="梗的褒贬语气")
    ap.add_argument("--unsafe", action="store_true", help="标记为不适合开玩笑")
    args = ap.parse_args()
    results = []
    errors = []
    for fn in (bing, duck):
        try:
            results = fn(args.query, max(1, min(args.limit, 8)))
            if results:
                break
        except Exception as e:
            errors.append(f"{fn.__name__}: {e}")
    learned = None
    if args.learn and results:
        from dm_learn_meme import load, save, upsert

        term = (args.term or re.sub(r"(是什么梗|什么意思|啥梗|梗|网络用语|出处)", "", args.query)).strip(" ：:？?")
        best = next(
            (r for r in results if any(k in (r["title"] + r["snippet"]) for k in ("梗", "意思", "网络用语", "出处"))),
            results[0],
        )
        item = {
            "term": term[:40],
            "summary": (args.summary or best["snippet"] or best["title"])[:300],
            "usage": (args.usage or "遇到同样说法时按这个意思接，不要解释成百科")[:300],
            "aliases": [x.strip() for x in args.aliases.replace("|", ",").split(",") if x.strip()],
            "tags": [x.strip() for x in args.tags.replace("|", ",").split(",") if x.strip()],
            "examples": [],
            "polarity": args.polarity,
            "safe_for_joke": not args.unsafe,
            "source": "web_search",
        }
        data = load()
        action = upsert(data, item)
        save(data)
        learned = {"action": action, "term": item["term"], "summary": item["summary"]}
    print(json.dumps({"ok": bool(results), "query": args.query, "results": results, "errors": errors, "learned": learned}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
