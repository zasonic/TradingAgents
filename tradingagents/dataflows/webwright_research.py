"""Live-web research via the Webwright browser agent.

Bridges TradingAgents to Webwright (https://github.com/microsoft/webwright),
a code-as-action browser-agent harness, strictly over a subprocess boundary:
the `webwright` CLI must be on PATH (e.g. `pipx install <path-to-Webwright>`)
and needs its own LLM API key. Nothing from Webwright is imported.

Used by the opt-in `research_web` analyst tool (config flag
``web_research_enabled``) for evidence the data APIs cannot provide: investor
relations pages, filings portals, product pages, social sentiment.
"""

import json
import os
import shutil
import subprocess
import uuid
from pathlib import Path

from .config import get_config

_TA_RESEARCH_CONFIG = Path(__file__).parent / "webwright_config" / "ta_research.yaml"


def _extract_final_response(output_dir: Path) -> str | None:
    """Pull the agent's final_response out of the run's trajectory.json."""
    trajectory_file = output_dir / "trajectory.json"
    if not trajectory_file.is_file():
        return None
    try:
        trajectory = json.loads(trajectory_file.read_text())
    except (OSError, json.JSONDecodeError):
        return None
    for message in reversed(trajectory.get("messages", [])):
        extra = message.get("extra") or {}
        final_response = extra.get("final_response")
        if final_response:
            return str(final_response)
    return None


def _list_artifacts(output_dir: Path, limit: int = 10) -> list[str]:
    artifacts = []
    for pattern in ("**/plan.md", "**/final_script.py", "**/*.png"):
        artifacts.extend(str(p) for p in output_dir.glob(pattern))
        if len(artifacts) >= limit:
            break
    return artifacts[:limit]


def run_web_research(
    task: str,
    start_url: str | None = None,
    timeout: int = 900,
) -> str:
    """Run a Webwright browser-research task and return its findings as text.

    Returns an error description string (never raises) so the calling agent
    can degrade gracefully when Webwright is unavailable or the task fails.
    """
    if shutil.which("webwright") is None:
        return (
            "Web research unavailable: the `webwright` CLI is not installed on "
            "PATH. Proceed using the API-based data tools instead."
        )

    config = get_config()
    output_root = Path(config["data_cache_dir"]) / "webwright"
    output_root.mkdir(parents=True, exist_ok=True)
    task_id = f"ta_{uuid.uuid4().hex[:8]}"

    cmd = ["webwright", "-t", task, "--task-id", task_id, "-o", str(output_root)]
    # Stack Webwright's own defaults, then the TradingAgents research overlay.
    for spec in config.get("webwright_configs") or []:
        cmd += ["-c", spec]
    if _TA_RESEARCH_CONFIG.is_file():
        cmd += ["-c", str(_TA_RESEARCH_CONFIG)]
    if start_url:
        cmd += ["--start-url", start_url]

    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            env=os.environ.copy(),
        )
    except subprocess.TimeoutExpired:
        return f"Web research timed out after {timeout}s for task: {task}"
    except OSError as e:
        return f"Web research failed to launch: {e}"

    run_dirs = sorted(output_root.glob(f"{task_id}_*"))
    output_dir = run_dirs[-1] if run_dirs else None

    final_response = _extract_final_response(output_dir) if output_dir else None
    if not final_response and proc.returncode != 0:
        stderr_tail = (proc.stderr or "").strip()[-500:]
        return f"Web research failed (exit {proc.returncode}): {stderr_tail}"
    if not final_response:
        # Fall back to the CLI's stdout, which prints final_response on success.
        final_response = (proc.stdout or "").strip()[-2000:] or "(no findings returned)"

    report = f"# Web research findings\nTask: {task}\n\n{final_response}"
    if output_dir:
        artifacts = _list_artifacts(output_dir)
        if artifacts:
            report += "\n\n# Artifacts (screenshots, scripts)\n" + "\n".join(artifacts)
    return report
