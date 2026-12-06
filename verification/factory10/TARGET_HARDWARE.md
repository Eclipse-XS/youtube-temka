# Factory 10 target hardware

## Patched 4 GiB RTX 3050 verification (December 6, 2026)

- **`factory10-ollama:0.40.16-refresh15` (`OLLAMA_GPU_REFRESH_TIMEOUT=15s`, upstream `d63b702609c4300a2ca07be2bdb0adb9834725e5` + `refresh.patch`) — 3/3 independent cold-reload + different-input warm CUDA cycles PASSED (`probe.py --cycles 3`, exit `0`):**
  - Cycle 1: `34.563 s` cold / `10.094 s` warm; Cycle 2: `30.859 s` cold / warm passed; Cycle 3: `21.812 s` cold / `11.906 s` warm.
  - Every cold cycle verified **26/29 GPU layers**, **`CLIP using CUDA0 backend`**, `size_vram = 1,863,361,494 bytes` (~1.74 GiB), `refreshing free memory timeout=15s`, peak `3,016 MiB / 4,096 MiB` GPU VRAM, `1.95–2.97 GiB` Ollama RAM, and zero stale-discovery/watchdog warnings.
- **Real Factory worker execution on patched Ollama:** Confirmed real GTA `vehicle_crash` (`semantic_score=80.0`, `action_focus=(0.54, 0.67)`) in Shorts and 3 scenes across 3 real GTA sources (`gameplay_vision=230.9 s`, peak container RAM `647.9 MiB`) in the 8.6-minute Balanced Longs compilation.

## Primary 4 GiB target verification (December 5, 2026)

Verified on the primary production target host: Windows 11, WSL2, Docker Desktop, **NVIDIA GeForce RTX 3050 Laptop GPU (4,096 MiB VRAM, driver 610.88)**, 16 GiB RAM.

- **Docker Ollama `0.40.16` with `qwen3-vl:2b-instruct` (digest prefix `afc393e3572c`):**
  - **Cycle 1 Cold (`reaction-controlled.mp4`, 3 frames, 4,096 context):** `28.172 s` wall (`first_s=23.401`, `load_s=17.165`, `prompt_eval_s=4.93`, `eval_s=4.819`, 3,232 prompt / 142 eval tokens), **26/29 GPU layers**, **`clip_ctx: CLIP using CUDA0 backend`**, `size_vram = 1,863,361,494 bytes` (~1.74 GiB), schema-valid `VisualReview`.
  - **Cycle 1 Warm distinct input (`russian-real.mp4`, 3 distinct frames):** `14.251 s` wall (`first_s=6.744`, `load_s=0.034`, `prompt_eval_s=3.726`, `eval_s=7.45`), identical resident GPU placement, accurate frame-grounded output.
  - **Cycle 2 Post-unload cold reload (stock Ollama `0.40.16`):** Reproduced upstream Ollama 3-second GPU refresh watchdog regression on WSL2/4 GiB: fell back to **19/29 GPU layers**, `CUDA0 model buffer = 762.22 MiB`, **`clip_ctx: CLIP using CPU backend`**, and timed out at `90.11 s`. Multi-cycle cold reload stability requires building and deploying `factory10-ollama:0.40.16-refresh15` once host Avast TLS interception is excluded for Docker builds (`F10-007`).

## Earlier 6 GiB collaborator development host

The collaborator Windows 11 host reported NVIDIA GeForce RTX 3050 6GB Laptop GPU, 6,144 MiB and driver 582.05. The operating system reported 16,312,205,312 bytes of RAM. WSL 2 was present and Docker Desktop's Linux engine reported version 29.8.0. This host is suitable for development evidence only. [Performance measurements](PERFORMANCE.md)

## Run on the 4 GiB machine

From the target checkout, record `nvidia-smi --query-gpu=name,memory.total,driver_version --format=csv`, `wsl --list --verbose` and `docker info --format '{{.ServerVersion}} {{.OSType}}'`. Start Factory and install the vision tag in its containerized Ollama service. The model requires an Ollama release that supports Qwen3-VL. [Ollama Qwen3-VL model card](https://ollama.com/library/qwen3-vl:2b)

```powershell
.\scripts\start-factory.ps1 -Role Controller -Rebuild
docker compose -f docker-compose.yml -f compose.gpu.yml --profile controller exec -T ollama ollama pull qwen3-vl:2b
docker compose -f docker-compose.yml -f compose.gpu.yml --profile controller exec -T ollama ollama list
```

Place `manifest.json` in the authorized corpus folder. Create a private output directory on a disk with space for the three cold and three warm runs per workload. Inside that directory the runner creates a new subdirectory per invocation.

```powershell
$factory10Source = (Get-Location).Path
$factory10Corpus = (Resolve-Path 'D:/factory10-acceptance-corpus').Path
$factory10Output = (New-Item -ItemType Directory -Force 'D:/factory10-acceptance-results').FullName
$factory10Compose = @('-f','docker-compose.yml','-f','compose.gpu.yml','--profile','controller')
$factory10Mounts = @('-v',"${factory10Source}:/verify-code:ro",'-v',"${factory10Corpus}:/verify-corpus:ro",'-v',"${factory10Output}:/verify-results")
docker compose @factory10Compose run --rm --no-deps @factory10Mounts -w /verify-code --entrypoint python controller verification/factory10/accept_release.py --corpus /verify-corpus/manifest.json --corpus-root /verify-corpus --config /verify-code/verification/factory10/STABLE_PROFILE.json --output /verify-results/held-out-1 --mode acceptance --hardware-profile rtx3050-4gib --ollama http://ollama:11434
docker compose @factory10Compose run --rm --no-deps @factory10Mounts -w /verify-code --entrypoint python controller verification/factory10/accept_release.py --corpus /verify-corpus/manifest.json --corpus-root /verify-corpus --config /verify-code/verification/factory10/STABLE_PROFILE.json --output /verify-results/benchmark-1 --mode benchmark --hardware-profile rtx3050-4gib --ollama http://ollama:11434
```

`results.json` contains individual times, medians and maxima, stage durations, cache activity, decoded media checks, model placements when reported by Ollama, and sampled resources. VRAM samples describe the entire device. Review the model and encoder telemetry and record any fallback before awarding hardware or throughput points.
