# Wisp

<!-- voice-register: informational -->
<!-- voice-english: ste -->

Wisp is a terminal UI for Claude Code agents that run on [fly.io Sprites](https://sprites.dev).
Each agent gets exactly one sprite, created when the agent starts and destroyed when you're
done. Agents run on your Claude subscription, not on API billing. A sprite goes cold by itself
once its agent is idle, and it starts again when Wisp reads it. One screen: the agent list on
the left, and the highlighted agent's results, transcript, artifacts, and console on the right.
The cost: Claude runs with permissions bypassed, on a machine that holds only that agent's work.

It's Harbor rebuilt for Sprites. It runs Claude Code only, because Claude is the only agent I
use. It doesn't manage local terminal panes (herdr already does that).

## Install

```bash
git clone https://github.com/ianparo/wisp.git && cd wisp
uv tool install .
fly auth login                  # Wisp signs in to Sprites with your Fly.io login
claude setup-token              # prints a long-lived token for your subscription
export CLAUDE_CODE_OAUTH_TOKEN=...  # that token; put it in your shell profile
mkdir -p ~/.config/wisp && cp config.example.toml ~/.config/wisp/config.toml  # then set org
wisp
```

To run from the clone instead, use `uv run wisp`.

## Config

Wisp reads `~/.config/wisp/config.toml`. Start from `config.example.toml`. Only `org` is
required. Your Claude token stays out of the file: Wisp reads
it from `CLAUDE_CODE_OAUTH_TOKEN`. If the file holds an `[env]` table, it holds secrets, so only
you may read it. If the file is readable by group or others, Wisp refuses to start and tells you
to run `chmod 600`.

```toml
org = "Dev Parento"                             # your Fly.io org, by name or slug
git = "~/.gitconfig-tacoda"                     # a gitconfig profile file
repo_owners = ["tacoda"]                        # where the repo list comes from
# gh_user = "tacoda"                            # gh account for repos and each sprite
# public_url = false                            # true: a sprite's URL needs no login
# setup = "setup.sh"                            # a script of your tools, run on every new sprite

# More env vars every agent gets. A table, so it goes after the top-level keys:
# [env]
# SOME_TOKEN = "..."

# Each repo's own commands, from its codebase (usually make targets or scripts):
# [repo."tacoda/wisp"]
# setup = "make setup"          # runs in the clone before the agent starts
# serve = "make serve"          # runs the project for UAT
# port = 8000                   # where serve listens
```

Wisp runs `fly auth token` and trades your Fly.io login for a Sprites token in `org`. So there
is no Sprites token to keep. `fly orgs list` shows your orgs.

The `git` profile gives each sprite a `user.name` and `user.email`, so commits carry the right
identity. The repo list comes from `gh repo list` for each of `repo_owners`, or from your own gh
account when the list is empty. The form's repo field starts on none. If you open it before `gh`
answers, the list fills in when it does.

Each sprite gets a GitHub token as `GH_TOKEN`, so agents can clone private repos and push. The
token comes from `gh auth token` for `gh_user`, or for gh's active account. To use another
token, put `GH_TOKEN` in `[env]`.

## How an agent and its sprite fit together

`n` starts an agent: pick a repo and a model, and write the task. Wisp then does these steps:

1. Creates a sprite named after the first words of the task, like `wisp-fix-the-flaky-test-3fa2`.
2. Runs your tools' `setup`, if there is one.
3. Sets your git identity and clones the repo to `~/name`.
4. Runs the repo's own `setup` in the clone, if there is one.
5. Starts the first turn.

If a step fails, you get the error and no agent starts.

Sprites has no agent API, so each turn is a sprite service that runs
`claude -p --output-format stream-json`. A follow-up turn adds `--continue`, so Claude keeps the
conversation. Claude's output goes to `~/.wisp/log.jsonl` on the sprite.

A sprite goes cold about 35 seconds after its last work. A turn holds a Sprites task, so the
sprite keeps running while Claude works. The agent's changes stay on the sprite's disk while it
is cold. Anything that reads a sprite starts it: a prompt, the transcript, artifacts, or the
console. Home never reads a sprite that isn't running, so Wisp keeps each agent's task, repo,
and model in `~/.local/state/wisp/agents.json`.

`x` destroys the agent's sprite, after you confirm. `y` or the **Destroy sprite** button
destroys it. `n`, `escape`, or `Enter` on **Cancel** (which has focus) keeps it. If its repo has
changes that aren't upstream yet, the dialog names them, so you can have the agent push first.

### Your subscription, not an API key

`claude setup-token` makes a long-lived OAuth token for your Pro or Max plan. Export it as
`CLAUDE_CODE_OAUTH_TOKEN`, and Wisp passes it to each turn. The turn unsets `ANTHROPIC_API_KEY` and
`ANTHROPIC_AUTH_TOKEN` first, because Claude Code prefers either one over the token. The token
never goes into a service's environment, because Sprites stores that. Each turn gets a private
file, which it reads and deletes before Claude starts.

### Permissions

Each turn runs `claude` with `--dangerously-skip-permissions` as the `sprite` user. Claude can
run any command on its sprite without asking, with your GitHub token. The sprite holds only that
agent's clone, and Wisp destroys it with the agent.

## Your tools

Sprites has no base image, so a new sprite gets your tools from a shell script. The top-level
`setup` key names that script, like Harbor's `base.sh`. A relative path is relative to the
config file. The script runs in `~` on every new sprite, before the clone. To add a tool, add a
line. Plugins and MCP servers go here:

```toml
setup = "setup.sh"   # ~/.config/wisp/setup.sh
```

```bash
claude plugin install <plugin> --marketplace <owner/marketplace-repo>
claude mcp add --scope user <name> -- npx -y <mcp-server-package>
```

Use `--scope user` for MCP servers, because agents run in the repo folder, not in `~`. Each line
must succeed: a failing line stops the start, and you get its error. If Wisp can't read the
script, it refuses to start and names the path. A setup runs on every new
sprite, so a long one makes every start slower.

## Home

Two lines per agent. The agents title says how many are working. The status makes it obvious
which agents need you:

| Status | Meaning |
|---|---|
| `● working` | The agent is at work |
| `? needs you` | Its turn is over and its last reply asks you something |
| `✓ done` | Its turn is over: read the result, then prompt it again or destroy it |
| `…, warm` or `…, cold` | Its sprite isn't running; reading it starts it |
| `■ no agent` | The sprite has no agent yet |

`n` starts an agent, `C` copies what's highlighted, and `q` quits. Everything refreshes every 5
seconds.

`/` (or `ctrl+p`) opens the command palette. It finds agents and consoles, and it runs "new
agent" plus the highlighted agent's commands, offering only the ones that fit what that agent is
doing. It holds Wisp's commands and nothing else.

## The highlighted agent

The right side follows the cursor in the agent list. It has four tabs: **Results** (`1`),
**Transcript** (`2`), **Artifacts** (`3`), and **Console** (`4`). Moving the cursor never starts
a sprite: the transcript and artifacts load only when you open their tab. `Enter` on an agent
moves into its results, and `escape` goes back to the list. The keys act on the highlighted
agent, and the footer shows only the ones that fit what it's doing:

| Key | Action | Shown |
|---|---|---|
| `p` | Prompt it, in a dialog | always |
| `t` | Steer its running turn, in a dialog | while it works |
| `i` | Interrupt it | while it works |
| `c` | Open a console on its sprite | always |
| `w` / `v` | Show the Transcript or Artifacts | always |
| `o` | Open its sprite's URL in your browser | always |
| `u` | Serve its repo for UAT and show the URL | always |
| `x` | Destroy its sprite | always |
| `C` | Copy the highlighted reply, artifact, or transcript | always |
| `escape` | Back to the agent list | |

Agents always run in the background. `p` sends a follow-up prompt and `t` steers a running turn,
each in a dialog, and the reply lands in Results. Sprites can't add text to a running turn, so a
steer stops the turn and starts a new one with your text. To approve, prompt it ("open a PR");
to deny, interrupt it (`i`) and destroy its sprite (`x`). With no agent highlighted, the right
side says how to start or pick one.

**Results** lists every reply the agent wrote, newest first. `Enter` opens one whole.

**Artifacts** lists what the agent made on its sprite, with a viewer:

| Artifact | What you see |
|---|---|
| diff | One per changed repo under `~`: commits not upstream yet, `git status`, and the full diff against the upstream branch |
| file | Each changed or new file in those repos, with syntax colors |
| image | Images from the last day under `~` and `/tmp`. `Enter` downloads one and opens it on this machine. |

`s` saves the highlighted one to `~/Downloads/wisp/`: a diff as `<repo>.diff`, anything else
under its own name. It only reads; it never touches a repo's index. `F5` lists again.

**Transcript** is everything that leads up to the results: your prompts, the agent's text, one
line per tool call (a skill shows its name, like `⚙ Skill · nw-deliver`, and a subagent its
type and task), steers, and errors. It loads the whole session, then reads the log again every
2 seconds while the agent works.

**Logs** stay out of the way: Wisp saves them to `~/.local/state/wisp/logs/<sprite>/` when an
agent's turn ends, and once more just before you destroy its sprite. `agent.log` is the whole
session with what each tool returned, and `sprite.log` holds the setup output, Claude's stderr,
and what serving printed.

**The console** is a real terminal inside Wisp. It runs `fly sprites console`, so it uses your
Fly.io login. Every key goes to the console except `ctrl+]`, which takes you back to Results.
The console keeps running while you're elsewhere, so `c` brings it back.

## UAT

`u` serves the highlighted agent's repo so you can test it by hand. I keep one sprite per agent
so that each sprite doubles as an ephemeral environment for UAT. Wisp runs the repo's `serve`
command in its clone, with `PORT` set, as a Sprites service. It starts the command only if
nothing answers on its `port` yet. The sprite's URL reaches that port, and a service comes back
when the sprite starts again. Press `C` to copy the URL. Set both under the repo's table:

```toml
[repo."tacoda/wisp"]
serve = "make serve"
port = 8000
```

By default, the URL needs a Sprites login in your org. Set `public_url = true` to open each new
agent's URL to anyone with the link. The link is hard to guess, because the name ends in random
characters, but nothing else protects it.

## The command line

`wisp agent` starts agents without the TUI, each with its own new sprite:

```bash
wisp agent --repo tacoda/wisp --model opus "fix the flaky test"
gh issue view 42 | wisp agent --repo tacoda/wisp -
wisp agent --orders orders.toml
```

An order file lists many tasks as `[[order]]` tables with the same keys as the flags (`prompt` or
`prompt_file`, `repo`, `model`). Flags act as defaults. Wisp checks every order before it starts
anything. Then it starts one agent and one sprite per order, up to 8 at once. It prints one
line per order and exits with 1 if any failed.

The same commands manage agents after they start, so you can work without the TUI at all.
Quitting the TUI leaves agents running in the cloud, and the command line sees exactly what the
TUI sees. Name an agent by its sprite name or a unique prefix of it:

```bash
wisp agents                          # each agent with the TUI's status words
wisp prompt wisp-bump "yes, push it and open a PR"
gh pr view 7 --comments | wisp prompt wisp-bump -
wisp steer wisp-fix "use the v2 API instead"
wisp interrupt wisp-fix
wisp results wisp-bump               # the newest reply; --all for every one
wisp destroy wisp-bump               # asks first; --yes skips that
```

`steer` and `interrupt` need a working agent. `destroy` saves the agent's logs before it
destroys the sprite. A command exits with 2 when the agent's name matches nothing or more than
one, and with 1 when Sprites refuses.

## How the repo gets there

Before an agent starts, Wisp puts your prompt first and a note about the clone after it, so
previews show your words. Then it runs the git identity commands and
`gh repo clone owner/name ~/name` (falling back to `git clone`) on its new sprite. If the repo
has a `setup` command in the config, Wisp runs it next, inside the clone
(`cd ~/name && make setup`). If the clone or the setup fails, you get the error and no agent
starts.

## Develop

```bash
uv run pytest
uv run ruff check .
```

Tests drive the real UI with Textual's pilot against a fake Sprites backend, and the console
tests run a local `bash` in a real pseudo-terminal. Nothing touches the network.

## License

MIT. See [LICENSE](LICENSE).
