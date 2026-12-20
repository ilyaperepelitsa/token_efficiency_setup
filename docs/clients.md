# Client integration and removal

## Shared instructions

Merge [AGENTS.snippet.md](../examples/AGENTS.snippet.md) into your canonical global
instructions. Do not replace existing AGENTS.md or CLAUDE.md. Codex commonly reads
`~/.codex/AGENTS.md`; Claude can import that one file from `~/.claude/CLAUDE.md`:

```text
@~/.codex/AGENTS.md
```

Confirm imports against your installed client. Cursor requires its supported rules
or an explicit session-start import; installation of a skill alone does not load
AGENTS.md. This installer does not add a Cursor instruction hook or claim that a
specific Cursor release reads another client's global instruction file.

Antigravity reads a global `~/.gemini/AGENTS.md` (and `~/.gemini/GEMINI.md`) with no
frontmatter. Each rule file is cut at 24,000 bytes
([rules](https://antigravity.google/docs/rules)), so a larger canonical file is better
delivered as several `~/.gemini/config/rules/*.md` parts, each starting with
`trigger: always_on` frontmatter (rules without a valid trigger are silently dropped).

## Skill installation

`scripts/install.py` links a shared installed copy into selected client roots:

| Client | Skill root |
| --- | --- |
| Claude | `~/.claude/skills/` |
| Codex | `~/.agents/skills/` |
| Cursor | `~/.cursor/skills/` |
| Antigravity | `~/.gemini/config/skills/` (a marked copy, not a link) |

Some Codex versions also discover `~/.codex/skills/`; avoid duplicate installations
of the same skill. Use the real client skill list to verify discovery. Python and
POSIX filesystem support are required; Windows/WSL behavior is not validated here.
Antigravity's [skill docs](https://antigravity.google/docs/skills) do not cover
symlinked skill folders, so the installer copies the skill there and removes only a
copy that carries its marker file. Re-run the install after updating this repository.

The launcher is installed at `~/.local/bin/codeburn-review`. Put that directory on
PATH or invoke it by absolute path. External MCP tools are configured separately.

## Claude's optional reminder

```sh
python3 scripts/install.py --clients claude --claude-hook
```

This adds one **PostToolUse** command to user settings. It preserves other keys
and backs up the JSON file before changing it. Re-running is idempotent. The hook
returns only `additionalContext`; it never returns a permission or Stop decision.
It skips workers using their agent metadata and starts its first 15-minute clock
on a main-session tool event. Long calls defer the reminder until completion.

The report is a local summary, not a scheduler that guarantees the model's behavior.
The main agent still has to apply the skill and verify the chosen correction. A
running process, installed file or forwarded instruction is not proof of use.

Disable reminders without changing other hooks:

```sh
mkdir -p ~/.config/codeburn-review
touch ~/.config/codeburn-review/disabled
```

Remove the marker to enable them again. No background service needs stopping.

## Codex and Cursor reminders

The report CLI and skill work independently of hooks. Codex hook support varies
by version and host. On versions supporting command PostToolUse hooks with the
Claude-compatible input/output envelope, the following is an **optional template**:

```toml
[[hooks.PostToolUse]]
matcher = ".*"
[[hooks.PostToolUse.hooks]]
type = "command"
command = "python3 /absolute/path/to/installed/skills/codeburn-review/scripts/review.py hook --provider codex"
timeout = 15
```

Inspect your installed schema before adding it. The adapter needs the actual
`transcript_path` to the native rollout; a missing path yields a bounded diagnostic
instead of inventing a total. Verify an actual delivery after normal reload/resume.
The installer does not alter Codex hooks. No Cursor reminder is supplied; its hooks
use a different protocol. Use the skill at native checkpoints in unsupported hosts.

## Optional periodic CodeBurn collection on Linux

The normal `check`, `action`, `report` and passive `hook` modes work without a
timer. Use one reminder path per client. The collector needs the CodeBurn CLI
on its service PATH and a source of main-session activity. For Codex and Claude
it can read an existing agent-watchdog database in report mode. A compatible
watchdog can call `periodic.consume` at a main-session boundary. Without that
integration, use `codeburn-review check` directly. The toolkit does not install a
watchdog or modify its database.

For Antigravity, merge this group into `~/.gemini/config/hooks.json`. Replace
the example path with the expanded absolute path to the installed script.

```json
{
  "codeburn-review": {
    "PreInvocation": [{
      "type": "command",
      "command": "python3 -B /absolute/path/to/skills/codeburn-review/scripts/agy_review.py",
      "timeout": 2
    }]
  }
}
```

The hook records main-conversation activity and delivers a due review once.
Native usage also requires a working CodeBurn provider. An initial snapshot has
no comparable interval. To opt in after installing the skill, check for existing
units with the same names and preserve any independently managed setup.

```sh
skill="$HOME/.local/share/token-efficiency-setup/skills/codeburn-review"
systemctl --user link "$skill/systemd/codeburn-review.service" "$skill/systemd/codeburn-review.timer"
systemctl --user daemon-reload
systemctl --user enable --now codeburn-review.timer
systemctl --user list-timers --all codeburn-review.timer
```

Verify an actual main-session receipt under
`${XDG_STATE_HOME:-$HOME/.local/state}/codeburn-review/` and an action on its
timestamp. A timer firing alone proves no delivery. The disabled marker above
also suppresses automatic collection. To remove this opt-in, disable the timer
with `systemctl --user disable --now codeburn-review.timer`, remove only this
installation's unit links and hook group, then run `systemctl --user daemon-reload`.

## Remove installed pieces

```sh
python3 scripts/install.py --clients claude codex cursor antigravity --remove
```

This removes managed links, the marked Antigravity copy, the last launcher and this
installation's optional Claude hook. It leaves the shared payload, cached reports
and backups for inspection. Delete those explicitly after reviewing them if desired.
Remove only this toolkit's instruction/MCP entries manually; preserve other config.
