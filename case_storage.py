"""Attribute serialized case-library bytes to selectable storage dimensions."""

from __future__ import annotations

import json

if __package__:
    from .case_library import feedback_closed
    from .group_names import clean_group_name
else:
    from case_library import feedback_closed
    from group_names import clean_group_name


STORAGE_VIEWS = {"feedback", "groups", "users", "analysis"}


def _size(value):
    return len(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


def _has_analysis(case):
    if str(case.get("analysis") or "").strip():
        return True
    history = case.get("analysis_history")
    return isinstance(history, list) and any(
        isinstance(row, dict)
        and row.get("status") == "success"
        and str(row.get("analysis") or "").strip()
        for row in history
    )


def _case_group(case, view, group_names):
    if view == "feedback":
        return ("feedback", "已反馈") if feedback_closed(case) else ("no-feedback", "未反馈")
    if view == "analysis":
        return _analysis_group(_has_analysis(case))
    if view == "groups":
        group = str(case.get("group_id") or "").strip()
        if not group:
            return "group:", "无群聊"
        name = group_names.get(group)
        return f"group:{group}", f"{name} · {group}" if name else f"群 {group}"
    user = str(case.get("caster_id") or "")
    name = str(case.get("caster_name") or "")
    return f"user:{user}", f"{name} · {user}" if name and user else user or "未知用户"


def _analysis_group(has_analysis):
    return ("analysis", "有 AI 解卦") if has_analysis else ("no-analysis", "无 AI 解卦")


def _chat_group(chat, view):
    if view == "feedback":
        return "admin-chat", "管理员解卦对话"
    if view == "groups":
        return "admin-chat", "管理后台"
    if view == "users":
        identity = chat["administrator_id"]
        return f"admin:{identity}", f"管理员 · {identity}"
    return _analysis_group(
        any(turn["status"] == "success" and turn["reply"] for turn in chat["turns"])
    )


def storage_distribution(library, chat_snapshot, view, *, online_group_names=None):
    """Measure both values and retain unattributed JSON bytes as library structure."""
    groups = {}

    def add(group, size, *, cases=0, chats=0):
        key, label = group
        row = groups.setdefault(key, {"id": key, "bytes": 0, "cases": 0, "chats": 0})
        row.update(
            label=label,
            bytes=row["bytes"] + size,
            cases=row["cases"] + cases,
            chats=row["chats"] + chats,
        )

    records = library.get("cases") if isinstance(library, dict) else library
    cases = (
        [row for row in records if isinstance(row, dict) and row.get("id")]
        if isinstance(records, list)
        else []
    )
    group_names = {}
    if view == "groups":
        for case in cases:
            group_id = str(case.get("group_id") or "").strip()
            name = clean_group_name(case.get("group_name"))
            if group_id and name:
                group_names[group_id] = name
        group_names.update(online_group_names or {})
    chats = chat_snapshot["conversations"] if chat_snapshot else []
    library_bytes = _size(library) if library is not None else 0
    chat_bytes = _size(chat_snapshot) if chats else 0
    attributed = 0
    for case in cases:
        size = _size(case)
        add(_case_group(case, view, group_names), size, cases=1)
        attributed += size
    for chat in chats:
        size = _size(chat)
        add(_chat_group(chat, view), size, chats=1)
        attributed += size
    total = library_bytes + chat_bytes
    if total > attributed:
        add(("metadata", "库级数据与 JSON 结构"), total - attributed)

    rows = sorted(groups.values(), key=lambda row: (-row["bytes"], row["id"]))
    for index, row in enumerate(rows):
        row["color"] = index if index < 8 else 8
    segments = rows[:8]
    if len(rows) > 8:
        remaining = rows[8:]
        segments.append(
            {
                "id": "other",
                "label": f"其余 {len(remaining)} 项",
                "color": 8,
                "bytes": sum(row["bytes"] for row in remaining),
            }
        )
    return {
        "total_bytes": total,
        "library_bytes": library_bytes,
        "chat_bytes": chat_bytes,
        "case_count": len(cases),
        "chat_count": len(chats),
        "segments": segments,
        "rows": rows,
    }
