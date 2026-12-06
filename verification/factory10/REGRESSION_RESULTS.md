# Factory 10 regression verification

## Final production validation & fresh complete regression pass (December 6, 2026)

- **Fresh complete regression suite (`pytest factory_tests/ verification/factory10/ollama-refresh/test_probe.py -q --tb=short`):** **291 passed, 0 failed in `337.34 s` (single uninterrupted fresh pass on final code)**, after fixing OpenCV non-ASCII Windows path handling (`load_face_cascade()` in `framing.py` & `thumbnails.py`), wiring Content Profile `ranking_weights`/`detection_signals`/`context`, adding `factory/tls.py`, fixing animated fade-in PNG logos, calibrating `VISION_COLD_RESERVE_MIB=2200`, adding `_normalize_live_review_json()`, and wiring Drive preflight `invalid_grant` warnings.
- **Clean from-scratch GPU Docker build & Compose validation:** `docker compose -f docker-compose.yml -f compose.gpu.yml --profile controller build controller` exited `0` (strict TLS verification with verified host CA via `update-ca-certificates` + `certifi` sync, zero bypass). Both CPU and GPU `docker compose config --quiet` and `scripts/check-secrets.py` exited `0`.
- **Patched `factory10-ollama:0.40.16-refresh15` 3-cycle cold/warm CUDA probe:** **3/3 cycles PASSED** (`probe.py --cycles 3`, exit `0`) on physical 4 GiB RTX 3050 (`34.56s`/`30.86s`/`21.81s` cold, `10.09s`/`11.91s` warm, 26/29 GPU layers, `CLIP using CUDA0 backend`, `1.74 GiB` VRAM, zero stale discovery/watchdog warnings).
- **Real remote-source retrieval & end-to-end production workflows (isolated validation DB inside live container):**
  - **Live YouTube retrieval (`xKx6lR17rm0`, 4 sequential 45s parts):** Coalesced bounded acquisition achieved **75.0% fewer transfers** (`1` vs `4`), `24.56 MB` vs `25.47 MB`, `150.04 s` vs `153.21 s`, exact `[45.0, 45.0, 45.0, 45.0]` s decoded durations.
  - **Live Vision Smart Highlights (`bb7edb11`, `gaming_comedy`):** Confirmed real GTA `vehicle_crash` (`semantic_score=80.0`, `ranking_profile_applied="gaming_comedy"`, grounded `action_focus=(0.54, 0.67)`), crisp fade-in `VICE SCOPE` logo, readable karaoke captions, `33.3 ms` A/V skew, `-15.01`/`-13.87 LUFS`.
  - **Live Remote Connect a Story (`5797c496`, `xKx6lR17rm0`):** `4/4` parts `READY` via 1 coalesced block (`75%` transfer reduction), clean `blur_background` 1080×1920, `0–30 ms` A/V skew, `-13.47` to `-16.25 LUFS`.
  - **Real 8.6-Minute 3-Source Balanced Longs with Live Vision (`5ad7c706`):** `READY`, **`516.022 s` (8.60 min, -4.4% vs 540 s target)**, **43 scenes**, 3 Vision-confirmed scenes, `all_within_tolerance=true` (`source-1: 180s / 0.0%`, `source-2: 168s / -6.7%`, `source-3: 168s / -6.7%`), `1280x720 @ 30fps`, `21.3 ms` A/V skew, `-14.36 LUFS`, `647.9 MiB` peak container RAM, crisp top-right logo across contact sheet.
  - **Real Partial Clip Failure & Targeted Recovery (`8464282b`):** Clip-2 failure transitioned to `BLOCKED` + `partial_completion=True` preserving clips 1 & 3 (aggregate `rendering`: `failed`, `2/3`); targeted `retry_clip(jid, 1)` reached `READY` with `pass2_renders=['clip-2.mp4']`, `pass2_downloads=[]`, and unchanged SHA-256 on clips 1 & 3.
- **Live Authenticated Chrome E2E (`http://127.0.0.1:5175/factory.html`):** Verified signed-in **Create**, **Jobs** (search/filter/sort/pagination across 38 real jobs), **Editor** (real 32-part GTA job + video player), and **Publish** (both channels + live `invalid_grant` readiness check + local-artifact option + `409` approval guard) with **0 console errors, 0 page errors, 0 failed assets**.

## Canonical Factory 10 integration & completion verification (December 5, 2026)

- **Full Windows Factory regression suite (`factory_tests/`):** After integrating `fdd33ab`, reconciling local OAuth & media-diagnostics fixes, completing all Factory 10 architectural milestones, and fixing transient retryable clip auto-requeue in `factory/pipeline.py`, the suite achieved **282/282 passed, 0 failed**:
  - Initial full run: 281 passed, 1 failed (`test_render_recovers_after_transient_failure_without_rerendering_first_clip` because retryable isolated clip failures paused in `BLOCKED` instead of auto-requeuing `QUEUED`).
  - Targeted rerun after fix (`factory_tests/test_workflows.py` + `factory_tests/test_task_isolation_progress.py`): **13/13 passed** in `101.86 s`, verifying both transient retryable auto-requeue (`QUEUED` -> `READY` without re-rendering clip 1) and non-retryable isolated clip failure (`BLOCKED` + `partial_completion=True` + preserved sibling clips + targeted `retry_clip` recovery).
  - New milestone suites all green: `test_media_diagnostics.py` (6/6), `test_profiles_director_retrieval.py` (5/5), `test_task_isolation_progress.py` (2/2), `test_factory10_completion.py` (5/5).
- **Frontend & Compose validation:**
  - `npm run build` (`dashboard/`): exit `0`.
  - `npx vite build --config vite.factory.config.js`: exit `0` (`5.12 s`, built `factory-u6_OSUbI.js` + `factory-DNTM8obS.css`).
  - `docker compose config --quiet` (CPU) and `docker compose -f docker-compose.yml -f compose.gpu.yml config --quiet` (GPU): both exit `0`.
  - `scripts/check-secrets.py`: exit `0` (0 findings).
- **Live deployed 4 GiB stack & Chromium smoke (`http://127.0.0.1:5175/factory.html`):**
  - Deployed upgraded `youtube-temka-controller-1` and `youtube-temka-web-1` preserving all 38 historical jobs and both channels (`TheViceScope`, `Leonida Mayhem`).
  - `/health` (`ok`, `worker_alive=true`), `/api/content-profiles` (9 profiles), `/api/jobs` filtering/pagination, `/api/jobs/{id}/diagnostics` (`diagnostics_ok=true`), and `docker compose restart controller web` recovery all verified.
  - Real browser check on `http://127.0.0.1:5175/factory.html`: `200 OK`, `0` uncaught console errors, `0` failed asset requests, fail-closed `401` on unauthenticated API calls, clean responsive layout at desktop (`1280x800`) and mobile (`390x844`).

## Continuation after `3a52433`

- The delivery and recovery suite passed 24 tests, including corrupted packages and a retry queued during local verification. An isolated Chrome session completed a job locally after an injected Drive error, preserved the editable source and played the exact original MP4. The SHA-256 stayed unchanged. No browser exceptions occurred. Local evidence `scratch/f10-local-final-smoke/results.json`.
- The closing-scenes regression reached the 12-second target with two intact six-second scenes from different recordings. An independent Neverball probe had only two admissible seven-second scenes for its 12-second target. It correctly disclosed the shortfall. Those inputs cannot meet the target within 5% using both complete scenes.
- The local reliability pilot on frozen application `3a52433` ran all ten declared jobs to `READY`. It verified 12 decoded outputs, exact Story overlap and coverage, two two-source Longs at 20.021 seconds each, and an edited export after an injected preview cancellation and retry. The second process reopened five prior jobs and checked that their file hashes matched. The pilot used local Neverball captures and disabled vision. Local evidence `scratch/f10-dec01-pilot-approved-plan/evidence/results.json`.
- The pilot repeated on the tracked `4987290` snapshot and passed all ten jobs and all five reopened jobs. It verified 12 exports and two two-source Longs at 20.021 seconds each. The recorded job times sum to 220.599 seconds. Local evidence `scratch/f10-continuation-frozen-pilot/evidence/results.json`.
- Visual reanalysis and recovery passed 27 focused tests after the missing-source check. The tests used FFmpeg frames and controlled model decisions. The Ollama probe and pilot harness checks passed their offline cases. The model and authenticated delivery still require live verification.
- The Windows suite reported 257 passes and one missing-source reanalysis failure because it loaded the implementation before the fix. The final `a5c05d8` code passed all three focused reanalysis tests, including the failed case. Vite and both CPU and GPU Compose configuration checks passed.

Reproduce the ten-job development pilot with a new output path and the two authorized Neverball recordings already used for development.

```powershell
.venv/Scripts/python.exe -m verification.factory10.development_pilot --corpus-root verification/test-output/gameplay-inputs --output scratch/f10-pilot-repeat
```

## 2026-12-01 integration verification

- The Windows `factory_tests` suite passed 247 tests in 325.03 seconds during integration. After the final Drive compatibility and retention changes, the delivery, Drive and core suites passed a focused 26-test rerun. The Factory dashboard production build and both CPU and GPU Compose configuration checks passed. The Docker engine was stopped, so the broader Linux regression was not rerun.
- The clean `f2b72ee` baseline passed 36 focused Factory 10 and inference tests before integration. The first checkpoint passed all 28 workflow, cleanup and recovery tests, including a failed replacement render that preserved the prior MP4 and a browser-download route that still served it.
- At the `76ed2dd` checkout, an isolated Chrome smoke authenticated, uploaded a generated 14-second MP4, submitted through Create and reached `READY` in Jobs. Jobs and Editor both showed incomplete visual review after the model request failed. Chrome played the 8-second output at 1080×1920. Media validation decoded 240 video frames and 768,000 audio samples. This run exercised Gameplay Highlights end to end and inspected Story and Longs controls. The smoke ran in a shared checkout during integration. Local report `scratch/f10-browser-dec01-54bd31c7/results.json`.
- The Neverball development rerun produced three `READY` outputs with durations of 10.000, 20.021 and 10.000 seconds. These cover a Short, a two-source Longs export and a Short revision with proxy. Per-job wall times were 22.339, 28.703 and 42.550 seconds. This was a development run on two authorized local recordings with visual inference disabled. Local report `verification/test-output/f10-dec01-integrated-development/results.json`.
- The controlled Drive suite passed 26 tests, including a lost upload response, preservation of pre-upgrade metadata bytes, and recovery after retention registration failed. The live provider remains unverified. The migration rehearsal preserved the older SQLite job and restored the pre-upgrade backup in a separate directory. [Deployment and rollback](DEPLOYMENT_AND_ROLLBACK.md)
- Two isolated Chrome sessions verified that Create saved Shorts revision 1, read and applied its subtitle style and layout from a fresh browser context, and saved separate Longs revisions 1 and 2. The Shorts style remained available without a browser-local copy. This smoke did not render branded media. Local report `scratch/f10-brand-browser-dec01-fdc3ae77/results.json`.
- The release runner rejected the empty acceptance corpus and blocked the physical 4 GiB RTX 3050 test. The current host reported 6,144 MiB VRAM. Live Drive and YouTube checks were not run. Local report `verification/test-output/f10-dec01-release-gates/results.json`.

## Stable-candidate verification on 2026-11-25

- The Linux baseline at `ad163576e3037fbf883bd9b4f3cabb812ba7f124` passed 2,307 tests, skipped 66 and failed zero in 214.06 seconds. The existing worker image ran a tracked read-only snapshot with the documented Linux regression dependencies.
- Candidate `3a713c91885caed50c082d092fe99c1af3d16ab2` passed 2,313 Linux tests, skipped 66 and failed zero in 249.77 seconds. The latest code passed all 14 Factory 10 tests on Windows, including six new regressions for localized motion, black lead-ins, budget fairness and adaptive frame indices, overlapping source ranges, one-to-one detection scoring and the 100 ms A/V end-alignment check.
- The first run at `ac32ab0f2780e83d5b60e19a83cd7474eb28d122` passed 2,312, skipped 66 and failed one in 242.18 seconds. `test_resume_scan_reads_manifests_off_the_loop` recorded a 163 ms stall against a strict 150 ms limit while the isolated vision and browser workloads were active. The test and upstream queue implementation are identical to the baseline.
- After stopping the separate vision and browser workloads, the affected test passed in 2.41 seconds. The full repeat at the same `ac32ab0` revision passed 2,313, skipped 66 and failed zero in 208.51 seconds. The local logs are `scratch/f10-stable-regression-ac32ab0.log` and `scratch/f10-stable-regression-ac32ab0-isolated.log`.
- The dashboard production build and both CPU/GPU Compose configurations passed. ESLint for the changed Create page reported the same 12 pre-existing errors and two warnings at the baseline and candidate.
- The isolated Linux regression command pins the implementation SHA in the snapshot and reproducibility metadata.

```powershell
$factory10Commit = 'ac32ab0f2780e83d5b60e19a83cd7474eb28d122'
git archive --format=tar -o scratch/f10-stable-release-ac32ab0.tar $factory10Commit
$factory10Snapshot = (Resolve-Path scratch/f10-stable-release-ac32ab0.tar).Path
docker run --rm --user root --env PYTHON_DOTENV_DISABLED=1 --env FACTORY_BUILD_COMMIT=$factory10Commit --mount "type=bind,source=$factory10Snapshot,target=/snapshot.tar,readonly" --entrypoint sh youtube-temka-worker:latest -lc 'set -e; mkdir -p /tmp/repo /data/scratch; tar -xf /snapshot.tar -C /tmp/repo; cd /tmp/repo; python -m pip install -q --no-cache-dir -r requirements-billing.txt boto3==1.43.4 Pillow==13.0.0 google-genai==1.75.0 py3langid==0.3.0; python -m pytest -q factory_tests tests'
```

The representative ten-job pilot requires held-out local and remote gameplay and private Drive access. Predeclare the jobs in the manifest, run them consecutively with the final build and retain their outputs and final states. Include gameplay Shorts, multi-source Longs, captioned and silent inputs, a remote input, an edited rerender, and successful storage delivery. The current isolated Neverball run does not meet the production workload mix.

## Continuation verification

The current implementation was tested in the existing Linux Factory worker
image from a tracked repository snapshot at
`dbe0f229fb3276f074aa4de64abbdfc4a6d27e17`. The snapshot excludes local
secrets and host state. The full Linux run reported 2,307 passed, 66 skipped
and zero failed in 450.16 seconds. It includes the two previously blocked
subtitle API checks. The Factory dashboard build, edited editor lint and
Compose configuration passed.

```powershell
git archive --format=tar -o scratch/factory10-final-linux.tar dbe0f229fb3276f074aa4de64abbdfc4a6d27e17
$snapshot=(Resolve-Path scratch/factory10-final-linux.tar).Path
docker run --rm --user root --env FACTORY_BUILD_COMMIT=dbe0f229fb3276f074aa4de64abbdfc4a6d27e17 --mount "type=bind,source=$snapshot,target=/snapshot.tar,readonly" --entrypoint sh youtube-temka-worker:latest -lc 'set -e; mkdir -p /tmp/repo /data/scratch; tar -xf /snapshot.tar -C /tmp/repo; cd /tmp/repo; python -m pip install -q --no-cache-dir -r requirements-billing.txt boto3==1.43.4 Pillow==13.0.0 google-genai==1.75.0 py3langid==0.3.0; PYTHON_DOTENV_DISABLED=1 python -m pytest -q factory_tests tests'
```

## Earlier Factory 10 milestone

Run from the repository root with the Factory virtual environment.

```powershell
.venv/Scripts/python.exe -m pytest factory_tests -xq -p no:cacheprovider --basetemp scratch/f10-verified
.venv/Scripts/python.exe -m pytest factory_tests/test_factory10.py factory_tests/test_workflows.py -xq -p no:cacheprovider --basetemp scratch/f10-recheck
.venv/Scripts/python.exe -m compileall -q factory
docker compose config --quiet
Set-Location dashboard
npm run build -- --config vite.factory.config.js
```

The full Factory run passed 196 tests in 169.75 seconds. The focused Factory
run passed nine tests. It covers operation persistence and
attempts, cancellation, streamed model metrics, model budgets after retry,
rendering a full-range gameplay scan, visual evidence schema checks, reusable
word timings, compilation edit revisions, and restart recovery. The dashboard
production build, Compose configuration and Python compilation passed.

Five tests in `tests/test_caption_presets.py` passed. The Factory environment
initially lacked `boto3`. After installing the pinned dependency under the
ignored scratch directory and rerunning with the local `.env` disabled, two
app-level tests remained blocked by the upstream worker's POSIX-only `fcntl`
import on Windows.

An earlier run exposed a render-path import shadowing bug. The implementation
was corrected and tested again. Windows FastAPI TestClient needs permission to
use localhost sockets. Its fixture data lives in isolated scratch directories.
