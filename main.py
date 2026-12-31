"""Turns a brand and a topic into LinkedIn posts.

python main.py --brand my-brand --topic "AI in retail" --no-design
python main.py --brand my-brand --no-design            The team chooses a topic from the brand's themes
python main.py --brand my-brand --resume --no-design   Continue the last run that did not finish
"""

import argparse
import asyncio
import logging
import sys
from datetime import datetime
from pathlib import Path

from agents.manager import make_posts
from core.brand import Brand, load_brand
from core.config import ConfigError, load_config, secret
from core.llm import LLM
from core.mcp_client import causes, tavily_client
from core.report import write_results
from core.run import Run, RunStopped, new_folder, unfinished_run
from core.state import Limits, State

log = logging.getLogger("agents")


async def start(config: dict, brand: Brand, state: State, folder: Path) -> Run:
    """Connect to the services, run the team and write the results."""
    async with (
        LLM(api_key=secret("OPENCODE_API_KEY"), **config["llm"]) as llm,
        tavily_client(config) as tavily,
    ):
        run = Run(folder, brand, state, config["models"], Limits(**config["limits"]), llm, tavily)
        run.save()
        await make_posts(run)
    finish(run)
    return run


def finish(run: Run) -> None:
    write_results(run)
    run.brand.remember([run.state.post(idea_id).idea for idea_id in run.state.finals])
    run.state.finished = True
    run.save()


def set_up_logs(folder: Path) -> None:
    """Every detail goes to run.log. The screen shows only the team's steps."""
    log.setLevel(logging.INFO)
    details = logging.FileHandler(folder / "run.log", encoding="utf-8")
    details.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    log.addHandler(details)
    steps = logging.StreamHandler(sys.stdout)
    steps.setFormatter(logging.Formatter("%(asctime)s  %(message)s", "%H:%M"))
    logging.getLogger("agents.steps").addHandler(steps)


def read_arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--brand", required=True, help="a folder name in brands/")
    parser.add_argument("--topic", default="", help="leave out to use the brand's main themes")
    parser.add_argument("--resume", action="store_true", help="continue the last run that did not finish")
    parser.add_argument("--no-design", action="store_true", help="write the posts without Canva designs")
    args = parser.parse_args()
    if not args.no_design:
        parser.error("designs are not built yet, so add --no-design")
    if args.resume and args.topic:
        parser.error("--resume keeps the topic of the earlier run, so leave out --topic")
    return args


def main() -> int:
    args = read_arguments()
    try:
        config = load_config()
        brand = load_brand(args.brand)
        for key in ("OPENCODE_API_KEY", "TAVILY_API_KEY"):
            secret(key)  # Stop here if it is missing, before a run folder is made.
        if args.resume:
            folder, state = unfinished_run(brand.name)
        else:
            folder, state = new_folder(brand.name, datetime.now()), State(brand=brand.name, topic=args.topic)
    except ConfigError as error:
        print(f"ERROR  {error}")
        return 1

    set_up_logs(folder)
    print(f"Run folder: {folder}")
    try:
        run = asyncio.run(start(config, brand, state, folder))
    except KeyboardInterrupt:
        print("Stopped. Add --resume to continue.")
        return 1
    except Exception as error:  # Show a short reason. The full traceback is in run.log.
        for problem in causes(error):
            name = "" if isinstance(problem, RunStopped) else f"{type(problem).__name__}: "
            print(f"ERROR  {name}{problem}")
        log.exception("The run stopped")
        print("Finished steps are saved. Add --resume to continue. Details are in run.log.")
        return 1

    print(f"Done: {len(run.state.finals)} posts. Start with {folder / 'summary.md'}")
    if run.state.reason:
        print(f"Why there are fewer than {run.limits.final_posts}: {run.state.reason}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
