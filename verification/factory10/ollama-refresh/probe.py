"""Probe cold loads and different-input warm requests in isolated Ollama."""
import argparse
import base64
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess
import time

import httpx

from factory.inference import stream_generation
from factory.visual_review import VisualReview, review_payload

MODEL = 'qwen3-vl:2b-instruct'
DIGEST = 'afc393e3572c07db0bc84aa460d928a16c75f3fbb9ca9e0dccc4fbd2dafb573e'
SOURCE_REVISION = 'd63b702609c4300a2ca07be2bdb0adb9834725e5'
VERSION = '0.40.16'
BASE = 'http://127.0.0.1:11435/api'
REQUEST_SECONDS = 90
PROJECTOR_BACKEND = re.compile(r'\bCLIP using ([\w-]+) backend\b', re.IGNORECASE)
REFRESH_TIMEOUT = re.compile(r'\btimeout=|"timeout"\s*:')
LOG_MARKERS = ('refreshing free memory', 'using old values', 'watchdog timed out',
               'clip using', 'gpu memory', 'offloaded')


def docker(*args):
    return subprocess.check_output(['docker', *args], text=True, stderr=subprocess.STDOUT, timeout=15)


def image_identity(container):
    identity = docker('inspect', '--type', 'container', '--format',
                      '{{.Image}}|{{index .Config.Labels "org.opencontainers.image.revision"}}|'
                      '{{index .Config.Labels "io.factory10.ollama-refresh"}}', container).strip().split('|')
    if len(identity) != 3 or identity[1:] != [SOURCE_REVISION, 'deadline-v1']:
        raise RuntimeError('Container was not built from the labeled refresh experiment')
    if docker('port', container, '11434/tcp').strip() != '127.0.0.1:11435':
        raise RuntimeError('Experimental container must expose only 127.0.0.1:11435')
    return identity[0]


def inputs(paths):
    images = [path.read_bytes() for path in paths]
    fingerprints = [sha256(image).hexdigest() for image in images]
    if set(fingerprints[:3]) & set(fingerprints[3:]):
        raise ValueError('The cold and warm frame sequences must not share an identical JPEG')
    encoded = [base64.b64encode(image).decode() for image in images]
    return [(review_payload(MODEL, encoded[:3], 'en'), fingerprints[:3]),
            (review_payload(MODEL, encoded[3:], 'en'), fingerprints[3:])]


def models(client):
    response = client.get(BASE+'/ps', timeout=2)
    response.raise_for_status()
    return response.json()['models']


def unload(client):
    client.post(BASE+'/generate', json={'model': MODEL, 'keep_alive': 0}, timeout=10).raise_for_status()
    deadline = time.monotonic() + 10
    while models(client):
        if time.monotonic() >= deadline:
            raise RuntimeError('Runner did not unload')
        time.sleep(.25)


def placement(client):
    active = models(client)
    if len(active) != 1 or active[0].get('name') != MODEL or active[0].get('digest') != DIGEST:
        raise RuntimeError('Expected one resident model with the pinned digest')
    return {key: active[0].get(key) for key in ('name', 'digest', 'size', 'size_vram')}


def generation(client, frames):
    payload, fingerprints = frames
    started = time.monotonic()
    first_response = None

    def activity(_):
        nonlocal first_response
        if first_response is None:
            first_response = round(time.monotonic() - started, 3)

    response = stream_generation(client, BASE+'/generate', payload, activity, started + REQUEST_SECONDS).json()
    seconds = time.monotonic() - started
    if seconds > REQUEST_SECONDS:
        raise RuntimeError('Request exceeded the 90 second wall-time budget')
    review = VisualReview.model_validate_json(response['response'], context={'frame_count': len(fingerprints)})
    timings = {}
    for key in ('load_duration', 'prompt_eval_duration', 'eval_duration', 'total_duration'):
        value = response.get(key)
        if not isinstance(value, int) or value < 0:
            raise RuntimeError(f'Ollama did not report valid {key}')
        timings[key.removesuffix('_duration')+'_seconds'] = round(value / 1e9, 6)
    return {'frame_sha256': fingerprints, 'wall_seconds': round(seconds, 3),
            'first_response_seconds': first_response, **timings,
            'prompt_eval_count': response.get('prompt_eval_count'), 'eval_count': response.get('eval_count'),
            'result': review.model_dump(), 'language_model_residency': placement(client)}


def log_evidence(cold_logs, warm_logs):
    cold_backends = PROJECTOR_BACKEND.findall(cold_logs)
    warm_backends = PROJECTOR_BACKEND.findall(warm_logs)
    cold_refresh = any('refreshing free memory' in line.lower() and REFRESH_TIMEOUT.search(line)
                       for line in cold_logs.splitlines())
    combined = (cold_logs + '\n' + warm_logs).lower()
    stale = 'using old values' in combined or 'watchdog timed out' in combined
    failures = []
    if len(cold_backends) != 1 or not re.fullmatch(r'CUDA\d*', cold_backends[0], re.IGNORECASE):
        failures.append('cold CUDA projector initialization was not confirmed')
    if warm_backends:
        failures.append('warm request initialized a projector again')
    if not cold_refresh or stale:
        failures.append('fresh GPU discovery with the patched timeout was not confirmed')
    return {'cold_projector_backends': cold_backends, 'warm_projector_backends': warm_backends,
            'cold_refresh_observed': cold_refresh, 'stale_discovery_observed': stale,
            'failures': failures,
            'log_lines': [line for line in (cold_logs + '\n' + warm_logs).splitlines()
                          if any(marker in line.lower() for marker in LOG_MARKERS)]}


def probe_cycle(client, container, cycle, cold_frames, warm_frames):
    unload(client)
    free_before = docker('exec', container, 'nvidia-smi', '--query-gpu=memory.free',
                         '--format=csv,noheader,nounits').strip()
    cold_start = datetime.now(timezone.utc).isoformat()
    report = {'cycle': cycle, 'gpu_free_before_mib': free_before}
    warm_start = None
    try:
        report['cold'] = generation(client, cold_frames)
        warm_start = datetime.now(timezone.utc).isoformat()
        report['warm'] = generation(client, warm_frames)
        if report['warm']['language_model_residency'] != report['cold']['language_model_residency']:
            raise RuntimeError('Model residency changed during the warm request')
        report['container_ram_after_requests'] = docker('stats', '--no-stream', '--format', '{{.MemUsage}}', container).strip()
        report['gpu_used_after_requests_mib'] = docker('exec', container, 'nvidia-smi', '--query-gpu=memory.used',
                                                     '--format=csv,noheader,nounits').strip()
    except (httpx.HTTPError, KeyError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        report['request_error'] = str(error)
    cold_until = warm_start or datetime.now(timezone.utc).isoformat()
    cold_logs = docker('logs', '--since', cold_start, '--until', cold_until, container)
    warm_logs = docker('logs', '--since', warm_start, container) if warm_start else ''
    report['runtime'] = log_evidence(cold_logs, warm_logs)
    passed = 'request_error' not in report and not report['runtime']['failures']
    print(json.dumps({**report, 'passed': passed}), flush=True)
    return passed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('images', type=Path, nargs=6, metavar='JPEG',
                        help='Two sets of three chronological JPEGs from authorized, distinct sequences')
    parser.add_argument('--container', default='factory10-ollama-refresh')
    parser.add_argument('--cycles', type=int, default=2, help='Number of independent cold+warm cycles (default 2)')
    args = parser.parse_args()
    if args.cycles < 1:
        parser.error('--cycles must be >= 1')
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*',args.container):
        parser.error('Invalid experimental container name')
    try:
        first, second = inputs(args.images)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    identity = image_identity(args.container)
    with httpx.Client(timeout=REQUEST_SECONDS, trust_env=False) as client:
        tags = client.get(BASE+'/tags')
        tags.raise_for_status()
        if not any(m['name'] == MODEL and m['digest'] == DIGEST for m in tags.json()['models']):
            raise RuntimeError('Expected existing Instruct artifact is missing')
        version = client.get(BASE+'/version')
        version.raise_for_status()
        if version.json()['version'] != VERSION:
            raise RuntimeError('Unexpected experimental server version')
        print(json.dumps({'image_id': identity, 'source_revision': SOURCE_REVISION,
                          'ollama_version': VERSION, 'model': MODEL, 'model_digest': DIGEST}), flush=True)
        all_passed = True
        try:
            for c in range(1, args.cycles + 1):
                cold_seq, warm_seq = (first, second) if c % 2 == 1 else (second, first)
                if not probe_cycle(client, args.container, c, cold_seq, warm_seq):
                    all_passed = False
        finally:
            unload(client)
    return 0 if all_passed else 1


if __name__ == '__main__':
    raise SystemExit(main())
