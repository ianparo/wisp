# Wisp

<!-- voice-register: informational -->
<!-- voice-english: ste -->

Wisp is a terminal UI for Claude Code agents that run on [fly.io Sprites](https://sprites.dev).
Each agent gets exactly one sprite, made when the agent starts and destroyed when you close it.
Agents run on your Claude subscription, not on API billing. A sprite sleeps by itself once its
agent is idle, and it wakes when Wisp needs it. The cost: Claude runs with permissions bypassed,
on a machine that holds only that agent's work.

It's Harbor rebuilt for Sprites. It runs Claude Code only, because Claude is the only agent I
use. It doesn't manage local terminal panes (herdr already does that).

## Install

```bash
git clone https://github.com/ianparo/wisp.git && cd wisp
uv tool install .
mkdir -p ~/.config/wisp && cp config.example.toml ~/.config/wisp/config.toml   # then edit it
claude setup-token              # prints a long-lived token for your subscription
export CLAUDE_CODE_OAUTH_TOKEN=...
export SPRITES_TOKEN=...        # from https://sprites.dev
sprite login                    # the Shell tab uses the sprite CLI
wisp
```

To run from the clone instead, use `uv run wisp`.

## Config

Every key is optional, and the file never holds a secret. Each `*_env` key and `env` name an
environment variable, and Wisp reads the value from your shell.

```toml
token_env = "SPRITES_TOKEN"                     # your Sprites API token
claude_token_env = "CLAUDE_CODE_OAUTH_TOKEN"    # from `claude setup-token`
env = ["GH_TOKEN"]                              # more variables every agent gets
git = "~/.gitconfig-tacoda"                     # a gitconfig profile file
repo_owners = ["tacoda"]                        # where the repo list comes from
# gh_user = "tacoda"                            # gh account for repos and the sprite
# setup = "~/.config/wisp/setup.sh"             # run in the repo on each new sprite
# public_url = false                            # true: a sprite's URL needs no Sprites login
# base_url = "https://api.sprites.dev"
```

The `git` profile gives each sprite a `user.name` and `user.email`, so commits carry the right
identity. The repo list comes from `gh repo list` for each of `repo_owners`. If the list is
empty, it comes from your own gh account.

Each sprite gets a GitHub token as `GH_TOKEN`, so agents can clone private repos and push. The
token comes from `gh auth token` for `gh_user`, or for gh's active account if `gh_user` is
unset. To use another token, put `GH_TOKEN` in `env`. Setup runs `gh auth setup-git` first, so
git on the sprite uses that token too.

## How an agent and its sprite fit together

`n` starts an agent: pick a repo and a model, write the task, and name a setup script if you
want one. Wisp then does these steps:

1. Creates a sprite named after the first words of the task, like `wisp-fix-the-flaky-test-3fa2`.
2. Sets your git identity and clones the repo to `~/name`.
3. Runs the setup script in the repo, if there is one.
4. Starts the first turn.

If a step fails, you get the error and no agent starts. Setup output goes to `~/.wisp/run.log`
on the sprite.

Sprites has no agent API, so each turn is a sprite service that runs
`claude -p --output-format stream-json`. A follow-up turn adds `--continue`, so Claude keeps the
conversation. Claude's output goes to `~/.wisp/log.jsonl`, and Wisp reads Results and Logs from
that file.

A sprite stops itself about 35 seconds after its last work. A turn holds a Sprites task, so the
sprite stays up while Claude works. The agent's changes stay on the sprite's disk while it
sleeps. Anything that reads the sprite wakes it: a message, the shell, artifacts, or logs.

Home never reads a sleeping sprite, because the read would wake it. So Wisp keeps each agent's
task, repo, and model in `~/.local/state/wisp/agents.json`, and Home shows those while the sprite
sleeps. Replies show once Wisp has read them from an awake sprite.

Closing an agent (`x`) destroys its sprite, after you confirm. `y` or the **Close agent** button
closes it. `n`, `escape`, or `Enter` on **Cancel** (which has focus) keeps it. If a repo on the
sprite has changes that aren't upstream yet, the dialog names that repo. Push first if you want
to keep the changes.

### Your subscription, not an API key

`claude setup-token` makes a long-lived OAuth token for your Pro or Max plan. Wisp passes it to
each turn as `CLAUDE_CODE_OAUTH_TOKEN`. The turn unsets `ANTHROPIC_API_KEY` and
`ANTHROPIC_AUTH_TOKEN` first, because Claude Code prefers either one over the token.

The token never goes into a service's environment, because Sprites stores that. Each turn gets a
private file, `~/.wisp/turn.env`, written with `umask 077`. The turn reads that file and deletes
it before Claude starts.

### Permissions

Each turn runs `claude` with `--dangerously-skip-permissions` as the `sprite` user. Claude can
run any command on its sprite without asking. The sprite holds only that agent's clone, and Wisp
destroys it on close. Don't put a credential in `env` that you wouldn't give the agent.

## Home

Three numbers (agents working, items in the inbox, and sprites awake), the inbox, and one line
per agent.

**The inbox** sits on top, oldest first, and hides when it's empty. It holds each agent whose
turn is over, whether it asks a question or waits. With the inbox highlighted, `y` approves, `d`
denies, `p` sends feedback, `Enter` opens the agent, and `x` dismisses the item. An item also
leaves by itself when the agent starts its next turn. A dismissal lasts until the next turn, and
Wisp keeps it in `~/.local/state/wisp/inbox.json`, so it survives a restart.

The agent list has one line per agent:

| Status | Meaning |
|---|---|
| `● working` | The agent is at work |
| `? asks` | Its last reply ends in a question |
| `○ waiting` | Its turn is over and it waits for you |
| `…, asleep` | Its sprite sleeps; Wisp wakes it when you need it |

`Enter` opens an agent, `n` starts one, `C` copies the highlighted sprite's name, `g` refreshes,
and `q` quits. Everything refreshes every 5 seconds.

`/` (or `ctrl+p`) opens the command palette. It finds agents and shells, and it runs commands.
"New agent" and "refresh" work anywhere. In an agent's view, the palette also offers that agent's
commands, but only the ones that fit what the agent is doing.

## An agent's view

Four tabs, **Results** (`1`), **Artifacts** (`2`), **Logs** (`3`), and **Shell** (`4`), and the
message bar at the bottom. Keys act on the agent, and the footer shows only the keys that fit
what it's doing:

| Key | Action | Shown |
|---|---|---|
| `y` / `d` | Approve or deny. Deny asks for an optional reason. | when its turn is over |
| `r` | Continue it | when its turn is over |
| `t` | Steer it | while it works |
| `s` | Stop it | while it works |
| `p` | Send it feedback | always |
| `c` | Open a shell on its sprite | always |
| `v` / `l` | Show Artifacts or Logs | always |
| `o` | Open its sprite's URL in your browser | always |
| `S` | List, save, and restore its checkpoints | always |
| `]` | Open the next agent with something in the inbox | always |
| `x` | Close it: its sprite is destroyed | always |
| `C` | Copy the highlighted reply, artifact, or logs | always |
| `escape` | Back to Home (from the message bar: back to the results) | |

Approving and denying are replies, because Claude has no approval gate here. `y` sends "Approved.
Go ahead.", and `d` sends "Denied. Don't do that." plus your reason. `p` sends whatever you type.
Each reply starts a new turn.

Sprites can't add text to a running turn. So steering stops the turn and starts a new one with
your text. **The message bar** sends a message on `Enter`, or steers the agent if it's mid-turn.
`F8` stops the turn.

**Results** lists every reply the agent wrote, newest first. `Enter` opens one whole.

**Artifacts** lists what the agent made on its sprite, with a viewer:

| Artifact | What you see |
|---|---|
| diff | One per changed repo under `~`: commits not upstream yet, `git status`, and the full diff against the upstream branch |
| file | Each changed or new file in those repos, with syntax colors |
| image | Images from the last day under `~` and `/tmp`. `Enter` downloads one and opens it on this machine. |

The Artifacts tab only reads. It never touches a repo's index. `F5` lists again.

**Logs** shows the agent's whole conversation (prompts, replies, and tool calls), then the setup
output and Claude's stderr from `~/.wisp/run.log`.

**The shell** is a real terminal inside Wisp. It runs `sprite console -s NAME`, so it uses the
sprite CLI's own login. Every key goes to the shell except `ctrl+]`, which takes you back to
Results. The shell keeps running while you're elsewhere, so `c` brings it back.

### Testing what the agent built

I keep one sprite per agent so that each sprite doubles as an ephemeral environment for UAT. A
sprite serves port 8080 at its URL, `https://<name>-<org>.sprites.app`. `o` opens that URL, so
you can test an app the agent runs on the sprite. By default, the URL needs a Sprites login. Set
`public_url = true` to open each new agent's URL to anyone with the link. The link is hard to
guess, because the name ends in random characters, but nothing else protects it.

## Checkpoints

A checkpoint is a saved state of one agent's sprite. `S` in an agent's view lists its
checkpoints, newest first. `n` saves one now, with an optional note. `Enter` restores the
highlighted checkpoint after you confirm.

A restore rolls the whole disk back: files, repos, the agent's log, and Claude's session. So the
conversation goes back to that point too. Anything newer is lost.

On a real sprite, a save took 0.3 seconds and a restore took 3 seconds. A checkpoint can't start
a new sprite, so there is no base image. Use a setup script for that.

## Setup scripts

A setup script gets a new sprite ready for your stack. Wisp runs it in the repo, after the clone
and before the first turn. Claude Code is already on the sprite image, so the script only needs
what your project needs:

```bash
# ~/.config/wisp/setup.sh
npm ci
cp .env.example .env
```

The config's `setup` is the default script. The agent form shows it, and you can name another
script there or clear the field. `wisp agent --setup PATH` and an order file's `setup` key do the
same from the command line. Wisp reads the script on your machine when you start the agent. If
the file is missing, no agent starts. On the sprite, the script runs with the variables from
`env`, and its output goes to `~/.wisp/run.log`.

## The command line

`wisp agent` starts agents without the TUI, each with its own new sprite:

```bash
wisp agent --repo tacoda/wisp --model opus "fix the flaky test"
gh issue view 42 | wisp agent --repo tacoda/wisp -
wisp agent --orders sprint.toml --setup ~/.config/wisp/setup.sh
```

An order file lists many tasks as `[[order]]` tables. Each table takes the same keys as the
flags: `prompt` or `prompt_file`, `repo`, `model`, and `setup`. Flags act as defaults. Wisp
checks every order before it starts anything. It starts up to 8 agents at once and prints one
line per order. It exits with 1 if any order failed, and with 2 if an order is invalid.

## Develop

```bash
uv run pytest
uv run ruff check .
```

Tests drive the real UI with Textual's pilot against a fake Sprites backend. The shell tests run
a local `bash` in a real pseudo-terminal. Nothing touches the network.

## License

MIT. See [LICENSE](LICENSE).
