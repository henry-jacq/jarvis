"""The engine service app wires the v1 API (no database needed to build it)."""

from jarvis.service.app import app


def test_v1_routes_are_mounted() -> None:
    paths = set(app.openapi()["paths"])
    assert "/" in paths
    for expected in ("/api/v1/agents/", "/api/v1/executions/approvals/pending", "/api/v1/jobs/", "/api/v1/llm/providers"):
        assert any(p.rstrip("/") == expected.rstrip("/") for p in paths), expected


def test_root_shim_exposes_the_same_app() -> None:
    import main

    assert main.app is app
