# gflow-flow-media

An Agent Skill (compatible with Antigravity / Codex / Claude-style skill layouts) for generating Veo/Omni videos and Imagen/Nano Banana images via local [`gflow-cli`](https://github.com/ffroliva/gflow-cli) (`flow.google`), paired with a sticky multi-profile selector (`scripts/pick_profile.py`) and practical prompt/quality guardrails.

## Features

- **Zero MCP Context Overhead**: Invokes local `gflow` CLI directly on demand without keeping an MCP server mounted.
- **Sticky Account Selection (`scripts/pick_profile.py`)**:
  - Reads `GFLOW_CLI_HOME/config.toml` (`default_profile`) and `credits-cache.json` (15-minute TTL).
  - Queries only the active sticky account first (`gflow credits user`) and keeps using it while credits `>= 100` (configurable via `--switch-below`).
  - Attempts headless session renewal (`gflow auth renew`) before falling back to scanning all profiles, avoiding frequent account switching or rate-limit triggers.
- **Model & Billing Guardrails**:
  - Defaults to `nano3` for image generation (uses per-model daily quota without consuming video credits) and `omni-1.2` (`720p`) for video generation.
  - Enforces `--no-max-credits` / `--max-credits` awareness, `--end-frame` 10s duration limit, and `cancel.server: no` reconciliation before retrying `exit 7` / `exit 9`.
- **Optional Google Flow Music Workflow**: Documents a browser-based workflow for `https://www.flowmusic.app` (Lyria) using an authenticated browser skill/tool when BGM is requested.

## Structure

```text
gflow-flow-media/
├── SKILL.md                 # Skill instructions & workflow
├── scripts/
│   └── pick_profile.py      # Sticky profile selector & credits cache helper
├── .gitignore
└── README.md
```

## Installation

1. Install and authenticate [`gflow-cli`](https://github.com/ffroliva/gflow-cli) (`gflow auth login`).
2. Copy this folder into your agent skills directory:
   - Antigravity: `%USERPROFILE%\.gemini\config\skills\gflow-flow-media` (Windows) or `~/.gemini/config/skills/gflow-flow-media`
   - Codex: `%USERPROFILE%\.codex\skills\gflow-flow-media` (or junction to the directory above)
3. Configure your local proxy in `%LOCALAPPDATA%\ffroliva\gflow-cli\.env` (example port `127.0.0.1:7897`; adjust to match your own proxy):
   ```dotenv
   GFLOW_CLI_BROWSER_PROXY=http://127.0.0.1:7897
   GFLOW_CLI_MAX_CREDITS=30
   ```
   > Note: `SKILL.md` uses `%USERPROFILE%\.gemini\config\skills\gflow-flow-media\scripts\pick_profile.py` and `http://127.0.0.1:7897` as defaults; adjust them if you install to another path or use a different local proxy port. Optional Flow Music steps reference an authenticated browser skill (`ego-browser`), which can be swapped for any logged-in browser automation tool.
