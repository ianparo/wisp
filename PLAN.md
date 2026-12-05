# Wisp plan

Wisp is Harbor (`~/tacoda/harbor`) on fly.io Sprites: the same one-screen UI and
command line, for Claude Code agents, one sprite per agent. The README describes
what it does; this file records the decisions and what's left.

## Decisions

| Harbor on Boat | Wisp on Sprites | Why |
|---|---|---|
| `BOAT_API_KEY` | Your Fly.io login: `fly auth token`, traded for a Sprites token with `sprites-py`'s `create_token`, in config `org` (name or slug) | No token to keep; no Fly Python library exists beyond `sprites-py` |
| Boat conversations | Each turn is a sprite service running `claude -p --output-format stream-json`; follow-ups add `--continue` | Sprites has no agent API |
| Any provider | Claude Code only, on your subscription (`CLAUDE_CODE_OAUTH_TOKEN` from `claude setup-token`) | You use only Claude |
| Steer mid-turn | Stop the turn, start one with the steer | No mid-turn input |
| Transcript stream | Read the log again every 2 s while the turn runs | No event stream |
| Saved snapshot `base` | A top-level `setup` installs your tools (plugins, MCP servers) on every new sprite, then each repo's `setup` runs in its clone | A checkpoint can't start a new sprite; `fly sprites create` has no `--from` |
| SSH console | `fly sprites console` | No SSH |
| Desktop (`o`) | The sprite's URL | No desktop |
| UAT host-port URL with a token | The repo's `serve` as a service on its `port`; the sprite URL needs a Sprites login unless `public_url = true` | Sprites URL auth |
| Auto-stop, resume | Sprites go cold by themselves and start on any read; a turn holds a Sprites task to stay up | |
| Polling reads stopped sandboxes | Polling never reads a sprite that isn't running; a local ledger keeps each agent's task, repo, and model | A read would start it |
| Environments, webhooks, live events, cost | Dropped | Sprites has none |
| Secrets in Boat environments | A private `turn.env` per turn, read and deleted; never in a service's env | Sprites stores service env |

## Status (2026-12-05)

Done: the port of Harbor's final layout (one screen, two-line agent rows, Results,
Transcript, Artifacts, Console; `p t i c w v o u x C`; a palette with Wisp's commands
only), the command line (`agents prompt steer interrupt results destroy`), local logs,
the fly login, tools setup, and the Rosé Pine Dawn theme. 100 tests, ruff clean, Code
Health 10 on every file.

Live checked on real sprites: create, turn, follow-up, steer, interrupt, the followed
transcript, serving on a port, a private repo clone with the gh token, and the fly
login trade.

## Risks and notes

- `list_all_sprites` leaves `status` empty, so Wisp pages `list_sprites`.
- Sprites once reported a working sprite as `cold` mid-turn; a working agent keeps
  that state for one more look.
- Claude Code refuses a bare foreground `sleep`, so long live tests need a real command.
- Each tools `setup` runs on every new sprite, so a long one slows every start.

## Non-goals

- No local terminal panes. herdr already does that.
- No agent but Claude Code, and no API-key billing path.
- No base images or checkpoints.
