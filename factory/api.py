import asyncio
from contextlib import asynccontextmanager
from hashlib import sha256
import hmac
import json
import os
from pathlib import Path
import threading
import time
import uuid
import re
import mimetypes
from typing import Annotated, Literal
from fastapi import FastAPI, Request, HTTPException, UploadFile, File, Form, Header
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field
from . import config, store, media
from .brand_kits import apply_kit, router as brand_kits_router
from .content_profiles import apply_profile, router as content_profiles_router
from .models import JobRequest, TimelineCaptionTrack, TimelineCard, TimelineEffect, TimelineHook, TimelineSound
from .resources import preflight, usage


@asynccontextmanager
async def lifespan(app):
    config.initialize()
    from .worker import local_loop
    stop=threading.Event()
    if os.environ.get('FACTORY_LOCAL_WORKER','1')=='1':
        thread=threading.Thread(target=local_loop,args=(stop,),daemon=True)
        thread.start()
        app.state.local_worker=thread
    if os.environ.get('FACTORY_PUBLISHER','1')=='1':
        from .publisher import loop
        app.state.publisher=threading.Thread(target=loop,args=(stop,),daemon=True)
        app.state.publisher.start()
    if os.environ.get('FACTORY_ANALYTICS','1')=='1':
        from .analytics import loop as analytics_loop
        app.state.analytics=threading.Thread(target=analytics_loop,args=(stop,),daemon=True)
        app.state.analytics.start()
    yield
    stop.set()
    for name in ('local_worker','publisher','analytics'):
        thread=getattr(app.state,name,None)
        if thread:thread.join(timeout=5)


app=FastAPI(title='AI Content Factory',lifespan=lifespan)
app.include_router(brand_kits_router)
app.include_router(content_profiles_router)


def drive_is_configured():
    standard=os.environ.get('DRIVE_TOKEN_FILE','')
    legacy=[os.environ.get('DRIVE_OAUTH_CLIENT_FILE',''),os.environ.get('DRIVE_OAUTH_TOKEN_FILE','')]
    return bool((standard and Path(standard).is_file()) or all(p and Path(p).is_file() for p in legacy))


@app.middleware('http')
async def authenticate(request, call_next):
    from fastapi.responses import JSONResponse
    if request.url.path not in ('/health','/api/session'):
        provided=request.headers.get('Authorization','').removeprefix('Bearer ') or request.cookies.get('factory_session','')
        if len(config.TOKEN)<32:
            return JSONResponse({'detail':'Set FACTORY_TOKEN to a random secret of at least 32 characters before using this controller'},status_code=503)
        if not hmac.compare_digest(provided,config.TOKEN):
            return JSONResponse({'detail':'Controller authentication required'},status_code=401)
    return await call_next(request)


@app.get('/health')
def health():
    worker=getattr(app.state,'local_worker',None)
    if worker is not None and not worker.is_alive():raise HTTPException(503,'Local processing worker stopped; inspect controller logs')
    return {'status':'ok','configured':len(config.TOKEN)>=32,'worker_alive':worker is None or worker.is_alive()}


class Login(BaseModel):
    token: str = Field(max_length=256)


@app.get('/api/readiness')
def deployment_readiness():
    from .deployment import readiness
    result=readiness()
    result['services']={}
    for name in ('local_worker','publisher','analytics'):
        thread=getattr(app.state,name,None)
        result['services'][name]='RUNNING' if thread and thread.is_alive() else 'DISABLED_OR_STOPPED'
    return result


@app.post('/api/session')
def login(body:Login):
    from fastapi.responses import JSONResponse
    if len(config.TOKEN)<32 or not hmac.compare_digest(body.token,config.TOKEN):
        raise HTTPException(401,'Invalid controller token or controller not configured')
    response=JSONResponse({'authenticated':True})
    response.set_cookie('factory_session',body.token,httponly=True,samesite='strict',secure=os.environ.get('FACTORY_HTTPS')=='1')
    return response


@app.delete('/api/session')
def logout():
    from fastapi.responses import JSONResponse
    response=JSONResponse({'authenticated':False})
    response.delete_cookie('factory_session')
    return response


@app.get('/api/settings')
def settings():
    from .model_setup import status
    from .publisher import channels
    from .tts import status as tts_status
    return {'storage':usage(),'workers':store.workers(),'channels':channels(),'drive_configured':drive_is_configured(),'inference_mode':os.environ.get('OLLAMA_GPU_LAYERS','0'),'ollama_model':config.MODEL,'whisper_model':config.ASR_MODEL,'model_setup':status(),'tts':tts_status(),'publishing':{'enabled':bool(list(Path(os.environ.get('YOUTUBE_TOKEN_DIR','secrets/youtube')).glob('*.json'))),'state':'CONNECTED' if channels() else 'YOUTUBE_AUTH_REQUIRED','reason':'Use the one-time Desktop OAuth consent, discover the channel, then approve a versioned publishing draft. Public publishing requires explicit channel authorization.'},'limits':{'interval_minutes':1440,'audio_chunk_minutes':config.AUDIO_CHUNK_SECONDS/60,'concurrent_jobs':1},'notes':['Smart Crop samples faces on CPU; no-face footage falls back to a blurred background.','GPU inference is sequential; CPU/int8 is the default.','Remote workers process URL jobs with Drive enabled; uploaded local sources stay on controller.','Failed/cancelled scratch workspaces expire after 72 hours; running jobs are excluded.']}


@app.post('/api/settings/check-ollama')
def check_ollama():
    import httpx
    try:
        response=httpx.get(config.OLLAMA+'/api/tags',timeout=5,trust_env=False)
        response.raise_for_status()
        found=config.MODEL in [m['name'] for m in response.json()['models']]
        return {'available':found,'action':None if found else 'ollama pull '+config.MODEL}
    except (httpx.HTTPError,KeyError,ValueError):
        return {'available':False,'action':'Start Ollama, then run: ollama pull '+config.MODEL}


@app.post('/api/tts/setup')
def tts_setup():
    from .tts import setup,status
    if not status()['runtime']:raise HTTPException(409,'Rebuild with WITH_TTS=1 for optional narration. Original audio works without it.')
    return setup()


class VoicePreview(BaseModel):
    voice:str=Field(pattern=r'^(af_heart|af_bella|am_michael|ef_dora|em_alex)$')


@app.post('/api/tts/preview')
def voice_preview(body:VoicePreview):
    from .tts import synthesize,VOICES
    language=VOICES[body.voice]
    text='A clear, friendly voice for your next video.' if language=='en' else 'Una voz clara y agradable para tu próximo vídeo.'
    folder=config.DATA/'voice-previews';folder.mkdir(parents=True,exist_ok=True)
    path=folder/(body.voice+'.wav')
    from .heavy import HEAVY_LOCK
    if not HEAVY_LOCK.acquire(False):raise HTTPException(409,'Processing slot busy; try the voice preview after the current task')
    try:
        if not path.is_file():synthesize(text,body.voice,1,language,path)
    except (ValueError,RuntimeError) as error:raise HTTPException(409,str(error)) from None
    finally:HEAVY_LOCK.release()
    return {'url':'/api/tts/previews/'+body.voice+'.wav'}


@app.get('/api/tts/previews/{name}')
def voice_file(name:str):
    from .tts import VOICES
    if name not in [v+'.wav' for v in VOICES]:raise HTTPException(404,'Unknown voice')
    path=config.DATA/'voice-previews'/name
    if not path.is_file():raise HTTPException(404,'Generate the preview first')
    return FileResponse(path,media_type='audio/wav')


@app.post('/api/settings/setup-model')
def setup_model():
    from .model_setup import start
    return start()


class Models(BaseModel):
    ollama_model:str=Field(pattern=r'^[A-Za-z0-9][A-Za-z0-9._:/-]{0,99}$')
    whisper_model:str=Field(pattern=r'^(tiny|base|small|medium|large-v3|large-v3-turbo)$')


@app.post('/api/settings/models')
def configure_models(body:Models):
    from .model_setup import _lock
    from jsonfile import write_json_atomic
    if _lock.locked():
        raise HTTPException(409,'Wait for the active model setup to finish')
    config.initialize()
    write_json_atomic(config.DATA/'settings.json',body.model_dump())
    config.MODEL=body.ollama_model
    config.ASR_MODEL=body.whisper_model
    return {'saved':True,'action':'Check availability or download the configured model. Existing jobs retain their model selection.'}


@app.post('/api/settings/check-drive')
def check_drive():
    from .drive import Drive, BASE
    try:
        drive=Drive()
        try:
            drive.request('GET',BASE+'/about',params={'fields':'storageQuota'})
        finally:
            drive.close()
        return {'authorized':True}
    except (ValueError,KeyError,OSError):
        raise HTTPException(409,'Drive authorization unavailable. Configure the existing authorized-user JSON with Drive scope; original credential files are not modified.') from None


class Source(BaseModel):
    source:str=Field(max_length=2048)


@app.post('/api/probe')
def probe(body:Source):
    try:
        return media.probe(body.source)
    except Exception:
        raise HTTPException(400,'Source cannot be probed. Use a completed public YouTube/Twitch VOD or a valid uploaded video; verify network access.') from None


@app.post('/api/uploads')
async def upload(file:UploadFile=File(...), rights_confirmed:bool=Form(...), background:bool=Form(False),music:bool=Form(False),logo:bool=Form(False),license:str=Form('Operator-confirmed rights; license documentation not supplied'),category:str=Form('custom')):
    if not rights_confirmed:
        raise HTTPException(422,'Source/background rights confirmation is required')
    suffix=Path(file.filename or '').suffix.lower()
    if sum((background,music,logo))>1:raise HTTPException(422,'Choose only one asset type')
    if suffix not in (('.png',) if logo else (('.mp3','.wav','.mp4') if music else ('.mp4','.mkv','.mov'))) or (background and suffix!='.mp4'):
        raise HTTPException(422,'Upload MP4/MKV/MOV; backgrounds must be MP4')
    folder=config.DATA/'logos' if logo else (config.DATA/'music' if music else ((config.DATA/'backgrounds') if background else config.SCRATCH/'uploads'))
    folder.mkdir(parents=True,exist_ok=True)
    name=uuid.uuid4().hex+suffix
    target=folder/name
    try:
        with target.open('xb') as output:
            while chunk:=await file.read(1024*1024):
                preflight(len(chunk))
                if target.stat().st_size+len(chunk)>2*1024**3:
                    raise ValueError('Upload exceeds 2 GB; use a bounded source URL or a smaller file')
                output.write(chunk)
        if not background and not music and not logo:
            metadata=media.probe('upload:'+name)
        else:
            metadata=None
            from .library import register
            name,duplicate=register(target,'logos' if logo else ('music' if music else 'backgrounds'),license[:1000],'Operator upload',category[:80])
    except Exception:
        target.unlink(missing_ok=True)
        raise HTTPException(400,'Upload failed validation or exceeded available storage') from None
    finally:
        await file.close()
    return {'source':'upload:'+name,'name':name,'metadata':metadata,'duplicate':duplicate if background or music or logo else False}


@app.get('/api/library')
def library():
    from .library import entries
    return entries()


@app.post('/api/library/bootstrap')
def starter_library():
    from .library import bootstrap
    from .heavy import HEAVY_LOCK
    if not HEAVY_LOCK.acquire(False):raise HTTPException(409,'Wait for the current heavy task before creating starter assets')
    try:return bootstrap()
    finally:HEAVY_LOCK.release()


@app.get('/api/library/{kind}/{name}')
def library_file(kind:str,name:str):
    from .assets import asset_path
    try:return FileResponse(asset_path(kind,name))
    except ValueError as error:raise HTTPException(404,str(error)) from None


@app.get('/api/library/{kind}/{name}/frame')
def library_frame(kind:str,name:str):
    from .assets import asset_path
    from .heavy import HEAVY_LOCK
    try:source=asset_path(kind,name)
    except ValueError as error:raise HTTPException(404,str(error)) from None
    folder=config.DATA/'asset-previews';folder.mkdir(parents=True,exist_ok=True)
    target=folder/(kind+'-'+name+'.jpg')
    if not target.is_file():
        if not HEAVY_LOCK.acquire(False):raise HTTPException(409,'Preview waits for the active processing task')
        try:
            temporary=target.with_suffix('.part.jpg')
            try:
                media.run([media.ffmpeg(),'-hide_banner','-loglevel','error','-y','-threads','1','-i',str(source),'-vf','scale=270:-2','-frames:v','1','-threads','1',str(temporary)],timeout=30)
                temporary.replace(target)
            finally:temporary.unlink(missing_ok=True)
        finally:HEAVY_LOCK.release()
    return FileResponse(target)


@app.get('/api/backgrounds')
def backgrounds():
    return [p.name for p in (config.DATA/'backgrounds').glob('*.mp4')]


@app.get('/api/source-preview/{name}')
def source_preview(name:str):
    try:
        path=media.local_source('upload:'+name)
        return FileResponse(path)
    except ValueError as error:raise HTTPException(404,str(error)) from None


@app.get('/api/assets/music')
def music_assets():
    return [p.name for p in (config.DATA/'music').glob('*') if p.suffix in ('.mp3','.wav','.mp4')]


@app.post('/api/preflight')
def preflight_job(body: JobRequest):
    import math
    from .models import CompilationSource
    from .signals import MAX_WINDOWS, WINDOW_SECONDS
    from .timeline import story_part_count

    body = apply_profile(body)
    body = apply_kit(body)
    sources = body.sources or [CompilationSource(source=body.source,start=body.start,end=body.end)]
    checked = []
    for index, item in enumerate(sources,1):
        record = {'source_id':item.source_id or f'source-{index}'}
        try:
            data = media.probe(item.source)
            end = min(data['duration'], item.end or data['duration'])
            span = end-item.start
            if not 0 < span <= 86400:
                raise ValueError('Choose a selected range of up to 24 hours inside the source')
            if body.resolution != 'best' and data['platform']!='local' and not any(r<=body.resolution for r in data['resolutions']):
                raise ValueError('No source format matches the selected input resolution')
            if body.workflow=='story':
                overlap = body.series_overlap
                min_c = max(1, math.ceil((span - overlap) / (body.maximum - overlap) - 1e-9))
                max_c = min(100, math.floor((span - overlap) / (body.minimum - overlap) + 1e-9))
                record['story_range'] = {'min': min_c, 'max': max_c, 'feasible': min_c <= max_c}
                record['story_count'] = story_part_count(body,span)
            if any(b>end for _,b in body.intervals):
                raise ValueError('A manual interval extends beyond the source')
            if any(b>end for _,b in item.exclude):
                raise ValueError('An excluded interval extends beyond the source')
            windows=math.ceil(span/WINDOW_SECONDS)
            if not body.gameplay_only:
                windows=min(windows,MAX_WINDOWS)
            if body.intervals:
                windows=0
            audio=span if data.get('has_audio',True) else 0
            if body.gameplay_only:
                audio=min(audio,body.maximum*body.count) if body.captions or (body.audio_mode=='voiceover' and not body.tts_text) else 0
            resolutions=data['resolutions']
            limit=max(resolutions) if body.resolution=='best' else body.resolution
            resolution=min(max(resolutions),limit) if data['platform']=='local' else max(r for r in resolutions if r<=limit)
            record.update(title=data['title'],duration=data['duration'],selected_seconds=span,
                          selected_start=item.start,selected_end=end,audio_seconds_upper_bound=audio,
                          signal_windows=windows,input_resolution=resolution)
        except (ValueError, media.MediaFailure) as error:
            record['error'] = str(error)[:500]
        except Exception:
            record['error'] = 'Media is unavailable. Check access, format or connection.'
        checked.append(record)
    audio=sum(item.get('audio_seconds_upper_bound',0) for item in checked)
    if body.gameplay_only:
        audio=min(audio,body.maximum*body.count)
    target=body.target_duration or (900 if body.workflow=='compilation' else body.maximum*body.count)
    drive_check = {'requested': bool(body.save_drive), 'configured': drive_is_configured(), 'local_export_available': True}
    if body.save_drive:
        if not drive_check['configured']:
            drive_check['warning'] = 'Google Drive credentials are not configured; switch to Local Export or mount Drive credentials.'
        else:
            from . import delivery
            try:
                delivery.preflight()
                drive_check['authorized'] = True
            except delivery.DeliveryError as error:
                drive_check['authorized'] = False
                drive_check['warning'] = str(error)
    return {'sources':checked,'ready':all('error' not in item for item in checked),
            'shorts_max_seconds':config.SHORTS_MAX_SECONDS,
            'drive':drive_check,
            'effective_config':{
                'content_profile':body.content_profile,
                'content_profile_revision':body.content_profile_revision,
                'framing_strategy':body.framing_strategy or body.preset,
                'editing_intensity':body.editing_intensity,
                'source_balance_mode':body.source_balance_mode,
                'save_drive':body.save_drive,
            },
            'estimate':{'selected_seconds':sum(item.get('selected_seconds',0) for item in checked),
                        'audio_seconds_upper_bound':audio,
                        'asr_blocks':body.count*math.ceil(body.maximum/config.AUDIO_CHUNK_SECONDS)
                                     if body.gameplay_only and audio else math.ceil(audio/config.AUDIO_CHUNK_SECONDS),
                        'signal_windows':sum(item.get('signal_windows',0) for item in checked),
                        'signal_fps':body.gameplay_scan_fps if body.gameplay_only else 2,
                        'text_call_limit':body.max_text_model_calls,
                        'visual_call_limit':body.max_visual_model_calls if body.gameplay_only and body.visual_model else 0,
                        'output_target_seconds':target,'output_fps':None if body.preserve_fps else 30}}


@app.post('/api/jobs',status_code=201)
def create(
    body: JobRequest,
    idempotency_key: Annotated[str | None, Header(pattern=r'^[A-Za-z0-9._:-]{1,128}$')] = None,
):
    choose_background = body.background_mode == 'random' or (body.background_category and body.background_mode == 'auto')
    submission = None
    if idempotency_key is not None:
        # Validate omitted defaults as well so they hash like explicit values of the same type.
        request = JobRequest.model_validate(body.model_dump()).model_dump(mode='json')
        if choose_background:
            request['background'] = None
        if body.publish_channel:
            request['metadata_preferences'] = {}
        fingerprint = sha256(json.dumps(request, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
        submission = (idempotency_key, fingerprint)
        try:
            existing = store.submitted_job(*submission)
        except ValueError as error:
            raise HTTPException(409, str(error)) from None
        if existing is not None:
            return existing
    body = apply_profile(body)
    body = apply_kit(body)
    body.asr_model=body.asr_model or config.ASR_MODEL
    body.llm_model=body.llm_model or config.MODEL
    if body.publish_channel:body.metadata_preferences=store.preferences(body.publish_channel)
    if choose_background:
        import random
        from .library import entries
        choices=[a['name'] for a in entries() if a['kind']=='backgrounds' and a['availability']=='AVAILABLE' and (not body.background_category or a['category']==body.background_category)]
        if not choices:raise HTTPException(409,'No licensed asset in this category; import authorized media or choose another category')
        body.background=random.choice(choices) if choices else None
        body.background_mode='specific'
    if body.publish_automatic:
        from .publisher import channels
        policy=next((c for c in channels() if c['id']==body.publish_channel),None)
        if not policy or not policy['public_allowed'] or not policy['automatic']:
            raise HTTPException(409,'Explicitly enable automatic public publishing for this authenticated channel first')
    try:
        if body.workflow=='compilation':
            for index, item in enumerate(body.sources,1):
                try:
                    if not media.local_source(item.source):
                        media.validate_url(item.source)
                except ValueError as error:
                    raise ValueError(f'Source {index}: {error}') from error
        elif body.source.startswith('edit:'):
            _,origin,index=body.source.split(':')
            original=store.get(origin)
            if not original or original['state']!='READY' or not original['result']['outputs'][int(index)].get('edit_source'):raise ValueError('Editable source unavailable; re-upload this older source once')
        elif not media.local_source(body.source):
            media.validate_url(body.source)
    except (ValueError,IndexError,KeyError) as error:
        raise HTTPException(422,str(error)) from None
    try:
        preflight()
    except RuntimeError as error:
        raise HTTPException(409,str(error)) from None
    try:return store.create(body.model_dump(), submission=submission)
    except ValueError as error:raise HTTPException(409,str(error)) from None


@app.get('/api/jobs')
def jobs(limit:int=50,offset:int=0,state:str|None=None,workflow:str|None=None,search:str|None=None,sort:str='created_desc'):
    if not 1<=limit<=200 or offset<0:raise HTTPException(422,'Use limit 1-200 and a nonnegative offset')
    return store.list_jobs(limit,offset,state=state,workflow=workflow,search=search,sort=sort)


@app.get('/api/jobs/{jid}')
def get_job(jid:str):
    value=store.get(jid)
    if not value:
        raise HTTPException(404,'Job not found')
    return value


@app.get('/api/jobs/{jid}/diagnostics')
def job_diagnostics(jid:str):
    from .diagnostics import diagnostic_report
    job=get_job(jid)
    return diagnostic_report(job,store.events(jid),store.operations(jid))


@app.get('/api/jobs/{jid}/events')
def events(jid:str):
    get_job(jid)
    return store.events(jid)


@app.get('/api/jobs/{jid}/operations')
def job_operations(jid:str,limit:int=200,offset:int=0):
    if not 1<=limit<=200 or offset<0:
        raise HTTPException(422,'Use limit 1-200 and a nonnegative offset')
    get_job(jid)
    return store.operations(jid,limit,offset)


@app.post('/api/jobs/{jid}/visual-reanalysis', status_code=202)
def queue_visual_reanalysis(jid: str):
    try:
        accepted = store.queue_visual_reanalysis(jid)
    except KeyError:
        raise HTTPException(404, 'Job not found') from None
    if not accepted:
        raise HTTPException(409, 'No unresolved visual evidence is available for reanalysis on this job')
    return get_job(jid)


@app.post('/api/jobs/{jid}/cancel')
def cancel(jid:str):
    store.cancel(jid)
    return get_job(jid)


@app.post('/api/jobs/{jid}/retry')
def retry(jid:str):
    if not store.retry(jid):
        raise HTTPException(409,'Only failed, blocked or cancelled jobs can be retried')
    return get_job(jid)


@app.post('/api/jobs/{jid}/clips/{index}/retry')
def retry_clip(jid:str,index:int):
    if index < 0:
        raise HTTPException(422,'Invalid clip index')
    try:
        accepted = store.retry_clip(jid,index)
    except KeyError:
        raise HTTPException(404,'Job not found') from None
    except ValueError as error:
        raise HTTPException(409,str(error)) from None
    if not accepted:
        raise HTTPException(409,'Only failed, blocked or cancelled jobs can retry an individual clip')
    return get_job(jid)


@app.post('/api/jobs/{jid}/complete-local')
def complete_local(jid: str):
    try:
        store.complete_locally(jid)
    except KeyError:
        raise HTTPException(404, 'Job not found') from None
    except ValueError as error:
        raise HTTPException(409, str(error)) from None
    return get_job(jid)


class EditSegment(BaseModel):
    id: int = Field(ge=1, le=120)
    start_seconds: float = Field(ge=0, allow_inf_nan=False)
    end_seconds: float = Field(gt=0, allow_inf_nan=False)
    transition: Literal['cut','fade','crossfade'] = 'cut'
    transition_duration: float | None = Field(default=None, ge=.1, le=2, allow_inf_nan=False)
    hook: TimelineHook | None = None
    sounds: list[TimelineSound] = Field(default_factory=list, max_length=8)
    effects: list[TimelineEffect] = Field(default_factory=list, max_length=12)
    caption_track: TimelineCaptionTrack | None = None


class EditPlanUpdate(BaseModel):
    revision: int = Field(ge=1)
    segments: list[EditSegment] = Field(min_length=1, max_length=120)
    target_duration: float | None = Field(default=None,ge=10,le=3600,allow_inf_nan=False)
    intro: TimelineCard | None = None
    outro: TimelineCard | None = None
    chapter_titles: bool = False


@app.get('/api/jobs/{jid}/edit-plan')
def get_edit_plan(jid: str):
    plan = get_job(jid)['result'].get('edit_plan')
    if not plan:
        raise HTTPException(404,'No edit plan available')
    return plan


@app.get('/api/jobs/{jid}/timeline/{revision}')
def timeline_revision(jid: str, revision: int):
    job = get_job(jid)
    timeline = job['result'].get('render_timeline')
    if timeline and timeline['revision'] == revision:
        return timeline
    snapshot = config.SCRATCH/jid/f'timeline-r{revision}.json'
    if snapshot.is_file():
        return FileResponse(snapshot, media_type='application/json')
    raise HTTPException(404,'Timeline revision not found')


@app.post('/api/jobs/{jid}/timeline/{revision}/render')
def replay_timeline(jid: str, revision: int):
    try:
        store.replay_timeline(jid,revision)
    except KeyError:
        raise HTTPException(404,'Job not found') from None
    except InterruptedError as error:
        raise HTTPException(409,str(error)) from None
    return get_job(jid)


@app.get('/api/jobs/{jid}/edit-plan/{segment_id}/captions')
def edit_caption_cues(jid: str, segment_id: int):
    from .compilation import append_transcript
    from .models import CaptionCue
    from .render_timeline import output_suffix

    job = get_job(jid)
    plan = job['result'].get('edit_plan') or {}
    segment = next((item for item in plan.get('segments', []) if item['id'] == segment_id), None)
    if segment is None:
        raise HTTPException(404,'Scene not found')
    track = segment.get('caption_track') or {}
    if track.get('mode') == 'manual':
        return {'cues':track.get('cues',[])}
    root = config.SCRATCH/jid
    timeline_path = root/'timeline.json'
    transcript = {'segments':[], 'language':None}
    start, end = segment['start_seconds'], segment['end_seconds']
    if timeline_path.is_file():
        timeline = json.loads(timeline_path.read_text(encoding='utf-8'))
        for index, scene in enumerate(timeline.get('segments', []), 1):
            if scene['segment_id'] != str(segment_id):
                continue
            suffix = output_suffix(job['result'].get('timeline_output_generation', 1))
            retained = root/f'edit-clip-{index}{suffix}.json'
            offset = segment['source_offset']
            if (retained.is_file() and scene['source_id'] == segment['source_id'] and
                    scene['source_start_ms'] == round((offset+start)*1000) and scene['source_end_ms'] == round((offset+end)*1000)):
                transcript = json.loads(retained.read_text(encoding='utf-8'))
            break
    if not transcript['segments'] and not JobRequest.model_validate(job['request']).gameplay_only:
        folder = root/segment['source_id'] if job['request'].get('workflow') == 'compilation' else root
        source = folder/'transcript.json'
        if source.is_file():
            append_transcript(transcript,json.loads(source.read_text(encoding='utf-8')),start,end,0)
    cues = []
    position = 0
    for speech in transcript['segments'][:400]:
        begin, finish = max(position, speech['start']), min(end-start, speech['end'])
        if finish <= begin or not speech['text'].strip():
            continue
        cue = {'text':speech['text'][:300], 'start':begin, 'end':finish, 'words':speech.get('words',[])}
        try:
            value = CaptionCue.model_validate(cue)
        except ValueError:
            value = CaptionCue.model_validate({**cue,'words':[]})
        cues.append(value.model_dump())
        position = finish
    return {'cues':cues}


def save_edit_plan(jid, body, approve=False, *, preview=False):
    try:
        return store.edit_plan(jid,body.revision,[item.model_dump(exclude_unset=True) |
                                                  {'transition':item.transition} for item in body.segments],
                               body.target_duration,approve,
                               branding=body.model_dump(include=body.model_fields_set & {'intro','outro','chapter_titles'}),
                               preview=preview)
    except KeyError:
        raise HTTPException(404,'Job not found') from None
    except InterruptedError as error:
        raise HTTPException(409,str(error)) from None
    except ValueError as error:
        raise HTTPException(422,str(error)) from None


@app.patch('/api/jobs/{jid}/edit-plan')
def revise_edit_plan(jid: str, body: EditPlanUpdate):
    return save_edit_plan(jid,body)


@app.post('/api/jobs/{jid}/render')
def render_plan(jid: str, body: EditPlanUpdate):
    return save_edit_plan(jid,body,approve=True)


@app.post('/api/jobs/{jid}/preview')
def preview_plan(jid: str, body: EditPlanUpdate):
    return save_edit_plan(jid,body,preview=True)


class Approval(BaseModel):
    approved:bool


@app.post('/api/jobs/{jid}/outputs/{index}/approve')
def approve(jid:str,index:int,body:Approval):
    try:
        if index<0:
            raise ValueError('Invalid output')
        store.approve(jid,index,body.approved)
    except (ValueError,IndexError):
        raise HTTPException(409,'Output unavailable or not complete') from None
    return get_job(jid)


@app.post('/api/jobs/{jid}/metadata')
def generate_metadata(jid:str):
    from .drafts import regenerate
    from .inference import HEAVY_LOCK
    if not HEAVY_LOCK.acquire(False):raise HTTPException(409,'The processing slot is busy. Metadata regeneration can run after the current GPU task finishes.')
    try:return regenerate(jid)
    except (ValueError,KeyError,IndexError) as error:raise HTTPException(409,str(error)) from None
    finally:HEAVY_LOCK.release()


@app.post('/api/jobs/{jid}/outputs/{index}/hooks')
def suggest_hooks(jid:str,index:int):
    from .drafts import contexts_for_job
    from .hooks import suggest, suggest_gameplay
    from .heavy import HEAVY_LOCK
    if not HEAVY_LOCK.acquire(False):raise HTTPException(409,'Wait for the current processing stage')
    try:
        job=get_job(jid)
        if index<0:raise ValueError('Invalid output')
        request=JobRequest.model_validate(job['request'])
        if request.gameplay_only:
            if index>=len(job['result'].get('outputs',[])):
                raise ValueError('Invalid output')
            candidates=job['result'].get('candidates',[])
            candidate={'source_offset':request.start,**candidates[index]} if index<len(candidates) else {}
            return suggest_gameplay(candidate,
                                    request.metadata_language or request.language or 'en')
        ctx=contexts_for_job(job)[index]
        return suggest(ctx['transcript'],ctx['metadata_language'],job['request'].get('llm_model'),ctx['source_title'])
    except (ValueError,IndexError,KeyError) as error:raise HTTPException(409,str(error)) from None
    finally:HEAVY_LOCK.release()


class MetadataEdit(BaseModel):
    title:str|None=Field(default=None,min_length=1,max_length=100)
    alternative_titles:list[str]|None=None
    description:str|None=Field(default=None,min_length=1,max_length=5000)
    tags:list[str]|None=None
    hashtags:list[str]|None=None
    category_id:str|None=None
    metadata_language:str|None=None
    thumbnail_text:str|None=Field(default=None,max_length=60)


@app.patch('/api/jobs/{jid}/outputs/{index}/metadata')
def edit_metadata(jid:str,index:int,body:MetadataEdit):
    from .drafts import revise
    try:return revise(jid,index,body.model_dump(exclude_none=True))
    except (ValueError,KeyError,IndexError) as error:raise HTTPException(409,str(error)) from None


@app.get('/api/jobs/{jid}/outputs/{index}/metadata/history')
def metadata_history(jid:str,index:int):
    get_job(jid)
    return store.metadata_history(jid,index)


@app.get('/api/jobs/{jid}/files/{name}')
def output(jid:str,name:str,request:Request):
    job=get_job(jid)
    items = (job['result'].get('previous_timeline_outputs') or []) + job['result'].get('outputs',[])
    manifests={item['name']:item.get('drive') for item in items}
    for item in items:
        if item.get('thumbnail'):
            manifests[item['thumbnail']['name']]=item['thumbnail'].get('drive')
    manifests.update(job['result'].get('artifacts',{}))
    preview=job['result'].get('preview') or {}
    allowed=set(manifests)|set(preview.get('files',[]))|{'transcript.json','transcript.srt','transcript.vtt','timeline.json','reproducibility.json'}
    if name not in allowed:
        raise HTTPException(404,'Artifact not found')
    root=config.SCRATCH/jid
    path=root/name
    if path.is_file():
        return FileResponse(path)
    remote=manifests.get(name)
    if not remote:
        raise HTTPException(410,'Local artifact expired or is not available; inspect the job and Drive link')
    from .drive import Drive,BASE,CHUNK
    size=int(remote['size'])
    first,last=0,size-1
    ranged=request.headers.get('Range')
    if ranged:
        match=re.fullmatch(r'bytes=(\d+)-(\d*)',ranged)
        if not match:
            raise HTTPException(416,'Use a single forward byte range')
        first=int(match.group(1))
        last=min(int(match.group(2)) if match.group(2) else size-1,first+CHUNK-1,size-1)
        if first>last:
            raise HTTPException(416,'Range outside artifact')
    drive=Drive()
    context=drive.client.stream('GET',BASE+'/files/'+remote['id'],params={'alt':'media','supportsAllDrives':'true'},headers={'Range':f'bytes={first}-{last}'})
    response=context.__enter__()
    if response.status_code!=206 or response.headers.get('Content-Range')!=f'bytes {first}-{last}/{size}':
        context.__exit__(None,None,None)
        drive.close()
        raise HTTPException(502,'Drive did not honor the requested artifact range')
    def chunks():
        try:
            remaining=last-first+1
            for chunk in response.iter_bytes(256*1024):
                if len(chunk)>remaining:
                    raise ValueError('Drive artifact exceeded verified size')
                remaining-=len(chunk)
                yield chunk
        finally:
            context.__exit__(None,None,None)
            drive.close()
    headers={'Accept-Ranges':'bytes','Content-Length':str(last-first+1)}
    if ranged:
        headers['Content-Range']=f'bytes {first}-{last}/{size}'
    return StreamingResponse(chunks(),status_code=206 if ranged else 200,headers=headers,media_type=mimetypes.guess_type(name)[0] or 'application/octet-stream')


class Worker(BaseModel):
    worker:str=Field(pattern=r'^[A-Za-z0-9_-]{1,80}$')
    resources:dict=Field(default_factory=dict)


@app.post('/api/workers/heartbeat')
def heartbeat(body:Worker):
    store.heartbeat(body.worker,body.resources)
    return {'ok':True}


@app.post('/api/workers/claim')
def claim(body:Worker):
    store.heartbeat(body.worker,body.resources)
    claimed=store.claim(body.worker,remote=True)
    if claimed:
        result=claimed['job']['result']
        if result.get('delivery_plan') is not None or result.get('cloud_verified'):
            return claimed
        from .assets import manifest
        try:
            timeline=result.get('render_timeline')
            revision=timeline['revision'] if timeline else None
            if 'asset_manifest' not in result or result.get('asset_timeline_revision')!=revision:
                result['asset_manifest']=manifest(claimed['job']['request'],timeline)
                store.update(claimed['job']['id'],claimed['lease'],result={'asset_manifest':result['asset_manifest'],
                                                                       'asset_timeline_revision':revision})
            claimed['assets']=result['asset_manifest']
        except ValueError as error:
            store.update(claimed['job']['id'],claimed['lease'],state='BLOCKED',error=str(error))
            return None
    return claimed


@app.get('/api/workers/assets/{kind}/{name}')
def worker_asset(kind:str,name:str,sha256:str):
    import hashlib
    from .assets import asset_path
    try:path=asset_path(kind,name)
    except ValueError:raise HTTPException(404,'Approved asset unavailable') from None
    with path.open('rb') as source:digest=hashlib.file_digest(source,'sha256').hexdigest()
    if not hmac.compare_digest(digest,sha256):
        raise HTTPException(409,'Asset changed; retry to fetch the current approved version')
    return FileResponse(path)


class Checkpoint(BaseModel):
    lease:str=Field(max_length=64)
    state:str|None=None
    result:dict|None=None
    error:str|None=Field(default=None,max_length=500)
    current:float|None=None
    total:float|None=None
    stage_update:dict|None=None


@app.post('/api/workers/jobs/{jid}')
def checkpoint(jid:str,body:Checkpoint):
    states={'QUEUED','PROBING','DOWNLOADING','TRANSCRIBING','ANALYZING','RENDERING','UPLOADING','READY','FAILED','BLOCKED','REVIEW'}
    if body.state and body.state not in states:
        raise HTTPException(422,'Invalid worker state')
    try:
        if body.state=='READY':
            # Register a verified package while the lease can still be retried.
            from .retention import register
            store.update(jid,body.lease,result=body.result)
            register(store.get(jid))
        store.update(jid,**body.model_dump())
    except InterruptedError:
        raise HTTPException(409,'Worker lease lost or job cancelled') from None
    except ValueError as error:
        raise HTTPException(422,str(error)) from None
    return {'ok':True}


@app.get('/api/publisher')
def publisher(limit:int=200,offset:int=0):
    from .publisher import channels, history
    return {'channels':channels(),'publications':history(limit=limit,offset=offset)}


@app.get('/api/publisher/readiness')
def publisher_readiness():
    from .publisher import channel_readiness
    return {'channels':channel_readiness()}


@app.post('/api/publisher/discover')
def discover_channels():
    from .publisher import discover_channels
    return discover_channels()


@app.get('/api/analytics')
def analytics_dashboard():
    from .analytics import snapshot
    return snapshot()


@app.post('/api/analytics/discover')
def discover_analytics():
    from .analytics import discover
    return discover()


@app.post('/api/analytics/{channel}/sync')
def sync_analytics(channel:str):
    from .analytics import start_sync
    try:return start_sync(channel)
    except ValueError as error:raise HTTPException(409,str(error)) from None


class ChannelPreferences(BaseModel):
    profile_name:str=Field(default='',max_length=100)
    target_region:str=Field(default='',max_length=20)
    content_category:str=Field(default='auto',max_length=40)
    editing_preset:str=Field(default='auto',pattern=r'^(auto|smart|crop|blur|gameplay)$')
    metadata_language:str|None=Field(default=None,pattern=r'^[a-z]{2,3}(?:-[A-Za-z0-9]{2,8})*$')
    category_id:str|None=Field(default=None,pattern=r'^\d{1,3}$')
    description_footer:str=Field(default='',max_length=500)
    review_first:bool=True
    auto_approve:bool=False
    max_silence_fraction:float=Field(default=.65,ge=.1,le=.8)
    timezone:str=Field(default='Europe/Kyiv',max_length=80)


class RetentionPolicy(BaseModel):
    enabled:bool=False
    maximum_packages:int=Field(default=50,ge=1,le=10000)
    grace_days:int=Field(default=7,ge=1,le=365)


@app.get('/api/storage/retention')
def retention_status():
    from .retention import snapshot
    return snapshot()


@app.post('/api/storage/retention/settings')
def retention_settings(body:RetentionPolicy):
    from .retention import configure
    return configure(body.model_dump())


@app.post('/api/storage/retention/run')
def retention_run(dry_run:bool=True):
    from .retention import cleanup
    try:return cleanup(dry_run)
    except ValueError as error:raise HTTPException(409,str(error)) from None


@app.post('/api/storage/retention/{jid}/protect')
def retention_protect(jid:str,body:Approval):
    from .retention import protect
    try:protect(jid,body.approved)
    except ValueError as error:raise HTTPException(404,str(error)) from None
    return {'protected':body.approved}


class Policy(BaseModel):
    daily_limit:int=Field(default=3,ge=1,le=20)
    public_allowed:bool=False
    automatic:bool=False
    interval_minutes:int=Field(default=120,ge=30,le=1440)
    preferences:ChannelPreferences|None=None


@app.post('/api/publisher/channels/{channel}/policy')
def policy(channel:str,body:Policy):
    from .publisher import channels, set_policy
    try:
        if body.preferences:
            from zoneinfo import ZoneInfo,ZoneInfoNotFoundError
            try:ZoneInfo(body.preferences.timezone)
            except (ZoneInfoNotFoundError,ValueError):raise ValueError('Choose a valid IANA timezone, for example Europe/Kyiv') from None
            from .metadata import CATEGORIES
            if body.preferences.category_id and body.preferences.category_id not in CATEGORIES:raise ValueError('Choose a supported YouTube category')
        set_policy(channel,**body.model_dump(exclude_unset=True))
        return {'ok':True,'channel':next(c for c in channels() if c['id']==channel)}
    except ValueError as error:
        raise HTTPException(409,str(error)) from None


class Publication(BaseModel):
    job:str=Field(pattern=r'^[a-f0-9]{32}$')
    output:int=Field(ge=0)
    channel:str=Field(pattern=r'^[A-Za-z0-9_-]{1,100}$')
    title:str|None=Field(default=None,min_length=1,max_length=100)
    description:str|None=Field(default=None,max_length=5000)
    privacy:str='private'
    publish_at:str|None=None
    publish_at_local:str|None=None


@app.post('/api/publisher/queue')
def queue_publication(body:Publication):
    from .publisher import enqueue
    values=body.model_dump()
    local=values.pop('publish_at_local')
    values['jid']=values.pop('job')
    values['index']=values.pop('output')
    try:
        if local:
            if values['publish_at']:raise ValueError('Choose either UTC or channel-local time')
            from .calendar import local_time
            values['publish_at']=local_time(local,store.preferences(body.channel).get('timezone','Europe/Kyiv'))
        return {'id':enqueue(**values)}
    except ValueError as error:
        raise HTTPException(409,str(error)) from None


@app.post('/api/publisher/{pid}/retry')
def retry_publication(pid:str):
    from .publisher import retry
    if not retry(pid):
        raise HTTPException(409,'Only failed uploads can resume. An UNCERTAIN outcome requires YouTube Studio reconciliation.')
    return {'ok':True}


@app.post('/api/publisher/{pid}/reconcile')
def reconcile_publication(pid:str):
    from .publisher import reconcile
    try:
        reconcile(pid)
    except ValueError as error:
        raise HTTPException(409,str(error)) from None
    return {'ok':True}


class PublicationEdit(BaseModel):
    title:str=Field(min_length=1,max_length=100)
    description:str=Field(default='',max_length=5000)
    privacy:str='private'
    publish_at:str|None=None


@app.patch('/api/publisher/{pid}')
def edit_publication(pid:str,body:PublicationEdit):
    from .publisher import edit
    try:edit(pid,**body.model_dump())
    except ValueError as error:raise HTTPException(409,str(error)) from None
    return {'ok':True}
