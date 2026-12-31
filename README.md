# Multi-agent copywriting system

Turns a brand and a topic into LinkedIn posts with Canva designs, using plain Python agents.
See [DESIGN.md](DESIGN.md) for how it works.

**Status:** step 2 of 5. The service checks and the agent loop are built; the writing agents are next.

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

## Run the tests

```bash
pip install -r requirements-dev.txt
python -m pytest
```
