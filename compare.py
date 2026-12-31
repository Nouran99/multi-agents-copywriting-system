"""Helps you choose the Copywriter's model. Several models write the same posts, and you pick blind.

python compare.py --brand my-brand            Write the posts, then choose
python compare.py --brand my-brand --pick     Choose later, or change your choices

It uses the ideas and sources of the brand's latest run, so run main.py first.
"""

import argparse
import asyncio
import random
import sys
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime
from pathlib import Path

from pydantic import BaseModel

from agents.copywriter import write_versions
from agents.editor import missing_numbers
from core.agent import AgentError
from core.brand import load_brand
from core.config import ConfigError, load_config, secret
from core.llm import LLM
from core.run import RUNS, Run, new_folder, run_with_ideas
from core.state import Limits, Post
from core.tools import as_text

LETTERS = "ABCDEFGH"
SAVED = "comparison.json"


class Entry(BaseModel):
    """What one model wrote for one idea. The first version is the one you judge."""

    model: str
    versions: list[str]
    missing_numbers: list[str]


class Brief(BaseModel):
    title: str
    angle: str
    entries: list[Entry]  # Shuffled for each idea, so a letter never points to a model
    choice: str = ""


class ModelStats(BaseModel):
    seconds: float = 0
    tokens: int = 0
    plan_usage: float = 0
    failures: list[str] = []


class Comparison(BaseModel):
    briefs: list[Brief]
    stats: dict[str, ModelStats]


async def compare(run: Run, models: list[str], count: int) -> Comparison:
    """Every model gets exactly the same instructions, ideas and sources."""
    posts = run.state.posts[:count]
    stats = {model: ModelStats() for model in models}
    written = await asyncio.gather(*(_write_all(run, model, posts, stats[model]) for model in models))
    briefs = []
    for post, *entries in zip(posts, *written, strict=True):
        entries = [entry for entry in entries if entry]
        random.shuffle(entries)
        if len(entries) > 1:  # With one text there is nothing to choose.
            briefs.append(Brief(title=post.idea.title, angle=post.idea.angle, entries=entries))
    return Comparison(briefs=briefs, stats=stats)


async def _write_all(run: Run, model: str, posts: list[Post], stats: ModelStats) -> list[Entry | None]:
    """One post at a time, so the time per post is fair."""
    run = replace(run, models={**run.models, "copywriter": model})
    entries = []
    for post in posts:
        started = time.monotonic()
        try:
            # A new Post, so no model sees earlier drafts or feedback.
            versions = [version.text for version in await write_versions(run, Post(idea=post.idea), "")]
        except AgentError as error:
            print(f"{model} could not write '{post.idea.title}': {error}")
            stats.failures.append(str(error))
            entries.append(None)
            continue
        stats.seconds += time.monotonic() - started
        evidence = run.brand.guide + as_text(
            [source.model_dump(exclude={"id", "url"}) for source in run.state.sources_of(post.idea)]
        )
        entries.append(Entry(model=model, versions=versions, missing_numbers=missing_numbers(versions[0], evidence)))
    usage = run.llm.usage.get(model, Counter())
    stats.tokens, stats.plan_usage = usage["tokens"], usage["plan_usage"]
    return entries


def blind_page(comparison: Comparison) -> str:
    lines = [
        "# Which post would you publish?",
        "Read the posts for one idea, then choose. The order changes every time.",
    ]
    for number, brief in enumerate(comparison.briefs, 1):
        lines += [f"# Idea {number}: {brief.title}", f"Angle: {brief.angle}"]
        for letter, entry in zip(LETTERS, brief.entries, strict=False):
            lines += [f"## {number}{letter}", entry.versions[0]]
    return "\n\n".join(lines) + "\n"


def pick(comparison: Comparison, ask: Callable[[str], str] = input) -> None:
    for number, brief in enumerate(comparison.briefs, 1):
        letters = LETTERS[: len(brief.entries)]
        answer = ""
        while answer not in {*letters, "NONE"}:
            answer = ask(f"Idea {number}, {brief.title}: {', '.join(letters)} or none? ").strip().upper()
        brief.choice = "none" if answer == "NONE" else brief.entries[letters.index(answer)].model


def result_page(comparison: Comparison, editor: str) -> str:
    wins = Counter(brief.choice for brief in comparison.briefs)
    lines = [
        "# Result",
        "| Model | Chosen | Texts with unsupported numbers | Seconds per idea | Tokens | Plan usage | Failed |\n"
        "|---|---|---|---|---|---|---|\n"
        + "\n".join(_row(comparison, model, wins[model]) for model in comparison.stats),
        f"No good post: {wins['none']} of {len(comparison.briefs)} ideas.",
        "Unsupported numbers are in neither the sources nor the brand guide. Some are only advice, so read them.",
        advice(comparison, editor),
        "# Every text",
    ]
    for number, brief in enumerate(comparison.briefs, 1):
        lines.append(f"## Idea {number}: {brief.title}")
        for letter, entry in zip(LETTERS, brief.entries, strict=False):
            chosen = " (your choice)" if entry.model == brief.choice else ""
            lines.append(f"### {number}{letter}: {entry.model}{chosen}")
            if entry.missing_numbers:
                lines.append(f"Unsupported numbers in version 1: {', '.join(entry.missing_numbers)}")
            lines += [f"**Version {index}**\n\n{text}" for index, text in enumerate(entry.versions, 1)]
    return "\n\n".join(lines) + "\n"


def _row(comparison: Comparison, model: str, wins: int) -> str:
    stats = comparison.stats[model]
    entries = [entry for brief in comparison.briefs for entry in brief.entries if entry.model == model]
    flagged = sum(bool(entry.missing_numbers) for entry in entries)
    pace = f"{stats.seconds / len(entries):.0f}" if entries else "-"
    usage = f"${stats.plan_usage:.3f}" if stats.plan_usage else "not reported"
    return f"| {model} | {wins} | {flagged} | {pace} | {stats.tokens} | {usage} | {len(stats.failures)} |"


def advice(comparison: Comparison, editor: str) -> str:
    wins = Counter(brief.choice for brief in comparison.briefs if brief.choice != "none").most_common()
    if not wins:
        return "You liked none of the posts, so change the brand guide or the writing skill before the model."
    if len(wins) > 1 and wins[0][1] == wins[1][1]:
        tied = [model for model, count in wins if count == wins[0][1]]
        return f"It is a tie between {' and '.join(tied)}. Compare again after a new run."
    winner = wins[0][0]
    text = f'You chose {winner} most often. To use it, set `copywriter = "{winner}"` in config.toml.'
    if winner == editor:
        text += " The Editor uses the same model now. Give the Editor another one, so no model marks its own work."
    return text


def ask_and_save(comparison: Comparison, folder: Path, editor: str) -> None:
    print(f"\nRead {folder / 'posts.md'} and choose the post you would publish for each idea.")
    try:
        pick(comparison)
    except (EOFError, KeyboardInterrupt):
        print("\nNot finished. Add --pick to choose later.")
        return
    save(comparison, folder)
    (folder / "result.md").write_text(result_page(comparison, editor), encoding="utf-8")
    print(f"\n{advice(comparison, editor)}\nThe models and all texts are in {folder / 'result.md'}")


def save(comparison: Comparison, folder: Path) -> None:
    (folder / SAVED).write_text(comparison.model_dump_json(indent=2), encoding="utf-8")


def latest(brand: str, runs: Path = RUNS) -> Path:
    folders = sorted(path.parent for path in (runs / brand).glob(f"compare_*/{SAVED}"))
    if not folders:
        raise ConfigError(f"There is no comparison for {brand}. Leave out --pick to make one.")
    return folders[-1]


async def write(args: argparse.Namespace, config: dict) -> tuple[Comparison, Path]:
    brand = load_brand(args.brand)
    source, state = run_with_ideas(brand.name)
    models = list(dict.fromkeys(config["compare"]["models"]))
    if not 2 <= len(models) <= len(LETTERS):
        raise ConfigError(f"Give 2 to {len(LETTERS)} different models under [compare] in config.toml.")
    count = min(args.ideas, len(state.posts))
    print(f"{len(models)} models write {count} ideas from {source.name}. This takes a few minutes.")
    async with LLM(api_key=secret("OPENCODE_API_KEY"), **config["llm"]) as llm:
        run = Run(source, brand, state, config["models"], Limits(**config["limits"]), llm)
        comparison = await compare(run, models, count)
    if not comparison.briefs:
        raise ConfigError("Fewer than two models could write, so there is nothing to compare. See the messages above.")
    folder = new_folder(brand.name, datetime.now(), prefix="compare_")
    save(comparison, folder)
    (folder / "posts.md").write_text(blind_page(comparison), encoding="utf-8")
    return comparison, folder


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--brand", required=True, help="a folder name in brands/")
    parser.add_argument("--ideas", type=int, default=5, choices=range(1, 11), metavar="1-10", help="default: 5")
    parser.add_argument("--pick", action="store_true", help="choose from the last comparison, without writing again")
    args = parser.parse_args()
    try:
        config = load_config()
        if args.pick:
            folder = latest(load_brand(args.brand).name)
            comparison = Comparison.model_validate_json((folder / SAVED).read_text(encoding="utf-8"))
        else:
            comparison, folder = asyncio.run(write(args, config))
    except ConfigError as error:
        print(f"ERROR  {error}")
        return 1
    ask_and_save(comparison, folder, config["models"]["editor"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
