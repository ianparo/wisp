"""Turn command-line flags and TOML order files into Orders.

Every input becomes a plain dict (a spec) first. Flags are defaults, and each
`[[order]]` in a file overrides them.
"""

import tomllib
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

from wisp.core import Order, parse_repo

KEYS = {"prompt", "prompt_file", "repo", "model", "setup", "serve", "evidence"}


def resolve(path: str, base: Path) -> Path:
    local = Path(path).expanduser()
    return local if local.is_absolute() else base / local


def check_keys(spec: dict) -> None:
    unknown = set(spec) - KEYS
    if unknown:
        raise ValueError(f"unknown order keys: {', '.join(sorted(unknown))}")


def spec_prompt(spec: dict, base: Path) -> str:
    prompt = spec.get("prompt", "")
    if spec.get("prompt_file"):
        prompt = resolve(spec["prompt_file"], base).read_text()
    if not prompt.strip():
        raise ValueError("an order needs a prompt or a prompt_file")
    return prompt


def spec_setup(spec: dict, base: Path) -> str:
    """The setup script's text, read now, so a missing file fails before any agent starts."""
    return resolve(spec["setup"], base).read_text() if spec.get("setup") else ""


def build(spec: dict, base: Path) -> Order:
    """Check one spec. Fails before any agent starts."""
    check_keys(spec)
    return Order(prompt=spec_prompt(spec, base).strip(), model=spec.get("model", ""),
                 repo=parse_repo(spec["repo"]) if spec.get("repo") else "",
                 setup=spec_setup(spec, base), serve=spec.get("serve", ""),
                 evidence=spec.get("evidence", ""))


def load_orders(path: Path, defaults: dict) -> list[Order]:
    specs = tomllib.loads(path.read_text()).get("order")
    if not specs:
        raise ValueError(f"{path}: no [[order]] tables")
    return [build({**defaults, **spec}, path.parent) for spec in specs]


def read_prompt(text: str | None, prompt_file: str | None, stdin) -> str:
    if prompt_file:
        return Path(prompt_file).expanduser().read_text()
    if text == "-":
        return stdin.read()
    return text or ""


def from_args(args, stdin) -> list[Order]:
    flags = {"prompt": read_prompt(args.prompt, args.prompt_file, stdin), "repo": args.repo,
             "model": args.model, "setup": args.setup, "serve": args.serve,
             "evidence": args.evidence}
    defaults = {key: value for key, value in flags.items() if value}
    if args.orders:
        return load_orders(Path(args.orders), defaults)
    return [build(defaults, Path.cwd())]


def with_defaults(order: Order, defaults: Callable[[str], tuple[str, str, str]]) -> Order:
    """Fill what the order leaves out from the config: its repo's setup script and commands,
    else the defaults. An order's own values win."""
    setup_path, serve, evidence = defaults(order.repo)
    setup = order.setup or (Path(setup_path).expanduser().read_text() if setup_path else "")
    return replace(order, setup=setup, serve=order.serve or serve,
                   evidence=order.evidence or evidence)
