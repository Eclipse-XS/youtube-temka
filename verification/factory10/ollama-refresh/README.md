# Ollama 0.40.16 refresh experiment

The patch targets upstream commit `d63b702609c4300a2ca07be2bdb0adb9834725e5`. Set `OLLAMA_GPU_REFRESH_TIMEOUT` to a positive Go duration such as `15s`. The experimental default is 15 seconds per refresh phase. The longer initial discovery and memory admission logic are unchanged.

Build from PowerShell at the Factory repository root. The experimental image compiles the Go entrypoint using the upstream CGO and PIE build flags and reuses the pinned release's CUDA libraries.

```powershell
$files = Resolve-Path verification/factory10/ollama-refresh
$ctx = Join-Path ([IO.Path]::GetTempPath()) ([guid]::NewGuid().ToString())
New-Item -ItemType Directory $ctx | Out-Null
git clone --depth 1 --branch v0.40.16 https://github.com/ollama/ollama.git "$ctx/source"
if ((git -C "$ctx/source" rev-parse HEAD) -ne 'd63b702609c4300a2ca07be2bdb0adb9834725e5') { throw 'Unexpected upstream source' }
git -C "$ctx/source" apply --check "$files/refresh.patch"
if ($LASTEXITCODE -ne 0) { throw 'Patch check failed' }
Copy-Item "$files/Dockerfile","$files/refresh.patch" $ctx
docker build -t factory10-ollama:0.40.16-refresh15 $ctx
if ($LASTEXITCODE -ne 0) { throw 'Build failed' }
docker run --rm factory10-ollama:0.40.16-refresh15 --version
```

Run on the target during an authorized Factory idle window with other model servers stopped. The experiment mounts the existing model cache read-only and binds to loopback. Use the rebuilt, labeled image and two authorized sets of three chronological JPEGs from visibly different sequences. The probe checks the image ID, source label and model digest, then unloads before each cold request and alternates the input sets between cold and warm requests.

```powershell
docker stop youtube-temka-ollama-1
if ($LASTEXITCODE -ne 0) { throw 'Stock Ollama did not stop' }
$refreshContainer = $null
try {
    $refreshContainer = docker run --rm -d --name factory10-ollama-refresh --gpus all --memory 4g --memory-swap 4g --cpus 4 -p 127.0.0.1:11435:11434 -e OLLAMA_DEBUG=1 -e OLLAMA_LLM_LIBRARY=cuda_v12 -e OLLAMA_NUM_PARALLEL=1 -e OLLAMA_MAX_LOADED_MODELS=1 -e OLLAMA_GPU_REFRESH_TIMEOUT=15s --mount type=volume,source=youtube-temka_ollama_models,target=/root/.ollama/models,volume-subpath=models,readonly factory10-ollama:0.40.16-refresh15
    if ($LASTEXITCODE -ne 0) { throw 'Experimental Ollama did not start' }
    $deadline = (Get-Date).AddSeconds(45)
    do {
        try { $ready = Invoke-RestMethod http://127.0.0.1:11435/api/version -TimeoutSec 2 } catch { Start-Sleep 1 }
    } until ($ready -or (Get-Date) -ge $deadline)
    if (-not $ready) { throw 'Experimental Ollama not ready' }
    $env:PYTHON_DOTENV_DISABLED = '1'
    .venv/Scripts/python.exe -m verification.factory10.ollama-refresh.probe scene-a1.jpg scene-a2.jpg scene-a3.jpg scene-b1.jpg scene-b2.jpg scene-b3.jpg
    if ($LASTEXITCODE -ne 0) { throw 'Cold and warm runtime verification failed' }

    # Use a private development manifest with gameplay jobs configured for qwen3-vl:2b-instruct.
    $refreshResults = 'D:/factory10-development/results-refresh-1'
    .venv/Scripts/python.exe verification/factory10/accept_release.py --mode development --hardware-profile rtx3050-4gib --ollama http://127.0.0.1:11435 --corpus D:/factory10-development/manifest.json --corpus-root D:/factory10-development --output $refreshResults
    if ($LASTEXITCODE -ne 0) { throw 'Factory worker media verification failed' }
    $jobs = @( (Get-Content -Raw (Join-Path $refreshResults 'results.json') | ConvertFrom-Json).jobs )
    foreach ($job in $jobs) {
        $completedVision = @($job.render.inference | Where-Object { $_.model_type -eq 'visual' -and $_.status -eq 'completed' })
        if (!$completedVision.Count) { throw "Factory job $($job.job) has no completed live visual call" }
    }
} finally {
    if ($refreshContainer) { docker stop $refreshContainer }
    docker start youtube-temka-ollama-1
}
```

Keep the JSON Lines probe output with the private development report. Each cycle requires schema-valid cold and warm reviews, one CUDA projector initialization during the cold request, continued model residency during the warm request, and a refresh log with its timeout and without stale-memory or watchdog warnings. The probe records first-response, wall, load and generation times. RAM and VRAM values are individual samples. Projector evidence comes from the CUDA backend line written by the visual encoder. [Pinned llama.cpp visual backend](https://github.com/ggml-org/llama.cpp/blob/b12177/tools/mtmd/clip.cpp) · [Pinned Ollama GPU discovery](https://github.com/ollama/ollama/blob/d63b702609c4300a2ca07be2bdb0adb9834725e5/discover/runner.go)

For each Factory job, also check `jobs[].render.inference` in `results.json` for a completed visual call and confirm the output and review evidence. A `READY` export can be produced after heuristic fallback. Use the separate held-out corpus and target-hardware procedure for release acceptance.
