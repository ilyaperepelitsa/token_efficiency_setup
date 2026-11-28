---
name: cpu-utilization
description: Arrange required builds, tests and experiments into native scheduler jobs. Use when planning or resuming a batch, preparing independent prerequisites, or changing task dependencies. Resource admission belongs to the installed scheduler and launchers.
---

# Workload scheduling

Identify the next acceptance gate and the task dependencies that control it. Choose the smallest sufficient production-backed build or test workload. Prepare independent fixtures and validators while prerequisites run.

For a project with workload-flux, discover its approved profile once and submit ready jobs with their real core count, runtime, priority and dependencies. Reuse the profile until its contract changes. Set build parallelism to the requested cores. Request an approved fixed lane when qualification requires exact topology.

Submit independent ready jobs while capacity is busy. Flux handles placement, priority, backfill and completion events. The installed admission path handles CPU authority, RAM and swap limits, writer locks and resource retries. Native status explains a wait. Use wait or wait_many for terminal results and continue useful independent work.

Preserve seals, writer ownership, original inputs and acceptance checks. Distinct tests may overlap when their data and outputs are independent. A successor starts when its actual prerequisite passes. Failed payloads require their first diagnostic and a material repair before another expensive verifier.

Resource ownership and profile changes belong to the scheduler infrastructure task. Inspect host reservations and original admission contracts at that boundary. Ordinary job submission uses the approved native path. Include a resource issue in a project update when it requires operator action.

Verify executed checks, output content, exit status and elapsed time from the job receipts. Record a changed resource contract with its proof in the owning project. Keep launch ownership continuous while a native waiter handles an unavailable resource.
