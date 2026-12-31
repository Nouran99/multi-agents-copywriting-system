# Multi-agent copywriting system

Turns a brand and a topic into LinkedIn posts with Canva designs, using plain Python agents.
See [DESIGN.md](DESIGN.md) for how it works.

**Status:** step 4 of 5. The team can research and write posts, and you can compare writing models.
Canva designs are not built yet.
Everything is tested with fake services only, so start with the service checks below.

## Setup

You need Python 3.11 or later.

```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env             # Windows: copy .env.example .env
```

Then fill in `.env`:

1. **OpenCode Go:** in the [Console](https://opencode.ai/console), open **API keys** and create a key
   in the workspace that has your Go subscription.
2. **Tavily:** copy your key from [app.tavily.com](https://app.tavily.com).
3. **Canva:** in the [Developer Portal](https://www.canva.com/developers/apps):
   1. Create an app, open **Outside Canva** and click **Start integrating**.
   2. In **Configuration**, turn on **Canva MCP**.
   3. Copy the **Client ID**, then click **Generate secret** and copy it. It is shown only once.
   4. If the page lists **Scopes**, turn on the ones under `scopes` in `config.toml`.
   5. In **Redirect URLs**, add exactly `http://127.0.0.1:8765/callback`.

## Test the services

```bash
python check.py go               # runs a very small agent on each model
python check.py tavily
python check.py canva            # opens your browser to sign in
python check.py canva --design   # creates one design and uses Canva AI allowance
```

Each line starts with `PASS` or `FAIL`.

## Add a brand

Copy `brands/_template` to `brands/<your-brand>` and fill in `brand.md`. Brand folders are ignored
by git, so client data stays on your computer. Back them up yourself.

## Write posts

```bash
python main.py --brand my-brand --topic "AI in retail" --no-design
python main.py --brand my-brand --no-design              # the team chooses a topic from the brand themes
python main.py --brand my-brand --resume --no-design     # continue a run that stopped
```

The results are in `runs/<brand>/<date and time>/`. Start with `summary.md`, which shows each post with
its score and sources. `final/` has one `post.md` per post, ready to paste. Nothing is published for you,
and the fact check is made by an AI, so read each post and open its sources first.

Models and limits are in `config.toml`.

## Choose the writing model

After your first run, compare the models under `[compare]` in `config.toml`:

```bash
python compare.py --brand my-brand            # each model writes the latest run's first 5 ideas
python compare.py --brand my-brand --pick     # choose later, or change your choices
```

Read `posts.md`, which does not name the models, and type the letter of the post you would publish for
each idea. `result.md` then shows which model you preferred, its speed and its usage.

## Run the tests

```bash
pip install -r requirements-dev.txt
python -m pytest
```
