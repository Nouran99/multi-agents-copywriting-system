"""Writes the results of a run as files a person can read."""

import re
import shutil

from core.run import Run
from core.state import Design, Post, Scores, Source, Version

CRITERIA = {
    "first_line": "First line",
    "brand_voice": "Brand voice",
    "usefulness": "Usefulness",
    "trend_link": "Trend link",
    "clear_and_human": "Clear and human",
}


def write_results(run: Run) -> None:
    """Create final/ (the posts), summary.md, and work/notes.md (everything that was written)."""
    final = run.folder / "final"
    shutil.rmtree(final, ignore_errors=True)  # Left over if an earlier try stopped halfway.
    for number, idea_id in enumerate(run.state.finals, 1):
        post = run.state.post(idea_id)
        folder = final / f"{number:02}-{slug(post.idea.title)}"
        folder.mkdir(parents=True)
        _write(folder / "post.md", post.best(run.limits.pass_score).text)
        if run.image(post).exists():
            shutil.copyfile(run.image(post), folder / "design.png")
        if post.design and post.design.url:
            _write(folder / "canva_link.txt", post.design.url)
    _write(run.folder / "summary.md", _summary(run))
    _write(run.folder / "work" / "notes.md", _notes(run))


def slug(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:50].rstrip("-") or "post"


def _summary(run: Run) -> str:
    state, pass_score = run.state, run.limits.pass_score
    lines = [
        f"# {len(state.finals)} posts for {state.brand}",
        f"Topic: {state.topic or 'chosen from the brand themes'}",
        "Read each post, open its sources and check the text on each image before you publish. "
        "The scores, fact checks and images are made by AI.",
    ]
    if state.reason:
        lines.append(f"**Why there are fewer than {run.limits.final_posts}:** {state.reason}")
    for number, idea_id in enumerate(state.finals, 1):
        post = state.post(idea_id)
        best = post.best(pass_score)
        lines += [
            f"## {number}. {post.idea.title}",
            best.text,
            f"**Image:** {_image(post.design)}",
            f"**Score:** {_scores(best.review.scores)}",
            f"**Editor:** {best.review.comment}",
            f"**Sources**\n\n{_sources(state.sources_of(post.idea))}",
        ]
    others = [post for post in state.posts if post.idea.id not in state.finals]
    if others:
        lines += ["## Ideas not used", "\n".join(f"- {_why_not(post, pass_score)}" for post in others)]
    return "\n\n".join(lines)


def _image(design: Design | None) -> str:
    if not design:
        return "none"
    text = f"[{design.headline}]({design.url})" if design.url else f"{design.headline} (not made)"
    if design.width != design.height:
        text += f". It is not square ({design.width}x{design.height}), so resize it in Canva"
    return text + (f". Problem: {design.error}" if design.error else "")


def _why_not(post: Post, pass_score: int) -> str:
    text = f"**{post.idea.title}**: {post.status(pass_score)}"
    best = post.best(pass_score)
    if best:
        text += f", {best.review.scores.total}/100"
        text += "".join(f"; {problem}" for problem in best.review.fact_problems)
    return text


def _notes(run: Run) -> str:
    state = run.state
    lines = ["# Trends"]
    for trend in state.trends:
        found = [source for source in state.sources if source.id in trend.source_ids]
        lines += [f"## {trend.id}. {trend.title}", trend.summary, f"Why it matters: {trend.why_it_matters}"]
        lines.append(_sources(found))
    lines.append("# Ideas and drafts")
    for post in state.posts:
        lines += [
            f"## {post.idea.id}. {post.idea.title}",
            f"Status: {post.status(run.limits.pass_score)}",
            f"Angle: {post.idea.angle}",
        ]
        for number, written in enumerate(post.rounds, 1):
            for letter, version in zip("ABC", written.versions, strict=False):
                lines += [f"### Round {number}, version {letter}", version.text, _review(version)]
            if written.feedback:
                lines.append(f"**Feedback:** {written.feedback}")
    return "\n\n".join(lines)


def _review(version: Version) -> str:
    if not version.review:
        return "Not reviewed."
    problems = "".join(f"\n- Fact problem: {problem}" for problem in version.review.fact_problems)
    return f"**Score:** {_scores(version.review.scores)}. {version.review.comment}{problems}"


def _scores(scores: Scores) -> str:
    parts = ", ".join(f"{label} {getattr(scores, name)}" for name, label in CRITERIA.items())
    return f"{scores.total}/100 ({parts})"


def _sources(sources: list[Source]) -> str:
    return "\n".join(f"- [{source.title}]({source.url}), {source.date or 'no date given'}" for source in sources)


def _write(path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text.rstrip() + "\n", encoding="utf-8")
