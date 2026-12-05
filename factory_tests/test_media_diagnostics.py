import json
import sys
from pathlib import Path

import pytest
from factory import media
from factory.diagnostics import MediaProcessError,DownloadLogger,sanitize,safe_command,classify


def test_diagnostics_redact_urls_headers_and_credentials(monkeypatch,capsys):
    monkeypatch.setenv('FACTORY_TOKEN','very-private-controller-token')
    raw='https://name:password@private.invalid/media?token=secret Authorization: Bearer hidden\nCookie: session=hidden\nvery-private-controller-token'
    clean=sanitize(raw)
    assert 'opaque-token-value' not in sanitize('{"access_token": "opaque-token-value"}')
    for secret in ('password@','private.invalid','token=secret','Bearer hidden','session=hidden','very-private-controller-token'):
        assert secret not in clean
    args=safe_command(['ffmpeg','-headers','Authorization: Bearer hidden\r\nCookie: value','--password=hidden','-i','https://private.invalid/x?sig=secret'])
    assert args[2]=='[REDACTED]' and args[3]=='--password=[REDACTED]' and args[-1]=='[URL_REDACTED]'
    DownloadLogger().debug("[debug] ffmpeg command line: ffmpeg -headers 'Authorization: Bearer hidden' -ss 346.35 -i 'https://private.invalid/x?sig=secret' out.mp4")
    output=capsys.readouterr().out
    assert '346.35' in output and 'hidden' not in output and 'private.invalid' not in output


def test_failed_child_retains_exit_code_and_sanitized_diagnostics(tmp_path,monkeypatch):
    monkeypatch.setattr(media,'preflight',lambda *_:None)
    target=tmp_path/'child.json'
    code="import sys; print('HTTP error 503 Service Unavailable at https://private.invalid/x?sig=secret',file=sys.stderr); sys.exit(37)"
    with pytest.raises(MediaProcessError) as failure:
        media.run([sys.executable,'-c',code],diagnostic_path=target)
    data=json.loads(target.read_text())
    assert data['exit_code']==37 and data['category']=='HTTP_503' and data['retryable']
    assert 'private.invalid' not in json.dumps(data) and 'sig=secret' not in str(failure.value)
    assert 'disk' not in str(failure.value).lower()


def test_deadline_kills_child_and_persists_actual_exit(tmp_path,monkeypatch):
    monkeypatch.setattr(media,'preflight',lambda *_:None)
    with pytest.raises(MediaProcessError) as failure:
        media.run([sys.executable,'-c','import time; time.sleep(10)'],timeout=.1,diagnostic_path=tmp_path/'timeout.json')
    assert failure.value.diagnostic['category']=='DEADLINE_EXCEEDED'
    assert failure.value.diagnostic['exit_code']!=0


@pytest.mark.parametrize('category,retryable,expected_calls',[('HTTP_503',True,2),('HTTP_403',False,1),('CHILD_FAILED',False,1)])
def test_retrieval_retries_only_confirmed_transient_errors_and_is_atomic(tmp_path,monkeypatch,category,retryable,expected_calls):
    monkeypatch.setattr(media,'preflight',lambda *_:None)
    monkeypatch.setattr(media,'local_source',lambda _:None)
    monkeypatch.setattr(media,'validate_url',lambda _:None)
    monkeypatch.setattr(media.time,'sleep',lambda _:None)
    monkeypatch.setattr(media,'validate_output',lambda path,duration: {'validated':Path(path).read_bytes()==b'complete'})
    target=tmp_path/'selected-3.mp4';calls=[]
    def run(args,*a,**kw):
        calls.append(list(args));path=Path(args[4]);path.write_bytes(b'partial' if len(calls)==1 else b'complete')
        if len(calls)==1:raise MediaProcessError({'category':category,'retryable':retryable,'exit_code':1,'action':'fixture'})
    monkeypatch.setattr(media,'run',run)
    if retryable:
        assert media.download('https://www.youtube.com/watch?v=fixture',target,346.35,392.21,480)==target
        assert target.read_bytes()==b'complete' and calls[0][4]!=calls[1][4]
    else:
        with pytest.raises(MediaProcessError) as failure:media.download('https://www.youtube.com/watch?v=fixture',target,346.35,392.21,480)
        assert failure.value.diagnostic['interval']==[346.35,392.21]
        assert not target.exists()
    assert len(calls)==expected_calls
    assert all(command[5:7]==['346.35','392.21'] for command in calls)
    assert any(p.read_bytes()==b'partial' for p in tmp_path.glob('.*.mp4'))


def test_disk_and_safety_failures_are_not_misclassified_as_network():
    assert classify('No space left on device')[0]=='STORAGE_FULL'
    assert not classify('does not resolve to a public address')[2]
    assert classify('Conversion failed')[0]=='CHILD_FAILED'
