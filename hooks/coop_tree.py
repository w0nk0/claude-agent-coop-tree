#!/usr/bin/env python3
"""claude-agent-coop-tree hook for PreToolUse, PostToolUseFailure and SessionStart.

Not a security boundary: it catches the usual commands, not every way of writing them.
Any internal error exits 0 without output, so a bug here never blocks Claude Code.
"""
import hashlib
import json
import os
import re
import shlex
import sys
import tempfile
import time
from pathlib import Path

OURS = ("search", "grep", "research", "tests")
STATE_PREFIX = "claude-coop-tree-errors-"


def out(event, **fields):
    print(json.dumps({"hookSpecificOutput": {"hookEventName": event, **fields}}))


def deny(reason):
    out("PreToolUse", permissionDecision="deny", permissionDecisionReason=reason)


# ---------- shell command parsing ----------

def segments(cmd):
    """Split a shell command into simple commands (token lists) at ; && || | & ( ) and newlines."""
    result = []
    for line in cmd.splitlines():
        try:
            lexer = shlex.shlex(line, posix=True, punctuation_chars=True)
            lexer.whitespace_split = True
            tokens = list(lexer)
        except ValueError:
            tokens = line.split()
        current = []
        for tok in tokens:
            if tok and set(tok) <= set("();<>|&"):
                if current:
                    result.append(current)
                current = []
            else:
                current.append(tok)
        if current:
            result.append(current)
    return result


WRAPPERS = {"sudo", "env", "time", "nice", "nohup", "command", "exec", "xargs", "timeout", "caffeinate", "npx", "pnpx", "bunx"}
RUNNERS = {"uv": "run", "poetry": "run", "pdm": "run", "hatch": "run", "pipenv": "run", "rye": "run",
           "bundle": "exec", "pnpm": "exec", "yarn": "dlx"}


def name_of(token):
    base = os.path.basename(token.replace("\\", "/")).lower()
    return base[:-4] if base.endswith(".exe") else base


def commands(cmd, depth=0):
    """Yield (program, args) for every simple command, looking through wrappers and sh -c."""
    for seg in segments(cmd):
        i = 0
        while i < len(seg):
            tok, base = seg[i], name_of(seg[i])
            if re.match(r"^[A-Za-z_]\w*=", tok):
                i += 1
            elif base in WRAPPERS:
                i += 1
                while i < len(seg) and seg[i].startswith("-"):
                    i += 1
                if base == "timeout" and i < len(seg) and seg[i][:1].isdigit():
                    i += 1
            elif base in RUNNERS and i + 1 < len(seg) and seg[i + 1] == RUNNERS[base]:
                i += 2
            else:
                break
        if i >= len(seg):
            continue
        base, args = name_of(seg[i]), seg[i + 1:]
        if base in ("sh", "bash", "zsh", "dash") and "-c" in args and depth < 3:
            idx = args.index("-c")
            if idx + 1 < len(args):
                yield from commands(args[idx + 1], depth + 1)
                continue
        yield base, args


# ---------- what counts as a repo search / test run ----------

LIST_LONG = ("--files-with-matches", "--files-without-match", "--count", "--count-matches",
             "--files", "--name-only", "--quiet")


def lists_only(args, letters):
    for a in args:
        if a == "--":
            break
        if a.startswith(LIST_LONG):
            return True
        if a.startswith("-") and not a.startswith("--") and set(a[1:]) & letters:
            return True
    return False


def git_sub(args):
    i = 0
    while i < len(args):
        a = args[i]
        if a in ("-C", "-c", "--git-dir", "--work-tree", "--namespace", "--config-env"):
            i += 2
        elif a.startswith("-"):
            i += 1
        else:
            return a, args[i + 1:]
    return "", []


def is_search(base, args):
    """Searches that return file contents. File lists and counts stay allowed."""
    if base in ("rg", "ag", "ack", "ugrep", "ug"):
        return not lists_only(args, set("lLcq"))
    if base in ("grep", "egrep", "fgrep"):
        recursive = any(a in ("--recursive", "--dereference-recursive") or a.startswith("--directories=recurse")
                        or (a.startswith("-") and not a.startswith("--") and set(a[1:]) & set("rR")) for a in args)
        return recursive and not lists_only(args, set("lLcq"))
    if base == "git":
        sub, rest = git_sub(args)
        return sub == "grep" and not lists_only(rest, set("lLcq"))
    if base == "findstr":
        low = [a.lower() for a in args]
        return "/s" in low and "/m" not in low
    return False


def ps_search(cmd):
    """PowerShell: Select-String over a recursive listing, unless it only counts or lists paths."""
    low = cmd.lower()
    if not re.search(r"\b(select-string|sls)\b", low) or "-recurse" not in low:
        return False
    tail = low[re.search(r"\b(select-string|sls)\b", low).end():]
    return not re.search(r"measure|\bpath\b|\.path", tail)


TEST_BINS = {"pytest", "py.test", "vitest", "jest", "rspec", "mocha", "ava", "tox", "nox", "phpunit",
             "ctest", "bats", "invoke-pester", "playwright"}


def is_test(base, args):
    pos = [a for a in args if not a.startswith("-")]
    first = pos[0] if pos else ""
    if base in TEST_BINS:
        return base != "playwright" or first == "test"
    if re.fullmatch(r"python[\d.]*|py", base):
        return any(args[i] == "-m" and i + 1 < len(args) and args[i + 1] in ("pytest", "unittest", "tox", "nox")
                   for i in range(len(args)))
    if base in ("npm", "pnpm", "yarn", "bun"):
        if first == "run" and len(pos) > 1:
            first = pos[1]
        return first in ("t", "tst") or first.startswith("test")
    if base in ("cargo", "go", "swift", "dotnet", "deno", "mix", "flutter", "dart", "zig", "bazel",
                "stack", "cabal", "lein", "sbt"):
        return first == "test"
    if base in ("make", "gmake", "mvn", "mvnw", "gradle", "gradlew", "rake", "just", "task", "ninja"):
        return any(p in ("test", "tests", "check", "verify") or re.search(r"(^|:)test", p, re.I) for p in pos)
    if base == "xcodebuild":
        return "test" in pos
    return False


# ---------- git state guard for our subagents ----------

READ_ONLY_GIT = {"status", "diff", "log", "show", "blame", "annotate", "grep", "ls-files", "ls-tree", "ls-remote",
                 "rev-parse", "rev-list", "describe", "shortlog", "cat-file", "merge-base", "name-rev",
                 "for-each-ref", "show-ref", "whatchanged", "diff-tree", "diff-files", "diff-index",
                 "check-ignore", "check-attr", "count-objects", "var", "version", "help", "range-diff", "cherry"}
LISTING = {"--list", "-l", "--contains", "--no-contains", "--merged", "--no-merged", "--points-at",
           "--show-current", "-a", "-r", "--all", "--remotes", "-n"}


def git_mutates(args):
    sub, rest = git_sub(args)
    if not sub or sub in READ_ONLY_GIT:
        return False
    flags = [a for a in rest if a.startswith("-")]
    pos = [a for a in rest if not a.startswith("-")]
    listing = any(f in LISTING or f.startswith("--format") for f in flags)
    if sub in ("branch", "tag"):
        changing = any(f in ("-d", "-D", "-m", "-M", "-c", "-C", "-f", "-u", "-a" if sub == "tag" else "",
                             "--delete", "--move", "--copy", "--force", "--unset-upstream", "--edit-description")
                       or f.startswith("--set-upstream") for f in flags if f)
        return changing or (bool(pos) and not listing)
    if sub in ("stash", "notes"):
        return pos[:1] not in (["list"], ["show"])
    if sub == "worktree":
        return pos[:1] != ["list"]
    if sub == "remote":
        return bool(pos) and pos[0] not in ("show", "get-url")
    if sub == "config":
        return not (any(f.startswith(("--get", "--list", "--show")) or f == "-l" for f in flags)
                    or pos[:1] in (["get"], ["list"]))
    if sub == "reflog":
        return bool(pos) and pos[0] not in ("show", "exists")
    if sub == "submodule":
        return bool(pos) and pos[0] not in ("status", "summary")
    return True


# ---------- events ----------

def pre_tool(d):
    tool = d.get("tool_name")
    args = d.get("tool_input") or {}
    shell = tool in ("Bash", "PowerShell")
    if d.get("agent_id"):
        agent = d.get("agent_type")
        if agent in OURS and shell:
            if any(b == "git" and git_mutates(a) for b, a in commands(args.get("command", ""))):
                deny(f"Subagent '{agent}' must not change git state (checkout, commit, stash, reset, ...). "
                     "Report what should be done instead.")
        return
    if tool == "Grep":
        if args.get("output_mode") == "content":
            deny("Rule: searches that return file contents go to the 'grep' (call sites) or 'search' (mapping) "
                 "subagent. In the main session use output_mode files_with_matches or count, or Read a known file.")
        return
    if shell:
        cmd = args.get("command", "")
        found = list(commands(cmd))
        if any(is_test(b, a) for b, a in found):
            deny("Rule: test runs go to the 'tests' subagent.")
        elif any(is_search(b, a) for b, a in found) or (tool == "PowerShell" and ps_search(cmd)):
            deny("Rule: searches that return file contents go to the 'grep' or 'search' subagent. "
                 "File lists (rg -l, rg --files, find) and counts are fine here.")


def failure(d):
    if d.get("is_interrupt"):
        return
    err = str(d.get("error") or "")
    if not err.strip():
        return
    text = re.sub(r"0x[0-9a-fA-F]+|\d+", "N", err)[-800:]
    key = hashlib.sha1((str(d.get("tool_name")) + "\0" + text).encode("utf-8", "replace")).hexdigest()[:16]
    sid = re.sub(r"[^\w-]", "", str(d.get("session_id", "x")))[:64]
    state = Path(tempfile.gettempdir()) / (STATE_PREFIX + sid)
    try:
        seen = state.read_text(encoding="utf-8").split()
    except OSError:
        seen = []
    try:
        state.write_text("\n".join(seen + [key]), encoding="utf-8")
    except OSError:
        pass
    n = seen.count(key) + 1
    if n < 2:
        return
    if d.get("agent_id"):
        msg = (f"This error has now occurred {n} times. Consult the advisor if you have one; "
               "otherwise stop and report the repeated error verbatim.")
    else:
        msg = (f"This error has now occurred {n} times. Consult the advisor before another attempt. "
               "If the approach or the task definition is in question, use EnterPlanMode so Opus plans the next step.")
    out("PostToolUseFailure", additionalContext=msg)


def session_start(d):
    tmp = Path(tempfile.gettempdir())
    try:
        for f in tmp.glob(STATE_PREFIX + "*"):
            if time.time() - f.stat().st_mtime > 2 * 86400:
                f.unlink()
    except OSError:
        pass
    project = Path(d.get("cwd") or ".") / ".claude"
    home = Path(__file__).resolve().parent.parent
    try:
        if project.resolve() == home.resolve():
            return
    except OSError:
        return
    found = []
    for name in ("settings.json", "settings.local.json"):
        try:
            cfg = json.loads((project / name).read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            continue
        found += [f"{name}: {k}" for k in ("model", "advisorModel", "disableAllHooks") if k in cfg]
    found += [f"agents/{a}.md" for a in OURS if (project / "agents" / f"{a}.md").exists()]
    if found:
        print(json.dumps({"systemMessage": "This project overrides the coop-tree rule set: " + ", ".join(found)}))


def main():
    data = json.loads(sys.stdin.buffer.read().decode("utf-8"))
    handler = {"PreToolUse": pre_tool, "PostToolUseFailure": failure,
               "SessionStart": session_start}.get(data.get("hook_event_name"))
    if handler:
        handler(data)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        pass
    sys.exit(0)
