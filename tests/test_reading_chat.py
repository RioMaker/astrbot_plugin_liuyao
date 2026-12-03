from __future__ import annotations

import asyncio
import copy
import json
from datetime import datetime
from io import BytesIO
from types import SimpleNamespace
from zipfile import ZipFile

import pytest
from test_permissions import _Event, _make_enabled_plugin

from case_export import build_case_export
from case_storage import STORAGE_VIEWS, storage_distribution
from divination import CastResult
from reading_chat_store import ReadingChatStore
from token_usage import TOKEN_USAGE_KEY
from user_management import CASES_KEY, ManagementError

ALICE = "alice"
FIRST = "a" * 32
SECOND = "b" * 32
THIRD = "c" * 32
AT = "2026-11-12T09:15:00+08:00"
QUESTION = "这个项目本月能交付吗？"


def example_case(case_id, serial, lines, **updates):
    return {
        "id": case_id,
        "serial": serial,
        "question": QUESTION,
        "created_at": AT,
        "group_id": "10001",
        "caster_id": "20002",
        "caster_name": "测试用户",
        "intent": "career",
        "cast": {"lines": lines},
        **updates,
    }


@pytest.fixture
def setup_chat(monkeypatch, tmp_path):
    plugin = _make_enabled_plugin()
    plugin._reading_chat_tasks = set()
    plugin._admin_page_active = True
    plugin.config.update(
        admin_pre_review_provider_id="admin-review",
        admin_interpretation_provider_id="admin-reading",
        command_pre_review_provider_id="ordinary-review",
        command_interpretation_provider_id="ordinary-reading",
    )
    path = tmp_path / "reading_chats.db"
    monkeypatch.setattr("reading_chat.reading_chat_path", lambda: path)
    calls = []

    async def generate(**kwargs):
        calls.append(kwargs)
        if kwargs["chat_provider_id"] == "admin-review":
            return SimpleNamespace(
                completion_text='{"reject":false,"valid_question":true,"intent":"事业"}'
            )
        return SimpleNamespace(completion_text="用神有助，仍需核对动变。\n断语：有望交付。")

    plugin.context = SimpleNamespace(
        get_config=lambda: {"admins_id": ["20000", "20001"]}, llm_generate=generate
    )
    return plugin, calls, path


async def wait_for_models(plugin):
    await asyncio.gather(*plugin._reading_chat_tasks)


def test_chat_uses_admin_models_and_supports_new_and_referenced_charts(setup_chat):
    plugin, calls, path = setup_chat
    original = example_case("saved", 37, [7, 8, 9, 6, 7, 8])
    reference = example_case(
        "comparison",
        99,
        [8, 8, 7, 7, 9, 8],
        analysis="历史原断",
        feedback=[{"text": "客户确认了实际时间", "valid": True}],
    )
    library = {"cases": [original, reference], "next_serial": 100}
    plugin._test_store[CASES_KEY] = copy.deepcopy(library)

    async def scenario():
        assert await plugin._reading_chat_snapshot() is None
        assert not path.exists()
        body = {
            "request_id": FIRST,
            "source": "case",
            "case_id": "saved",
            "administrator_id": "spoof",
        }
        assert await plugin._admin_start_reading_chat(payload=body, actor=ALICE) == {"id": FIRST}
        await plugin._admin_start_reading_chat(payload=body, actor=ALICE)
        await wait_for_models(plugin)
        data = await plugin._page_reading_chat(FIRST, query={}, actor=ALICE)
        assert data["chat"]["administrator_id"] == "20000"
        assert data["chat"]["owner"] == ALICE and len(data["turns"]) == 1
        first = data["turns"][0]
        assert first["status"] == "success"
        assert first["attachments"][0]["cast"]["lines"] == original["cast"]["lines"]
        assert first["attachments"][0]["created_at"] == AT
        assert [call["chat_provider_id"] for call in calls] == ["admin-review", "admin-reading"]
        assert "原始" not in first["reply"] and "有望交付" in first["reply"]

        followup = {
            "request_id": SECOND,
            "message": "两卦的用神取法有什么不同？",
            "attachments": [
                {"source": "case", "case_id": "comparison"},
                {"source": "new", "question": "供应商下周能发货吗？"},
            ],
        }
        await plugin._admin_send_reading_chat(FIRST, payload=followup, actor=ALICE)
        await plugin._admin_send_reading_chat(FIRST, payload=followup, actor=ALICE)
        await wait_for_models(plugin)
        prompt = calls[-1]["prompt"]
        for expected in (
            "两卦的用神取法",
            "库中卦例 #37",
            "库中卦例 #99",
            "供应商下周",
            "有望交付",
            "历史原断",
            "客户确认了实际时间",
        ):
            assert expected in prompt
        assert len(calls) == 4
        assert plugin._test_store[CASES_KEY] == library
        assert all(
            run["kind"] == "reading_chat" and run["caster_id"] == "dashboard:20000"
            for run in plugin._test_store[TOKEN_USAGE_KEY]["runs"].values()
        )

        # The saved snapshot survives changes to the library and reloading the database.
        plugin._test_store[CASES_KEY]["cases"].clear()
        plugin._reading_chats = None
        data = await plugin._page_reading_chat(FIRST, query={}, actor=ALICE)
        assert len(data["turns"]) == 2
        attachments = data["turns"][-1]["attachments"]
        assert attachments[0]["analysis"] == "历史原断"
        assert attachments[1]["source"] == "new" and attachments[1]["serial"] is None

    asyncio.run(scenario())


def test_archive_only_current_owner_and_recovers_interrupted_turns(setup_chat):
    plugin, calls, path = setup_chat
    entered, release = None, None
    generate = plugin.context.llm_generate

    async def blocked(**kwargs):
        entered.set()
        await release.wait()
        return await generate(**kwargs)

    async def scenario():
        nonlocal entered, release
        entered, release = asyncio.Event(), asyncio.Event()
        plugin.context.llm_generate = blocked
        await plugin._admin_start_reading_chat(
            payload={"request_id": FIRST, "source": "new", "question": QUESTION}, actor=ALICE
        )
        await entered.wait()
        with pytest.raises(ManagementError) as exc:
            await plugin._admin_archive_reading_chat(FIRST, payload={}, actor=ALICE)
        assert exc.value.status == 409
        with pytest.raises(ManagementError) as exc:
            await plugin._admin_send_reading_chat(
                FIRST, payload={"request_id": SECOND, "message": "下一轮"}, actor=ALICE
            )
        assert exc.value.status == 409
        with pytest.raises(ManagementError) as exc:
            await plugin._page_reading_chat(FIRST, query={}, actor="bob")
        assert exc.value.status == 404
        assert (await plugin._page_reading_chats(query={}, actor="bob"))["items"] == []
        await plugin.terminate()
        plugin._admin_page_active = True
        interrupted = (await plugin._page_reading_chat(FIRST, query={}, actor=ALICE))["turns"][0]
        assert interrupted["status"] == "interrupted"
        release.set()
        await plugin._admin_send_reading_chat(
            FIRST, payload={"request_id": SECOND, "retry_turn_id": interrupted["id"]}, actor=ALICE
        )
        await wait_for_models(plugin)
        await plugin._admin_archive_reading_chat(FIRST, payload={}, actor=ALICE)
        await plugin._admin_archive_reading_chat(FIRST, payload={}, actor=ALICE)
        with pytest.raises(ManagementError) as exc:
            await plugin._admin_send_reading_chat(
                FIRST, payload={"request_id": THIRD, "message": "再次追问"}, actor=ALICE
            )
        assert exc.value.status == 409
        assert (await plugin._page_reading_chats(query={}, actor=ALICE))["items"] == []
        data = await plugin._page_reading_chats(query={"state": "archived"}, actor=ALICE)
        assert data["items"][0]["archived_at"]
        previous, current = ReadingChatStore(path).snapshot()["conversations"][0]["turns"]
        assert previous["attachments"] == current["attachments"]
        assert current["status"] == "success" and len(calls) == 2

    asyncio.run(scenario())


def test_chat_export_and_storage_count_raw_bytes_and_each_dimension(setup_chat):
    plugin, _, _ = setup_chat
    library = {
        "cases": [
            example_case("a", 1, [7] * 6, analysis="原断🌱", feedback=[{"text": "旧版反馈"}]),
            example_case(
                "b",
                2,
                [8] * 6,
                group_id="",
                feedback=[{"valid": False}],
                analysis_history=[{"status": "failed", "analysis": "错误提示"}],
            ),
        ],
        "next_serial": 9,
        "future_data": {"字段": "保留"},
    }
    plugin._test_store[CASES_KEY] = library

    async def scenario():
        await plugin._admin_start_reading_chat(
            payload={"request_id": FIRST, "source": "new", "question": QUESTION}, actor=ALICE
        )
        await wait_for_models(plugin)
        snapshot = await plugin._reading_chat_snapshot()
        for view in STORAGE_VIEWS:
            data = await plugin._page_case_storage(
                query={"view": view},
            )
            expected = sum(
                len(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode())
                for value in (library, snapshot)
            )
            assert data["total_bytes"] == expected == sum(row["bytes"] for row in data["items"])
            assert sum(row["bytes"] for row in data["segments"]) == expected
            assert data["case_count"] == 2 and data["chat_count"] == 1
        feedback = await plugin._page_case_storage(query={"view": "feedback"})
        assert {row["id"]: row["cases"] for row in feedback["items"]} == {
            "feedback": 1,
            "no-feedback": 1,
            "admin-chat": 0,
            "metadata": 0,
        }
        analysis = await plugin._page_case_storage(query={"view": "analysis"})
        assert next(row for row in analysis["items"] if row["id"] == "analysis")["cases"] == 1
        assert next(row for row in analysis["items"] if row["id"] == "analysis")["chats"] == 1
        with ZipFile(BytesIO(build_case_export(library, chat_snapshot=snapshot))) as archive:
            assert json.loads(archive.read("liuyao_case_library.json")) == library
            assert json.loads(archive.read("liuyao_admin_reading_chats.json")) == snapshot
            assert "reading_chats.db" in archive.read("AGENTS.md").decode()
        with ZipFile(
            BytesIO(build_case_export(library, feedback_only=True, chat_snapshot=snapshot))
        ) as archive:
            assert set(archive.namelist()) == {"README.md", "liuyao_case_library.json"}

    asyncio.run(scenario())


def test_storage_groups_legacy_cases_and_aggregates_extra_legend_items():
    legacy = [example_case(str(id), id, [7] * 6, group_id=str(id)) for id in range(1, 12)]
    result = storage_distribution(legacy, None, "groups")
    assert len(result["segments"]) == 9
    assert result["segments"][-1]["label"] == "其余 4 项"
    assert result["total_bytes"] == sum(row["bytes"] for row in result["segments"])
    assert storage_distribution(None, None, "groups")["total_bytes"] == 0


def test_group_storage_labels_old_cases_with_online_names_and_falls_back_to_saved_names(setup_chat):
    plugin, _, _ = setup_chat
    library = {
        "cases": [
            example_case("legacy", 1, [7] * 6),
            example_case("old-name", 2, [7] * 6, group_name="原群名"),
            example_case("new-name", 3, [7] * 6, group_name="最近保存的群名"),
            example_case("unnamed", 4, [7] * 6, group_id="10002"),
            example_case("legacy-only", 5, [7] * 6, group_id="10003"),
            example_case("private", 6, [7] * 6, group_id=""),
        ]
    }
    plugin._test_store[CASES_KEY] = copy.deepcopy(library)
    calls = []
    online = True

    async def call_action(action, *, self_id):
        calls.append((action, self_id))
        if self_id == "20001" or not online:
            raise RuntimeError("bot offline")
        return {
            "status": "ok",
            "data": [
                {"group_id": 10001, "group_name": "当前群名"},
                {"group_id": 10003, "group_name": "当前群名"},
            ],
        }

    client = SimpleNamespace(
        call_action=call_action, _wsr_api_clients={"20001": object(), "20002": object()}
    )
    adapter = SimpleNamespace(
        meta=lambda: SimpleNamespace(name="aiocqhttp"), get_client=lambda: client
    )
    plugin.context.platform_manager = SimpleNamespace(get_insts=lambda: [adapter])

    async def scenario():
        nonlocal online
        await plugin._page_case_storage(query={"view": "feedback"})
        assert calls == []
        result = await plugin._page_case_storage(query={"view": "groups"})
        assert sorted(calls) == [("get_group_list", "20001"), ("get_group_list", "20002")]
        groups = {row["id"]: row for row in result["items"]}
        assert groups["group:10001"]["label"] == "当前群名 · 10001"
        assert groups["group:10001"]["cases"] == 3
        assert groups["group:10002"]["label"] == "群 10002"
        assert groups["group:10003"]["label"] == "当前群名 · 10003"
        assert groups["group:10003"]["cases"] == 1
        assert groups["group:"]["label"] == "无群聊"
        assert "当前群名 · 10001" in {row["label"] for row in result["segments"]}

        online = False
        offline = await plugin._page_case_storage(query={"view": "groups"})
        assert "最近保存的群名 · 10001" in {row["label"] for row in offline["items"]}
        assert result["total_bytes"] == offline["total_bytes"]
        assert plugin._test_store[CASES_KEY] == library

    asyncio.run(scenario())


@pytest.mark.parametrize(
    ("source", "group_id", "expected", "lookup"),
    [
        ("message", "10001", "六爻交流", False),
        ("onebot", "10001", "六爻交流", True),
        ("offline", "10001", None, True),
        ("private", "", None, False),
    ],
)
def test_case_creation_saves_known_group_name_for_chart_only(source, group_id, expected, lookup):
    event = _Event("member")
    event.get_group_id = lambda: group_id
    event.message_obj.raw_message["self_id"] = 20002
    calls = []

    async def call_action(action, **params):
        calls.append((action, params))
        if source == "offline":
            raise RuntimeError("bot offline")
        return {"group_id": 10001, "group_name": " 六爻交流 "}

    if source in {"message", "private"}:
        event.message_obj.group = SimpleNamespace(group_name=" 六爻交流 ")
    event.bot = SimpleNamespace(call_action=call_action)
    plugin = _make_enabled_plugin()
    at = datetime.fromisoformat(AT)
    case_id, _, _ = asyncio.run(
        plugin._open_agent_case(
            event,
            CastResult((7,) * 6, cast_at=at),
            intent="career",
            question=QUESTION,
            method="手动",
            cast_at=at,
            track_agent=False,
            execution_mode="chart",
        )
    )
    (case,) = plugin._test_store[CASES_KEY]["cases"]
    assert case["id"] == case_id and case["group_id"] == group_id
    assert case.get("group_name") == expected
    assert calls == ([("get_group_info", {"group_id": 10001, "self_id": 20002})] if lookup else [])
