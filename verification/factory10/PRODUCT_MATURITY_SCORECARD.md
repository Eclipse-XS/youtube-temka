# Factory 10 product maturity scorecard

**2/100 verified** on integration base `f2b72ee418090a232dd475ba6cf8396f48b0f174`. The baseline remains `FACTORY_10_RELEASE_CANDIDATE_BLOCKED`. Release requires at least 90/100 overall, at least 85% of each domain's available weight and independent satisfaction of the frozen 61-check scorecard and mandatory release gates. [Weighted checks, outcomes and evidence](PRODUCT_MATURITY_SCORECARD.json) · [Frozen release scorecard](RELEASE_SCORECARD.md)

- Architecture and maintainability (0/8). Reassess module contracts, configuration precedence, migrations and render reproducibility against the integrated candidate.
- Extensibility and content profiles (2/7). A real non-GTA Short, two-source compilation and Short revision with proxy all reached `READY` with technically verified outputs. The development configuration disabled vision. Representative profile strategy and channel setup remain open. [Neverball recording and workflow](EDITORIAL_ACCEPTANCE.md)
- Recovery and artifact protection (0/12). Earlier regression runs exercised scoped recovery. The candidate still needs a restart and failure matrix with retained outputs. [Regression results](REGRESSION_RESULTS.md)
- Progress and diagnostics (0/8). Verify combined operations and retries, waiting workers, operator-visible errors, redaction and log retention. [Telemetry implementation](IMPLEMENTATION_REPORT.md)
- Resource efficiency and scalability (0/10). Both Compose configurations validated. The available GPU has 6,144 MiB VRAM. Benchmarks on the required 4,096 MiB device and live multi-worker verification remain open. [Target hardware](TARGET_HARDWARE.md)
- Multimodal discovery and ranking (0/12). The checked-in corpus is empty. Precision, recall, low-motion recall and event completeness still need independent annotations and live inference. [Corpus](ACCEPTANCE_CORPUS.json) · [Evaluation procedure](EDITORIAL_ACCEPTANCE.md)
- Automatic editing and visual quality (0/12). Independent review must cover ten held-out Shorts, effect selection, framing, hooks, captions and audio. [Editorial rubric](EDITORIAL_ACCEPTANCE.md)
- Longs planning and source balance (0/8). The development export is 20.021 seconds. Verify two 8–15-minute Longs, source balance, duration, continuity and chapter behavior. [Longs review procedure](EDITORIAL_ACCEPTANCE.md)
- Branding and persistent profiles (0/5). Channel style saves to browser storage. Versioned server-side Brand Kits and persistence across independent browsers and workers fail on this base. [Channel style implementation](../../dashboard/src/factory/channelStyle.js)
- UI/UX and editor (0/8). Earlier browser evidence covers a localized edit and preview. The integrated Create, Jobs, editor and accessibility matrix remains open. [Browser evidence](EDITORIAL_ACCEPTANCE.md)
- Delivery and Publisher (0/7). Private Drive and authorized YouTube acceptance, channel policy persistence and Publisher browser verification remain open. [Delivery procedure](DEPLOYMENT_AND_ROLLBACK.md)
- Security and release integrity (0/3). Docker Desktop's Linux engine was unavailable. The held release still needs a full secret-handling review, deployment rollback and final remote revision verification. [Deployment and rollback](DEPLOYMENT_AND_ROLLBACK.md) · [Release status](RELEASE_STATUS.md)

Each check receives its full weight after verification. `FAIL`, `BLOCKED` and `UNVERIFIED` receive zero. The JSON records the observation and evidence reference for each outcome. Earlier observations retain the revision and scope recorded in their source documents. Refresh this baseline on the integrated candidate before release.

The December 1 integration work added artifact protection, delivery-only retry, Create idempotency and versioned server-side channel styling. Local regression evidence for those changes is in the integration report. The weighted baseline above records what was verified at `f2b72ee`. [Regression results](REGRESSION_RESULTS.md) · [Architecture decisions](ARCHITECTURE_DECISIONS.md)

The non-GTA run used the two authorized local Neverball recordings and the existing development manifest. Pass the same private manifest and recording directory to the runner from the repository root. The evidence from this run is stored locally at `verification/test-output/f10-maturity-development-f2b72ee/results.json`.

```powershell
.venv/Scripts/python.exe verification/factory10/accept_release.py --corpus scratch/f10-release-development-corpus.json --corpus-root verification/test-output/gameplay-inputs --output verification/test-output/f10-maturity-development-repeat --mode development --hardware-profile development
```
