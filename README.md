# Wisp

<!-- voice-register: informational -->
<!-- voice-english: ste -->

Wisp is a terminal UI for Claude Code agents that run on [fly.io Sprites](https://sprites.dev).
Each agent gets exactly one sprite, created when the agent starts and destroyed when you're
done. Agents run on your Claude subscription, not on API billing. A sprite goes cold by itself
once its agent is idle, and it starts again when Wisp reads it. The cost: Claude runs with permissions bypassed,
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
sprite login                    # the Console tab uses the sprite CLI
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
# serve = "npm run dev"                         # runs the project on $PORT (8080), for UAT
# evidence = "npx playwright test"              # writes screenshots and reports to $EVIDENCE_DIR
# public_url = false                            # true: a sprite's URL needs no Sprites login
# base_url = "https://api.sprites.dev"

[repo."ianparo/claimdet"]                       # one repo's own setup and commands
setup = "~/.config/wisp/claimdet.sh"
serve = "bin/dev"
evidence = "bin/rails test:system"
```

The `git` profile gives each sprite a `user.name` and `user.email`, so commits carry the right
identity. The repo list comes from `gh repo list` for each of `repo_owners`. If the list is
empty, it comes from your own gh account.

Each sprite gets a GitHub token as `GH_TOKEN`, so agents can clone private repos and push. The
token comes from `gh auth token` for `gh_user`, or for gh's active account if `gh_user` is
unset. To use another token, put `GH_TOKEN` in `env`. Setup runs `gh auth setup-git` first, so
git on the sprite uses that token too.

## How an agent and its sprite fit together

`n` starts an agent: pick a repo and a model, and write the task. Picking a repo fills in its
setup script and its serve and evidence commands from the config, and you can change any of them. Wisp then does
these steps:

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
is cold. Sprites lists a sprite as `running`, `warm`, or `cold`. Anything that reads a sprite
starts it: a message, the console, artifacts, logs, or checkpoints.

Home never reads a sprite that isn't running, because the read would start it. So Wisp keeps each
agent's task, repo, model, and serve command in `~/.local/state/wisp/agents.json`, and Home shows
those while the sprite is warm or cold. Replies show once Wisp has read them from a running
sprite.

`x` destroys the highlighted agent's sprite, after you confirm. `y` or the **Destroy sprite**
button destroys it. `n`, `escape`, or `Enter` on **Cancel** (which has focus) keeps it. If a repo on the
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
destroys it with the agent. Don't put a credential in `env` that you wouldn't give the agent.

## Home

Home is the only screen. Three numbers sit on top (agents working, items in the inbox, and
sprites running), then the inbox, then the agent list on the left. The highlighted agent's panel
sits beside the list.

**The inbox** sits on top, oldest first, and hides when it's empty. It holds each agent whose
turn is over, whether it asks a question or waits. With the inbox highlighted, `y` approves, `d`
denies, `p` sends feedback, `Enter` highlights the agent and goes to its results, and `x`
dismisses the item. An item also leaves by itself when the agent starts its next turn. A
dismissal lasts until the next turn, and Wisp keeps it in `~/.local/state/wisp/inbox.json`, so it
survives a restart.

The agent list has one line per agent:

| Status | Meaning |
|---|---|
| `● working` | The agent is at work |
| `? asks` | Its last reply ends in a question |
| `○ waiting` | Its turn is over and it waits for you |
| `…, warm` or `…, cold` | Its sprite isn't running; reading it starts it |

`n` starts an agent, `C` copies the highlighted sprite's name, and `q` quits. Home refreshes every
5 seconds.

`/` (or `ctrl+p`) opens the command palette. It finds agents and consoles, and it runs "new
agent" and the highlighted agent's commands, but only the ones that fit what the agent is doing.

## The highlighted agent

Its panel has five tabs: **Results** (`1`), **Artifacts** (`2`), **Logs** (`3`), **Console**
(`4`), and **Checkpoints** (`5`), with the message bar under them. The keys act on the
highlighted agent wherever focus is on Home. The inbox, the message bar, and the console keep
their own keys. The footer shows only the keys that fit what the agent is doing:

| Key | Action | Shown |
|---|---|---|
| `y` / `d` | Approve or deny. Deny asks for an optional reason. | when its turn is over |
| `r` | Continue it | when its turn is over |
| `t` | Steer it | while it works |
| `s` | Stop it | while it works |
| `p` | Send it feedback | always |
| `c` | Open its sprite's console | always |
| `v` / `l` / `S` | Go to Artifacts, Logs, or Checkpoints | always |
| `u` | Serve the project for UAT | always |
| `e` | Record evidence: screenshots, videos, or reports | always |
| `o` | Open its sprite's URL in your browser | always |
| `]` | Highlight the next agent with something in the inbox | always |
| `x` | Destroy its sprite | always |
| `C` | Copy the highlighted reply, artifact, or logs | always |
| `Enter` | From the agent list: go to its results | |
| `escape` | From the panel: back to the agent list | |

Each agent keeps its own panel, so its console keeps running while you look at another agent.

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
| evidence | Each file the last evidence run wrote. Text files show in the viewer; `Enter` opens the rest on this machine. |
| image | Images from the last day under `~` and `/tmp`. `Enter` downloads one and opens it on this machine. |

`D` downloads the highlighted artifact to `~/Downloads/wisp/<sprite>/`. A diff lands as
`<repo>.diff`, and a file or image keeps its path. The Artifacts tab only reads. It never touches
a repo's index. `F5` lists again.

**Logs** shows the agent's whole conversation (prompts, replies, and tool calls), the setup
output and Claude's stderr from `~/.wisp/run.log`, the served project's output from `~/.wisp/serve.log`, and the last evidence
run's output from `~/.wisp/evidence.log`.

**The console** is a real terminal inside Wisp. It runs `sprite console -s NAME`, so it uses the
sprite CLI's own login. Every key goes to the console except `ctrl+]`, which takes you back to
Results.

### Serving the project for UAT

I keep one sprite per agent so that each sprite doubles as an ephemeral environment for UAT. `u`
runs the agent's serve command in its repo as a Sprites service named `wisp-app`, with `PORT` set
to 8080. The sprite's URL, `https://<name>-<org>.sprites.app`, reaches port 8080, and `o` opens
it. A service comes back when the sprite starts again, so opening the URL brings the app up with
it. `u` again restarts the service with the newest command.

The serve command comes from the agent form, else the repo's `[repo."owner/name"]` table, else
the config's `serve`. Make it listen on `$PORT`, for example `npm run dev -- --port $PORT`.

### Recording evidence

Manual UAT and generated evidence work side by side. `e` runs the agent's evidence command in its
repo on the sprite, for example a Playwright suite that takes screenshots. The command gets
`EVIDENCE_DIR` (where to write files) and `BASE_URL` (`http://localhost:8080`, the project `u`
serves). So serve first if the command tests the running app.

Each run replaces the last run's evidence. Its files show in Artifacts as `evidence`, and `D`
downloads one. A failing suite still leaves its screenshots and reports, so Wisp lists them and
tells you the exit code. The evidence command comes from the same places as the serve command.

### Who can open the URL

By default, the URL needs a Sprites login. Set `public_url = true` to open each new agent's URL to
anyone with the link. The link is hard to guess, because the name ends in random characters, but
nothing else protects it.

## Checkpoints

A checkpoint is a saved state of one agent's sprite. `S` opens the Checkpoints tab, newest
first. `n` saves one now, with an optional note. `Enter` restores the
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

Each repo can have its own script in a `[repo."owner/name"]` table. The config's `setup` is the
script for every other repo. The agent form fills in the chosen repo's script, and you can name
another one there or clear the field. `wisp agent --setup PATH` and an order file's `setup` key
do the same from the command line. Without them, the repo's script or the default applies. Wisp reads the script on your machine when you start the agent. If
the file is missing, no agent starts. On the sprite, the script runs with the variables from
`env`, and its output goes to `~/.wisp/run.log`.

## The command line

`wisp agent` starts agents without the TUI, each with its own new sprite:

```bash
wisp agent --repo tacoda/wisp --model opus "fix the flaky test"
gh issue view 42 | wisp agent --repo tacoda/wisp -
wisp agent --orders sprint.toml --setup ~/.config/wisp/setup.sh --serve "bin/dev"
```

An order file lists many tasks as `[[order]]` tables. Each table takes the same keys as the
flags: `prompt` or `prompt_file`, `repo`, `model`, `setup`, `serve`, and `evidence`. Flags act as defaults,
and the config's repo tables fill in whatever an order leaves out. Wisp
checks every order before it starts anything. It starts up to 8 agents at once and prints one
line per order. It exits with 1 if any order failed, and with 2 if an order is invalid.

## Develop

```bash
uv run pytest
uv run ruff check .
```

Tests drive the real UI with Textual's pilot against a fake Sprites backend. The console tests run
a local `bash` in a real pseudo-terminal. Nothing touches the network.

## License

MIT. See [LICENSE](LICENSE).
