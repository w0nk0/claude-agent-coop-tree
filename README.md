# claude-agent-coop-tree

A user-level Claude Code rule set: Sonnet does the work, Opus plans and advises, and Haiku subagents keep the main context small.

| Part | What it does |
|---|---|
| `model: opusplan` | Opus in plan mode, Sonnet for execution |
| `advisorModel: opus` | Sonnet consults Opus at decision points and on repeated errors |
| Subagents (Haiku) | `search` maps a repo/topic, `grep` finds call sites, `research` does web/curl research, `tests` runs tests and checks the diff |
| `CLAUDE.md` rules | delegation; plan mode for decisions about definition or direction; advisor on a repeated error |
| Hook | Main session: blocks test runs and searches that return file contents (file lists and counts stay allowed). Subagents: blocks git commands that change state. Repeated identical error: reminds Claude to consult the advisor. Session start: warns when a project overrides the rule set |

## Install / update on each computer

```bash
cd "$YOUR_CODE_PATH"          # the folder that holds your projects
git clone https://github.com/w0nk0/claude-agent-coop-tree.git
cd claude-agent-coop-tree
python3 install.py --scan ..  # Windows: py install.py --scan ..
```

`--scan ..` lists projects next to this repo whose own `.claude` settings override the rule set. It is optional, can point at any folder, and skips your home folder and drive roots.

Update later with `git pull && python3 install.py`. Restart Claude Code afterwards.

Needs Python 3.7+ and Claude Code 2.1.293+. The installer backs up every file it changes, runs a self-test of the hook, and warns about environment variables or settings that would undo the setup. Remove everything except the model settings with `python3 install.py --uninstall`.

## Limits

- Projects can override user settings (their own `model`, `advisorModel`, `disableAllHooks`, or agents with the same names). `--scan` lists them; the hook warns at session start.
- Claude decides when to call the advisor and when to enter plan mode; the rules make it likely, not certain. Press Shift+Tab to enter plan mode yourself.
- The hook matches common commands; it is a guard rail, not a security boundary.
- Built-in agents (Explore, Plan, general-purpose) still run on the main model.
- Subagents inherit the Opus advisor, which adds Opus usage.
- The advisor needs the Anthropic API or a supported Claude platform, not Bedrock, Vertex or Foundry.

## License

MIT, see [LICENSE](LICENSE). Use at your own risk: the installer edits your `~/.claude` (with backups).
