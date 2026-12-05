"""Sanitized, structured diagnostics, error taxonomy, and exportable reports."""
import json
import os
import re
import shlex
import time

COMMAND_MARKER='FACTORY_CHILD_COMMAND='
_PRIVATE_FLAGS={'-headers','--add-header','--http-header','--password','--username',
                '--proxy','--cookies','--cookies-from-browser','-cookies',
                '--client-certificate-key','--video-password'}
SYSTEMIC_CODES={'STORAGE_FULL','MEMORY_EXHAUSTED','GPU_EXHAUSTED','SOURCE_CHANGED','OPERATOR_CANCELLED'}


def sanitize(text):
    text=re.sub(r'\x1b\[[0-?]*[ -/]*[@-~]','',str(text))
    text=re.sub(r'(?i)\b(?:https?|rtmps?|rtsp|ftp|sftp|file)://[^\s\"\'<>]+','[URL_REDACTED]',text)
    text=re.sub(r'(?im)(authorization|proxy-authorization|cookie|set-cookie|x-api-key)[\"\']?\s*[:=][^\r\n]*',r'\1: [REDACTED]',text)
    text=re.sub(r'''(?i)\b(access_token|refresh_token|client_secret|password|api_key)["']?\s*[:=]\s*(?:["'][^"'\r\n]*["']|[^\s,;]+)''',r'\1=[REDACTED]',text)
    for key,value in os.environ.items():
        if len(value)>=8 and any(part in key.upper() for part in ('TOKEN','SECRET','PASSWORD','API_KEY')):
            text=text.replace(value,'[REDACTED]')
    return ''.join(c for c in text if c in '\n\r\t' or ord(c)>=32)


def sanitize_obj(value):
    if isinstance(value,str):
        return sanitize(value)
    if isinstance(value,list):
        return [sanitize_obj(item) for item in value]
    if isinstance(value,dict):
        out={}
        for k,v in value.items():
            kl=str(k).lower()
            if any(secret in kl for secret in ('token','secret','password','cookie','session','authorization','credential')):
                out[k]='[REDACTED]'
            else:
                out[k]=sanitize_obj(v)
        return out
    return value


def safe_command(args):
    result=[];private=False
    for arg in args:
        arg=str(arg)
        if private:result.append('[REDACTED]');private=False;continue
        flag=arg.split('=',1)[0].lower()
        if flag in _PRIVATE_FLAGS:
            if '=' in arg:result.append(arg.split('=',1)[0]+'=[REDACTED]')
            else:result.append(arg);private=True
        else:result.append(sanitize(arg))
    return result


def classify(text):
    lower=text.lower()
    for code in (403,401,404,408,429,500,502,503,504):
        if re.search(r'http[^\n]{0,30}\b'+str(code)+r'\b',lower):
            retry=code in (408,429,500,502,503,504)
            action=('Remote server temporarily unavailable; retrying only this interval is safe.' if retry else
                    'Source access was denied; verify authorization or upload the source.' if code in (401,403) else
                    'Requested source or segment is unavailable; verify the source interval.')
            return f'HTTP_{code}',action,retry
    if 'invalid_grant' in lower or 'token has been expired or revoked' in lower:
        return 'AUTH_EXPIRED','OAuth refresh token expired or revoked; renew credentials using the existing OAuth client.',False
    if 'quotaexceeded' in lower or 'dailylimitexceeded' in lower:
        return 'QUOTA_EXHAUSTED','Remote API quota is exhausted; wait for quota reset before retrying.',True
    if any(s in lower for s in ('connection reset','connection timed out','timed out','temporary failure in name resolution','server returned 5')):
        return 'NETWORK_TRANSIENT','Remote transfer interrupted; refresh source metadata and retry only this interval.',True
    if any(s in lower for s in ('requested format is not available','unknown encoder','encoder not found','unsupported codec','invalid data found')):
        return 'FORMAT_OR_CODEC','Selected format/codec could not be read; inspect source format or use a local upload.',False
    if 'no space left on device' in lower or 'free-space reserve' in lower:
        return 'STORAGE_FULL','The child reported a full filesystem; inspect the affected mounted storage.',False
    if 'out of memory' in lower or 'cuda out of memory' in lower or 'alloc' in lower and 'vram' in lower:
        return 'GPU_EXHAUSTED' if 'cuda' in lower or 'vram' in lower else 'MEMORY_EXHAUSTED','Available memory was exhausted; close competing workloads or reduce resolution/model size.',False
    if any(s in lower for s in ('does not resolve to a public address','unsafeurl','not a single video')):
        return 'SOURCE_REJECTED','Source failed the public-source safety check.',False
    return 'CHILD_FAILED','Inspect the saved sanitized child diagnostics; no automatic retry for an unknown failure.',False


def classify_exception(error, stage='processing'):
    """Produce a structured, honest failure classification distinguishing confirmed vs unknown causes."""
    if isinstance(error, MediaProcessError):
        d=dict(error.diagnostic)
        code=d.get('category','CHILD_FAILED')
        return {
            'code':code,
            'confidence':'confirmed' if code!='CHILD_FAILED' else 'unknown',
            'retryable':bool(d.get('retryable',False)),
            'action':d.get('action','Inspect saved sanitized diagnostics before retrying.'),
            'message':sanitize(str(error))[:500],
            'diagnostic':sanitize_obj(d),
        }
    text=sanitize(str(error))
    code,action,retryable=classify(text)
    if code!='CHILD_FAILED':
        return {'code':code,'confidence':'confirmed','retryable':retryable,'action':action,'message':text[:500]}
    name=type(error).__name__
    if hasattr(error,'code') and isinstance(getattr(error,'code'),str):
        return {
            'code':error.code,
            'confidence':'confirmed',
            'retryable':bool(getattr(error,'retryable',False)),
            'action':'Inspect the failed operation and retry only the affected step.',
            'message':text[:500],
        }
    if isinstance(error, TimeoutError):
        return {'code':'MODEL_TIMEOUT' if stage in ('highlights','hooks','metadata') else 'DEADLINE_EXCEEDED',
                'confidence':'confirmed','retryable':True,
                'action':'Operation timed out; check service load and retry.',
                'message':text[:500]}
    if isinstance(error, ValueError):
        return {'code':'INVALID_CONFIG','confidence':'probable','retryable':False,
                'action':'Correct the invalid input or configuration before retrying.',
                'message':text[:500]}
    return {
        'code':'RENDER_FAILED' if stage=='rendering' else 'RETRIEVAL_FAILED' if stage=='retrieval' else 'STAGE_FAILED',
        'confidence':'unknown',
        'retryable':False,
        'action':'Inspect sanitized operation logs and retry the failed step.',
        'message':f'{name}: {text}'[:500] if text else f'{name} in {stage}',
    }


def diagnostic_report(job, events=(), operations=()):
    """Build an exportable, strictly sanitized diagnostic bundle for an operator."""
    result=job.get('result') or {}
    outputs=result.get('outputs') or []
    clip_tasks=result.get('clip_tasks') or {}
    failed_ops=[op for op in operations if op.get('status')=='failed']
    return {
        'schema_version':1,
        'generated_at':time.time(),
        'job_id':job.get('id'),
        'state':job.get('state'),
        'workflow':(job.get('request') or {}).get('workflow') or (job.get('request') or {}).get('mode'),
        'worker':job.get('worker'),
        'created':job.get('created'),
        'last_seen':job.get('seen'),
        'error':sanitize(job['error']) if job.get('error') else None,
        'failure':sanitize_obj(result.get('failure')),
        'process_failure':sanitize_obj(result.get('process_failure')),
        'progress':{
            'planned_outputs':result.get('planned_outputs',result.get('clips_total')),
            'validated_outputs':result.get('validated_outputs',len(outputs)),
            'failed_outputs':result.get('failed_outputs',len(result.get('failed_clips') or [])),
            'partial_completion':bool(result.get('partial_completion')),
            'delivery_state':result.get('delivery_state'),
            'analysis_outcome':result.get('analysis_outcome'),
        },
        'preserved_artifacts':[
            {'name':o.get('name'),'output_hash':o.get('output_hash'),'validated':bool((o.get('validation') or {}).get('validated'))}
            for o in outputs
        ],
        'clip_tasks':sanitize_obj(clip_tasks),
        'stages':sanitize_obj(job.get('stages') or []),
        'failed_operations':sanitize_obj(failed_ops[:50]),
        'recent_events':sanitize_obj(list(events)[:50]),
    }


class MediaProcessError(RuntimeError):
    def __init__(self,diagnostic):
        self.diagnostic=diagnostic
        super().__init__()

    def __str__(self):
        d=self.diagnostic
        span=d.get('interval');prefix=f"Video retrieval {span[0]:.2f}-{span[1]:.2f}s: " if span else ''
        nested=f"; FFmpeg exit {d['ffmpeg_exit_code']}" if d.get('ffmpeg_exit_code') is not None else ''
        return prefix+f"{d.get('category','CHILD_FAILED')} (child exit {d.get('exit_code')}{nested}). {d.get('action','Inspect saved sanitized diagnostics.')}"


class DownloadLogger:
    def debug(self,message):
        match=re.search(r'\b(?:ffmpeg|avconv) command line: (.*)',message,re.S)
        if match:
            try:args=shlex.split(match.group(1))
            except ValueError:args=[sanitize(match.group(1))]
            print(COMMAND_MARKER+json.dumps(safe_command(args)),flush=True)
        elif not message.startswith('[debug]'):
            print(sanitize(message),flush=True)

    def info(self,message):print(sanitize(message),flush=True)
    def warning(self,message):print(sanitize(message),flush=True)
    def error(self,message):print(sanitize(message),flush=True)
