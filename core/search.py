"""Searches the web with Tavily and saves every result as a source."""

from datetime import date, datetime, timedelta
from email.utils import parsedate_to_datetime
from typing import Literal

from core.mcp_client import call_tool
from core.run import Run
from core.state import Source

MAX_AGE = timedelta(days=8)  # 7 days, plus one for time zones
MAX_TEXT = 3000

Kind = Literal["news", "general"]


async def search(run: Run, query: str, kind: Kind) -> list[Source]:
    found = await call_tool(
        run.tavily,
        "tavily_search",
        {
            "query": query,
            "topic": kind,
            "time_range": "week",
            "include_published_date": True,
            "max_results": 5,
        },
    )
    results = [_save(run, item) for item in found.get("results", []) if item.get("url") and item.get("content")]
    run.save()
    return [source for source in results if source]


def _save(run: Run, item: dict) -> Source | None:
    published = read_date(item.get("published_date"))
    if published and date.today() - published > MAX_AGE:
        return None
    sources = run.state.sources
    # The same page can come back with a different part of its text, which is new evidence.
    known = next((source for source in sources if source.url == item["url"]), None)
    if known:
        if item["content"][:MAX_TEXT] not in known.text:
            known.text += "\n" + item["content"][:MAX_TEXT]
        return known
    source = Source(
        id=f"S{len(sources) + 1}",
        title=item.get("title") or item["url"],
        url=item["url"],
        date=published.isoformat() if published else None,
        text=item["content"][:MAX_TEXT],
    )
    sources.append(source)
    return source


def read_date(text: str | None) -> date | None:
    """News results use the email date format, others use ISO."""
    for read in (datetime.fromisoformat, parsedate_to_datetime):
        try:
            return read(text).date()
        except (TypeError, ValueError):
            continue
    return None
