# Design

One command turns a brand and an optional topic into up to 5 finished LinkedIn posts in English,
each with a Canva design. Nothing is posted automatically.

```
python main.py --brand my-brand --topic "AI in retail"
```

Status: all 5 steps of the build order are built and tested with fake services. Nothing has run with
real keys yet: start with the service checks in the README.

## Main decisions

| Subject | Decision |
|---|---|
| Users | One operator running it for several brands, with one folder per brand |
| Code | Python with our own agents, loops and tools. No agent framework (LangChain, CrewAI, ...) |
| Control | A Manager agent chooses the next step. Python enforces the limits |
| Approval | Fully automatic. A person reviews the result in the run folder |
| Models | OpenCode Go, one model per agent, set in `config.toml` |
| Search | Tavily MCP: news and articles from the last 7 days in the brand's market |
| Designs | Canva MCP on a Free plan. Canva AI makes each design |
| Post type | English text with one square image |
| Skills | `SKILL.md` files loaded into each agent's instructions |

## Agents

The Manager runs a loop: read the state, choose an agent, check the result, repeat.
The other agents are its tools, except the Designer, which works after the final posts are chosen.

| Agent | Job | Tools | Model |
|---|---|---|---|
| Manager | Chooses the next step and sends feedback | The next 4 agents | GLM-5.3 |
| Researcher | Finds trends, with links and dates | Tavily MCP | GLM-5.3-Flash |
| Strategist | Creates up to 10 ideas and avoids past ones | None | GLM-5.3-Flash |
| Copywriter | Writes 2 or 3 versions per idea and does rewrites | None | Kimi K3.1 Pro |
| Editor | Checks facts, scores every version, picks the top 5 | None | GLM-5.3 |
| Designer | Plans the image: headline (max 8 words), colours, layout | None | GLM-5.3-Flash |

The Copywriter's model is not final. `compare.py` gives 3 models the same instructions, ideas and
sources from an earlier run. The operator picks the best post for each idea without seeing the model
names. The 3 are set in `config.toml`:

| Model | Why it is compared | Go limit per month |
|---|---|---|
| Kimi K3.1 Pro | The first choice | $60 |
| GLM-5.3 | Scores above Kimi in three public tests of creative writing | $200 |
| MiniMax M4 | A third maker, for a different style | $15 |

Those tests mostly judge fiction, so they only decide who is compared. If GLM-5.3 wins, the Editor
moves to another model, so that no model marks its own work. Limits were read on 31 December 2026.
Models that need another API format, such as Qwen4 Max, are left out.

## How an agent works

`core/agent.py` holds the one loop that every agent uses:

1. Send the task and the tool list to the model.
2. Check and run the tools it chose, send back the results, and repeat.
3. Stop when it calls `finish` with a result that fits the agent's Pydantic model.

- A tool is an async Python function with `@tool`. Its type hints and docstring describe it to the model.
- A failed tool returns `ERROR: ...` to the model. A bug in our code stops the run.
- An agent can be another agent's tool. If it fails, the Manager gets the reason and continues.
- An agent that makes 3 mistakes (no valid `finish`, or calls after its limit) is stopped.

## How a run works

`agents/team.py` holds the steps the Manager can choose: `research`, `create_ideas`, `write` and
`review`. `write` and `review` take several ideas and work on 3 at a time.

- Every search result is saved as a source with its link and date. A trend must name its sources, and
  Python refuses one that was not found. Pages older than a week are dropped.
- Copywriter and Editor get the same sources. Python also lists the numbers in a post that appear in
  neither the sources nor the brand guide, and the Editor decides on each one.
- Python adds up the scores. The version with the highest passing score represents its idea.
- If more than 5 posts pass, the Editor chooses 5 that don't repeat each other.
- Only ideas that became final posts are remembered as past ideas.

`agents/studio.py` makes the images, after the posts are saved:

1. The Designer plans the image from the post and the brand's `design.md`.
2. Python checks the plan: at most 8 words, and no number that is not in the post.
3. Python asks Canva for one design, saves its link, and downloads the PNG.

The Designer has no Canva tool, so it can't use allowance by mistake. A design that fails is reported
and the others continue. `--add-designs` later makes only what is missing, and a design that exists but
was not downloaded is never paid for twice.

## Rules enforced in Python

| Rule | Limit |
|---|---|
| Ideas | 10 at most, with 2 or 3 versions each |
| Manager steps | 25 |
| Research rounds | 2 |
| Rewrites per idea | 2 |
| Tool calls per agent task | 8 |
| Final posts | 5 at most, one per idea |
| Designs | One per final post, only after the Editor approves it, never redone automatically |

- The Manager can finish only with 5 posts or a written reason for having fewer.
- A failed step is tried 3 times, then marked as failed, and the run continues.
  The run stops only if research or writing fails completely.
- Finished steps are saved, so `--resume` continues from the last one. It gives the Manager 25 new steps
  and failed ideas another chance.

## Scoring

Facts are pass or fail: every number, quote or news claim must match a saved source or the brand's
own facts. The rest is scored out of 100, and a post needs 75. Fewer than 5 posts is better than a
lower bar.

| Criterion | Points |
|---|---|
| Strong first line | 25 |
| Fits the brand voice | 25 |
| Useful to the audience | 25 |
| Trend link feels natural | 15 |
| Clear and human | 10 |

The weights are a first guess, to be adjusted after a few real runs.

## Known limits

- **Canva Free** has one shared monthly AI allowance, which resets on the 1st at 00:00 UTC. Canva does not
  publish a number of designs: the amount used depends on the task. The app counts its own designs and
  warns at `monthly_designs` in `config.toml` (20 is an estimate). The real use is in Canva under
  Settings > Billing > AI usage. `--no-design` and `--designs N` save allowance.
- **Images** are made by AI from a text prompt. Colours and fonts may not match exactly, and the text can
  contain mistakes, so a person must check each one. An image that is not square is reported.
- **Canva sign-in** is our own code (`core/canva_login.py`): OAuth with PKCE in the browser once, then the
  saved login is renewed by itself. Tokens for Canva MCP come from `auth/v1`, not the REST API's `rest/v1`.
- **Logo files** are not placed on designs yet. The brand name is written as text.
- **OpenCode Go** is meant for coding agents and may refuse this use. The app identifies itself
  honestly and sends a session ID. If it is refused, change `base_url` to pay-as-you-go.

## Files

```
main.py          the command
check.py         tests each outside service
compare.py       compares models for the Copywriter
config.toml      models, limits, addresses
core/            agent loop, model client, MCP client, tool registry, run state, report
agents/          one small file per agent, and team.py with the steps and their limits
skills/          SKILL.md files loaded into agents
brands/<brand>/  brand.md, design.md (optional), examples/, logo.png, past ideas
runs/<brand>/compare_2026-12-31_16-00/   posts.md (no model names), result.md
runs/<brand>/2026-12-31_15-30/
  final/01-post-title/   post.md, design.png, canva_link.txt
  work/                  notes.md (trends, ideas, all drafts, scores), state.json
  summary.md             the posts, why they won, sources
  run.log
```

`brands/` (except the template), `runs/`, `.env` and `.secrets/` are never committed.

## Build order

1. Test the risky parts: Go access, Tavily search, Canva sign-in, and one design created and exported.
2. Agent loop and tool registry, tested with fake responses.
3. Research, ideas, writing and editing, with `--no-design`.
4. Model comparison for the Copywriter.
5. Designs and one full run.
