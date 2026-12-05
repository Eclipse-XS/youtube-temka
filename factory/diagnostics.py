"""Sanitized, structured media-process failures suitable for authenticated UI/logs."""
import json
import os
import re
import shlex

COMMAND_MARKER='FACTORY_CHILD_COMMAND='
_PRIVATE_FLAGS={'-headers','--add-header','--http-header','--password','--username',
                '--proxy','--cookies','--cookies-from-browser','-cookies',
                '--client-certificate-key','--video-password'}


def sanitize(text):
    text=re.sub(r'\x1b\[[0-?]*[ -/]*[@-~]','',str(text))
    text=re.sub(r'(?i)\b(?:https?|rtmps?|rtsp|ftp|sftp|file)://[^\s\"\'<>]+','[URL_REDACTED]',text)
    text=re.sub(r'(?im)(authorization|proxy-authorization|cookie|set-cookie|x-api-key)[\"\']?\s*[:=][^\r\n]*',r'\1: [REDACTED]',text)
    text=re.sub(r'''(?i)\b(access_token|refresh_token|client_secret|password|api_key)["']?\s*[:=]\s*(?:["'][^"'\r\n]*["']|[^\s,;]+)''',r'\1=[REDACTED]',text)
    for key,value in os.environ.items():
        if len(value)>=8 and any(part in key.upper() for part in ('TOKEN','SECRET','PASSWORD','API_KEY')):
            text=text.replace(value,'[REDACTED]')
    return ''.join(c for c in text if c in '\n\r\t' or ord(c)>=32)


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
    if any(s in lower for s in ('connection reset','connection timed out','timed out','temporary failure in name resolution','server returned 5')):
        return 'NETWORK_TRANSIENT','Remote transfer interrupted; refresh source metadata and retry only this interval.',True
    if any(s in lower for s in ('requested format is not available','unknown encoder','encoder not found','unsupported codec','invalid data found')):
        return 'FORMAT_OR_CODEC','Selected format/codec could not be read; inspect source format or use a local upload.',False
    if 'no space left on device' in lower:
        return 'STORAGE_FULL','The child reported a full filesystem; inspect the affected mounted storage.',False
    if any(s in lower for s in ('does not resolve to a public address','unsafeurl','not a single video')):
        return 'SOURCE_REJECTED','Source failed the public-source safety check.',False
    return 'CHILD_FAILED','Inspect the saved sanitized child diagnostics; no automatic retry for an unknown failure.',False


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
