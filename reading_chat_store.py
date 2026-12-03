"""Persistent, owner-scoped conversations for the dashboard reading page."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing, contextmanager
from datetime import datetime
from pathlib import Path

if __package__:
    from .paipan import BEIJING
    from .user_management import ManagementError
else:
    from paipan import BEIJING
    from user_management import ManagementError


PAGE_SIZE = 20
SCHEMA = """
CREATE TABLE IF NOT EXISTS chats (
    id TEXT PRIMARY KEY, owner TEXT NOT NULL, administrator_id TEXT NOT NULL,
    identity_source TEXT NOT NULL, title TEXT NOT NULL, created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL, archived_at TEXT
);
CREATE INDEX IF NOT EXISTS chat_owner ON chats(owner, archived_at, updated_at);
CREATE TABLE IF NOT EXISTS turns (
    id INTEGER PRIMARY KEY, chat_id TEXT NOT NULL REFERENCES chats(id),
    request_id TEXT NOT NULL, operation TEXT NOT NULL, at TEXT NOT NULL, completed_at TEXT,
    message TEXT NOT NULL, attachments TEXT NOT NULL, status TEXT NOT NULL,
    reply TEXT NOT NULL DEFAULT '', run_id TEXT NOT NULL, provider TEXT NOT NULL DEFAULT '',
    model TEXT NOT NULL DEFAULT '', UNIQUE(chat_id, request_id)
);
CREATE INDEX IF NOT EXISTS chat_turns ON turns(chat_id, id);
CREATE UNIQUE INDEX IF NOT EXISTS chat_pending ON turns(chat_id) WHERE status='pending';
"""
INTERRUPTED = "插件重载时本轮尚未完成。已保留本轮卦盘，可以重试。"


def reading_chat_path():
    from astrbot.core.utils.astrbot_path import get_astrbot_data_path

    return (
        Path(get_astrbot_data_path()) / "plugin_data" / "astrbot_plugin_liuyao" / "reading_chats.db"
    )


def _now():
    return datetime.now(BEIJING).isoformat(timespec="milliseconds")


def _turn(row):
    item = dict(row)
    item["attachments"] = json.loads(item["attachments"])
    return item


def _owned_chat(db, chat_id, owner):
    row = db.execute("SELECT * FROM chats WHERE id=? AND owner=?", (chat_id, owner)).fetchone()
    if row is None:
        raise ManagementError("找不到该解卦对话", 404)
    return dict(row)


class ReadingChatStore:
    def __init__(self, path):
        self.path = path

    def initialize(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect(write=True) as db:
            db.executescript(SCHEMA)
            db.execute(
                "UPDATE turns SET status='interrupted', completed_at=?, reply=? "
                "WHERE status='pending'",
                (_now(), INTERRUPTED),
            )

    @contextmanager
    def connect(self, *, write=False):
        path = self.path.resolve().as_uri() + ("?mode=rwc" if write else "?mode=ro")
        try:
            with closing(sqlite3.connect(path, uri=True)) as db, db:
                db.row_factory = sqlite3.Row
                if write:
                    db.execute("PRAGMA foreign_keys=ON")
                db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                yield db
        except sqlite3.Error as exc:
            raise ManagementError("解卦对话读写失败，请检查插件数据目录", 503) from exc

    def list(self, owner, state, page):
        criteria = "owner=?"
        if state == "active":
            criteria += " AND archived_at IS NULL"
        elif state == "archived":
            criteria += " AND archived_at IS NOT NULL"
        with self.connect() as db:
            total = db.execute(f"SELECT COUNT(*) FROM chats WHERE {criteria}", (owner,)).fetchone()[
                0
            ]
            pages = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
            page = min(page, pages)
            rows = db.execute(
                f"SELECT * FROM chats WHERE {criteria} ORDER BY updated_at DESC, id "
                "LIMIT ? OFFSET ?",
                (owner, PAGE_SIZE, (page - 1) * PAGE_SIZE),
            )
            return {
                "items": [dict(row) for row in rows],
                "total": total,
                "page": page,
                "pages": pages,
            }

    def detail(self, chat_id, owner, before):
        with self.connect() as db:
            chat = _owned_chat(db, chat_id, owner)
            rows = db.execute(
                "SELECT * FROM turns WHERE chat_id=? AND id<? ORDER BY id DESC LIMIT ?",
                (chat_id, before, PAGE_SIZE + 1),
            ).fetchall()
            return {
                "chat": chat,
                "turns": [_turn(row) for row in reversed(rows[:PAGE_SIZE])],
                "has_older": len(rows) > PAGE_SIZE,
            }

    def prior_request(self, chat_id, owner, request_id, *, creating=False):
        with self.connect() as db:
            if creating and not db.execute("SELECT 1 FROM chats WHERE id=?", (chat_id,)).fetchone():
                return False
            chat = _owned_chat(db, chat_id, owner)
            duplicate = creating or self._has_request(db, chat_id, request_id)
            if not duplicate:
                self._check_mutable(db, chat)
            return duplicate

    @staticmethod
    def _has_request(db, chat_id, request_id):
        return (
            db.execute(
                "SELECT 1 FROM turns WHERE chat_id=? AND request_id=?", (chat_id, request_id)
            ).fetchone()
            is not None
        )

    @staticmethod
    def _check_mutable(db, chat):
        if chat["archived_at"]:
            raise ManagementError("该对话已归档，只能查看", 409)
        if db.execute(
            "SELECT 1 FROM turns WHERE chat_id=? AND status='pending'", (chat["id"],)
        ).fetchone():
            raise ManagementError("正在等待上一轮的 AI 回复，请稍后重试", 409)

    def retry(self, chat_id, turn_id):
        with self.connect() as db:
            row = db.execute(
                "SELECT * FROM turns WHERE chat_id=? AND id=? "
                "AND status IN ('failed','interrupted')",
                (chat_id, turn_id),
            ).fetchone()
            if row is None:
                raise ManagementError("该消息无法重试", 409)
            return _turn(row)

    def start(self, chat_id, owner, request_id, material, run_id, *, identity=None, title=""):
        at = _now()
        with self.connect(write=True) as db:
            if identity is not None:
                created = db.execute(
                    "INSERT OR IGNORE INTO chats VALUES (?, ?, ?, ?, ?, ?, ?, NULL)",
                    (chat_id, owner, identity["id"], identity["source"], title, at, at),
                ).rowcount
                if not created:
                    _owned_chat(db, chat_id, owner)
                    return None
            chat = _owned_chat(db, chat_id, owner)
            if self._has_request(db, chat_id, request_id):
                return None
            self._check_mutable(db, chat)
            turn_id = db.execute(
                "INSERT INTO turns(chat_id, request_id, operation, at, message, attachments, "
                "status, run_id) VALUES (?, ?, ?, ?, ?, ?, 'pending', ?)",
                (
                    chat_id,
                    request_id,
                    material["operation"],
                    at,
                    material["message"],
                    json.dumps(material["attachments"], ensure_ascii=False),
                    run_id,
                ),
            ).lastrowid
            db.execute("UPDATE chats SET updated_at=? WHERE id=?", (at, chat_id))
            return {**material, "id": turn_id, "chat": chat}

    def model_context(self, chat_id, turn_id):
        with self.connect() as db:
            first = db.execute(
                "SELECT * FROM turns WHERE chat_id=? AND operation='initial' "
                "ORDER BY status<>'success', id LIMIT 1",
                (chat_id,),
            ).fetchone()
            previous = db.execute(
                "SELECT * FROM turns WHERE chat_id=? AND id<? AND status='success' "
                "AND operation='discussion' "
                "ORDER BY id DESC LIMIT 12",
                (chat_id, turn_id),
            )
            added = db.execute(
                "SELECT * FROM turns WHERE chat_id=? AND id<? AND status='success' "
                "AND attachments<>'[]' ORDER BY id DESC LIMIT 8",
                (chat_id, turn_id),
            )
            return _turn(first), [_turn(row) for row in previous], [_turn(row) for row in added]

    def finish(self, turn, status, reply, run):
        at = _now()
        with self.connect(write=True) as db:
            if db.execute(
                "UPDATE turns SET status=?, completed_at=?, reply=?, attachments=?, provider=?, "
                "model=? WHERE id=? AND status='pending'",
                (
                    status,
                    at,
                    reply,
                    json.dumps(turn["attachments"], ensure_ascii=False),
                    run.get("interpretation_provider", ""),
                    run.get("interpretation_model", ""),
                    turn["id"],
                ),
            ).rowcount:
                db.execute("UPDATE chats SET updated_at=? WHERE id=?", (at, turn["chat"]["id"]))

    def archive(self, chat_id, owner):
        with self.connect(write=True) as db:
            chat = _owned_chat(db, chat_id, owner)
            if not chat["archived_at"]:
                self._check_mutable(db, chat)
                at = _now()
                db.execute(
                    "UPDATE chats SET archived_at=?, updated_at=? WHERE id=?", (at, at, chat_id)
                )

    def snapshot(self):
        with self.connect() as db:
            chats = {
                row["id"]: dict(row) | {"turns": []}
                for row in db.execute("SELECT * FROM chats ORDER BY created_at, id")
            }
            for row in db.execute("SELECT * FROM turns ORDER BY id"):
                chats[row["chat_id"]]["turns"].append(_turn(row))
            return {"schema_version": 1, "conversations": list(chats.values())}
