"""回复口吻硬校验：像本人说话，不暴露机器过程。"""
from __future__ import annotations

# 这些词一出现就说明在描述“系统怎么处理”，不是人在聊天
ROBOT_TERMS = [
    "加载", "卡片", "解析", "识别", "没跟过来", "接口", "抓取",
    "后台", "AI抖音", "视频总结", "读取失败", "系统里", "数据库",
    "缓存", "模型", "处理完", "转交",
]


def robot_hits(text: str) -> list[str]:
    return [w for w in ROBOT_TERMS if w in (text or "")]


def check_messages(messages: list[dict]) -> list[str]:
    hits: list[str] = []
    for m in messages:
        if m.get("type") == "text":
            for w in robot_hits(m.get("text") or ""):
                if w not in hits:
                    hits.append(w)
    return hits
