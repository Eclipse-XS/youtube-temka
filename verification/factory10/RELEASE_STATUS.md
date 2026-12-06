# Factory 10 release status

**FACTORY_10_RELEASE_CANDIDATE_BLOCKED**

## Final production validation & blocker resolution (December 6, 2026)

- **Resolved production blockers from `8084fca`:**
  1. **Strict Container TLS Recovery (Zero Bypass):** Added `factory/tls.py`, `deploy/factory.Dockerfile` CA import + `certifi` sync, and `scripts/start-factory.ps1` host CA sync (`secrets/certs/host-extra-ca.pem`, gitignored). Verified strict TLS on clean from-scratch GPU Docker build (`exit 0`), `yt-dlp`, `httpx`, `requests`, and `oauth2.googleapis.com`.
  2. **Patched 4 GiB Ollama Cold-Reload Stability (`factory10-ollama:0.40.16-refresh15`):** Passed **3/3 independent cold-reload + different-input warm CUDA cycles** (`probe.py --cycles 3`, exit `0`; `34.6s`/`30.9s`/`21.8s` cold, `10.1s`/`11.9s` warm, `26/29` GPU layers, `CLIP using CUDA0 backend`, `1.74 GiB` VRAM, zero watchdog warnings) and live Factory worker execution.
  3. **Live Google OAuth Diagnosis:** After strict TLS recovery, Google confirmed existing Testing-mode refresh tokens are genuinely expired/revoked (`invalid_grant`) for Drive, `TheViceScope`, and `Leonida Mayhem`; both channel identities and policies (`public_allowed=true, automatic=false`) are preserved intact, and `/api/preflight` + Publish UI now surface exact `invalid_grant` diagnostics.
  4. **Content Profile Consumption & Real Media Defect Fixes:** Wired `ranking_weights`, `detection_signals`, `context`, `audio_signal_fraction`, and speech weights into ranking/discovery; fixed invisible `logo_animation='fade'` PNG overlays (`-loop 1`); calibrated `VISION_COLD_RESERVE_MIB=2200` + `repeat_penalty=1.15` + `_normalize_live_review_json()`; fixed OpenCV non-ASCII Windows path crash (`load_face_cascade()`); prioritized `avc1+m4a` + FFmpeg reconnect flags for remote range downloads.
  5. **Real Production Workflows, Media Inspection & Authenticated UI E2E:** Verified live remote YouTube coalesced retrieval (`75%` fewer transfers), live Vision Shorts (`gaming_comedy`, `semantic_score=80.0`, fade-in logo), live remote 4-part Story, real **8.6-minute (516 s, 43 scenes) 3-source Balanced Longs with live Vision** (`0.0% / -6.7% / -6.7%` deviation, `21.3 ms` A/V skew, `-14.36 LUFS`), real partial-failure targeted recovery (`0` repeated downloads/renders), authenticated Chrome E2E across Create/Jobs/Editor/Publish (`0` errors), and a **single fresh complete 291/291 passing regression pass**.
- **Scorecards:** [Product Maturity Scorecard](PRODUCT_MATURITY_SCORECARD.md) advanced honestly to **`58/100`** (Domains A, B, C, D, I at 100%, E at 60%, J at 62.5%, H at 50%, L at 66.7%). Release remains `FACTORY_10_RELEASE_CANDIDATE_BLOCKED` solely on genuine external/operator gates: `F10-006` (held-out annotated GTA corpus & independent human review), `F10-008` (operator OAuth renewal for Drive & YouTube + private upload verification), `F10-009` (10-job production pilot with renewed Drive), `F10-010` (3x `start-factory.ps1 -Rebuild` + live rollback replay), and `E3` (matched Workload S/L/E speed budgets with `h264_nvenc`).

## Canonical Factory 10 completion & 4 GiB target verification (December 5, 2026)

- **Canonical Git integration:** Fast-forwarded `codex/factory-10-rtx3050` from `f2b72ee` through collaborator PR #4 head `fdd33ab6ef76efac8fa9d6b158e32faae02001f8`, reconciled legitimate local OAuth & media-diagnostics commits (`aa621a5`, `b4fe6a8`, `8960f93`), and preserved a recoverable pre-integration checkpoint at `backup/pre-factory10-canonical-20261205`.
- **Completed engineering & product architecture:**
  - Task-level per-clip failure isolation, targeted single-clip retry (`POST /api/jobs/{jid}/clips/{index}/retry`), non-regressing counters, aggregate batch stage progress (`Progress.begin_batch`/`update_batch`/`finish_batch`), structured diagnostics (`GET /api/jobs/{jid}/diagnostics`), and transient retryable clip auto-requeue (`factory/pipeline.py`, `factory/progress.py`, `factory/store.py`, `factory/diagnostics.py`).
  - Nine versioned server-side Content Profiles (`/api/content-profiles`) and evidence-driven Automatic Edit Director (`factory/content_profiles.py`, `factory/edit_director.py`).
  - Cost-based retrieval planner (`factory/retrieval_planner.py`), 120-scene Longs planning with five source-balance modes (`factory/compilation.py`), pure FFmpeg+numpy action-aware framing (`factory/framing.py`), multimodal `audio_reaction` signal discovery (`factory/signals.py`), Brand Kit logo overlay rendering (`factory/brand_kits.py`, `factory/media.py`), and Drive-independent local-artifact YouTube publishing + `/api/publisher/readiness` (`factory/publisher.py`).
  - Upgraded Dashboard UX across Create, Composition/Brand Kit, Jobs (search/filter/sort/pagination), StageProgress (per-clip retry + sanitized diagnostics export), Editor (proportional timeline strip, Undo/Redo, balance display, Edit Director rationale), and Publisher (local validated MP4s + readiness check + pagination).
- **Verified regression & live 4 GiB deployment:**
  - Full `factory_tests/` suite: **282/282 passed, 0 failed**; Vite production builds, CPU/GPU Compose configs, and `scripts/check-secrets.py` all passed.
  - Online SQLite backup + isolated restore verified (`sha256: 86c2b9a8...`, 38 historical jobs, 2 channels intact). Upgraded `youtube-temka-controller-1` and `youtube-temka-web-1` live with rollback tags (`rollback-20261205`), verified restart recovery and live Chromium smoke (`http://127.0.0.1:5175/factory.html`: `200 OK`, 0 console/asset errors, responsive desktop & mobile).
  - Physical 4 GiB RTX 3050 Cycle 1 vision probe succeeded (`28.172 s` cold / `14.251 s` warm, 26/29 GPU layers, `CLIP using CUDA0 backend`, `1.74 GiB` VRAM).
- **Remaining mandatory blockers keeping status `FACTORY_10_RELEASE_CANDIDATE_BLOCKED`:**
  1. `F10-006`: Empty held-out GTA corpus (`ACCEPTANCE_CORPUS.json`) and independent human editorial reviews (10 Shorts + two 8–15-minute Longs).
  2. `F10-007`: Stock Ollama `0.40.16` Cycle 2 post-unload cold reload regressed to CPU projector (`90.11 s` timeout); building `factory10-ollama:0.40.16-refresh15` and running Workload S/L/E require excluding Docker from host Avast TLS interception + held-out corpus.
  3. `F10-008`: Live Google Drive & YouTube verification blocked by host Avast Web/Mail Shield TLS interception (`Verify return code: 21`) and expired OAuth tokens.
  4. `F10-009`: Full 10-job production pilot with live vision, remote retrieval, and private Drive on held-out inputs.
  5. `F10-010`: Three clean `start-factory.ps1 -Rebuild` launches once host Avast TLS interception is excluded for container `pip install`.
- **Scorecards:** Product Maturity Scorecard advanced honestly from `2/100` to **`51/100`** (Domains A, B, C, D, I at 100%); Frozen 61-check Release Scorecard remains blocked on external/editorial/hardware gates. [Maturity scorecard](PRODUCT_MATURITY_SCORECARD.md) · [Frozen release scorecard](RELEASE_SCORECARD.md)

## Continuation after `3a52433`

- Jobs can finish a verified local package after a Drive failure, and Jobs and Editor can retry gameplay evidence without replacing the approved export. The isolated Chrome test played the same MP4 after local completion. [Regression results](REGRESSION_RESULTS.md)
- Longs selection now keeps intact closing scenes that can reach a feasible target. The Ollama experiment requires distinct cold and warm inputs, explicit CUDA projector evidence and a separate real Factory worker check. [Architecture decisions](ARCHITECTURE_DECISIONS.md) · [Ollama procedure](ollama-refresh/README.md)
- The isolated development pilot passed ten jobs with 12 validated local outputs on `3a52433` and repeated successfully on `4987290`. It reopened SQLite from a fresh process, preserved a prior export through cancellation and completed all three primary workflows. The production pilot still requires real vision, remote input, Drive and a deployed service restart. [Pilot evidence and command](REGRESSION_RESULTS.md)
- The 6 GiB development GPU, stopped Docker engine and empty annotated manifest still block production inference, held-out editorial acceptance and the deployed lifecycle rehearsal. Private Drive and authorized YouTube checks remain open. [Target hardware](TARGET_HARDWARE.md) · [Deployment and rollback](DEPLOYMENT_AND_ROLLBACK.md)

## December 1 integration checkpoint

The local `codex/factory-10-rtx3050` branch uses `f2b72ee` from the primary repository as its integration base. The account can write to the PR's source fork. Verified checkpoints are fast-forwarded to `denusbtw/youtube-temka:codex/factory-10`, the existing [draft PR #4](https://github.com/Eclipse-XS/youtube-temka/pull/4).

- Validated outputs are retained through failed-job expiry and replacement rendering. Drive retries can resume a checkpointed package on its original worker. Create retries reuse a durable submission key.
- Gameplay fallback is visible in Jobs and Editor. Channel style revisions for Shorts and Longs are stored on the controller and pinned to jobs and timelines.
- The implementation checkpoint is `ab33d34e7ac75c8437b07aad584123c00a5c2d64`. The Windows Factory suite passed 247 tests during integration. After the final Drive changes, 26 focused tests passed. Chrome covered export playback and shared Brand Kit revisions with isolated data. [Regression results](REGRESSION_RESULTS.md)
- The additional product maturity assessment starts from 2/100 verified on the integration base. The original 61 checks retain their criteria and weights. [Maturity scorecard](PRODUCT_MATURITY_SCORECARD.md) · [Frozen release scorecard](RELEASE_SCORECARD.md)
- Integrated release acceptance still requires the authorized, annotated held-out corpus and human review, real inference and performance on the 4 GiB target, live private Drive verification, authorized YouTube verification, the ten-job pilot and a deployed restart and rollback rehearsal. This host reports 6 GiB VRAM and Docker Desktop is stopped. [Regression results](REGRESSION_RESULTS.md) · [Deployment and rollback](DEPLOYMENT_AND_ROLLBACK.md)

## Earlier release evidence

The stable candidate adds localized-motion proposals, separate proposal and visual review limits, cross-source model scheduling, bounded evidence expansion, grounded hooks, source-aware Longs ordering, and automatic trimming of black preroll. The Windows Neverball rerun produced five decoded exports and a revised proxy. The verified release criteria, known defects, and target-machine procedure are maintained in the following files.

- [Release scorecard](RELEASE_SCORECARD.md) · [JSON](RELEASE_SCORECARD.json) · [Defect register](DEFECT_REGISTER.md)
- [Acceptance corpus](ACCEPTANCE_CORPUS.json) · [Editorial review](EDITORIAL_ACCEPTANCE.md) · [Runner](accept_release.py) · [Stable profile](STABLE_PROFILE.json)
- [Regression](REGRESSION_RESULTS.md) · [Performance](PERFORMANCE.md) · [Target hardware](TARGET_HARDWARE.md) · [Deployment and rollback](DEPLOYMENT_AND_ROLLBACK.md)

Factory 10 remains a draft. The head is `denusbtw/youtube-temka:codex/factory-10`.
The existing review targets `Eclipse-XS/youtube-temka:main`.
[Factory 10 draft PR](https://github.com/Eclipse-XS/youtube-temka/pull/4)

GitHub confirmed the pushed implementation commit `ac32ab0` on the draft PR branch. The GitHub checks API listed zero check runs for that commit. The isolated Linux repeat passed 2,313 tests, skipped 66 and failed zero. [Regression results](REGRESSION_RESULTS.md)

## Delivered

- Reviewed timeline revisions drive source selection, ordering, trim, visual
  effects, crossfades, mixing, hooks, captions, and branding. The worker saves
  approved revisions and can replay the current approved local edit.
- Gameplay Longs use a source-aware planner with visible evidence, contribution
  limits, and explicit uncertainty. Operators can revise the order and timing.
- Longs support rendered title cards, chapter labels, and audio/video fades.
  Gameplay editing profiles can use visible payoff evidence for optional effects.
- Caption cues and styles are versioned per scene. Composited proxies use the
  same edit decisions, and a later render can reuse analysis and selected ranges.
- Persistent checkpoints reuse eligible analysis and scene outputs. The report
  records timeline and input hashes, settings, runtime measurements and checks.

## Open release gates

- Review on authorized GTA recordings, including silent physics anomalies,
  NPC comedy, and other specified events. Human editorial quality remains open.
- Live vision and end-to-end model benchmarking on the target 4 GiB GPU.
  The measured cold-cache CPU workload improved 8.2%, below the 30% target.
- Live Drive acceptance and external publishing are pending. Recovery and
  idempotency were exercised against controlled test clients.

The local Neverball review package covers three Shorts, a two-source export,
and an edited revision with a composited preview.
Linux regression passed 2,307 tests with 66 skips and zero failures.

See [acceptance evidence](ACCEPTANCE.md), [machine-readable requirements](ACCEPTANCE.json),
[performance](PERFORMANCE.md), and [editorial acceptance](EDITORIAL_ACCEPTANCE.md).

## Implementation commits

- `ac32ab0f2780e83d5b60e19a83cd7474eb28d122` bounded vision thumbnails and first-token wait
- `3a713c91885caed50c082d092fe99c1af3d16ab2` measured vision context budget and 100 ms gameplay stream-end validation
- `ce1035424e95016df0ec866113f4c14208d9fc3d` separated gameplay proposals, shared visual review and release runner
- `690042548c3be7854571776425828e5cddc3540f` approved timeline rendering
- `9e2c525ee2d861b48e0d2757ea84d258a756818f` gameplay narrative planning
- `278d49a2a4168942022ed718b3cbe1d3cc5c4228` effects, mixer and crossfades
- `9ed68170540290131801313d78d52cf89c6854a9` branding and gameplay hooks
- `b1c389b969caf35c2d957efec8f170c1e47b766e` independent caption revisions
- `e1dc01086b88117d5aea8bebd71251a03f906288` draft video proxies
- `7f42aabf58a027d3c3378557d7413b16946b4fd4` reusable checkpoints and reproducibility
- `dbe0f229fb3276f074aa4de64abbdfc4a6d27e17` evidence-led effects, profiles and asset compatibility
