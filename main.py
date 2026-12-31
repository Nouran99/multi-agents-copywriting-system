"""Turns a brand and a topic into LinkedIn posts, each with a Canva design.

python main.py --brand my-brand --topic "AI in retail"
python main.py --brand my-brand                 The team chooses a topic from the brand's themes
python main.py --brand my-brand --designs 2     Design only the best 2 posts, to save Canva allowance
python main.py --brand my-brand --no-design     Only write the posts
python main.py --brand my-brand --add-designs   Design the posts of the last finished run that have no image
python main.py --brand my-brand --resume        Continue the last run that did not finish
"""

import argparse
import asyncio
import logging
import sys
from datetime import datetime
from pathlib import Path

from agents.manager import make_posts
from agents.studio import make_designs, without_image
from core.brand import Brand, load_brand
from core.canva import designs_this_month
from core.config import ConfigError, load_config, secret
from core.llm import LLM
from core.mcp_client import canva_client, causes, tavily_client
from core.report import write_results
from core.run import Run, RunStopped, finished_run, new_folder, unfinished_run
from core.state import Limits, State

log = logging.getLogger("agents")
steps = logging.getLogger("agents.steps")


async def start(config: dict, brand: Brand, state: State, folder: Path, designs: int) -> Run:
    """Write the posts if they are not finished, then make the designs."""
    if designs:
        async with canva_client(config):  # Sign in now, not after a long run.
            log.info("Signed in to Canva")
    async with LLM(api_key=secret("OPENCODE_API_KEY"), **config["llm"]) as llm:
        run = Run(folder, brand, state, config["models"], Limits(**config["limits"]), llm)
        run.save()
        if not state.finished:
            async with tavily_client(config) as run.tavily:
                await make_posts(run)
            finish(run)
        if designs and without_image(run):
            await add_designs(config, run, designs)
    return run


def finish(run: Run) -> None:
    """The posts are safe from here on, whatever happens to the designs."""
    write_results(run)
    run.brand.remember([run.state.post(idea_id).idea for idea_id in run.state.finals])
    run.state.finished = True
    run.save()


async def add_designs(config: dict, run: Run, count: int) -> None:
    count = min(count, len(without_image(run)))
    used, usual = designs_this_month(), config["canva"]["monthly_designs"]
    if used + count > usual:
        steps.warning("This app made %d designs this month. Canva may refuse more: check your AI usage there.", used)
    try:
        async with canva_client(config) as canva:
            await make_designs(run, canva, count)
    finally:
        write_results(run)


def set_up_logs(folder: Path) -> None:
    """Every detail goes to run.log. The screen shows only the team's steps."""
    log.setLevel(logging.INFO)
    details = logging.FileHandler(folder / "run.log", encoding="utf-8")
    details.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    log.addHandler(details)
    screen = logging.StreamHandler(sys.stdout)
    screen.setFormatter(logging.Formatter("%(asctime)s  %(message)s", "%H:%M"))
    steps.addHandler(screen)


def read_arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--brand", required=True, help="a folder name in brands/")
    parser.add_argument("--topic", default="", help="leave out to use the brand's main themes")
    earlier = parser.add_mutually_exclusive_group()
    earlier.add_argument("--resume", action="store_true", help="continue the last run that did not finish")
    earlier.add_argument("--add-designs", action="store_true", help="add missing designs to the last finished run")
    parser.add_argument("--no-design", action="store_true", help="write the posts without Canva designs")
    parser.add_argument("--designs", type=int, metavar="N", help="make at most N designs, for the best posts first")
    args = parser.parse_args()
    if args.topic and (args.resume or args.add_designs):
        parser.error("an earlier run keeps its topic, so leave out --topic")
    if args.no_design and (args.add_designs or args.designs is not None):
        parser.error("--no-design does not go with --designs or --add-designs")
    if args.designs is not None and args.designs < 1:
        parser.error("--designs needs a number from 1, or use --no-design")
    return args


def next_step(state: State) -> str:
    if state.finished:
        return "The posts are ready. Use --add-designs to make the missing images."
    return "Finished steps are saved. Use --resume to continue, or --resume --no-design to go on without Canva."


def main() -> int:
    args = read_arguments()
    try:
        config = load_config()
        brand = load_brand(args.brand)
        designs = 0 if args.no_design else args.designs or config["limits"]["final_posts"]
        keys = ["OPENCODE_API_KEY", "TAVILY_API_KEY"] + ["CANVA_CLIENT_ID", "CANVA_CLIENT_SECRET"] * bool(designs)
        for key in keys:
            secret(key)  # Stop here if it is missing, before a run folder is made.
        if args.resume:
            folder, state = unfinished_run(brand.name)
        elif args.add_designs:
            folder, state = finished_run(brand.name)
        else:
            folder, state = new_folder(brand.name, datetime.now()), State(brand=brand.name, topic=args.topic)
    except ConfigError as error:
        print(f"ERROR  {error}")
        return 1

    set_up_logs(folder)
    print(f"Run folder: {folder}")
    try:
        run = asyncio.run(start(config, brand, state, folder, designs))
    except KeyboardInterrupt:
        print(f"Stopped. {next_step(state)}")
        return 1
    except Exception as error:  # Show a short reason. The full traceback is in run.log.
        for problem in causes(error):
            name = "" if isinstance(problem, RunStopped) else f"{type(problem).__name__}: "
            print(f"ERROR  {name}{problem}")
        log.exception("The run stopped")
        print(f"{next_step(state)} Details are in run.log.")
        return 1

    images = len(run.state.finals) - len(without_image(run))
    print(f"Done: {len(run.state.finals)} posts, {images} with an image. Start with {folder / 'summary.md'}")
    if run.state.reason:
        print(f"Why there are fewer than {run.limits.final_posts}: {run.state.reason}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
