# Harbor

<!-- voice-register: informational -->

Harbor is a terminal UI for coding agents that run on [Boat](https://boat.dev).
Each agent gets exactly one sandbox, made when the agent starts and deleted
when you close it, so an agent's work and its machine never drift apart. A
sandbox stops itself once its agent sits idle, and Harbor wakes it whenever you
need it again. Home lists every agent; `Enter` opens one.

It doesn't manage local terminal panes (herdr already does that), and it doesn't
edit Boat environments, secrets, or webhooks.

## Install

```bash
uv tool install harbor-tui
curl -fsSL --create-dirs -o ~/.config/harbor/config.toml \
  https://raw.githubusercontent.com/tacoda/harbor/main/config.example.toml   # then edit it
export BOAT_API_KEY=...    # https://boat.dev/dashboard?tab=api-keys
harbor
```

To run from a clone instead, use `uv run harbor`.

## Config

Every key is optional, and the file never holds a secret:

```toml
token_env = "BOAT_API_KEY"      # the env var that holds your Boat API key
git = "~/.gitconfig-tacoda"     # a gitconfig profile file
repo_owners = ["tacoda"]        # where the repo list comes from
# gh_user = "tacoda"            # gh account to list repos as
# ssh_key = "~/.ssh/id_tacoda"  # override the profile's key
# auto_stop_minutes = 30        # an idle agent's sandbox stops after this; 0 never stops
# snapshot = "base"             # new agents start from this saved snapshot
# environment = "tools"         # new agents' sandboxes join this Boat environment
# live_events = true            # receive Boat's webhooks and OTel (needs cloudflared)
# base_url = "https://boat.dev/api/v1"
```

The `git` profile does two things. Its `user.name` and `user.email` go onto a
sandbox before an agent starts, so commits carry the right identity. Its
`core.sshCommand` key (`ssh -i ~/.ssh/id_tacoda`) is the key Harbor uses for
shells. Your private key never leaves your machine, and pushing from a sandbox
still uses Boat's GitHub access.

The repo list comes from `gh repo list` for each of `repo_owners`, or for your
own gh account when the list is empty.

## How an agent and its sandbox fit together

`n` starts an agent: pick a repo, a provider, and a model, and write the task.
Harbor then creates a sandbox just for it, sets your git identity there, clones
the repo, and starts the agent. The sandbox's labels remember the agent, its
task, and its repo, so Harbor knows them even while it sleeps.

The sandbox has an auto-stop timer (`auto_stop_minutes`, 30 by default). Boat
resets it while the agent works, so the sandbox stops only once the agent has
been idle that long, and the agent's changes stay on its disk. Harbor starts
the sandbox again by itself whenever something needs it up: messaging the agent,
approving or denying, opening the shell, or looking at artifacts. Results and
logs read fine while it sleeps.

Closing an agent (`x`) deletes its sandbox, after you confirm: `y` or the
**Close agent** button closes it, and `n`, `escape`, or `Enter` on **Cancel**
(which has focus) keeps it. If its repo has changes that aren't upstream yet,
the dialog names them, so you can have the agent push first (`p`: "commit this
on a branch and push it").

## Home

Three numbers (agents working, items in the inbox, and cost this month), the
inbox, one line per agent, and live events when they're on.

**The inbox** sits on top, oldest first, and hides when it's empty. It holds
what needs you: an agent whose turn is over (it asks, or it waits), a sandbox
with an error or degraded health, and a finished snapshot save. With the inbox
highlighted, `y` approves, `d` denies, `p` sends feedback, `Enter` opens the
agent, and `x` dismisses the item. An item also leaves by itself once its cause
clears, for example when the agent starts its next turn. A dismissal lasts
until the next turn or event, and Harbor keeps it in
`~/.local/state/harbor/inbox.json`, so it survives a restart.

The agent list has one line per agent:

| Status | Meaning |
|---|---|
| `▲ …` | Its sandbox has an error, degraded health, or a failed setup |
| `● working` | The agent is at work |
| `? asks` | Its last reply ends in a question |
| `○ waiting` | Its turn is over and it waits for you |
| `◷ sleeps soon` | Its sandbox stops itself within 15 minutes |
| `, asleep` | Its sandbox is stopped; Harbor wakes it when you need it |

`Enter` opens an agent, `n` starts one, `S` lists snapshots, `E` lists environments, `W` lists webhooks, `C` copies the highlighted sandbox's
id, `g` refreshes, and `q` quits.

`/` (or `ctrl+p`) opens the command palette. It finds agents and shells, and it
runs commands: "new agent" and "refresh" anywhere, and in an agent's view, that
agent's commands (approve, steer, stop, close, and the rest), offering only the
ones that fit what the agent is doing.
Everything refreshes every 5 seconds.

## An agent's view

Four tabs, **Results** (`1`), **Artifacts** (`2`), **Logs** (`3`), and **Shell**
(`4`), and the message bar at the bottom. Keys act on the agent, and the footer
shows only the ones that fit what it's doing:

| Key | Action | Shown |
|---|---|---|
| `y` / `d` | Approve or deny. Deny asks for an optional reason. | when its turn is over |
| `r` | Continue it | when its turn is over |
| `t` | Steer it | while it works |
| `s` | Stop it | while it works |
| `p` | Send it feedback | always |
| `c` | Open a shell on its sandbox | always |
| `v` / `l` | Show Artifacts or Logs | always |
| `o` | Open its sandbox's desktop in your browser | always |
| `S` | Save its sandbox as a snapshot | always |
| `]` | Open the next agent with something in the inbox | always |
| `x` | Close it: its sandbox is deleted | always |
| `C` | Copy the highlighted reply, artifact, or logs | always |
| `escape` | Back to Home (from the message bar: back to the results) | |

Agents always run in the background. Boat has no approval gate, so approving
and denying are replies: `y` sends "Approved. Go ahead.", `d` sends "Denied.
Don't do that." plus your reason, and `p` sends whatever you type. **The message
bar** sends a message on `Enter`, or steers the agent if it's mid-turn; `F8`
interrupts it.

**Results** lists every reply the agent wrote, newest first. `Enter` opens one
whole.

**Artifacts** lists what the agent made on its sandbox, with a viewer:

| Artifact | What you see |
|---|---|
| diff | One per changed repo under `~`: commits not upstream yet, `git status`, and the full diff against the upstream branch |
| file | Each changed or new file in those repos, with syntax colors |
| image | Images from the last day under `~` and `/tmp`. `Enter` downloads one and opens it on this machine. |

It only reads; it never touches a repo's index. `F5` lists again.

**Logs** shows the agent's whole conversation (prompts, replies, and tool calls)
and the commands Boat ran on its sandbox, without Harbor's own.

**The shell** is a real terminal inside Harbor. Harbor authorizes your public
key on the sandbox, writes the host key Boat reports to
`~/.config/harbor/known_hosts`, and runs `ssh` with
`StrictHostKeyChecking=yes`. Every key goes to the shell except `ctrl+]`, which
takes you back to Results. The shell keeps running while you're elsewhere, so
`c` brings it back.

## Snapshots

A snapshot is a sandbox frozen under a name, and a new agent can start from
one. `S` in an agent's view saves its sandbox. Boat answers at once and
finishes in the background, which can take minutes for a running sandbox, so
Harbor checks every 10 seconds and tells you when it's ready or failed. Saving
under a name you already used replaces that snapshot once the new save is
ready.

`S` on Home lists every snapshot with its status, size, source, and age.
`Enter` on a ready one opens the new agent form with it chosen, and `x`
deletes one after you confirm.

A snapshot keeps everything on the sandbox's disk, cloned repos included, and
a sandbox started from it inherits the env of the sandbox it was saved from.
Keep API keys in a Boat environment, not in files on the image.

### Build a base image

The snapshot holds the tools; an environment holds the keys they need (see
Environments below).

1. Press `n`, leave the repo empty, and give the agent a task like "install
   rtk, graphify, and the CodeScene MCP server, then check each one runs".
   Or open its shell with `c` and install things yourself.
2. When it's done, press `S` in its view and save it as `base`.
3. Add `snapshot = "base"` to the config. Every new agent starts from it, and
   the form's snapshot field lets you pick another one or none.
4. To add a tool later, start an agent from `base`, install it, and save as
   `base` again.

## Environments

A Boat environment decides what a sandbox gets passed in: your GitHub access,
secrets, credentials, variables, and secret files. `E` on Home lists them with
their version, how many sandboxes use them, and what they pass. Harbor shows
names only: never a variable's value or a secret file's contents. `n` creates
one, which starts safe (its sandboxes get nothing of yours), and `x` deletes
one after you confirm.

`Enter` opens one:

| Key | Action |
|---|---|
| `a` | Set a variable. The value field is masked. |
| `f` | Write a secret file, read from a local file you name, so the contents are never typed or shown |
| `x` | Remove the highlighted variable or file |
| `s` | Turn "safe for third parties" on or off, after you confirm |
| `u` | Move its sandboxes to the latest version |

Every change makes a new version. A new agent joins the config's
`environment`, or the one you pick in the form, or Boat's default.

## Live events

Boat pushes sandbox lifecycle events (ready, error, degraded, recovered,
stopped) and per-sandbox gauges to a public HTTPS URL. With
`live_events = true`, Harbor starts a receiver on `127.0.0.1`, opens a
cloudflared quick tunnel to it, and registers the tunnel with Boat: one
webhook named `harbor-live`, and the OTel export. When Harbor quits, it
removes both. You need `cloudflared` (`brew install cloudflared`).

Home then shows a Live events panel, newest first, and each agent's line ends
with its sandbox's CPU and memory use. An event also refreshes Home at once,
instead of on the next 5-second poll.

The tunnel makes the receiver public, so Harbor checks everything that
arrives. A webhook needs Boat's signature and must be under 5 minutes old.
OTel needs a token Harbor makes for each run and keeps in memory. Harbor
refuses bodies over 1 MiB, and it never writes what it receives to disk or runs it.

Two limits. Boat has one OTel export per account, so if yours already goes
somewhere else (Datadog, Grafana), Harbor leaves it alone, tells you, and
uses only the webhook, which carries the events but not the gauges. OTel also
needs an API key with `account.admin`. And Harbor misses whatever Boat sends while
it's closed, though it still polls everything when it starts.

### Webhooks and the OTel export by hand

`W` lists every webhook on your account and the OTel export. Live events
manage Harbor's own `harbor-live` webhook; this screen is for your own
endpoints and for sending OTel to a vendor.

| Key | Action |
|---|---|
| `n` | Add a webhook for every sandbox event. Its signing secret shows once, with `C` to copy it. |
| `r` | Rotate the highlighted webhook's secret, after you confirm. The new one shows once. |
| `o` | Point the OTel export at an endpoint, with one optional header (hidden), like `dd-api-key=...`. Boat sends a test export, and Harbor tells you how it went. |
| `x` | Delete the highlighted webhook, or the export, after you confirm |

## The command line

`harbor agent` starts agents without the TUI, each with its own new sandbox.
Every order needs a provider:

```bash
harbor agent --repo tacoda/harbor --provider codex --model gpt-5 "fix the flaky test"
gh issue view 42 | harbor agent --repo tacoda/harbor --provider claude -
harbor agent --orders sprint.toml --provider claude
```

An order file lists many tasks as `[[order]]` tables with the same keys as the
flags (`prompt` or `prompt_file`, `repo`, `provider`, `model`, `snapshot`, `environment`). Flags act as
defaults. Harbor checks every order before it starts anything, starts up to 8
at once, prints one line per order, and exits with 1 if any failed.

## How the repo gets there

Before an agent starts, Harbor puts your prompt first and a note about the
clone after it, so previews show your words. Then it runs the git identity
commands and
`gh repo clone owner/name ~/name` (falling back to `git clone`) on its new
sandbox. If the clone fails, you get the error and no agent starts.

## Develop

```bash
uv run pytest
uv run ruff check .
```

Tests drive the real UI with Textual's pilot against a fake Boat, and the shell
tests run a local `bash` in a real pseudo-terminal. Nothing touches the network.

## License

MIT. See [LICENSE](LICENSE).
