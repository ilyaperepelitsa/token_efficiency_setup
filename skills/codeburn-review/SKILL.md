---
name: codeburn-review
description: Review CodeBurn every 15 minutes during active main-session work. Compare usage with accepted work, apply a warranted correction and verify it at the next review.
---

# CodeBurn review

Use the latest delivered review at an active work boundary. Skip workers and idle
sessions. A review is advisory. Preserve native permissions, ongoing jobs,
project ownership and acceptance checks. Never wake a model for a review.

## Read one report

When no current review arrived, run the matching command. Codex can infer an
active thread from `CODEX_THREAD_ID`. For Antigravity use the conversation UUID.

```sh
codeburn-review check --provider codex
codeburn-review check --provider claude --session CURRENT_SESSION_UUID
codeburn-review check --provider antigravity --session CONVERSATION_UUID
```

Use `--transcript /absolute/current/rollout.jsonl` when a Codex session path is
ambiguous. Reuse fresh receipts instead of scanning twice. For historical
transcript windows use `codeburn-review report --provider codex --transcript
ROLL_OUT_PATH --until ISO_TIMESTAMP`. The optional passive reminder supplies a
compact transcript report on its own. Consult exact local JSON only to resolve a
specific anomaly.

## Act and verify

1. Check whether the prior adjustment took effect. Use comparable work receipts
   from the same project and interval. Lower activity alone cannot establish a gain.
2. Compare uncached input, cache writes, cache reads, output and calls separately.
   Keep daily native counters separate from transcript windows. Treat missing
   counters or acceptance evidence as unmeasured. Recorded tokens do not measure
   subscription quotas. API prices are estimates.
3. Make a bounded, evidence-based adjustment if warranted. Batch independent
   lookups, narrow repeated reads or wait on completion events. At a safe handoff,
   shorten oversized context while retaining outstanding acceptance checks.
4. For a delivered collector or `check` receipt, record the action in the next
   normal tool batch. Use `batch`, `trim-context`, `event-wait`, `narrow-read`,
   `other` or `keep`. Verify its effect at the next comparable review.

```sh
codeburn-review action batch --provider codex --session CURRENT_SESSION_UUID
```

A passive transcript-only reminder has no collector receipt. Carry its action in
the existing checkpoint. Keep routine reviews to three short lines covering
result, action and evidence. See [runtime and limits](references/limits.md).
