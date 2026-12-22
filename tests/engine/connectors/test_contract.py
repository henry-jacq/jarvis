"""Every connector, built in or mock, keeps the contract. New connectors are covered by being registered."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from jarvis.engine.connectors import registry
from jarvis.engine.connectors.base import (
    ActionSpec,
    Confirmation,
    ConfirmationMissing,
    ConnectorContext,
    Manifest,
)
from jarvis.engine.connectors.mock import MockConnector, NoArgs
from jarvis.engine.policy.effects import ON_SCREEN_EFFECTS, ToolEffect

CONNECTORS = [*registry.BUILTIN, MockConnector]
ACTIONS = [pytest.param(connector, action, id=connector.manifest.tool_name(action))
           for connector in CONNECTORS for action in connector.manifest.actions]
EFFECTFUL = [param for param in ACTIONS if param.values[1].effect in ON_SCREEN_EFFECTS]


def _refuse(*_args):
    raise AssertionError("the action touched the outside world")


def build(connector):
    return connector(ConnectorContext(http=_refuse, open_link=_refuse, now=lambda: datetime.now(UTC)))


@pytest.mark.parametrize("connector", CONNECTORS, ids=lambda c: c.manifest.id)
def test_the_manifest_is_complete(connector) -> None:
    manifest = connector.manifest
    assert manifest.id.isidentifier() and manifest.name and manifest.description and manifest.actions
    for host in manifest.hosts:
        assert host == host.lower() and "." in host and not set(host) & set("/:*@ ")
    if manifest.tier != "api":
        assert not manifest.hosts, "only api connectors contact a host"
    for action in manifest.actions:
        assert action.title and action.description
        assert action.args.model_config["extra"] == "forbid"


@pytest.mark.parametrize(("connector", "action"), EFFECTFUL)
def test_no_effect_without_its_own_confirmation(connector, action, monkeypatch) -> None:
    monkeypatch.setattr(connector, "act", _refuse)
    monkeypatch.setattr(connector, "search", _refuse)
    args = action.args.model_construct()
    built = build(connector)
    for confirmation in (None, True, "yes", Confirmation("a1", "some_other_action")):
        with pytest.raises(ConfirmationMissing):
            built.run(action, args, confirmation)


@pytest.mark.parametrize(("connector", "action"), EFFECTFUL)
def test_every_effect_has_a_preview(connector, action) -> None:
    from jarvis.engine.connectors.base import Connector

    assert connector.preview is not Connector.preview


def test_manifests_refuse_unsafe_declarations() -> None:
    def make(**kwargs):
        action = kwargs.pop("action", ActionSpec("x", "X", "X.", NoArgs))
        return Manifest(id="bad", name="Bad", description="Bad.", tier="api", actions=(action,), **kwargs)

    make()
    for scheme in ("https:", "HTTP:", "file:", "javascript:"):
        with pytest.raises(ValueError, match="exact HTTPS hosts"):
            make(opens=(scheme,))
    with pytest.raises(ValueError, match="search can't have effect"):
        make(action=ActionSpec("x", "X", "X.", NoArgs, kind="search", effect=ToolEffect.MESSAGE))
    with pytest.raises(ValueError, match="needs a guide"):
        make(action=ActionSpec("x", "X", "X.", NoArgs, intent="x.y"))


def test_ids_and_tool_names_are_unique() -> None:
    with registry.registered(MockConnector):
        assert registry.find_tool("mock_send").action.id == "send"
        with pytest.raises(ValueError, match="already registered"):
            registry.register(MockConnector)
    assert registry.find_tool("mock_send") is None and registry.get_connector("mock") is None
