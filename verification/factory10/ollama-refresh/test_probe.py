from importlib import import_module
import json

import httpx
import pytest


probe = import_module('verification.factory10.ollama-refresh.probe')
PATCHED_REFRESH = 'level=DEBUG msg="refreshing free memory" timeout=15s'
CUDA_PROJECTOR = 'clip_ctx: CLIP using CUDA0 backend'


def test_log_evidence_requires_visual_backend_and_patched_discovery():
    evidence = probe.log_evidence(PATCHED_REFRESH + '\n' + CUDA_PROJECTOR, 'model still loaded')
    assert evidence['failures'] == []
    assert evidence['cold_projector_backends'] == ['CUDA0']
    assert evidence['warm_projector_backends'] == []


@pytest.mark.parametrize(('cold_logs', 'warm_logs'), [
    (PATCHED_REFRESH + '\ngpu memory free=3962 MiB\nrunner using CUDA', ''),
    (PATCHED_REFRESH + '\nclip_ctx: CLIP using CPU backend\nrunner using CUDA', ''),
    (PATCHED_REFRESH + '\n' + CUDA_PROJECTOR + '\nusing old values', ''),
    (PATCHED_REFRESH + '\n' + CUDA_PROJECTOR, CUDA_PROJECTOR),
    ('refreshing free memory\n' + CUDA_PROJECTOR, ''),
])
def test_rejects_ambiguous_cpu_stale_or_reloaded_projector(cold_logs, warm_logs):
    assert probe.log_evidence(cold_logs, warm_logs)['failures']


def test_refuses_reused_frame_across_cold_and_warm_sequences(tmp_path):
    files = []
    for index in range(6):
        image = tmp_path / f'frame-{index}.jpg'
        image.write_bytes(str(index % 3).encode())
        files.append(image)
    with pytest.raises(ValueError, match='identical JPEG'):
        probe.inputs(files)


def test_paired_probe_uses_distinct_inputs_and_reports_runtime_metrics(tmp_path, monkeypatch, capsys):
    files = []
    for index in range(6):
        image = tmp_path / f'frame-{index}.jpg'
        image.write_bytes(str(index).encode())
        files.append(image)
    cold, warm = probe.inputs(files)
    review = {'category': 'unknown_event', 'observation': 'Scene change', 'setup': 'Scene',
              'trigger_frame': None, 'payoff_frame': None, 'evidence_frames': [1],
              'comprehensible_without_speech': False, 'uncertain': True}
    resident = {'name': probe.MODEL, 'digest': probe.DIGEST, 'size': 2, 'size_vram': 1}
    generated = []
    active = []

    def endpoint(request):
        if request.url.path == '/api/ps':
            return httpx.Response(200, json={'models': active})
        payload = json.loads(request.content)
        if payload.get('keep_alive') == 0:
            active.clear()
            return httpx.Response(200)
        generated.append(payload['images'])
        active[:] = [resident]
        body = [json.dumps({'response': json.dumps(review), 'done': False}),
                json.dumps({'done': True, 'load_duration': 100, 'prompt_eval_duration': 200,
                            'eval_duration': 300, 'total_duration': 600})]
        return httpx.Response(200, text='\n'.join(body))

    def docker(*args):
        if args[0] == 'logs':
            return PATCHED_REFRESH + '\n' + CUDA_PROJECTOR if '--until' in args else ''
        return '31'

    monkeypatch.setattr(probe, 'docker', docker)
    with httpx.Client(transport=httpx.MockTransport(endpoint)) as client:
        assert probe.probe_cycle(client, 'isolated', 1, cold, warm)
    result = json.loads(capsys.readouterr().out)
    assert generated == [cold[0]['images'], warm[0]['images']]
    assert set(result['cold']['frame_sha256']).isdisjoint(result['warm']['frame_sha256'])
    assert result['cold']['first_response_seconds'] is not None
    assert result['cold']['language_model_residency'] == resident
    assert result['runtime']['cold_projector_backends'] == ['CUDA0']
