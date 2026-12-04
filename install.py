#!/usr/bin/env python3
"""Install the claude-agent-coop-tree rule set into your user-level Claude Code config.

  python3 install.py               install or update (rerun after every git pull)
  python3 install.py --scan DIR    also list projects under DIR that override the rule set
  python3 install.py --uninstall   remove hooks, agents and CLAUDE.md block (keeps model settings)

On Windows use `py` instead of `python3`. Needs Python 3.7+. Every changed file is backed up
next to itself as <name>.bak-<timestamp>. Honours CLAUDE_CONFIG_DIR.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude").expanduser()
STAMP = time.strftime("%Y%m%d-%H%M%S")
HOOK_NAME = "coop_tree.py"
LEGACY_HOOK = "ruleset.py"  # earlier single-file installer
AGENTS = ("search", "grep", "research", "tests")
BEGIN, END = "<!-- coop-tree:begin -->", "<!-- coop-tree:end -->"
LEGACY_BLOCK = ("<!-- ruleset:begin -->", "<!-- ruleset:end -->")
SETTINGS = {"model": "opusplan", "advisorModel": "opus"}
HOOK_EVENTS = (("PreToolUse", "Bash|PowerShell|Grep|Glob"),
               ("PostToolUseFailure", "Bash|PowerShell|Edit|Write"),
               ("SessionStart", None))
MIN_VERSION = (2, 1, 293)


def read(path):
    return path.read_text(encoding="utf-8-sig") if path.exists() else ""


def backup(path):
    if path.exists():
        shutil.copy2(path, path.with_name(f"{path.name}.bak-{STAMP}"))


def write(path, text):
    if path.exists() and read(path) == text:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    backup(path)
    path.write_text(text, encoding="utf-8")
    print("wrote", path)


def retire(path):
    """Move a file aside instead of deleting it."""
    if path.exists():
        target = path.with_name(f"{path.name}.removed-{STAMP}")
        path.rename(target)
        print("moved aside", path, "->", target.name)


def strip_block(text, begin, end):
    if begin in text and end in text:
        before, after = text[:text.index(begin)], text[text.index(end) + len(end):]
        joined = before.rstrip() + ("\n\n" if before.strip() and after.strip() else "") + after.lstrip("\n")
        return joined.rstrip() + "\n" if joined.strip() else ""
    return text


def ours(group, hook_dir):
    """True if a hook group runs one of our hook files from hook_dir."""
    for h in group.get("hooks", []):
        for part in [str(h.get("command", ""))] + [str(a) for a in h.get("args", [])]:
            if str(hook_dir) in part and (HOOK_NAME in part or LEGACY_HOOK in part):
                return True
    return False


def load_settings():
    sp = ROOT / "settings.json"
    try:
        return sp, (json.loads(read(sp)) if read(sp).strip() else {})
    except ValueError as e:
        sys.exit(f"{sp} is not valid JSON ({e}). Fix it first; nothing was changed.")


def clean_hooks(cfg, hook_dir):
    hooks = cfg.get("hooks", {})
    for event in list(hooks):
        hooks[event] = [g for g in hooks[event] if not ours(g, hook_dir)]
        if not hooks[event]:
            del hooks[event]
    if not hooks:
        cfg.pop("hooks", None)


def install():
    sp, cfg = load_settings()
    hook_dir = ROOT / "hooks"
    hook_path = hook_dir / HOOK_NAME

    # files
    write(hook_path, (HERE / "hooks" / HOOK_NAME).read_text(encoding="utf-8"))
    for name in AGENTS:
        write(ROOT / "agents" / f"{name}.md", (HERE / "agents" / f"{name}.md").read_text(encoding="utf-8"))

    # legacy cleanup from the first installer
    legacy_audit = ROOT / "agents" / "audit.md"
    if "SNAPSHOT=" in read(legacy_audit):
        retire(legacy_audit)
    retire(hook_dir / LEGACY_HOOK)

    # CLAUDE.md
    md = ROOT / "CLAUDE.md"
    text = strip_block(read(md), *LEGACY_BLOCK)
    rules = BEGIN + "\n" + (HERE / "rules.md").read_text(encoding="utf-8").strip() + "\n" + END
    if BEGIN in text and END in text:
        text = text[:text.index(BEGIN)] + rules + text[text.index(END) + len(END):]
    else:
        text = (text.rstrip() + "\n\n" if text.strip() else "") + rules + "\n"
    write(md, text)

    # settings.json
    cfg.update(SETTINGS)
    clean_hooks(cfg, hook_dir)
    handler = {"type": "command", "command": sys.executable, "args": [str(hook_path)], "timeout": 30}
    for event, matcher in HOOK_EVENTS:
        group = {"hooks": [dict(handler)]}
        if matcher:
            group["matcher"] = matcher
        cfg.setdefault("hooks", {}).setdefault(event, []).append(group)
    write(sp, json.dumps(cfg, indent=2, ensure_ascii=False) + "\n")
    return cfg, hook_path


def uninstall():
    sp, cfg = load_settings()
    hook_dir = ROOT / "hooks"
    clean_hooks(cfg, hook_dir)
    write(sp, json.dumps(cfg, indent=2, ensure_ascii=False) + "\n")
    md = ROOT / "CLAUDE.md"
    if md.exists():
        write(md, strip_block(strip_block(read(md), BEGIN, END), *LEGACY_BLOCK))
    for name in AGENTS:
        retire(ROOT / "agents" / f"{name}.md")
    retire(hook_dir / HOOK_NAME)
    print('Kept "model" and "advisorModel" in settings.json; change them with /model and /advisor.')


def checks(cfg):
    env = {**cfg.get("env", {}), **os.environ}
    for var in ("ANTHROPIC_MODEL", "ANTHROPIC_BASE_URL", "CLAUDE_CODE_SUBAGENT_MODEL_FORCE",
                "CLAUDE_CODE_DISABLE_ADVISOR_TOOL", "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX",
                "CLAUDE_CODE_USE_FOUNDRY", "DISABLE_TELEMETRY"):
        if env.get(var):
            print(f"WARNING: {var} is set; it can override the model or switch off the advisor.")
    if cfg.get("disableAllHooks"):
        print("WARNING: disableAllHooks is set in settings.json; the hooks will not run.")
    if isinstance(cfg.get("availableModels"), list):
        print("NOTE: an availableModels allowlist is set; make sure it allows opus, sonnet and haiku.")
    if cfg.get("worktree", {}).get("baseRef") == "head":
        print('NOTE: worktree.baseRef is "head" (the earlier installer set it). Remove it if you did not want that.')
    if sys.prefix != getattr(sys, "base_prefix", sys.prefix):
        print(f"WARNING: running from a virtualenv; the hooks will call {sys.executable}. "
              "Rerun with your system Python if that venv may disappear.")
    exe = shutil.which("claude")
    if not exe:
        print("NOTE: 'claude' is not on PATH here; make sure Claude Code is "
              + ".".join(map(str, MIN_VERSION)) + " or later.")
        return
    try:
        v = subprocess.run([exe, "--version"], capture_output=True, text=True, timeout=20).stdout
    except (OSError, subprocess.SubprocessError):
        return
    m = re.search(r"(\d+)\.(\d+)\.(\d+)", v)
    if m and tuple(map(int, m.groups())) < MIN_VERSION:
        print(f"WARNING: Claude Code {m.group(0)} is too old for Haiku 5.5 subagents; run: claude update")


def scan(base):
    base = Path(base).resolve()
    if base == Path.home().resolve() or base == Path(base.anchor):
        print(f"Skipping scan of {base}: pass the folder that holds your projects instead.")
        return
    for path, dirs, _ in os.walk(base):
        dirs[:] = [d for d in dirs if d not in ("node_modules", ".git", "Library", ".venv", "venv")]
        if ".claude" not in dirs:
            continue
        dirs.remove(".claude")
        c = Path(path) / ".claude"
        if c.resolve() == ROOT.resolve():
            continue
        hits = []
        for n in ("settings.json", "settings.local.json"):
            try:
                j = json.loads(read(c / n) or "{}")
            except ValueError:
                hits.append(f"{n}: invalid JSON")
                continue
            hits += [f"{n}: {k}" for k in ("model", "advisorModel", "disableAllHooks") if k in j]
        hits += [f"agents/{a}.md" for a in AGENTS if (c / "agents" / f"{a}.md").exists()]
        if hits:
            print("OVERRIDE", path, "-", ", ".join(hits))


def main():
    if sys.version_info < (3, 7):
        sys.exit("Python 3.7 or later is required.")
    print("Claude Code config:", ROOT)
    if "--uninstall" in sys.argv:
        uninstall()
        return
    cfg, hook_path = install()
    checks(cfg)
    result = subprocess.run([sys.executable, str(HERE / "selftest.py"), str(hook_path)])
    if "--scan" in sys.argv:
        i = sys.argv.index("--scan")
        if i + 1 < len(sys.argv):
            scan(os.path.expanduser(sys.argv[i + 1]))
    else:
        print("Hint: run with --scan <folder that holds your projects> (e.g. --scan .. if you cloned this repo there)\n"
              "      to list projects whose own .claude settings override this rule set.")
    if result.returncode:
        sys.exit("Installed, but the hook self-test failed; see above.")
    print("Done. Restart Claude Code, then check /model (opusplan) and /advisor (opus).")


if __name__ == "__main__":
    main()
