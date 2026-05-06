# -*- coding: utf-8 -*-
"""Tests for Hermes-style skill evolution extension."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest


def test_lazy_import_applies_agent_patch() -> None:
    pytest.importorskip("agentscope")
    pytest.importorskip("agentscope_runtime")
    from qwenpaw.agents import QwenPawAgent
    from qwenpaw.extensions.hermes_auto_skill.agent_extension import (
        HermesSkillQwenPawAgent,
    )

    assert QwenPawAgent is HermesSkillQwenPawAgent


def test_schedule_skipped_when_disabled() -> None:
    from qwenpaw.extensions.hermes_auto_skill.runner_hook import (
        schedule_skill_auto_evolution_after_turn,
    )

    runner = MagicMock()
    runner.agent_id = "default"

    agent = MagicMock()
    agent.memory = AsyncMock()
    agent.memory.get_memory = AsyncMock(return_value=[])

    cfg = MagicMock()
    cfg.running.skill_auto_evolution_enabled = False

    async def _run() -> None:
        with patch(
            "qwenpaw.extensions.hermes_auto_skill.runner_hook.asyncio.create_task",
        ) as ct:
            await schedule_skill_auto_evolution_after_turn(runner, agent, cfg)
        ct.assert_not_called()

    asyncio.run(_run())


def test_schedule_respects_min_tool_calls() -> None:
    from qwenpaw.extensions.hermes_auto_skill.runner_hook import (
        schedule_skill_auto_evolution_after_turn,
    )

    runner = MagicMock()
    runner.agent_id = "default"

    msg = MagicMock()
    msg.content = [{"type": "tool_use", "name": "x"}]

    agent = MagicMock()
    agent.memory = AsyncMock()
    agent.memory.get_memory = AsyncMock(return_value=[msg])
    agent._workspace_dir = None
    agent._request_context = {}

    cfg = MagicMock()
    cfg.running.skill_auto_evolution_enabled = True
    cfg.running.skill_auto_evolution_max_history_messages = 80
    cfg.running.skill_auto_evolution_min_tool_calls = 10
    cfg.running.skill_auto_evolution_reload = True

    async def _run() -> None:
        with patch(
            "qwenpaw.extensions.hermes_auto_skill.runner_hook.asyncio.create_task",
        ) as ct:
            await schedule_skill_auto_evolution_after_turn(runner, agent, cfg)
        ct.assert_not_called()

    asyncio.run(_run())


def test_schedule_creates_task_when_threshold_met() -> None:
    import sys
    from types import ModuleType

    fake_key = "qwenpaw.extensions.hermes_auto_skill.skill_evolution"
    fake_mod = ModuleType(fake_key)

    async def _runner(**_kwargs) -> None:
        return None

    # Bound coroutine factory so asyncio.create_task receives a fresh coroutine.
    def _runner_call(**kwargs):
        return _runner(**kwargs)

    fake_mod.run_skill_evolution_background = _runner_call
    sys.modules[fake_key] = fake_mod

    from qwenpaw.extensions.hermes_auto_skill.runner_hook import (
        schedule_skill_auto_evolution_after_turn,
    )

    runner = MagicMock()
    runner.agent_id = "default"
    runner._manager = None

    msgs = []
    for _ in range(10):
        m = MagicMock()
        m.content = [{"type": "tool_use", "name": "t"}]
        msgs.append(m)

    agent = MagicMock()
    agent.memory = AsyncMock()
    agent.memory.get_memory = AsyncMock(return_value=msgs)
    agent._workspace_dir = None
    agent._request_context = {}

    cfg = MagicMock()
    cfg.running.skill_auto_evolution_enabled = True
    cfg.running.skill_auto_evolution_max_history_messages = 80
    cfg.running.skill_auto_evolution_min_tool_calls = 10
    cfg.running.skill_auto_evolution_reload = True

    async def _run() -> None:
        def _consume_task(coro):
            coro.close()
            return MagicMock()

        with patch(
            "qwenpaw.extensions.hermes_auto_skill.runner_hook.asyncio.create_task",
            side_effect=_consume_task,
        ) as ct:
            await schedule_skill_auto_evolution_after_turn(runner, agent, cfg)
        assert ct.call_count == 1

    try:
        asyncio.run(_run())
    finally:
        sys.modules.pop(fake_key, None)
