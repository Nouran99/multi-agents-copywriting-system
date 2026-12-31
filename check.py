"""Tests each outside service with your own keys.

    python check.py go               OpenCode Go accepts this app and each model can run an agent
    python check.py tavily           Tavily returns recent news (one search)
    python check.py canva            Canva sign-in works (uses no AI allowance)
    python check.py canva --design   Creates and downloads one design (USES AI allowance)
"""

import argparse
import asyncio
import sys
from typing import Annotated

from pydantic import BaseModel, Field

from core.agent import Agent, AgentError
from core.canva import REQUIRED_TOOLS, create_design, export_png
from core.config import ROOT, load_config, secret
from core.llm import LLM
from core.mcp_client import call_tool, canva_client, tavily_client
from core.tools import tool

class City(BaseModel):
    name: str
    temperature: int


class Weather(BaseModel):
    cities: list[City]


@tool
async def get_weather(city: Annotated[str, Field(description="City name in English")]) -> dict:
    """Get today's temperature in a city, in Celsius."""
    return {"city": city, "temperature": 31}


TEST_BRIEF = (
    "A square 1:1 social media image for a LinkedIn post. "
    'The only text is the headline "Start small with AI". '
    "Clean, modern, professional. Dark blue background, white text."
)


async def check_go(config: dict) -> bool:
    """Run a very small agent on each model: it must call a tool, then finish with structured data."""
    passed = True
    async with LLM(api_key=secret("OPENCODE_API_KEY"), **config["llm"]) as llm:
        for model in sorted(set(config["models"].values())):
            agent = Agent(
                name="checker",
                model=model,
                instructions="You report the weather. Always use the tool, never guess.",
                result=Weather,
                tools=[get_weather],
                max_tool_calls=3,
                check=lambda weather: None if weather.cities else "The list of cities is empty.",
            )
            try:
                weather = await agent.run(llm, "What is the temperature in Cairo?")
            except AgentError as error:
                print(f"FAIL  {model}: {error}")
                passed = False
                continue
            used_tool = weather.cities[0].temperature == 31
            print(f"{'PASS' if used_tool else 'FAIL'}  {model}: {weather.model_dump_json()}")
            passed = passed and used_tool
    return passed


async def check_tavily(config: dict) -> bool:
    async with tavily_client(config) as client:
        result = await call_tool(
            client,
            "tavily_search",
            {
                "query": "artificial intelligence small business",
                "topic": "news",
                "time_range": "week",
                "include_published_date": True,
                "max_results": 3,
            },
        )
    items = result.get("results", [])
    for item in items:
        print(f"      {item.get('published_date', 'NO DATE')} | {item.get('title')} | {item.get('url')}")
    print(f"{'PASS' if items else 'FAIL'}  Tavily returned {len(items)} results")
    if not items:
        print(f"      Raw answer: {str(result)[:500]}")
    return bool(items)


async def check_canva(config: dict, design: bool) -> bool:
    async with canva_client(config) as client:
        names = await list_tool_names(client)
        missing = REQUIRED_TOOLS - names
        if missing:
            print(f"FAIL  Canva is connected but these tools are missing: {', '.join(sorted(missing))}")
            return False
        print(f"PASS  Signed in to Canva, {len(names)} tools available")
        if not design:
            return True

        print("      Creating one design. This can take a few minutes...")
        created = await create_design(client, TEST_BRIEF)
        print(f"PASS  Design created: {created.get('url')}")
        path = ROOT / "runs" / "check" / "design.png"
        width, height = await export_png(client, created["id"], path)
        print(f"PASS  Saved {path} ({width}x{height})")
        if width != height:
            print("NOTE  The image is not square. Please tell me the size above.")
    return True


async def list_tool_names(client) -> set[str]:
    names, cursor = set(), None
    while True:
        page = await client.list_tools(cursor=cursor)
        names.update(tool.name for tool in page.tools)
        cursor = page.next_cursor
        if not cursor:
            return names


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("service", choices=["go", "tavily", "canva"])
    parser.add_argument("--design", action="store_true", help="canva only: create one real design")
    args = parser.parse_args()
    if args.design and args.service != "canva":
        parser.error("--design only works with canva")

    config = load_config()
    checks = {
        "go": lambda: check_go(config),
        "tavily": lambda: check_tavily(config),
        "canva": lambda: check_canva(config, args.design),
    }
    try:
        return 0 if asyncio.run(checks[args.service]()) else 1
    except Exception as error:  # Show a short reason instead of a long traceback.
        for problem in _causes(error):
            print(f"FAIL  {type(problem).__name__}: {problem}")
        return 1


def _causes(error: BaseException) -> list[BaseException]:
    if isinstance(error, BaseExceptionGroup):
        return [cause for inner in error.exceptions for cause in _causes(inner)]
    return [error]


if __name__ == "__main__":
    sys.exit(main())
