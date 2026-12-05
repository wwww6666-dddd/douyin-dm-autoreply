#!/usr/bin/env python
"""dsh-memewiki 梗库查询/每日学习工具。

数据来自 GitHub: thawline/dsh-memewiki（MIT），SQLite 词库来自 cnmeme.wiki。
不抓热榜，不联网猜梗：只查本地词库；refresh 时才从 GitHub 更新。

用法：
  python dm_memes.py meta
  python dm_memes.py refresh
  python dm_memes.py daily [--force] [--limit 8]
  python dm_memes.py lookup --text "你这也太典了"
  python dm_memes.py brief --text "今天又被老板抓去加班" --context "烦死了"
  python dm_memes.py search --query "典"
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import re
import shutil
import sqlite3
import subprocess
import tempfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
from typing import Any, Iterable

ROOT = Path(ROOT)
STATE = ROOT / "_shared" / "state" / "douyin-dm"
DATA_DIR = ROOT / "_shared" / "data" / "dsh-memewiki"
DB_PATH = DATA_DIR / "memes.db"
REPO_DIR = ROOT / "_cache" / "dsh-memewiki"
DAILY_PATH = STATE / "memes-daily.json"
META_PATH = STATE / "memes-meta.json"
REPO_URL = "https://github.com/thawline/dsh-memewiki.git"

_ALL_CACHE: list[dict[str, Any]] | None = None
_ALL_MTIME = 0

# 这些标签直接判为不适合拿来开玩笑；宁可少玩，不冒犯。
UNSAFE_TAGS = {
    "擦边", "擦边球", "软色情", "软色情营销", "色情内容", "低俗", "恶俗",
    "地狱笑话", "政治", "政治梗", "政治讽刺", "政治事件", "政治动荡", "政治正确",
    "军事", "军事梗", "恐怖", "恐怖游戏", "恐怖悬疑", "网络暴力",
    "性别议题", "性别争议", "性别对立", "地域黑", "地域歧视", "民族", "少数民族",
    "宗教", "宗教元素", "宗教文化", "未成年", "赌博", "赌博文化", "毒品",
    "自杀", "死亡", "角色死亡", "暴力", "血腥", "恋童", "性转", "性少数",
    "同性恋", "男同性恋题材", "真夏夜的淫梦", "黑称", "综艺梗", "历史梗",
}

# 标题/摘要里出现这些词，也不进“每日梗”和自动提示。
UNSAFE_WORDS = (
    "政治", "大选", "选举", "战争", "开战", "空难", "坠机", "地震", "洪水", "台风灾害",
    "疫情", "封控", "去世", "死亡", "自杀", "跳楼", "强奸", "性侵", "色情", "裸体",
    "约炮", "嫖娼", "毒品", "吸毒", "赌博", "枪击", "屠杀", "恐怖袭击", "种族灭绝",
    "地域黑", "男女对立", "女权", "男权", "民族仇恨", "宗教冲突", "恋童", "未成年",
    "彩礼", "婚姻法", "离婚", "性别", "女性", "男性", "女权", "男权", "地域歧视",
    "开车", "少儿不宜", "性暗示", "体位", "臀部", "屁股", "擦边", "软色情",
    "新疆", "河南", "东北", "上海人", "北京人", "袁世凯", "皇帝", "皇室", "帝王", "龙袍", "天家",
    "R18", "r18", "成人向", "里番", "黄油", "对魔忍", "H游戏", "性感",
)

STOPWORDS = {
    "什么", "怎么", "这个", "那个", "就是", "不是", "可以", "没有", "一个", "真的",
    "感觉", "现在", "今天", "明天", "昨天", "怎么", "为什么", "啥意思", "什么梗",
}

CATEGORY_TAGS: list[tuple[str, tuple[str, ...]]] = [
    ("日常", ("生活用语", "日常", "社交媒体", "情绪表达", "口头禅", "幽默表达")),
    ("打工人/学习", ("职场文化", "校园梗", "打工人", "学习", "上班", "学生")),
    ("吃货", ("美食", "吃货", "食物")),
    ("游戏/二次元", ("游戏梗", "二次元", "acgn", "动画梗", "电竞梗")),
    ("影视/音乐", ("电影梗", "电视剧梗", "音乐梗", "台词模仿")),
    ("动物/表情包", ("动物梗", "表情包", "图像梗", "萌宠")),
    ("情感/社交", ("情感关系", "恋爱", "社交", "友情")),
    ("网络热词", ("网络用语", "网络迷因", "谐音梗", "句式模板", "抽象文化")),
]

# 不是只认标题：按聊天话题找相关梗，让 6792 条全库都能被“想起来”。
TOPIC_TERMS: dict[str, tuple[str, ...]] = {
    "游戏": ("游戏", "开黑", "上分", "排位", "连跪", "原神", "王者", "吃鸡", "英雄联盟", "lol", "steam", "手游", "抽卡", "氪金", "副本", "boss"),
    "上班": ("上班", "打工", "加班", "老板", "同事", "公司", "开会", "下班", "工资", "摸鱼", "周报", "裁员", "实习", "工位"),
    "学习": ("上课", "考试", "作业", "论文", "毕业", "老师", "同学", "复习", "挂科", "学校", "宿舍", "早八", "期末"),
    "恋爱": ("对象", "女朋友", "男朋友", "恋爱", "分手", "相亲", "结婚", "约会", "暧昧", "前任", "宝宝", "喜欢的人"),
    "吃饭": ("吃饭", "火锅", "烧烤", "奶茶", "咖啡", "外卖", "减肥", "饿了", "美食", "零食", "夜宵", "食堂"),
    "睡觉": ("睡觉", "熬夜", "失眠", "困了", "起床", "早睡", "午觉", "睡了"),
    "天气": ("天气", "下雨", "下雪", "热死", "冷死", "刮风", "太阳", "降温", "升温"),
    "周末": ("周末", "放假", "假期", "旅游", "出去玩", "宅家", "逛街", "休息"),
    "动物": ("猫", "狗", "宠物", "动物园", "萌宠", "小猫", "小狗", "猫咪", "狗狗"),
    "情绪": ("开心", "难过", "生气", "无语", "离谱", "尴尬", "崩溃", "烦死", "好累", "累", "心累", "疲惫", "焦虑", "害怕", "紧张", "破防", "麻了"),
    "钱": ("没钱", "好穷", "工资", "花呗", "信用卡", "股票", "基金", "投资", "亏了", "赚了", "彩票", "房租"),
    "代码": ("代码", "程序", "bug", "开发", "项目", "电脑", "手机", "ai", "模型", "服务器", "部署", "上线"),
    "影视": ("电影", "电视剧", "综艺", "动漫", "动画", "番剧", "追剧", "演员", "导演", "剧情"),
    "音乐": ("歌", "音乐", "唱歌", "演唱会", "耳机", "循环", "dj", "旋律"),
    "运动": ("足球", "篮球", "比赛", "健身", "跑步", "运动", "球赛", "冠军", "输了", "赢了"),
}

REACTION_WORDS = (
    "哈哈", "笑死", "牛", "啊", "这", "真的", "确实", "离谱", "无语", "然后",
    "所以", "那", "你", "我", "他", "她", "它", "咋", "什么", "怎么", "为啥",
    "不是", "对", "好", "行", "可以", "吗", "呢", "吧", "嘛", "哦", "噢",
)


TOPIC_TAGS: dict[str, set[str]] = {
    "游戏": {"游戏梗", "电竞梗", "二次元", "acgn", "动画梗"},
    "上班": {"职场文化", "打工人"},
    "学习": {"校园梗", "学习", "学生"},
    "恋爱": {"情感关系", "恋爱", "社交"},
    "吃饭": {"美食", "吃货", "食物"},
    "睡觉": {"情绪表达"},
    "天气": {"生活用语"},
    "周末": {"旅游"},
    "动物": {"动物梗", "表情包", "萌宠", "图像梗"},
    "情绪": {"情绪表达", "幽默表达", "抽象文化"},
    "钱": {"消费现象", "职场文化"},
    "代码": {"科技"},
    "影视": {"电影梗", "电视剧梗", "台词模仿"},
    "音乐": {"音乐梗", "声音梗"},
    "运动": {"体育梗", "赛事梗", "运动"},
}


def _clean(text: str, limit: int | None = None) -> str:
    t = re.sub(r"\s+", " ", (text or "").strip())
    if limit and len(t) > limit:
        t = t[: limit - 1].rstrip() + "…"
    return t


def _tags(text: str) -> list[str]:
    return [x.strip() for x in re.split(r"[、,，]", text or "") if x.strip()]


def is_safe(row: dict[str, Any]) -> bool:
    tags = set(_tags(row.get("tags") or ""))
    if tags & UNSAFE_TAGS:
        return False
    blob = " ".join(str(row.get(k) or "") for k in ("title", "summary", "usage", "origin", "aliases"))
    return not any(w in blob for w in UNSAFE_WORDS)


def _polarity(row: dict[str, Any]) -> str:
    """梗的褒贬：库里没标就按标签/释义粗分，给回复智能体定语气。"""
    val = str(row.get("polarity") or "").strip()
    if val:
        return val
    blob = " ".join(str(row.get(k) or "") for k in ("title", "tags", "usage", "summary", "origin"))
    if any(w in blob for w in ("骂", "嘲讽", "阴阳", "贬义", "侮辱", "怼", "嘲", "喷", "损")):
        return "贬义"
    if any(w in blob for w in ("夸", "赞美", "褒义", "正面", "称赞", "褒")):
        return "褒义"
    return "中性"


def _row_dict(row: sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    d["tags"] = _clean(d.get("tags") or "", 160)
    d["aliases"] = _clean(d.get("aliases") or "", 160)
    d["summary"] = re.sub(r"^(来源|出处)[：:\s]*", "", _clean(d.get("summary") or "", 260))
    d["usage"] = re.sub(r"^用法[：:\s]*", "", _clean(d.get("usage") or "", 300))
    d["origin"] = _clean(d.get("origin") or "", 220)
    d["safe_for_joke"] = is_safe(d)
    d["polarity"] = _polarity(d)
    return d


def connect() -> sqlite3.Connection:
    if not DB_PATH.exists():
        raise FileNotFoundError(f"梗库不存在：{DB_PATH}，先跑 python dm_memes.py refresh")
    con = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    return con


LEARNED = STATE / "memes-learned.json"


def learned_rows() -> list[dict[str, Any]]:
    """从私信里学到的新梗，和词库一起参与检索。"""
    try:
        data = json.loads(LEARNED.read_text(encoding="utf-8"))
    except Exception:
        return []
    rows = []
    for x in data.get("items", []):
        term = str(x.get("term") or "").strip()
        if not term:
            continue
        rows.append({
            "title": term,
            "slug": "",
            "tags": ",".join(x.get("tags") or ["聊天学到"]),
            "usage": x.get("usage") or "",
            "origin": "learned_from_chat",
            "summary": x.get("summary") or (x.get("examples") or [""])[0][:120],
            "aliases": ",".join(x.get("aliases") or []),
            "safe_for_joke": bool(x.get("safe_for_joke", True)),
            "polarity": x.get("polarity") or "中性",
            "learned_count": int(x.get("count") or 1),
        })
    return rows


def load_all() -> list[dict[str, Any]]:
    global _ALL_CACHE, _ALL_MTIME
    try:
        mtime = (DB_PATH.stat().st_mtime_ns, LEARNED.stat().st_mtime_ns if LEARNED.exists() else 0)
    except Exception:
        mtime = (0, 0)
    if _ALL_CACHE is not None and mtime == _ALL_MTIME:
        return _ALL_CACHE
    try:
        with connect() as con:
            rows = [_row_dict(r) for r in con.execute(
                "SELECT title, slug, tags, usage, origin, summary, aliases FROM memes"
            )]
    except FileNotFoundError:
        rows = []
    rows += learned_rows()
    _ALL_CACHE, _ALL_MTIME = rows, mtime
    return rows


def meta() -> dict[str, Any]:
    out: dict[str, Any] = {"db": str(DB_PATH), "exists": DB_PATH.exists()}
    if DB_PATH.exists():
        out["size"] = DB_PATH.stat().st_size
        try:
            with connect() as con:
                out["count"] = con.execute("SELECT count(*) FROM memes").fetchone()[0]
                out["built"] = dict(con.execute("SELECT key, value FROM meta").fetchall())
        except Exception as exc:
            out["error"] = repr(exc)[:200]
    try:
        out["state"] = json.loads(META_PATH.read_text(encoding="utf-8"))
    except Exception:
        pass
    return out


def refresh() -> dict[str, Any]:
    """从 GitHub 拉最新词库；失败时保留旧库。"""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    REPO_DIR.parent.mkdir(parents=True, exist_ok=True)
    pulled = ""
    try:
        if (REPO_DIR / ".git").exists():
            proc = subprocess.run(
                ["git", "-C", str(REPO_DIR), "pull", "--ff-only"],
                capture_output=True, text=True, timeout=180,
            )
            pulled = (proc.stdout or proc.stderr or "").strip()[-300:]
            if proc.returncode != 0:
                raise RuntimeError(pulled or "git pull failed")
        else:
            proc = subprocess.run(
                ["git", "clone", "--depth", "1", REPO_URL, str(REPO_DIR)],
                capture_output=True, text=True, timeout=300,
            )
            pulled = (proc.stdout or proc.stderr or "").strip()[-300:]
            if proc.returncode != 0:
                raise RuntimeError(pulled or "git clone failed")
        src = REPO_DIR / "data" / "memes.db"
        if not src.exists():
            raise RuntimeError("仓库里没有 data/memes.db")
        tmp = DATA_DIR / f"memes.db.tmp-{os.getpid()}"
        shutil.copy2(src, tmp)
        if DB_PATH.exists():
            backup = DATA_DIR / "memes.db.bak"
            shutil.copy2(DB_PATH, backup)
        os.replace(tmp, DB_PATH)
    except Exception as exc:
        return {"ok": False, "error": repr(exc)[:500], "db": str(DB_PATH), "meta": meta()}

    commit = ""
    try:
        commit = subprocess.run(
            ["git", "-C", str(REPO_DIR), "log", "-1", "--format=%H %cI"],
            capture_output=True, text=True, timeout=20,
        ).stdout.strip()
    except Exception:
        pass
    info = {
        "refreshed_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "source": REPO_URL,
        "commit": commit,
        "pull": pulled,
    }
    META_PATH.write_text(json.dumps(info, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"ok": True, **info, "meta": meta()}


def _score(row: dict[str, Any], q: str) -> int:
    title = row.get("title") or ""
    aliases = _tags(row.get("aliases") or "")
    qn = q.lower()
    # 单字词条只保留“典”这种明确玩梗的，避免“杭州”命中“州”。
    if len(title) == 1 and title != "典":
        return 0
    if qn == title.lower():
        return 120
    if title and title.lower() in qn:
        return 100 + min(len(title), 20)
    for a in aliases:
        if a and a.lower() in qn:
            if len(a) == 1 and a != "典":
                continue
            return 80 + min(len(a), 20)
    if len(qn) >= 3 and qn in title.lower():
        return 50 + min(len(qn), 20)
    return 0


def detect_topics(text: str) -> list[str]:
    """从聊天文本里判断话题，不要求出现某个梗的标题。"""
    t = (text or "").lower()
    found = []
    for topic, words in TOPIC_TERMS.items():
        if any(w.lower() in t for w in words):
            found.append(topic)
    return found


def _compact(row: dict[str, Any], why: list[str]) -> dict[str, Any]:
    return {
        "title": row["title"],
        "summary": _clean(row.get("summary") or "", 120),
        "usage": _clean(row.get("usage") or "", 180),
        "tags": row.get("tags") or "",
        "aliases": row.get("aliases") or "",
        "polarity": row.get("polarity") or "中性",
        "why": why,
        "safe_for_joke": True,
    }


def brief_text(text: str, context: Iterable[str] | None = None, limit: int = 3) -> list[dict[str, Any]]:
    """按“原话 + 最近上下文 + 话题”从全库找最相关的梗。

    不是只返回当天 8 条：所有 6792 条都参与检索，但只把最相关的 1-3 条
    放进上下文，避免把整库塞给模型。
    """
    current = _clean(text or "")
    ctx_items = [_clean(x) for x in (context or []) if _clean(x)]
    ctx = " ".join(ctx_items[-6:])
    if not current and not ctx:
        return []
    try:
        rows = load_all()
    except Exception:
        return []
    current_topics = detect_topics(current)
    context_topics = detect_topics(ctx)
    # 短句/接话才借上下文话题；完整陈述不硬扯上一句，避免“杭州第一美”被“电脑卡死”带跑。
    use_context = (not current) or bool(current_topics) or any(w in current for w in REACTION_WORDS)
    topics = list(dict.fromkeys(current_topics + (context_topics if use_context else [])))
    ctx_match = ctx if use_context else ""
    # 只拿当前话/上下文里真正出现的词去匹配，不能因为同话题就全捞。
    topic_queries: dict[str, list[str]] = {}
    for topic in topics:
        qwords = []
        for w in TOPIC_TERMS.get(topic, ()):
            if w.lower() in current.lower() or (use_context and w.lower() in ctx.lower()):
                qwords.append(w)
        if qwords:
            topic_queries[topic] = qwords
    hits: list[tuple[int, dict[str, Any], list[str]]] = []
    for row in rows:
        if not row.get("safe_for_joke"):
            continue
        title = row.get("title") or ""
        if len(title) == 1 and title != "典":
            continue
        score = 0
        why: list[str] = []
        if current:
            exact = _score(row, current)
            if exact:
                score += exact * 2
                why.append("原话命中")
            ctx_exact = _score(row, ctx_match) if ctx_match else 0
            if ctx_exact:
                score += ctx_exact // 2
                why.append("上下文命中")
        blob = " ".join(str(row.get(k) or "") for k in ("title", "aliases", "tags", "summary", "usage"))
        rt = set(_tags(row.get("tags") or ""))
        kw_hits: list[str] = []
        for topic in topics:
            weight = 1 if topic in current_topics else 0.6
            kws = [w for w in topic_queries.get(topic, []) if w.lower() in blob.lower()]
            if kws:
                score += min(len(kws), 3) * int(20 * weight)
                kw_hits.extend(kws)
                label = f"话题：{topic}"
                if label not in why:
                    why.append(label)
            if rt & TOPIC_TAGS.get(topic, set()):
                # 明确话题标签比“正文里碰巧出现一个词”更可靠。
                score += int(30 * weight)
                label = f"话题：{topic}"
                if label not in why:
                    why.append(label)
        if kw_hits:
            why.append(f"关键词：{'、'.join(dict.fromkeys(kw_hits))[:30]}")
        if score < 24:
            continue
        hits.append((score, row, why))
    hits.sort(key=lambda x: (-x[0], hashlib.sha1(f"{current}:{x[1]['title']}".encode()).hexdigest()))
    out = []
    seen = set()
    for _, row, why in hits:
        if row["title"] in seen:
            continue
        seen.add(row["title"])
        out.append(_compact(row, why[:3] or ["相关"]))
        if len(out) >= limit:
            break
    return out


def lookup_text(text: str, limit: int = 3) -> list[dict[str, Any]]:
    q = _clean(text or "")
    if len(q) < 2:
        return []
    try:
        rows = load_all()
    except Exception:
        return []
    hits = []
    for row in rows:
        if not row["safe_for_joke"]:
            continue
        score = _score(row, q)
        if score:
            hits.append((score, row))
    hits.sort(key=lambda x: (-x[0], x[1].get("title") or ""))
    out = []
    seen = set()
    for _, row in hits:
        if row["title"] in seen:
            continue
        seen.add(row["title"])
        out.append({
            "title": row["title"],
            "aliases": row["aliases"],
            "summary": row["summary"],
            "usage": row["usage"],
            "tags": row["tags"],
            "source": row["origin"][:120],
            "safe_for_joke": True,
        })
        if len(out) >= limit:
            break
    return out


def search(query: str, limit: int = 8) -> list[dict[str, Any]]:
    q = _clean(query or "")
    if not q:
        return []
    learned = [(max(_score(r, q), 10), r) for r in learned_rows() if r["safe_for_joke"] and _score(r, q)]
    with connect() as con:
        rows = [_row_dict(r) for r in con.execute(
            """SELECT title, slug, tags, usage, origin, summary, aliases FROM memes
               WHERE title LIKE ? OR aliases LIKE ? OR summary LIKE ? OR tags LIKE ?
               LIMIT 80""",
            tuple(f"%{q}%" for _ in range(4)),
        )]
    scored = [(max(_score(r, q), 10), r) for r in rows if r["safe_for_joke"]]
    scored += learned
    scored.sort(key=lambda x: (-x[0], x[1]["title"]))
    return [r for _, r in scored[:limit]]


def _daily_pool(rows: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    pool = []
    for r in rows:
        if not r["safe_for_joke"]:
            continue
        if not r["usage"] or not r["summary"]:
            continue
        if len(r["title"]) < 2 or len(r["title"]) > 16:
            continue
        if r["title"] in STOPWORDS or len(r["summary"]) < 18:
            continue
        pool.append(r)
    return pool


def _pick(category: str, tags: tuple[str, ...], pool: list[dict[str, Any]], date_key: str, used: set[str]) -> dict[str, Any] | None:
    candidates = []
    for r in pool:
        if r["title"] in used:
            continue
        rt = set(_tags(r["tags"]))
        if rt & set(tags):
            candidates.append(r)
    if not candidates:
        return None
    # 同一天固定，跨天会换；不是纯随机，避免每天完全重复。
    candidates.sort(key=lambda r: hashlib.sha1(f"{date_key}:{category}:{r['title']}".encode()).hexdigest())
    return candidates[0]


def daily(force: bool = False, limit: int = 8) -> dict[str, Any]:
    today = datetime.now().astimezone().strftime("%Y-%m-%d")
    if not force:
        try:
            old = json.loads(DAILY_PATH.read_text(encoding="utf-8"))
            if old.get("date") == today and old.get("entries"):
                return old
        except Exception:
            pass
    rows = _daily_pool(load_all())
    picked: list[dict[str, Any]] = []
    used: set[str] = set()
    for category, tags in CATEGORY_TAGS:
        r = _pick(category, tags, rows, today, used)
        if r:
            picked.append({"category": category, "title": r["title"], "summary": r["summary"],
                           "usage": r["usage"], "tags": r["tags"], "aliases": r["aliases"],
                           "source": r["origin"][:180], "safe_for_joke": True})
            used.add(r["title"])
        if len(picked) >= limit:
            break
    if len(picked) < limit:
        rest = [r for r in rows if r["title"] not in used]
        rest.sort(key=lambda r: hashlib.sha1(f"{today}:fill:{r['title']}".encode()).hexdigest())
        for r in rest[: limit - len(picked)]:
            picked.append({"category": "补充", "title": r["title"], "summary": r["summary"],
                           "usage": r["usage"], "tags": r["tags"], "aliases": r["aliases"],
                           "source": r["origin"][:180], "safe_for_joke": True})
            used.add(r["title"])
    all_rows = load_all()
    data = {
        "date": today,
        "source": "dsh-memewiki / cnmeme.wiki",
        "kind": "warmup",
        "total": len(all_rows),
        "safe_count": sum(1 for r in all_rows if r.get("safe_for_joke")),
        "count": len(picked),
        "note": f"这 8 条只是每天热身；全库 {len(all_rows)} 条都在，按对话用 brief/lookup/search 查，别只靠这 8 条。",
        "entries": picked,
    }
    DAILY_PATH.parent.mkdir(parents=True, exist_ok=True)
    DAILY_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return data


def main() -> None:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("meta")
    sub.add_parser("refresh")
    p_daily = sub.add_parser("daily")
    p_daily.add_argument("--force", action="store_true")
    p_daily.add_argument("--limit", type=int, default=8)
    p_lookup = sub.add_parser("lookup")
    p_lookup.add_argument("--text", required=True)
    p_lookup.add_argument("--limit", type=int, default=3)
    p_brief = sub.add_parser("brief")
    p_brief.add_argument("--text", default="")
    p_brief.add_argument("--context", action="append", default=[])
    p_brief.add_argument("--limit", type=int, default=3)
    p_search = sub.add_parser("search")
    p_search.add_argument("--query", required=True)
    p_search.add_argument("--limit", type=int, default=8)
    args = parser.parse_args()

    if args.cmd == "meta":
        out = meta()
    elif args.cmd == "refresh":
        out = refresh()
    elif args.cmd == "daily":
        out = daily(force=args.force, limit=args.limit)
    elif args.cmd == "lookup":
        out = {"query": args.text, "hits": lookup_text(args.text, args.limit)}
    elif args.cmd == "brief":
        out = {
            "query": args.text,
            "context": args.context,
            "topics": detect_topics(" ".join([args.text] + args.context)),
            "total": len(load_all()),
            "note": "全库检索；返回最相关的几条，不是只查当天 8 条。",
            "hits": brief_text(args.text, args.context, args.limit),
        }
    else:
        out = {"query": args.query, "hits": search(args.query, args.limit)}
    print(json.dumps(out, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
