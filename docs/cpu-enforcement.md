# Optional CPU enforcement

**Resource admission is enforced; improved throughput is not established.**
This is separate from the advisory usage-review skill. It is for Linux hosts with
a working systemd user manager, cgroup v2, `busctl`, `flock` and Python 3.10+.
Installing Codex's configuration requires Python 3.11+ for TOML validation.
It is not a macOS/Windows CPU scheduler or a general agent coordinator.

## Install explicitly

For planning, copy the [cpu-utilization skill](../skills/cpu-utilization/SKILL.md)
and its containing directory into your client's skills directory. Include the
planning rule from `examples/CPU-AGENTS.snippet.md` in the lead's instructions.

1. Make a private copy of [CPU.md](../examples/CPU.md) and
   [the configuration example](../examples/cpu-config.json). Every value is
   synthetic: replace the total, system reserve, budget, exact CPU IDs, worktree
   paths and unique service prefixes for your machine. Do not commit the private
   configuration. Register every table project; do not use broad system prefixes.
2. Preview, then apply:

   ```sh
   python3 scripts/install_cpu.py --config /path/to/private-config.json --clients claude codex
   python3 scripts/install_cpu.py --config /path/to/private-config.json --clients claude codex --apply
   ```

   Preview writes nothing. Apply copies the generic Python payload, installs a
   bounded guardian user service and service-prefix drop-ins, starts the guardian,
   then adds shell/review hooks. It backs up changed files, preserves unrelated
   settings and never rewrites CPU.md or global instructions. Existing Bash input
   hooks, unmanaged installations, overlapping prefixes and mixed Codex hook
   formats cause a refusal; integrate those explicitly instead of replacing them.
3. Review/trust the exact handlers using Codex's native `/hooks` UI. No trust or
   sandbox bypass is supplied. Reload/resume clients as needed and verify a real
   guarded command; installed files and an active daemon are insufficient evidence.
   Claude and Codex hooks were exercised on a local deployment; every supported
   version/host combination has not been tested. Cursor's shell path is not covered.
4. Merge the separate [CPU instruction snippet](../examples/CPU-AGENTS.snippet.md)
   into your canonical shared instructions. It is not activated by installing the
   Serena/CodeBurn review skill.

The guardian is enabled on `default.target`: it starts with the user systemd manager.
For service availability before login, inspect `loginctl show-user "$USER" -p Linger`.
If needed, an operator can explicitly enable lingering with `loginctl enable-linger`.
The installer does not silently change login policy or host-wide system services.

## What is mechanical

- A project shell wrapper waits before executing code. The guardian matches its
  actual PID/start identity and current reservation, then places that same process
  in a kernel CPU scope. Its native filesystem/network/seccomp sandbox stays in
  force; the guardian never executes submitted source or shell code.
- Service-prefix ExecCondition gates revalidate every start/restart and apply
  AllowedCPUs. Inactive owners, stale requests and undrained conflicting holders
  block new work. Existing healthy project jobs are not restarted or repinned.
- Flag/loan changes use a file lock. Inactive, release and borrowing an inactive
  pool check actual services, waiting processes, queued starts and populated scopes.
  A dead wrapper alone is not proof that its descendants drained. After recall,
  borrowers cannot launch successors on that loan and owners wait for safe release.
- Fixed CPU bookkeeping operations are validated by the trusted hook outside a
  restricted shell and returned as inert output. This grants no general filesystem
  writes, project-code execution, unit-stop permissions or model/routing overrides.
- The guardian takes deterministic minute samples without model calls. Main agents
  get a compact reminder every 15 active minutes at tool/Stop boundaries and must
  acknowledge a current lane constraint/action with nonempty fresh evidence:

  ```text
  cpu-enforce review --project NAME --constraint CODE --next ACTION --evidence /path/to/current-lane-brief
  ```

Workers do not run separate reviews. Idle sessions are not woken. Long tool calls
defer model feedback. `cpu-enforce audit` is compact; `audit --json` exposes exact
owned-service/scope accounting. Short/exited jobs can be missing; CPU time is not
accepted work, and allocated CPUs are not the same as measured busy CPUs.

The allocation field reports the measured duration, the full reserved capacity
in CPU-seconds, a lower bound on CPU-seconds in admitted services and a lower
bound on kernel idle time on those exact CPUs. The optional per-project
`utilization_target` is a fraction above zero through one and defaults to one.
An allocation is **met** when owned time proves the target, **missed** when
observed idle time makes the target impossible, and **unproven** between
those bounds. Each result labels partial windows until it covers at least
15 continuous active minutes. A restart of the host, reservation change or
measurement gap starts a new window. Reviews retain their measured outcome.
Leads can receive an early shortfall notice after a minute, rate-limited to
once per 15 minutes in addition to existing completion events.
While the lead has a review open, further releases within 15 minutes of a
detailed notice identify the unit or added CPUs and prompt the next launch.
The Stop check still verifies the most recent release.

The lower bound uses matching service admissions, invocation counters and
available terminal journal records. Foreground commands, collected units with
missing journal or admission evidence, and units running before enrollment
may contribute uncredited work. Reads of kernel idle counters provide the
independent upper bound even then. Check workload receipts for useful progress.
The JSON report identifies the eight largest observed service contributions by
unit and invocation so the lead can find the corresponding workload receipts.
The local `allocation-proof.json` keeps up to eight disjoint closed periods per
project, including partial periods ended by a reservation change. Releasing a
reservation preserves the preceding measured result.

Projects can opt into per-lane review validation by adding `refill_review`
to their project entry in the CPU enforcement JSON config. Set `brief` to the
absolute path of the existing lead lane brief and `lanes` to the list of lane
names the lead must account for. Replace the current block at each review:

````markdown
```cpu-refill-review
{
  "build": {"state": "started", "unit": "example-build.service", "invocation": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"},
  "timing": {"state": "blocked", "dependency": "required quiet sibling is busy", "owner": "timing lead", "next": "run the original probe when the sibling drains", "evidence": "current timing preflight"}
}
```
````

Use `running` for an already-started service that is still active. The hook
matches both states against the recorded admission, systemd invocation, payload
start timestamp and current CPU reservation. `started` requires a start after the
review opened. Enable this policy at a drained boundary so the next service
admissions are recorded. Ready lanes must start work or document a specific
constraint. The hook verifies lane coverage and service evidence. The lead
checks the cited blocker against the plan, live work and resource limits.
The latest review receipt keeps the validated launch records and the submitted
blocker dispositions together, so later brief edits do not change its evidence.
For a collected service, the hook can use systemd's journal start announcement
for the exact invocation. Its timestamp can lag the payload start, so keep it
distinct from the main-process timestamp in latency measurements.

On Linux systems with `python3-dbus` and `python3-gi` installed for the guardian's
Python, the guardian subscribes to systemd user-unit state changes. A registered
service reaching a terminal state after its payload starts opens a refill review
at the lead's next tool or Stop boundary, ahead of the periodic review. Adding
usable CPUs to an active reservation also wakes the review. Existing project
completion watchers can still track project-specific receipts. When the lead is
waiting for any eligible lane, use `cpu-enforce wait-refill --project NAME` as
the lead's pending tool call. It returns one small JSON object on a new capacity
event or after 15 minutes. Run the review and rearm the wait while lanes are
active. A capacity event reports that a slot may have freed up. Check queued
starts, restarts, quiet siblings and memory before choosing the next job.
For an incremental rollout, `"refill_events": true` enables the notifications
while the lead identifies the existing brief and lane roster for `refill_review`.
Set the project's `review_owner` to the execution lead's session ID to scope
reminders, Stop enforcement and hook-mediated submissions to that lead. Update
the ID on handoff. Other sessions still use the normal CPU admission rules.

Use the installed `cpu-reservations.py` with `--file /path/to/CPU.md status`, or
`--project NAME active|inactive|borrow|release`. Loans need `--cpus N,M` and releases
need `--drained`, which is verified rather than blindly trusted. Keep work/resource
details in existing lane briefs. CPU.md grows only for actual current project rows.

## Quieter terminal

The installer adds `cpu-run`, which keeps the actual command visible after a short
admission reference. Successful admission prints no resource banner. The reference
identifies admission metadata. Commands and failures remain available in the
client transcript.

For Codex versions supporting collapsed activity, merge these keys into the
existing `[tui]` table in `~/.codex/config.toml` and relaunch or resume the client.
The full-screen transcript folds tool activity, with details available to expand.
This changes the display of all tool activity and replaces normal inline scrollback.
[Codex configuration reference](https://learn.chatgpt.com/docs/config-file/config-reference).

```toml
[tui]
alternate_screen = "auto"
fullscreen_transcript = true
collapse_turn_details = true
```

To show resource status without model calls, add the following to `~/.tmux.conf`.
If you already customize `status-right`, merge the `#(...)` segment into it.
Reload with `tmux source-file ~/.tmux.conf`.

```tmux
set -g status-right '#(python3 "$HOME/.local/share/token-efficiency-setup/cpu/cpu_status.py" --cwd #{q:pane_current_path}) %H:%M'
set -g status-right-length 100
```

Example: `CPU guard:on | scopes:ok | ~2.0/4 cores`. The indicator follows the
selected pane's registered worktree. `guard:on` means the guardian service is
active. `scopes:ok` means the CPU masks in the latest tracked sample fit the
current reservation. The number is approximate owned CPU time per wall second
over at least a minute. Missing, stale or partial measurements are labeled.
This is a read-only display of existing measurements, with the same accounting
limits as the audit.

## Verification and honest evidence

```sh
python3 -m unittest discover -s tests -v
python3 scripts/check_cpu_native.py         # preview only
python3 scripts/check_cpu_native.py --run   # explicit isolated, tiny Linux probes
```

The native check starts/removes only its own UUID-named guardian and uses a separate
temporary CPU table. It checks exact CPU boundaries, denied affinity expansion,
reservation changes, inactive admission and shell/exit semantics, without model
calls or editing real project/client state. CI runs synthetic policy/installer
tests; it does not claim that hosted runners have a working systemd user manager.

A local deployment additionally passed eleven real service/loan scenarios and
nine native sandbox scenarios, plus an actual Codex shell dispatch. These local
checks included recall, stale inactive flags, waiting jobs and preserved filesystem
restrictions. Raw host configuration, private integration logs and session records
are not published; the public native check covers a smaller reproducible subset.

**Negative operational evidence:** idle reserved capacity persisted. Missing
completion notifications delayed worker handoffs, and a serial candidate build
left downstream lanes waiting. Reviews recorded these constraints and next actions;
that does not prove they were resolved or that accepted throughput improved.
There is no matched before/after accepted-work or token-savings result for this
component. Native client completion delivery and dependency planning remain real
limits. More polling or an artificial CPU load would not establish progress.

This is a guard for registered cooperating clients, not a security boundary against
the same Unix user deliberately disabling it. Unregistered execution paths are not
automatically covered. It cannot force useful work, parallelize a true dependency,
prove scientific acceptance or promise that every instruction will always be obeyed.

## Removal and recovery

If the systemd user manager stalls during active-service inventory, the
enforcer retries that read once within the existing ten-second query budget.
If neither attempt returns, admission remains blocked until it can verify
the live reservations. Systemd mutations are issued once.

Drain owned work and inspect requests first. Remove all installed CPU clients
together so one client is not left pointing to a stopped guardian:

```sh
python3 scripts/install_cpu.py --config /path/to/private-config.json --clients claude codex --remove
python3 scripts/install_cpu.py --config /path/to/private-config.json --clients claude codex --remove --apply
```

Removal affects only this installation's controller, hooks, launcher and marked
drop-ins. Remove the optional tmux segment separately if you added it.
Payload/configuration/backups remain for inspection; project jobs and
their original resource properties are retained. Existing foreign installations
are not migrated or overwritten automatically. For failures, inspect the exact
guard diagnostic and `journalctl --user -u cpu-reservation-guardian.service` before
retrying; do not duplicate a live workload or weaken its native permissions.

Native mechanism references: [systemd resource controls](https://www.freedesktop.org/software/systemd/man/latest/systemd.resource-control.html),
[systemd execution conditions](https://www.freedesktop.org/software/systemd/man/latest/systemd.service.html),
[Claude hook protocol](https://code.claude.com/docs/en/hooks),
[Codex hook protocol and trust](https://learn.chatgpt.com/docs/hooks).
