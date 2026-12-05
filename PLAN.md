# Wisp plan

Wisp is Harbor (`~/tacoda/harbor`) on fly.io Sprites instead of Boat: a
terminal UI where each coding agent gets exactly one sprite, made when the agent
starts and destroyed when you close it. Same stack: Python 3.12, uv, Textual,
pyte, pytest, ruff. The Sprites seam uses `sprites-py` (0.8.0), so no CLI
wrapper is needed, except `sprite console` for the Shell tab.

## Decisions (2026-12-05)

| Harbor on Boat | Wisp on Sprites | Why |
|---|---|---|
| Boat conversation = agent | Wisp runs the agent CLI as a sprite service, one turn at a time | Sprites has no agent API |
| Follow-up prompt | New turn: `claude -p --continue` | Same commands keep approve, deny, feedback, continue |
| Steer | Stop the running turn, then start a turn with the steer text | No mid-turn input |
| Interrupt (F8) | `stop_service` | |
| Results and Logs | Parsed from one JSON-lines log on the sprite: wisp's own prompt lines plus `claude -p --output-format stream-json` | |
| Providers (8 harnesses) | Claude Code only. No provider field in the form, the CLI, or order files. `model` stays | You use only Claude |
| Claude itself | Already on the sprite image; Wisp installs nothing | |
| Secrets in a turn | A private `~/.wisp/turn.env` written over exec env, read and deleted by the turn; the service gets no env | Sprites stores a service's env |
| Agent credentials from Boat | Your Claude subscription: `claude setup-token` makes a long-lived token; wisp reads it from a local env var (`claude_token_env`, default `CLAUDE_CODE_OAUTH_TOKEN`) and passes it to each turn as `CLAUDE_CODE_OAUTH_TOKEN`. The turn unsets `ANTHROPIC_API_KEY` and `ANTHROPIC_AUTH_TOKEN`, because either one beats the token. Never `--bare`, which ignores the token | Subscription, not API billing |
| Labels with agent details | The `wisp-` name prefix finds Wisp's sprites; details live in `~/.local/state/wisp/agents.json` | The Sprites API doesn't return labels (found in wipp), and reading a sprite wakes it |
| Auto-stop timer | Sprites sleep when idle; a turn holds a task so the sprite stays up while the agent works | |
| Wake | Automatic on any request | |
| Snapshots, base image | Checkpoints per agent (`S`: list, `n` save, Enter restore). A setup script per agent: the form's setup field, `--setup`, or an order's `setup`, defaulting to the config's `setup`. It runs in the repo after the clone | Checkpoints can't seed a new sprite; stack-specific setup belongs in config, not code |
| Environments | Config `env = ["GH_TOKEN", ...]`: names of more local env vars, passed to every turn and to setup | No environments; the config never holds a value |
| Webhooks, OTel, live events | Dropped | Sprites has none |
| SSH shell | `sprite console -s NAME` in the same pty console widget | No SSH |
| Desktop (`o`) | "Open URL": opens the sprite's URL, for UAT | |
| Cost card | Dropped | No per-sprite cost in the API |

Name: command `wisp`, package `wisp`, PyPI `wisp-tui`, config
`~/.config/wisp/config.toml`, token from `SPRITES_TOKEN`.

## Polling rule

Home polls `list_sprites` every 5 seconds and nothing else for a sprite that
isn't `running`. A cold or warm sprite has no turn running, so its results come
from the cache. Only a `running` sprite gets `get_service` and a log read. This
replaces Boat's `box.live` check, and it keeps polling from waking sprites.

## Status

Phases 1-5 done and the live check passed (2026-12-05): 91 tests, ruff clean, Code Health 10 on every
file. A checkpoint save is quick on Sprites (about 0.7 s, measured in wipp), so
it notifies instead of landing in the inbox. Phase 6 is next.

## Phases

Each phase ends with `uv run pytest`, `uv run ruff check .`, and the Code Health
gate passing.

1. **Scaffold.** Copy Harbor, rename to wisp, `git init`. Tests still run
   against the fake Boat. Verify: tests green, `uv run wisp --help`.
2. **Cut what Sprites lacks.** Environments, webhooks, live events, tunnel,
   cost card, ssh and known_hosts code, snapshot fields on `Order`.
   Verify: tests green.
3. **Sprites seam.** `wisp/sprites.py` with the methods the app calls today
   (`boxes`, `agent_of`, `results`, `events`, `start_agent`, `prompt`, `steer`,
   `interrupt`, `delete`, `artifacts`, `diff`, `read_text`, `download`,
   `desktop_url`, `wake`, `check`). The turn script and the two log parsers.
   Verify: unit tests against a fake `SpritesClient`; parser tests on recorded
   `stream-json` lines; a test that the turn env carries the OAuth token and
   the script unsets `ANTHROPIC_API_KEY`.
4. **Wire it in.** App, CLI, and config on the seam: `token_env`,
   `claude_token_env`, `env`, `setup`. Provider field gone. Shell tab runs `sprite console`. Remove `boat.py` and `boat-sdk`.
   Verify: pilot tests against a fake Sprites backend.
5. **Checkpoints and setup.** `S` in an agent's view lists its checkpoints:
   `n` saves one, `Enter` restores one after a confirm. The `setup` script
   runs on each new sprite before the agent starts. Inbox item when a save ends.
   Verify: unit and pilot tests.
6. **Docs and a live check.** README, then a live run: create, turn,
   follow-up, sleep, wake, checkpoint, restore, destroy. The live run waits on
   a go-ahead, because it creates real sprites.

## Live check (2026-12-05)

Run against real Sprites with the subscription token. What held, and what changed:

- A turn and a `--continue` follow-up both answered (`PONG`, then `PING`);
  create plus the first turn took 6 s.
- Steer stopped a turn and the new one answered; interrupt stopped a turn.
- A held task keeps a sprite awake (60 s probe); a service alone does not
  (cold after about 35 s). The turn's task hold works inside the service.
- Claude Code 2.1.319 is on the image at `/home/sprite/.local/bin`. The user is
  `sprite`, home `/home/sprite`.
- Checkpoint save 0.3 s, restore 3.0 s; restoring rolls the conversation back.
- Fixed: `list_all_sprites` leaves `status` empty, so `boxes()` pages
  `list_sprites` instead. That call returns labels too, despite wipp's note.
- Fixed: `list_checkpoints` includes the live state as `Current`; it's filtered.
- Fixed: `list_sprites` reported a working sprite as `cold` once mid-turn. A
  sprite that was working keeps that for one more look.
- Claude Code refuses a bare `sleep` as a foreground command, so a long test
  turn needs a real command.

## Non-goals

- No local terminal panes. herdr already does that.
- No agent but Claude Code.
- No API-key billing path. The subscription token is the one credential.
- No secrets in the config file.
