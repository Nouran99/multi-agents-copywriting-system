# Multi-agent copywriting system

Turns a brand and a topic into LinkedIn posts with Canva designs, using plain Python agents.
See [DESIGN.md](DESIGN.md) for how it works.

**Status:** all 5 steps are built, but the full run is only tested with fake services. Start with the
service checks below.

## End-to-end run

Run everything in the project folder. You need Python 3.11 or later.

### 1. Set up once

```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env             # Windows: copy .env.example .env
```

Fill in `.env`. Never share or commit this file.

| Key | Where to get it |
|---|---|
| `OPENCODE_API_KEY` | [OpenCode Console](https://opencode.ai/console) > **API keys**, in the workspace with your Go subscription |
| `TAVILY_API_KEY` | [app.tavily.com](https://app.tavily.com) |
| `CANVA_CLIENT_ID`, `CANVA_CLIENT_SECRET` | The Canva steps below. Not needed with `--no-design` |

For Canva, in the [Developer Portal](https://www.canva.com/developers/apps):

1. Create an app, open **Outside Canva** and click **Start integrating**.
2. In **Configuration**, turn on **Canva MCP**.
3. Copy the **Client ID**, then click **Generate secret** and copy it. It is shown only once.
4. If the page lists **Scopes**, turn on the ones under `scopes` in `config.toml`.
5. In **Redirect URLs**, add exactly `http://127.0.0.1:3001/oauth/redirect`.

If you can't create the app or the secret, turn on two-step login (MFA) in your Canva account settings.

### 2. Add your brand

Copy `brands/_template` to `brands/my-brand` and fill in `brand.md`. An optional `design.md` in the same
folder holds detailed rules for the images.

Brand folders are ignored by git, so client data stays on your computer. `git pull` never brings them:
back them up yourself, and copy them by hand to another computer.

### 3. Check the services

```bash
python check.py go               # runs a very small agent on each model
python check.py tavily
python check.py canva            # opens your browser to sign in
python check.py canva --design   # optional: creates one design and uses Canva AI allowance
```

Continue when `go` and `tavily` say `PASS`. If only `canva` fails, you can still use `--no-design`.

### 4. Run it

```bash
python main.py --brand my-brand --topic "AI in retail" --designs 1
```

This does everything, from research to a finished image. One image is enough for a first run, because
designs use the monthly AI allowance of your Canva account.

You can also write first, read the posts, and add the images later:

```bash
python main.py --brand my-brand --topic "AI in retail" --no-design
python main.py --brand my-brand --add-designs
```

| Option | What it does |
|---|---|
| `--topic "..."` | The subject. Without it, the team chooses from the brand's main themes |
| `--no-design` | Only writes the posts. Canva is not needed |
| `--designs N` | Makes at most N images, for the best posts first |
| `--add-designs` | Adds the missing images to the last finished run |
| `--resume` | Continues the last run that stopped before its posts were finished |

### 5. Read the results

Open `runs/my-brand/<date and time>/`:

- `summary.md`: start here. Every post with its score, sources and image.
- `final/`: one folder per post, with `post.md` (ready to paste), `design.png` and `canva_link.txt`.
- `work/notes.md`: the trends, all drafts and their reviews.
- `run.log`: details, if something went wrong.

Nothing is published for you. The fact check and the images are made by AI, so read each post, open its
sources and check the text on the image first.

## If something goes wrong

| Message | What to do |
|---|---|
| `There is no brand named ...` | Check that `brands/<name>/brand.md` exists, with no extra folder in between |
| `... is missing. Add it to the .env file.` | Fill in that key in `.env` |
| `check.py go` fails | Go is meant for coding agents and may refuse this app. For pay-as-you-go, change `base_url` in `config.toml` |
| `Canva refused the sign-in` or `the login` | Compare the redirect URL, scopes, client ID and secret in the portal with `.env` and `config.toml` |
| The run stopped | Run it again with `--resume`, without `--topic` |
| A post has no image | The reason is in `summary.md`. Then use `--add-designs` |

## Choose the writing model

After your first run, compare the models under `[compare]` in `config.toml`:

```bash
python compare.py --brand my-brand            # each model writes the latest run's first 5 ideas
python compare.py --brand my-brand --pick     # choose later, or change your choices
```

Read `posts.md`, which does not name the models, and type the letter of the post you would publish for
each idea. `result.md` then shows which model you preferred, its speed and its usage.

Models and limits are in `config.toml`.

## Run the tests

```bash
pip install -r requirements-dev.txt
python -m pytest
```
