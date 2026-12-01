# Factory 10 architecture decisions

## Preserve validated exports through failed-job cleanup and revisions

**Problem.** A blocked upload could become eligible for recursive workspace cleanup after retention expired. A replacement render also reused the previous export's filename and could remove the file before validating its replacement.

**Decision.** Retain failed workspaces that reference an export or contain a non-preview render with a validation report. Serialize cleanup eligibility and removal with job retries. Use a distinct output generation for each accepted replacement or replay, preserve the selected media and caption files of the prior generation, and keep prior downloads available during recovery. Existing output names continue to resolve. Reuse a prior checkpoint when its inputs and validation still match.

**Trade-off.** Workspaces containing deliverables can outlive the failed-job retention period. Replays may need extra disk space for copied artifacts. Their files require an explicit retention decision after recovery.

**Verification.** `test_cleanup.py`, `test_recovery.py` and `test_workflows.py` cover expiry, lease-aware recovery, interrupted replacement, previous export download, caption reuse and approved replay.

## Derive incomplete visual review from candidate evidence

**Problem.** A job could finish with heuristic gameplay candidates after failed or partial visual inference. Its existing analysis label did not show that difference in Jobs or Editor.

**Decision.** Derive the incomplete-review outcome from the request and stored candidate evidence. Keep the job's render status and review requirements intact. A separate database migration would duplicate facts already present in existing jobs.

**Trade-off.** The derived outcome describes missing confirmation. Runtime diagnostics still hold the specific reason for each failed or skipped review.

**Verification.** The Factory 10 regression suite checks a stored gameplay job with both confirmed and unconfirmed evidence. The dashboard build validates the Jobs and Editor notices.

## Resume Drive delivery from the validated local package

**Problem.** Retrying an interrupted delivery could go through source retrieval and inference again. Another worker could lease the job even though the original files were in a worker-specific scratch mount.

**Decision.** Persist the validated package and its file checksums before upload. Retry on the original worker, verify every local asset first and reconcile Drive with stable keys. Keep the local artifacts through delivery errors. Register the remote package after verification.

**Trade-off.** A retry waits for the worker that holds its package. Moving a package safely across workers requires a separate transfer and verification mechanism.

**Verification.** `test_delivery.py` renders a real local MP4, injects a lost response after an upload and retries while prohibiting retrieval, ASR and rendering. The provider in that test is controlled.

## Apply server-side Brand Kit revisions to job snapshots

**Problem.** A channel's styling was stored per browser, so another browser or worker could not reproduce the same settings.

**Decision.** Store append-only revisions in SQLite per channel and output mode. Check the expected revision before writing. Resolve selected defaults when the controller accepts the job, keep explicitly supplied overrides and record the selected revision in the job and timeline. The browser can import its earlier style if the channel and output mode have no server revision.

**Trade-off.** The preset contains fields already supported by rendering. Channel authorization and publication preferences keep their existing configuration and approval flows.

**Verification.** `test_brand_kits.py` covers cross-session reads, no stale overwrite, independent output modes, pinned revisions and per-job overrides.

## Finish locally from a failed Drive delivery

**Problem.** A job with a completed, downloadable export could remain blocked when the operator could not restore Drive connectivity.

**Decision.** Expose local completion after the controller verifies every file in the saved package. Recheck the job before committing the transition to keep it safe if someone queued a retry. Keep the existing media and editable source and turn off automatic publication for this job.

**Trade-off.** The recovery action requires the package to be readable by the controller. A remote worker holding the only copy can still resume its original delivery or transfer the verified workspace before local completion.

**Verification.** The delivery regression renders a local MP4 before an injected provider failure. It checks local recovery, corruption and concurrent retry. A clean Chrome run clicked the action and played the same MP4 with an unchanged checksum.

## Retry gameplay evidence independently of the export

**Problem.** A failed vision request left an operator with an intact video and no targeted recovery for its unresolved selections.

**Decision.** Lease a visual-only task that keeps the job in its existing editorial or ready state. Run a fresh bounded review for unresolved selected intervals. Store evidence against the exact interval and block draft timeline writes until the check finishes or is cancelled. Existing exports and approved timelines retain their original decisions.

**Trade-off.** The check requires retrievable source frames. It can confirm context for the existing selection, while changing selection or rerendering remains an explicit editorial operation.

**Verification.** The regression uses actual FFmpeg frames and controlled model responses. It covers cancellation, lease loss, incomplete review and protection of the prior output and approval.
