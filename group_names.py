"""Read group labels from the installed messaging adapters."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping

GROUP_LOOKUP_TIMEOUT = 2


def clean_group_name(value: object) -> str:
    return value.replace("\x00", "").strip() if isinstance(value, str) else ""


async def onebot_group_data(client, action, **params):
    try:
        result = await asyncio.wait_for(
            client.call_action(action, **params), timeout=GROUP_LOOKUP_TIMEOUT
        )
    except Exception:
        return None
    if isinstance(result, dict):
        return result.get("data", result) if result.get("status", "ok") == "ok" else None
    return result


async def online_qq_group_names(context) -> dict[str, str]:
    manager = getattr(context, "platform_manager", None)
    try:
        adapters = tuple(manager.get_insts()) if manager is not None else ()
    except Exception:
        return {}

    calls = []
    for adapter in adapters:
        try:
            if adapter.meta().name != "aiocqhttp":
                continue
            client = adapter.get_client()
        except Exception:
            continue
        # One adapter may have several QQ accounts connected by reverse WebSocket.
        connections = getattr(client, "_wsr_api_clients", None)
        accounts = (
            [key for key in connections if key != "*"] if isinstance(connections, Mapping) else []
        )
        for account in accounts or [None]:
            params = {"self_id": account} if account is not None else {}
            calls.append(onebot_group_data(client, "get_group_list", **params))

    names = {}
    for rows in await asyncio.gather(*calls):
        if not isinstance(rows, list):
            continue
        for row in rows:
            if not isinstance(row, dict):
                continue
            group_id = str(row.get("group_id") or "").strip()
            name = clean_group_name(row.get("group_name"))
            if group_id and name:
                names.setdefault(group_id, name)
    return names
