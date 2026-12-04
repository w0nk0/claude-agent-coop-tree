#!/usr/bin/env python3
"""Run the hook against sample inputs. Usage: python3 selftest.py [path/to/coop_tree.py]"""
import json
import subprocess
import sys
import uuid
from pathlib import Path

HOOK = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).parent / "hooks" / "coop_tree.py"
SID = "selftest-" + uuid.uuid4().hex[:8]


def run(event):
    p = subprocess.run([sys.executable, str(HOOK)], input=json.dumps(event).encode("utf-8"),
                       capture_output=True, timeout=30)
    return p.stdout.decode("utf-8", "replace")


def pre(tool, sub=None, **tool_input):
    e = {"hook_event_name": "PreToolUse", "session_id": SID, "tool_name": tool, "tool_input": tool_input}
    if sub:
        e.update(agent_id="a1", agent_type=sub)
    return "deny" in run(e)


CASES = [
    # (description, denied?, result)
    ("main: rg pattern", True, pre("Bash", command="rg TODO src")),
    ("main: rg -l pattern", False, pre("Bash", command="rg -l TODO src")),
    ("main: rg --files", False, pre("Bash", command="rg --files | head")),
    ("main: grep -rn", True, pre("Bash", command="grep -rn foo .")),
    ("main: grep -rc", False, pre("Bash", command="grep -rc foo .")),
    ("main: ps | grep", False, pre("Bash", command="ps aux | grep node")),
    ("main: git grep", True, pre("Bash", command="git --no-pager grep -n foo")),
    ("main: find by name", False, pre("Bash", command="find . -name '*.py'")),
    ("main: npm test after cd", True, pre("Bash", command="cd web && npm run test:unit")),
    ("main: uv run pytest", True, pre("Bash", command="FOO=1 uv run pytest -q")),
    ("main: python -m unittest", True, pre("Bash", command="python3 -m unittest discover")),
    ("main: ./gradlew test", True, pre("Bash", command="./gradlew :app:test")),
    ("main: bash -c go test", True, pre("Bash", command="bash -c 'go test ./...'")),
    ("main: npm run build", False, pre("Bash", command="npm run build")),
    ("main: git status", False, pre("Bash", command="git status")),
    ("main: Grep content", True, pre("Grep", pattern="foo", output_mode="content")),
    ("main: Grep files", False, pre("Grep", pattern="foo")),
    ("main: Glob", False, pre("Glob", pattern="**/*.ts")),
    ("main: PowerShell Select-String", True, pre("PowerShell", command="Get-ChildItem -Recurse | Select-String foo")),
    ("main: PowerShell dotnet test", True, pre("PowerShell", command="dotnet test")),
    ("sub search: rg", False, pre("Bash", "search", command="rg -n foo")),
    ("sub tests: pytest", False, pre("Bash", "tests", command="pytest -x")),
    ("sub tests: git diff", False, pre("Bash", "tests", command="git diff --staged")),
    ("sub tests: git branch -a", False, pre("Bash", "tests", command="git branch -a")),
    ("sub tests: git stash list", False, pre("Bash", "tests", command="git stash list")),
    ("sub tests: git checkout", True, pre("Bash", "tests", command="git checkout main")),
    ("sub tests: git stash", True, pre("Bash", "tests", command="git stash")),
    ("sub grep: git -C x reset", True, pre("Bash", "grep", command="cd x; git -C . reset --hard")),
    ("sub tests: git commit in sh -c", True, pre("Bash", "tests", command="sh -c \"git commit -am x\"")),
    ("sub other agent: git commit", False, pre("Bash", "general-purpose", command="git commit -am x")),
]


def main():
    failed = [d for d, want, got in CASES if want != got]
    fail = {"hook_event_name": "PostToolUseFailure", "session_id": SID, "tool_name": "Bash",
            "error": "Error: boom at line 42"}
    first, second = run(fail), run(dict(fail, error="Error: boom at line 43"))
    if "advisor" in first or "advisor" not in second:
        failed.append("repeated-error reminder")
    if run({"hook_event_name": "SessionStart", "session_id": SID, "cwd": "."}).strip().startswith("Traceback"):
        failed.append("session start")
    for d in failed:
        print("SELFTEST FAIL:", d)
    print(f"selftest: {len(CASES) + 2 - len(failed)}/{len(CASES) + 2} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
