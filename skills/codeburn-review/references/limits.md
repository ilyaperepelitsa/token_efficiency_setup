# Adapter limits

The report uses native local transcripts because the supported CodeBurn CLI has
date-only filters. It is not an account ledger and makes no quota/cost conversion.
Claude includes the named session and its workers; Codex includes one rollout only.
Codex legacy fallback is labelled and less reliable across forks/counter resets.
Incomplete records mark the report incomplete. Output already includes reasoning.

Hook data is capped at 1,000 characters including instructions; CLI output at 840.
The default is a dense rounded table; exact counters and names stay in local JSON.
Do not read exact JSON routinely. Written reviews are limited to three short lines,
with expansion only for a concrete anomaly. The cap does not constrain a model's
internal reasoning or guarantee that the model follows the guidance.

Reminders skip worker metadata, use a nonblocking lock and claim each 900-second
interval before scanning. A failure becomes one bounded advisory per interval,
never a permission decision, Stop continuation or retry loop. Idle clients receive
no reminders; a long-running tool defers delivery to completion. Registration is
not evidence of actual delivery: inspect the local state/report and client output.

Run the repository tests, including duplicate records, synthetic notices, adjacent
windows, main-only throttling, metadata rows and output-size regressions. Fixtures
are synthetic. No production session logs or measurements are distributed.

## Native session checks and optional collection

`check` runs the CodeBurn session query for the current day and selects a row by
provider and session UUID. It stores counters only. Claude and Codex get adjacent
15-minute windows from the local transcript adapter. A missing native row is
reported separately from transcript completeness. Antigravity needs two native
snapshots with nondecreasing counters on the same local day, at most 17 minutes
apart. A first sample or discontinuity establishes a baseline. Task-log file size
is a separate diagnostic and says nothing about billed tokens.

The opt-in Linux timer checks for recent main-session activity every minute.
The collector batches eligible sessions by provider, samples once per 15 minutes
and retries missing native data after three minutes of continued activity.
It reads an existing agent-watchdog database in report mode for Claude and Codex.
Antigravity's PreInvocation bridge records UUID and activity times. Workers and
idle sessions do not receive automatic reviews. The collector does not start a
model, install a watchdog or create CPU policy.

Inbox, delivered receipts and decisions live in the local state directory under
`codeburn-review`. Consumption claims one report by rename. A decision is tied to
the exact delivered timestamp. The next comparable review carries it forward.
Delivery and a recorded decision cannot establish the effect of a change.
The compact table and 1,000-character hook limits above apply to `report` and
the passive reminder. `check` returns a session summary or exact local JSON.
