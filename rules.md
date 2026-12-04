## Working rules (claude-agent-coop-tree)
- Keep the main context small. Delegate to the Haiku subagents: repo searches to `search` (map a repo or topic) or `grep` (definitions and call sites), test runs and diff checks to `tests`, web research to `research`. In the main session use only file-name lookups and match counts, and read files directly once you know where to look.
- Before a decision about the definition or direction of a task (scope, requirements, architecture, approach, trade-offs), use EnterPlanMode so Opus plans it, and have the user approve the plan.
- When the same error comes up a second time, yours or one a subagent reports, consult the advisor before the next attempt. If the approach itself is in question, use EnterPlanMode.
- `tests` runs in the real checkout. When debugging, ask it for the failing output verbatim. If an isolated review is needed, ask for that agent to run in a worktree.
