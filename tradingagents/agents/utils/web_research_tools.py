from langchain_core.tools import tool
from typing import Annotated
from tradingagents.dataflows.webwright_research import run_web_research


@tool
def research_web(
    task: Annotated[str, "specific research question to investigate on the live web"],
    start_url: Annotated[str, "optional URL to start from, empty string for none"] = "",
) -> str:
    """
    Research a question on the live web using a browser agent (Webwright).
    Use only for evidence the data APIs cannot provide: investor relations
    pages, SEC filing portals, product/launch pages, forum or social
    sentiment. Slow (can take minutes) — use at most once per analysis and
    keep the task narrowly scoped.
    Args:
        task (str): Specific research question, e.g. "Find the latest guidance
            figures on NVIDIA's investor relations page"
        start_url (str): Optional page to start from, e.g. "https://investor.nvidia.com"
    Returns:
        str: Findings summary plus paths of collected artifacts (screenshots, scripts).
    """
    return run_web_research(task, start_url=start_url or None)
