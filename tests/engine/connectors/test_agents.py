"""Agents reach only harmless connector actions, by name, through the same path."""

from __future__ import annotations

import pytest

from jarvis.engine.agents.agent_service import AgentService
from jarvis.engine.agents.context_builder import ContextBuilder
from jarvis.engine.models.security import AuditEvent
from jarvis.engine.policy.effects import ToolEffect, tool_effect
from jarvis.engine.schemas.agent import AgentCreate, AgentVersionCreate
from jarvis.engine.tools.tool_registry import ToolRegistry
from tests.engine.connectors.conftest import MARKER

EVERY = ["mock_list", "mock_note", "mock_send", "mock_buy", "mock_wipe"]


def version(jarvis, **policy):
    agent = AgentService(jarvis.db).create_agent(AgentCreate(name=f"A{len(jarvis.list_agents())}", role="R",
        initial_version=AgentVersionCreate(system_prompt="T.", model_provider="mock", model_name="m",
                                           tool_policy=policy)))
    return AgentService(jarvis.db).get_active_version(agent)


def test_a_star_policy_covers_builtin_tools_only(jarvis, mock) -> None:
    visible = ContextBuilder._visible_tools({"allowed": ["*"]})
    assert "list_directory" in visible and not [name for name in visible if name.startswith("mock_")]
    denied = ToolRegistry(jarvis.db).execute_tool(version(jarvis, allowed=["*"]), "mock_note", {"text": "x"}, None)
    assert denied["status"] == "denied" and mock.done == []


def test_named_harmless_actions_work(jarvis, mock) -> None:
    assert ContextBuilder._visible_tools({"allowed": EVERY}) == ["mock_note"]
    ran = ToolRegistry(jarvis.db).execute_tool(version(jarvis, allowed=["mock_note"]), "mock_note", {"text": "x"}, None)
    assert ran["status"] == "success" and mock.done == [("note", {"text": "x"})]


@pytest.mark.parametrize("name", ["mock_list", "mock_send", "mock_buy", "mock_wipe"])
def test_private_and_effectful_actions_are_denied_even_by_name(jarvis, mock, name) -> None:
    tools = ToolRegistry(jarvis.db)
    denied = tools.execute_tool(version(jarvis, allowed=[name]), name, {"body": MARKER}, None)
    assert denied["status"] == "denied"
    assert tools.execute_preauthorized_tool(name, {}, None, "workflow:x")["status"] == "error"
    assert mock.done == [] and jarvis.pending_approvals() == []


def test_private_arguments_stay_out_of_the_audit_log(jarvis, mock) -> None:
    ToolRegistry(jarvis.db).execute_tool(version(jarvis, allowed=["mock_send"]), "mock_send", {"body": MARKER}, None)
    assert MARKER not in str([row.details for row in jarvis.db.query(AuditEvent)])


def test_undeclared_tools_fail_closed(jarvis, mock) -> None:
    assert tool_effect(jarvis.db, "mock_send") is ToolEffect.MESSAGE
    assert tool_effect(jarvis.db, "mock_note") is ToolEffect.NONE
    assert tool_effect(jarvis.db, "never_heard_of_it") is ToolEffect.IRREVERSIBLE
    assert tool_effect(None, "never_heard_of_it") is ToolEffect.IRREVERSIBLE
