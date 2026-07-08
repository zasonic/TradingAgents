"""Unit tests for the Webwright live-web research bridge (no real browser)."""

import json
import os
import stat
import sys

import pytest

from tradingagents.dataflows import webwright_research


@pytest.fixture()
def stub_webwright(tmp_path, monkeypatch):
    """Put a fake `webwright` CLI on PATH that records its args and writes a
    plausible trajectory.json into the -o output root."""
    record = tmp_path / "args.json"
    stub = tmp_path / "bin" / "webwright"
    stub.parent.mkdir()
    stub.write_text(
        f"""#!{sys.executable}
import json, sys
from pathlib import Path

args = sys.argv[1:]
Path({str(record)!r}).write_text(json.dumps(args))

out_root = Path(args[args.index("-o") + 1])
task_id = args[args.index("--task-id") + 1]
run_dir = out_root / (task_id + "_20260708_120000")
run_dir.mkdir(parents=True)
trajectory = {{
    "messages": [
        {{"role": "system", "content": "s", "extra": {{}}}},
        {{"role": "exit", "content": "", "extra": {{"final_response": "AAPL IR page says X"}}}},
    ]
}}
(run_dir / "trajectory.json").write_text(json.dumps(trajectory))
(run_dir / "screenshot_001.png").write_bytes(b"png")
print("AAPL IR page says X")
"""
    )
    stub.chmod(stub.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", f"{stub.parent}{os.pathsep}{os.environ['PATH']}")

    cache_dir = tmp_path / "cache"
    monkeypatch.setattr(
        webwright_research,
        "get_config",
        lambda: {"data_cache_dir": str(cache_dir)},
    )
    return record


@pytest.mark.unit
def test_run_web_research_builds_command_and_parses_trajectory(stub_webwright):
    result = webwright_research.run_web_research(
        "Check AAPL investor relations", start_url="https://investor.apple.com"
    )

    args = json.loads(stub_webwright.read_text())
    assert args[args.index("-t") + 1] == "Check AAPL investor relations"
    assert args[args.index("--start-url") + 1] == "https://investor.apple.com"
    assert any(a.endswith("ta_research.yaml") for a in args)
    assert args[args.index("--task-id") + 1].startswith("ta_")

    assert "AAPL IR page says X" in result
    assert "screenshot_001.png" in result


@pytest.mark.unit
def test_run_web_research_missing_cli_degrades_gracefully(monkeypatch):
    monkeypatch.setattr(webwright_research.shutil, "which", lambda _: None)

    result = webwright_research.run_web_research("anything")

    assert "webwright" in result
    assert "not installed" in result


@pytest.mark.unit
def test_run_web_research_reports_failure(tmp_path, monkeypatch):
    stub = tmp_path / "bin" / "webwright"
    stub.parent.mkdir()
    stub.write_text(f"#!{sys.executable}\nimport sys\nsys.stderr.write('boom')\nsys.exit(3)\n")
    stub.chmod(stub.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", f"{stub.parent}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setattr(
        webwright_research,
        "get_config",
        lambda: {"data_cache_dir": str(tmp_path / "cache")},
    )

    result = webwright_research.run_web_research("anything")

    assert "exit 3" in result
    assert "boom" in result


@pytest.mark.unit
def test_web_research_tool_gated_by_config(monkeypatch):
    from tradingagents.agents.utils import agent_utils

    monkeypatch.setattr(
        "tradingagents.dataflows.config.get_config",
        lambda: {"web_research_enabled": False},
    )
    assert agent_utils.get_web_research_tools() == []

    monkeypatch.setattr(
        "tradingagents.dataflows.config.get_config",
        lambda: {"web_research_enabled": True},
    )
    tools = agent_utils.get_web_research_tools()
    assert len(tools) == 1
    assert tools[0].name == "research_web"
