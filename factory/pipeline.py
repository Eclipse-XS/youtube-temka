"""One checkpointed clipping pipeline for local and authenticated remote workers."""
import json
import math
import os
import re
import sys
import threading
import time
from . import config,store,media,render_timeline,stage_cache,delivery
from .models import JobRequest
from .highlights import analyze
from .resources import ResourcePeaks, preflight
from .cleanup import remove_workspace
from .progress import MODEL_PROGRESS, Progress
from jsonfile import write_json_atomic


class NeedsReview(ValueError):
    pass


def source_plan(source, request, root, progress):
    progress.begin('source','PROBING',message=source if source.startswith('upload:') else None)
    checkpoint = root/'source.json'
    identity=stage_cache.source_identity(source)
    shared=stage_cache.cache_path('probe',[1,identity]) if identity else None
    if checkpoint.is_file():
        metadata = json.loads(checkpoint.read_text(encoding='utf-8'))
        progress.reused('source_metadata')
        if metadata.get('local_identity') is not None and metadata['local_identity']!=identity:
            raise media.MediaFailure('SOURCE_CHANGED','The original upload changed after analysis. Submit the changed file as a new job.')
    else:
        metadata=stage_cache.read_json(shared)
        if metadata is not None:
            progress.reused('source_metadata')
        else:
            metadata = media.probe(source)
            if identity:
                metadata['local_identity']=identity
                stage_cache.save_json(shared,metadata)
        write_json_atomic(checkpoint, metadata, ensure_ascii=True)
    end = min(request.end or metadata['duration'],metadata['duration'])
    if end <= request.start:
        raise ValueError('Selected interval begins after the end of the source')
    if end-request.start > 86400:
        raise ValueError('Processing is bounded to 24 hours per source; select a shorter interval')
    available = [r for r in metadata['resolutions'] if request.resolution=='best' or r<=request.resolution]
    if media.local_source(source):
        height = max(metadata['resolutions'])
        available = [height if request.resolution=='best' else min(height,request.resolution)]
    if not available:
        raise ValueError('No source resolution at or below the selected quality is available')
    progress.done()
    return metadata,end,max(available)


def media_signals(source, request, metadata, end, resolution, root, progress):
    from .signals import MAX_WINDOWS, WINDOW_SECONDS, scan

    path = root/('gameplay-signals-v3.json' if request.gameplay_only else 'signals.json')
    if path.is_file():
        data = json.loads(path.read_text(encoding='utf-8'))
        progress.reused('visual_signals')
        return data['events'],data['scenes'],data['coverage']
    windows = math.ceil((end-request.start)/WINDOW_SECONDS)
    progress.begin('signals','ANALYZING',windows if request.gameplay_only else min(windows,MAX_WINDOWS),'windows')
    identity=metadata.get('local_identity')
    shared=stage_cache.cache_path('signals',[4 if request.gameplay_only else 2,identity,request.start,end,resolution,request.gameplay_only,
                                            request.gameplay_scan_fps,WINDOW_SECONDS,MAX_WINDOWS]) if identity else None
    cached=stage_cache.read_json(shared)
    if cached is None:
        events,scenes,coverage = scan(source,request,metadata,end,resolution,root,progress.tick)
        cached={'events':events,'scenes':scenes,'coverage':coverage}
        stage_cache.save_json(shared,cached)
    else:
        progress.reused('visual_signals')
    write_json_atomic(path,cached)
    progress.done()
    return cached['events'],cached['scenes'],cached['coverage']


def rank_gameplay(candidates, request, resolution):
    from .content_profiles import resolve_spec

    default_weights = {'visible_payoff': 30, 'context_clarity': 20, 'comedic_contrast': 15,
                       'event_completeness': 15, 'visual_comprehensibility': 10, 'technical_quality': 5, 'novelty': 5}
    preferred = {'comedy': {'npc_behavior', 'ragdoll', 'absurd_interaction'},
                 'physics': {'physics_glitch', 'animation_glitch', 'ragdoll'},
                 'stunts': {'vehicle_crash', 'stunt_fail', 'police_chase_fail'}}.get(request.gameplay_focus, set())
    weights = dict(default_weights)
    profile_categories = set()
    profile_id = getattr(request, 'content_profile', None)
    if profile_id:
        spec = resolve_spec(request)
        raw_weights = spec.get('ranking_weights') or {}
        usable = {k: float(v) for k, v in raw_weights.items() if k in default_weights and float(v) >= 0}
        total = sum(usable.values())
        if total > 0:
            scale = 100.0 / total
            weights = {k: round(usable.get(k, 0.0) * scale, 4) for k in default_weights}
        profile_categories = set(spec.get('event_categories') or [])
    category_counts = {}
    for item in candidates:
        cat = item.get('category') or 'unknown_event'
        category_counts[cat] = category_counts.get(cat, 0) + 1
    for item in candidates:
        components = item['evidence']['score_components']
        components['technical_quality'] = min(1, resolution / 720)
        cat = item.get('category') or 'unknown_event'
        if components.get('novelty') is None and cat != 'unknown_event':
            components['novelty'] = round(1.0 / max(1, category_counts.get(cat, 1)), 3)
        if item.get('visual_review_state') == 'model_hypothesis' and cat != 'unknown_event':
            item['semantic_score'] = round(sum(weight * float(components.get(key) or 0)
                                               for key, weight in weights.items()), 3)
            if profile_id:
                item['ranking_profile_applied'] = {'profile': profile_id, 'weights': weights}
        score = item['semantic_score']
        item['score'] = item['heuristic_score'] if score is None else score
    candidates.sort(key=lambda item: (item['semantic_score'] is None,
                                      -item['score'] - 6 * (item['category'] in preferred) - 3 * (item['category'] in profile_categories),
                                      -item['heuristic_score'], item['event_seconds']))


def rank_media(transcript, request, metadata, source, end, resolution, root, progress, signals,
               *, proposal_limit=None, defer_visual=False):
    from .signals import gameplay_candidates, gameplay_proposal_limit, propose
    from .inference import installed_model_digest

    events,scenes,coverage=signals
    duration=end-request.start
    identity=metadata.get('local_identity')
    model=(request.visual_model if request.max_visual_model_calls else None) if request.gameplay_only else request.llm_model or config.MODEL
    digest=installed_model_digest(progress,model) if identity and model and not defer_visual and (request.gameplay_only or request.max_text_model_calls) else None
    controls=(request.minimum,request.maximum,request.count,request.gameplay_focus,request.gameplay_low_signal_fraction,
              request.max_text_model_calls,request.max_visual_model_calls,request.max_model_context_tokens,
              request.max_model_output_tokens,request.max_model_seconds,
              getattr(request,'content_profile',None),getattr(request,'content_profile_revision',None))
    shareable=bool(identity and not defer_visual and (digest or (request.gameplay_only and not model)))
    if request.gameplay_only:
        proposal_limit = gameplay_proposal_limit(request) if proposal_limit is None else proposal_limit
        controls += (proposal_limit, request.workflow, request.metadata_language or request.language)
    shared=stage_cache.cache_path('selection',[6 if request.gameplay_only else 3,identity,request.start,end,resolution,progress.source_id,controls,
                                               request.gameplay_only,model,digest,signals,transcript]) if shareable else None
    cached=stage_cache.read_json(shared)
    if cached is not None:
        progress.reused('candidate_discovery')
        return cached
    if request.gameplay_only:
        from .visual_review import review_candidates

        proposals = gameplay_candidates(events,scenes,request,duration,metadata['title'],coverage,
                                        progress.source_id,proposal_limit)
        if not defer_visual:
            preview_resolution = max((r for r in metadata['resolutions'] if r <= min(resolution, 480)), default=resolution)
            review_candidates([(proposals, source, preview_resolution, root)], request, progress)
            rank_gameplay(proposals, request, resolution)
        candidates = proposals if request.workflow == 'compilation' else proposals[:request.count]
        result={'candidates':candidates,'proposal_count':len(proposals),
                'analysis':'gameplay_signals','analysis_outcome':'editorial_review_required',
                'selection_summary':f'{len(candidates)} of {len(proposals)} sampled gameplay proposals selected for review.'}
    else:
        result=analyze(transcript,request,duration,progress.tick,propose(events,scenes,request,duration,metadata['title']))
    result={**result,'signal_coverage':coverage}
    # Failed fetches, exhausted budgets and unverified selections must not become stable cross-job evidence.
    if request.gameplay_only:
        complete_vision = not model or (all(c.get('visual_review_state') == 'model_hypothesis' for c in candidates)
                                        and not any(c.get('visual_review_state') in ('unavailable_or_invalid', 'budget_exhausted')
                                                    for c in proposals))
    if (request.gameplay_only and complete_vision) or result['analysis']=='ollama':
        stage_cache.save_json(shared,result)
    return result


def compilation_plan(request, root, progress, update, previous=None):
    from .compilation import plan_gameplay, select
    from .signals import gameplay_proposal_limit
    from .visual_review import review_candidates

    sources = {}
    groups = []
    pending = []
    defer_visual = bool(request.gameplay_only and request.visual_model and request.max_visual_model_calls)
    quota, spare = divmod(gameplay_proposal_limit(request), len(request.sources))
    for index, item in enumerate(request.sources,1):
        key = item.source_id
        progress.source_id = key
        folder = root/key
        folder.mkdir(exist_ok=True)
        options = request.model_copy(update={'start':item.start,'end':item.end,'language':item.language or request.language})
        try:
            metadata,end,resolution = source_plan(item.source,options,folder,progress)
            if any(b>end for _,b in item.exclude):
                raise ValueError('An excluded interval extends beyond the source')
            checkpoint = folder/'analysis.json'
            if checkpoint.is_file():
                result = json.loads(checkpoint.read_text(encoding='utf-8'))
            else:
                transcript = discovery_transcript(item.source,options,folder,metadata,end,resolution,progress,lambda **_:None)
                signals = media_signals(item.source,options,metadata,end,resolution,folder,progress)
                progress.begin('highlights','ANALYZING',message=f'Source {index}/{len(request.sources)}')
                result = rank_media(transcript,options,metadata,item.source,end,resolution,folder,progress,signals,
                                    proposal_limit=quota + (index <= spare), defer_visual=defer_visual)
                if not defer_visual:
                    write_json_atomic(checkpoint,result,ensure_ascii=True)
                del transcript
                progress.done()
        except (ValueError, RuntimeError) as error:
            update(result={'failed_source_id':key})
            if isinstance(error, media.MediaFailure):
                raise media.MediaFailure(error.code, f'Source {index}: {error}', error.retryable) from error
            raise
        sources[key] = {'source':item.source,'metadata':metadata,'resolution':resolution,'end':end,'language':options.language,
                        'signal_coverage':result.get('signal_coverage')}
        source_fingerprint = render_timeline.fingerprint(item.source)
        group = [{**c,'source_id':key,'source_offset':item.start,'source_fingerprint':source_fingerprint,
                  'source_priority':item.priority,'source_max_contribution':item.max_contribution}
                 for c in result['candidates'] if all(
                     c['end_seconds']+item.start<=a or c['start_seconds']+item.start>=b for a,b in item.exclude)]
        groups.append(group)
        if defer_visual and not checkpoint.is_file():
            preview_resolution = max((r for r in metadata['resolutions'] if r <= min(resolution, 480)), default=resolution)
            pending.append((group, item.source, preview_resolution, folder, resolution, result, checkpoint))
        update(result={'sources':sources,'failed_source_id':None})
    progress.source_id = None
    if pending:
        progress.begin('gameplay_vision', 'ANALYZING', message='Reviewing visual evidence across sources')
        review_candidates([entry[:4] for entry in pending], request, progress)
        for group, _, _, _, resolution, result, checkpoint in pending:
            rank_gameplay(group, request, resolution)
            write_json_atomic(checkpoint, {**result, 'candidates': group}, ensure_ascii=True)
        progress.done()
    if previous is not None:
        return sources, previous
    target = request.target_duration or 900
    card_seconds = (request.intro.duration if request.intro else 0.0) + (request.outro.duration if request.outro else 0.0)
    balance_mode = getattr(request, 'source_balance_mode', 'balanced')
    # Adaptively lift default 20-scene ceiling when target duration requires more scenes (e.g. 8-15 min Longs).
    scene_budget = request.count
    if request.target_duration and request.count == 20:
        adaptive = math.ceil(max(10.0, target - card_seconds) / max(10.0, request.minimum)) + 5
        scene_budget = min(120, max(request.count, adaptive))
    narrative = None
    from .compilation import build_balance_report
    source_prefs = {item.source_id: item for item in request.sources}
    if request.gameplay_only:
        selected,duration,narrative = plan_gameplay(groups, scene_budget, target, source_prefs,
                                                    balance_mode=balance_mode, card_seconds=card_seconds)
        balance_summary = narrative.get('source_balance')
    else:
        selected,duration = select(groups, scene_budget, target, balance_mode=balance_mode, card_seconds=card_seconds)
        balance_summary = build_balance_report(groups, selected, max(5.0, target - card_seconds), source_prefs, balance_mode)
    result = {'candidates':selected, 'analysis':'gameplay_narrative' if narrative is not None else 'source_aware_compilation',
              'selection_summary':f'Selected {duration:.1f}s for a {target:g}s target from {len({c["source_id"] for c in selected})} sources ({balance_mode}).',
              'target_duration':target,'planned_duration':round(duration + card_seconds,3),
              'source_balance':balance_summary,'source_balance_mode':balance_mode,
              'duration_shortfall':(duration + card_seconds)<target*.95}
    if narrative is not None:
        result['narrative_plan'] = narrative
    if result['duration_shortfall']:
        result['selection_summary'] += ' Add more suitable material or adjust the target/clip constraints.'
    return sources,result


def transcript_artifacts(root, transcript, duration, *, replace=False):
    from subtitles import generate_srt

    srt = root/'transcript.srt'
    if replace or not srt.is_file():
        if not generate_srt(transcript,0,duration,str(srt)):
            srt.write_text('',encoding='utf-8')
    vtt = root/'transcript.vtt'
    if replace or not vtt.is_file():
        with srt.open(encoding='utf-8-sig') as source, vtt.open('w',encoding='utf-8') as output:
            output.write('WEBVTT\n\n')
            for line in source:
                output.write(re.sub(r'(\d\d:\d\d:\d\d),(\d{3})',r'\1.\2',line))


def empty_transcript(language=None):
    return {'language':language,'segments':[],'text':''}


def save_edit_transcript(root,name,transcript,start,end):
    from .compilation import append_transcript

    retained=empty_transcript(transcript.get('language'))
    append_transcript(retained,transcript,start,end,0)
    if not retained['segments']:
        (root/name).unlink(missing_ok=True)
        return None
    retained['text']=' '.join(segment['text'] for segment in retained['segments'])
    write_json_atomic(root/name,retained,ensure_ascii=True)
    return name


def reuse_edit_transcript(root,origin_job,output,request,tick):
    name=output.get('edit_transcript')
    checkpoint=root/'transcript.json'
    if (not name or not re.fullmatch(r'edit-(?:clip-\d+|long)(?:-v\d+)?\.json',name)
        or checkpoint.is_file() or request.start!=0 or any(
            getattr(request,key)!=origin_job['request'].get(key) for key in ('asr_model','language'))):
        return
    local=config.SCRATCH/origin_job['id']/name
    if local.is_file():
        write_json_atomic(checkpoint,json.loads(local.read_text(encoding='utf-8')),ensure_ascii=True)
    elif name in origin_job['result'].get('artifacts',{}):
        media.fetch_drive(origin_job['result']['artifacts'][name],checkpoint,tick)


def discovery_transcript(source,request,root,metadata,end,resolution,progress,update):
    if request.gameplay_only:
        progress.done('transcription','skipped','Gameplay discovery scans visual and audio signals first')
        return empty_transcript(request.language)
    return transcribe_chunks(source,request,root,metadata,end,resolution,progress,update)


def transcribe_chunks(source,request,root,metadata,end,resolution,progress,update,*,operation_prefix=''):
    path=root/'transcript.json'
    if path.is_file():
        progress.done('extraction',message='Reused transcript checkpoint');progress.done('transcription',message='Reused transcript checkpoint')
        progress.reused('asr')
        return json.loads(path.read_text(encoding='utf-8'))
    duration=end-request.start
    segments=[];language=request.language
    silent_short=request.audio_mode=='silent' and not request.captions and request.minimum<=duration<=request.maximum
    if metadata.get('has_audio',True) and not (request.intervals and not request.captions) and not silent_short:
        # Keep the original chunk size on retry: changing it would reuse partial
        # transcripts for different intervals. Pre-manifest checkpoints used 900s.
        plan=root/'asr-chunks.json'
        if plan.is_file():
            chunk_seconds=int(json.loads(plan.read_text(encoding='utf-8'))['seconds'])
            if not 60<=chunk_seconds<=900:raise ValueError('Invalid ASR chunk checkpoint')
        else:
            legacy=any(p.stem.removeprefix('transcript-').isdigit() for p in root.glob('transcript-*.json'))
            chunk_seconds=900 if legacy else config.AUDIO_CHUNK_SECONDS
            write_json_atomic(plan,{'seconds':chunk_seconds})
        chunks=math.ceil(duration/chunk_seconds)
        identity=metadata.get('local_identity')
        model=request.asr_model or config.ASR_MODEL
        for index in range(chunks):
            offset=index*chunk_seconds;chunk_end=min(offset+chunk_seconds,duration)
            partial=root/f'transcript-{offset}.json'
            dependency=[1,identity,request.start+offset,request.start+chunk_end,resolution,request.language,model,
                        os.environ.get('WHISPER_DEVICE'),os.environ.get('WHISPER_COMPUTE'),os.environ.get('WHISPER_MODEL_PATH')]
            shared=stage_cache.cache_path('asr',dependency) if identity else None
            if not partial.is_file():
                retained=stage_cache.read_json(shared)
                if retained is not None:
                    write_json_atomic(partial,retained)
                    progress.reused('asr')
            if not partial.is_file():
                operation=f'{operation_prefix}chunk-{offset}'
                progress.begin('extraction','DOWNLOADING',message=f'Audio chunk {index+1}/{chunks}',operation=operation)
                audio=root/f'audio-{offset}.mka'
                cached_audio=stage_cache.cache_path('audio',dependency[:5],'.mka') if identity else None
                if stage_cache.restore_file(cached_audio,audio):
                    progress.reused('audio_extraction')
                else:
                    media.download(source,audio,request.start+offset,request.start+chunk_end,resolution,True,progress.tick)
                    stage_cache.save_file(cached_audio,audio)
                progress.done()
                progress.begin('transcription','TRANSCRIBING',chunk_end-offset,'seconds',
                               f'Chunk {index+1}/{chunks}',operation=operation,model=model)
                media.run([sys.executable,'-m','factory.transcribe',str(audio),str(partial),language or 'auto'],progress.tick,duration=chunk_end-offset,env={**os.environ,'WHISPER_MODEL':model})
                stage_cache.save_json(shared,json.loads(partial.read_text(encoding='utf-8')))
                progress.done()
            (root/f'audio-{offset}.mka').unlink(missing_ok=True)
            part=json.loads(partial.read_text(encoding='utf-8'))
            if part['segments']:language=language or part.get('language')
            for segment in part['segments']:
                segment['start']+=offset;segment['end']+=offset
                for word in segment.get('words',[]):
                    word['start']+=offset;word['end']+=offset
                segments.append(segment)
            update(result={'audio_chunks_completed':index+1,'audio_chunks_total':chunks})
    else:
        progress.done('extraction','skipped','No audio, manual intervals without captions, or an explicitly silent short source')
        progress.done('transcription','skipped','No speech analysis required')
    transcript={'language':language if segments or request.language else None,'segments':segments,'text':' '.join(s['text'] for s in segments)}
    write_json_atomic(path,transcript,ensure_ascii=True)
    return transcript


def gameplay_clip_transcript(source,request,root,metadata,resolution,progress,candidate,offset,index):
    from .compilation import append_transcript

    start,end=candidate['start_seconds'],candidate['end_seconds']
    merged=empty_transcript(request.language)
    if not (request.captions or (request.audio_mode=='voiceover' and not request.tts_text)) or metadata.get('has_audio') is False:
        return merged
    key=render_timeline.fingerprint([source,offset+start,offset+end,resolution,request.language,request.asr_model])
    folder=root/f'gameplay-asr-{key}'
    folder.mkdir(exist_ok=True)
    options=request.model_copy(update={'start':offset+start,'end':offset+end,'intervals':[]})
    selected=transcribe_chunks(source,options,folder,metadata,options.end,resolution,progress,lambda **_:None,
                               operation_prefix=f'clip-{index}-')
    append_transcript(merged,selected,0,end-start,start)
    return merged


def process(claim,assets=None,*,remote=False):
    job=claim['job'];jid=job['id'];lease=claim['lease']
    root=config.SCRATCH/jid;stage='PROBING'
    cancel_event=threading.Event()
    def update(state=None,**kwargs):
        nonlocal stage
        if state:stage=state
        store.update(jid,lease,state=state,**kwargs)
    progress=Progress(update)
    peaks=ResourcePeaks()
    model_context=MODEL_PROGRESS.set(progress)

    def finish_delivery():
        if not remote:
            from .retention import register
            register(store.get(jid))
        if root.is_dir():
            remove_workspace(root)
        if request.source.startswith('upload:'):
            original=config.SCRATCH/'uploads'/request.source[7:]
            if original.is_file() and not store.source_in_use(request.source,jid):
                original.unlink()
        update('READY',result={'delivery_state':'DELIVERED','delivery_plan':None,'delivery_worker':None})

    def deliver(plan, *, verify_local=True):
        update('UPLOADING',result={'delivery_state':'UPLOADING'})
        delivery.upload(root,jid,plan,progress,update,verify_local=verify_local)
        finish_delivery()

    def renew():
        renewal=time.monotonic()+15
        while not cancel_event.wait(2):
            if time.monotonic()>=renewal:
                try:store.update(jid,lease)
                except Exception:return
                renewal=time.monotonic()+15
            peaks.sample()
    heartbeat=threading.Thread(target=renew,daemon=True);heartbeat.start()
    try:
        request=JobRequest.model_validate(job['request'])
        visual_reanalysis = job['result'].get('visual_reanalysis') or {}
        if visual_reanalysis.get('status') == 'running':
            from .visual_reanalysis import run
            try:
                run(job, request, progress, update, rank_gameplay)
            except InterruptedError:
                raise
            except Exception:
                message = 'Visual reanalysis failed. Check the original source and the local model before retrying.'
                progress.done(status='failed', message=message, error_code='VISUAL_REANALYSIS_FAILED')
                update(job['state'], result={'visual_reanalysis': {
                    **visual_reanalysis, 'status': 'failed', 'error': message,
                }})
            return
        if job['result'].get('cloud_verified'):
            update('UPLOADING',result={'delivery_state':'VERIFIED'})
            finish_delivery()
            return
        if request.save_drive and job['result'].get('delivery_plan') is not None:
            deliver(job['result']['delivery_plan'])
            return
        preview_timeline=job['result'].get('preview_pending')
        preview=preview_timeline is not None
        generation=job['result'].get('output_generation')
        if generation is None:
            generation=2 if job['result'].get('previous_timeline_outputs') and not request.save_drive else 1
            if generation > 1:
                update(result={'output_generation':generation})
        output_suffix=render_timeline.output_suffix(generation)
        previous_suffix=render_timeline.output_suffix(generation-1) if generation > 1 else None
        progress.limit_models(request,claim.get('model_usage',{}))
        root.mkdir(parents=True,exist_ok=True)
        preflight();source=request.source
        if source.startswith('edit:'):
            _,origin,index=source.split(':')
            origin_job=store.get(origin)
            original=origin_job['result']['outputs'][int(index)]
            if not original.get('edit_source'):raise NeedsReview('This older output has no preserved editable source. Re-upload the original once.')
            editable=original['edit_source']
            if editable.get('local'):
                name=editable['local']
                if not re.fullmatch(r'(selected-\d+|long-source)(?:-v\d+)?\.mp4',name):raise ValueError('Invalid preserved local source')
                path=config.SCRATCH/origin/name
                if not (root/'edit-source.mp4').is_file():
                    preflight(path.stat().st_size)
                    if not stage_cache.restore_file(path,root/'edit-source.mp4'):
                        raise ValueError('Preserved editable source could not be copied')
            else:media.fetch_drive(editable,root/'edit-source.mp4',progress.tick)
            reuse_edit_transcript(root,origin_job,original,request,progress.tick)
            source='job-local:'+jid
        compiling = request.workflow=='compilation'
        analysis_checkpoint=root/'analysis.json'
        source_url=request.source if request.source.startswith('https://') else origin_job['result'].get('source_url') if request.source.startswith('edit:') else None
        if compiling:
            source_url = None
            previous=json.loads(analysis_checkpoint.read_text(encoding='utf-8')) if analysis_checkpoint.is_file() else None
            sources,result = compilation_plan(request,root,progress,update,previous)
            metadata = {'title':'Highlights compilation','platform':'compilation'}
            update(result={'source':metadata,'source_url':None})
            end = request.start + result['planned_duration']
        else:
            progress.source_id = 'source-1'
            metadata,end,resolution = source_plan(source,request,root,progress)
            if request.workflow=='story':
                from .timeline import story_part_count
                story_part_count(request,end-request.start)
            update(result={'source':metadata,'source_url':source_url,'actual_resolution':resolution,'source_start':request.start,'processing_end':end,'ingest_strategy':'audio-first bounded chunks' if metadata.get('independent_audio',True) else 'bounded muxed segments: independent audio stream unavailable'})
        background=config.DATA/'backgrounds'/request.background if request.background else next(iter(sorted((config.DATA/'backgrounds').glob('*.mp4'))),None)
        if request.background_mode=='none':background=None
        if request.background_mode=='random':
            import random
            choices=sorted((config.DATA/'backgrounds').glob('*.mp4'))
            background=random.Random(jid).choice(choices) if choices else None
        if assets is not None:background=assets.get('backgrounds')
        if request.background_mode=='none':background=None
        if request.mode=='shorts' and request.preset=='gameplay' and (not background or not background.is_file()):raise NeedsReview('Add an authorized background asset or select Automatic / Blurred Background')
        if compiling:
            transcript = {'language':None,'segments':[]}
        else:
            transcript=discovery_transcript(source,request,root,metadata,end,resolution,progress,update)
            progress.begin('language','TRANSCRIBING')
            update(result={'language':transcript['language']})
            progress.done(message='Detected '+str(transcript['language']) if transcript['language'] else 'No speech detected')
            if not request.gameplay_only:
                transcript_artifacts(root,transcript,end-request.start)
        scan_needed = (not compiling and request.workflow in ('story','highlights') and not request.intervals
                       and not analysis_checkpoint.is_file() and not job['result'].get('candidates'))
        signals = media_signals(source,request,metadata,end,resolution,root,progress) if scan_needed else None
        progress.begin('highlights','ANALYZING')
        if compiling:
            candidates = result['candidates']
        elif analysis_checkpoint.is_file():
            result=json.loads(analysis_checkpoint.read_text(encoding='utf-8'));candidates=result['candidates']
        elif job['result'].get('candidates'):
            # Another worker may own the old scratch volume. The controller's
            # saved selection still fences clip identity across that handoff.
            result={key:job['result'][key] for key in ('candidates','analysis','model','analysis_outcome','analysis_diagnostics','selection_summary','series_applied','signal_coverage') if key in job['result']}
            candidates=result['candidates']
        elif request.intervals:
            if any(b>end for a,b in request.intervals):raise ValueError('Manual interval extends beyond the actual source duration')
            candidates=[{'start_seconds':a-request.start,'end_seconds':b-request.start,'title':metadata['title']} for a,b in (request.intervals if request.mode=='longs' else sorted(request.intervals))]
            result={'candidates':candidates,'analysis':'manual chronological intervals'}
        elif request.workflow in ('story','highlights'):
            if request.workflow=='story':
                from .timeline import story
                _,scenes,coverage=signals
                candidates,summary = story(transcript,request,end-request.start,metadata['title'],scenes)
                result = {'candidates':candidates,'analysis':'continuous_story','selection_summary':summary,
                          'series_applied':True,'signal_coverage':coverage}
            else:
                result = rank_media(transcript,request,metadata,source,end,resolution,root,progress,signals)
                candidates = result['candidates']
        elif not transcript['segments'] and request.minimum<=end-request.start<=request.maximum and request.audio_mode=='silent':
            candidates=[{'start_seconds':0,'end_seconds':end-request.start,'title':metadata['title']}]
            result={'candidates':candidates,'analysis':'whole short visual source; no AI claim'}
        else:
            result=analyze(transcript,request,end-request.start,progress.tick);candidates=result['candidates']
            if request.mode=='longs':candidates.sort(key=lambda c:c['start_seconds'])
        if request.series_mode=='connected' and not result.get('series_applied'):
            from .timeline import connected
            candidates,summary=connected(candidates,request,end-request.start)
            result.update(candidates=candidates,selection_summary=summary,series_applied=True)
        if request.mode=='longs' and not compiling and request.target_duration and not analysis_checkpoint.is_file() and not request.intervals:
            selected=[];remaining=request.target_duration
            for candidate in candidates:
                if remaining<request.minimum:break
                item=dict(candidate)
                length=item['end_seconds']-item['start_seconds']
                if length>remaining:
                    item['end_seconds']=item['start_seconds']+remaining;item['editorial_review_required']=True
                selected.append(item);remaining-=min(length,remaining)
            candidates=selected;result['candidates']=candidates
        if candidates:write_json_atomic(analysis_checkpoint,result,ensure_ascii=True)
        update(result=result);progress.done()
        if not candidates:
            raise NeedsReview('No suitable moments were found. Add source material, change the selected ranges, or select a manual interval.')
        if request.review_before_render and request.workflow in ('highlights','compilation'):
            review = job['result'].get('edit_plan')
            if review and not review['approved'] and not preview:
                update('REVIEW')
                return
            if not review:
                review_sources = ({key:{'title':item['metadata']['title'],'source':item['source'],'end':item['end']}
                                   for key,item in sources.items()} if compiling else
                                  {'source-1':{'title':metadata['title'],'source':request.source,'end':end}})
                review = {'version':1,'revision':1,'approved':False,'sources':review_sources,
                          'target_duration':result.get('target_duration'),
                          'intro':request.intro.model_dump() if request.intro else None,
                          'outro':request.outro.model_dump() if request.outro else None,
                          'chapter_titles':request.chapter_titles,
                          'segments':[render_timeline.edit_gameplay(
                              {**candidate,'id':i+1,'source_id':candidate.get('source_id','source-1'),
                               'source_offset':candidate.get('source_offset',request.start),
                               'transition':request.transition},request) for i,candidate in enumerate(candidates)]}
                update('REVIEW',result={'edit_plan':review})
                return
            candidates = review['segments']
            result['candidates'] = candidates
            if compiling:
                selected = sum(c['end_seconds']-c['start_seconds'] for c in candidates)
                target = review['target_duration']
                result.update(planned_duration=round(selected,3),target_duration=target,
                              duration_shortfall=selected<target*.95,
                              selection_summary=f'Edited plan: {selected:.1f}s for a {target:g}s target.')
            update(result=result)
        source_limits={key:item['end'] for key,item in sources.items()} if compiling else {'source-1':end}
        saved_timeline=preview_timeline or job['result'].get('render_timeline')
        timeline_path=root/'timeline.json'
        if saved_timeline is None and timeline_path.is_file():
            checkpoint=json.loads(timeline_path.read_text(encoding='utf-8'))
            if checkpoint.get('schema_version')==render_timeline.SCHEMA_VERSION:
                saved_timeline=checkpoint
        timeline=saved_timeline or render_timeline.build(
            candidates,request,source_limits,job['result'].get('edit_plan',{}).get('revision',1),
            result.get('target_duration') if compiling else None)
        scenes=render_timeline.compile_scenes(timeline,request)
        cards=render_timeline.cards_for(timeline)
        revision_path=root/f"timeline-r{timeline['revision']}.json"
        if not revision_path.is_file():
            write_json_atomic(revision_path,timeline,ensure_ascii=True)
        if not preview:
            write_json_atomic(timeline_path,timeline,ensure_ascii=True)
            update(result={'timeline_output_generation':generation})
        candidates=[scene.candidate for scene in scenes]
        update(result={'timeline_revision':timeline['revision']})
        force_audio=request.mode=='longs' and any(scene.sounds for scene in scenes)
        outputs=[];raw_sources={}
        last_source = None
        compilation_ranges = []
        hook_bindings=dict(job['result'].get('timeline_hook_bindings') or {})
        used_gameplay_hooks = set()
        isolate_clips = (request.mode == 'shorts' and not preview and len(scenes) > 1)
        batch_mode = (len(scenes) > 1 and not preview)
        clip_tasks = dict(job['result'].get('clip_tasks') or {})
        prior_outputs_by_name = {
            o['name']: o for o in (job['result'].get('outputs') or [])
            if isinstance(o, dict) and o.get('name')
        }
        failed_clips = []
        retrieved_count = 0
        rendered_count = 0
        validated_count = 0

        # Cost-based retrieval planning for multi-clip remote sources (coalesces dense sequential intervals).
        block_by_member = {}
        downloaded_blocks = {}
        if not compiling and not preview and len(scenes) >= 2:
            from .retrieval_planner import extract_local_interval, plan_retrieval
            intervals = [
                (s.candidate['source_offset'] + s.candidate['start_seconds'],
                 s.candidate['source_offset'] + s.candidate['end_seconds'])
                for s in scenes
            ]
            rplan = plan_retrieval(
                source, end, intervals,
                is_local=media.local_source(source) is not None,
                resolution=resolution,
            )
            update(result={'retrieval_plan': {k: v for k, v in rplan.items() if k != 'blocks'},
                           'planned_outputs': len(scenes)})
            if rplan['strategy'] in ('coalesced_blocks', 'full_bounded_acquisition'):
                for block in rplan['blocks']:
                    for member_idx in block['member_indices']:
                        block_by_member[member_idx] = block
        elif not preview:
            update(result={'planned_outputs': len(scenes)})

        if batch_mode:
            prior_done = sum(1 for t in clip_tasks.values() if t.get('status') in ('completed', 'reused'))
            progress.begin_batch('retrieval', len(scenes), 'clips', completed=prior_done)
            progress.begin_batch('rendering', len(scenes), 'clips', completed=prior_done)
            progress.begin_batch('validation', len(scenes), 'clips', completed=prior_done)

        for i,scene in enumerate(scenes):
            candidate,clip_request=scene.candidate,scene.request
            automatic_hook,sounds,transition_seconds=scene.automatic_hook,scene.sounds,scene.fade_seconds
            progress.source_id = candidate.get('source_id','source-1')
            operation=f'clip-{i+1}'
            clip_transcript = transcript
            clip_source = source
            offset = candidate['source_offset']
            clip_reused = False
            try:
                if compiling:
                    from .compilation import append_transcript
                    key = candidate['source_id']
                    clip_source = sources[key]['source']
                    clip_request.language = sources[key]['language']
                    resolution = sources[key]['resolution']
                    offset = candidate['source_offset']
                    if not request.gameplay_only and key!=last_source:
                        source_transcript = json.loads((root/key/'transcript.json').read_text(encoding='utf-8'))
                        last_source = key
                    if not request.gameplay_only:
                        clip_transcript = source_transcript
                if request.gameplay_only:
                    clip_metadata=sources[key]['metadata'] if compiling else metadata
                    speech_request=clip_request if scene.caption_cues is None else clip_request.model_copy(update={'captions':False})
                    clip_transcript=gameplay_clip_transcript(clip_source,speech_request,root,clip_metadata,resolution,progress,candidate,offset,i+1)
                    if not compiling:
                        from .compilation import append_transcript
                        append_transcript(transcript,clip_transcript,candidate['start_seconds'],candidate['end_seconds'],candidate['start_seconds'])
                if compiling:
                    length = candidate['end_seconds']-candidate['start_seconds']
                    scene_start = scene.start_ms / 1000
                    append_transcript(transcript,clip_transcript,candidate['start_seconds'],candidate['end_seconds'],scene_start)
                    compilation_ranges.append({**candidate,'start_seconds':scene_start,'end_seconds':scene_start+length})
                hook_candidates=None
                if automatic_hook:
                    from .hooks import normalize_hook, suggest, suggest_gameplay
                    progress.begin('hooks','ANALYZING',message=f'Clip {i+1}/{len(candidates)}',operation=operation)
                    evidence=' '.join(s['text'] for s in clip_transcript['segments'] if s['end']>candidate['start_seconds'] and s['start']<candidate['end_seconds'])
                    language=request.metadata_language or (request.language if request.gameplay_only else clip_transcript['language']) or 'en'
                    basis=[candidate.get('visual_review'), candidate.get('source_frame_times')] if request.gameplay_only else evidence
                    hook_version = 3 if request.gameplay_only else 2
                    hook_key=render_timeline.fingerprint([hook_version,automatic_hook,basis,language,request.llm_model,metadata['title'],
                        candidate['start_seconds'],candidate['end_seconds'],candidate['source_offset']])
                    hook_checkpoint=root/f'hook-{hook_key}.json'
                    binding=hook_bindings.get(automatic_hook)
                    if binding and binding['key']==hook_key:
                        hook_candidates=binding['decision']
                    elif hook_checkpoint.is_file():
                        hook_candidates=json.loads(hook_checkpoint.read_text(encoding='utf-8'))
                    else:
                        from .inference import installed_model_digest
                        model=request.llm_model or config.MODEL
                        digest=installed_model_digest(progress,model) if not request.gameplay_only and evidence and request.max_text_model_calls else None
                        shared=stage_cache.cache_path('hooks',[hook_version,basis,language,metadata['title'],digest,
                            candidate['start_seconds'],candidate['end_seconds'],candidate['source_offset']]) if request.gameplay_only or digest else None
                        hook_candidates=stage_cache.read_json(shared)
                        if hook_candidates is None:
                            hook_candidates=(suggest_gameplay(candidate,language) if request.gameplay_only else
                                             suggest(evidence,language,request.llm_model,metadata['title']))
                            if request.gameplay_only or hook_candidates['method']=='ollama':
                                stage_cache.save_json(shared,hook_candidates)
                        else:
                            progress.reused('hooks')
                        write_json_atomic(hook_checkpoint,hook_candidates,ensure_ascii=True)
                    if not binding or binding['key']!=hook_key:
                        hook_bindings[automatic_hook]={'key':hook_key,'decision':hook_candidates}
                        update(result={'timeline_hook_bindings':hook_bindings})
                    suggestions=hook_candidates['candidates']
                    if request.gameplay_only:
                        suggestions = [option for option in suggestions if normalize_hook(option['text']) not in used_gameplay_hooks]
                    clip_request.hook=suggestions[0]['text'] if suggestions else ''
                    if request.gameplay_only and clip_request.hook:
                        used_gameplay_hooks.add(normalize_hook(clip_request.hook))
                    progress.done(message=hook_candidates['method'])
                duration=candidate['end_seconds']-candidate['start_seconds']
                output=root/(f'proxy-clip-{i+1}.mp4' if preview else f'clip-{i+1}{output_suffix}.mp4')
                clip=root/f'selected-{i+1}{output_suffix}.mp4'
                identity=stage_cache.source_identity(clip_source)
                source_key=render_timeline.fingerprint([2,identity or [jid,clip_source],offset+candidate['start_seconds'],
                                                        offset+candidate['end_seconds'],resolution,request.output_height,compiling])
                clip_checkpoint=clip.with_suffix('.json')
                cached_clip=stage_cache.cache_path('selected',source_key,'.mp4')
                source_binding=stage_cache.read_json(clip_checkpoint)
                valid_clip=(clip.is_file() and isinstance(source_binding,dict) and source_binding.get('key')==source_key
                            and source_binding.get('file')==stage_cache.file_identity(clip))
                speech=[item for item in clip_transcript['segments'] if item['end']>candidate['start_seconds'] and item['start']<candidate['end_seconds']]
                from .assets import timeline_asset_identities
                asset_versions=timeline_asset_identities(clip_request,background,scene.effects,assets)
                render_key=render_timeline.fingerprint([3,source_key,clip_request.model_dump(),[sound.model_dump() for sound in sounds],
                                                        force_audio,transition_seconds,[effect.model_dump() for effect in scene.effects],
                                                        scene.caption_cues,preview,speech,asset_versions,os.environ.get('FFMPEG_ENCODER')])
                progress.begin('retrieval','RENDERING',message=f'Clip {i+1}/{len(candidates)}',operation=operation)
                if not valid_clip:
                    clip.unlink(missing_ok=True)
                    previous_clip=root/f'selected-{i+1}{previous_suffix}.mp4' if previous_suffix is not None else None
                    previous_binding=stage_cache.read_json(previous_clip.with_suffix('.json')) if previous_clip else None
                    if (previous_clip and previous_clip.is_file() and isinstance(previous_binding,dict)
                            and previous_binding.get('key')==source_key
                            and previous_binding.get('file')==stage_cache.file_identity(previous_clip)
                            and stage_cache.restore_file(previous_clip,clip)):
                        progress.reused('selected_media')
                    elif stage_cache.restore_file(cached_clip,clip):
                        progress.reused('selected_media')
                    elif compiling:
                        local = media.local_source(clip_source)
                        if local:
                            media.normalize_compilation(local,clip,duration,request.output_height,progress.tick,
                                                        start=offset+candidate['start_seconds'],input_height=resolution)
                        else:
                            temporary = clip.with_suffix('.input.mp4')
                            try:
                                media.download(clip_source,temporary,offset+candidate['start_seconds'],offset+candidate['end_seconds'],resolution,False,progress.tick)
                                media.normalize_compilation(temporary,clip,duration,request.output_height,progress.tick)
                            finally:
                                temporary.unlink(missing_ok=True)
                    elif i in block_by_member:
                        block = block_by_member[i]
                        bid = block['block_id']
                        block_path = root / f'retrieval-{bid}.mp4'
                        if bid not in downloaded_blocks:
                            if not block_path.is_file():
                                try:
                                    media.download(clip_source, block_path, block['start'], block['end'], resolution, False, progress.tick)
                                    downloaded_blocks[bid] = block_path
                                except Exception:
                                    downloaded_blocks[bid] = None
                            else:
                                downloaded_blocks[bid] = block_path
                        if downloaded_blocks.get(bid) is not None:
                            extract_local_interval(downloaded_blocks[bid], block['start'],
                                                   offset+candidate['start_seconds'], offset+candidate['end_seconds'],
                                                   clip, media.ffmpeg(), media.run, progress.tick)
                            progress.reused('coalesced_block')
                        else:
                            media.download(clip_source,clip,offset+candidate['start_seconds'],offset+candidate['end_seconds'],resolution,False,progress.tick)
                    else:
                        media.download(clip_source,clip,offset+candidate['start_seconds'],offset+candidate['end_seconds'],resolution,False,progress.tick)
                    write_json_atomic(clip_checkpoint,{'key':source_key,'file':stage_cache.file_identity(clip)})
                    stage_cache.save_file(cached_clip,clip)
                else:
                    progress.reused('selected_media')
                raw_sources[output.name]=clip;progress.done()
                retrieved_count += 1
                if batch_mode:
                    progress.update_batch('retrieval', retrieved_count, len(failed_clips), f'Clip {i+1}/{len(scenes)}')
                def render_stage(key,**details):
                    if progress.active in ('rendering','captions_audio'):progress.done()
                    progress.begin(key,'RENDERING',duration if key=='rendering' else None,'seconds' if key=='rendering' else None,
                                   f'Clip {i+1}/{len(candidates)}',operation=operation,**details)
                cache_render=stage_cache.cache_path('render',render_key,'.mp4')
                report_path=output.with_suffix('.validation.json')
                current_report=stage_cache.read_json(report_path)
                if output.is_file() and (not current_report or current_report.get('timeline_render_key')!=render_key):
                    output.unlink()
                if not output.is_file():
                    prior_render=root/f'clip-{i+1}{previous_suffix}.mp4' if previous_suffix is not None and not preview else None
                    source_render=cache_render
                    if prior_render:
                        prior_report=stage_cache.read_json(prior_render.with_suffix('.validation.json'))
                        if prior_render.is_file() and prior_report and prior_report.get('timeline_render_key')==render_key:
                            source_render=prior_render
                    source_report=source_render.with_suffix('.validation.json' if source_render==prior_render else '.json')
                    if stage_cache.restore_file(source_report,report_path) and stage_cache.restore_file(source_render,output):
                        for suffix in ('.ass','.srt'):
                            output.with_suffix(suffix).unlink(missing_ok=True)
                            stage_cache.restore_file(source_render.with_suffix(suffix),output.with_suffix(suffix))
                        output.with_suffix('.jpg').unlink(missing_ok=True)
                if output.is_file():
                    try:
                        checkpoint=json.loads(output.with_suffix('.validation.json').read_text(encoding='utf-8'))
                        if checkpoint.get('timeline_render_key')!=render_key:
                            raise ValueError('Timeline render inputs changed')
                        refreshed=media.verify_checkpoint(output,checkpoint,clip_request,preview=preview)
                        if refreshed is not checkpoint:
                            write_json_atomic(output.with_suffix('.validation.json'),refreshed)
                        progress.done('captions_audio','skipped','Reused validated render');progress.done('rendering',message='Reused validated render')
                        progress.reused('scene_render')
                        clip_reused = True
                        progress.begin('validation','RENDERING',operation=operation)
                    except Exception:output.unlink()
                if not output.is_file():
                    for suffix in ('.jpg','.translated.json','.ass','.srt','.voice.json'):
                        output.with_suffix(suffix).unlink(missing_ok=True)
                    media.render(clip,output,clip_transcript,candidate['start_seconds'],candidate['end_seconds'],
                                 clip_request,background,progress.tick,stage=render_stage,
                                 music_path=assets.get('music') if assets is not None else None,
                                 logo_path=assets.get('logos') if assets is not None else None,
                                 timeline_sounds=sounds,force_audio=force_audio,transition_seconds=transition_seconds,
                                 timeline_effects=scene.effects,asset_paths=assets,caption_cues=scene.caption_cues,preview=preview)
                    if report_path.is_file():
                        report=json.loads(report_path.read_text(encoding='utf-8'))
                        write_json_atomic(report_path,{**report,'timeline_render_key':render_key})
                        stage_cache.save_file(cache_render,output)
                        if cache_render.is_file():
                            stage_cache.save_json(cache_render.with_suffix('.json'),{**report,'timeline_render_key':render_key})
                            for suffix in ('.ass','.srt'):
                                if output.with_suffix(suffix).is_file():
                                    stage_cache.save_file(cache_render.with_suffix(suffix),output.with_suffix(suffix))
                progress.done('validation')
                rendered_count += 1
                validated_count += 1
                if batch_mode:
                    progress.update_batch('rendering', rendered_count, len(failed_clips), f'Clip {i+1}/{len(scenes)}')
                    progress.update_batch('validation', validated_count, len(failed_clips), f'Clip {i+1}/{len(scenes)}')
                validation=json.loads(output.with_suffix('.validation.json').read_text()) if output.with_suffix('.validation.json').is_file() else {}
                if preview:
                    outputs.append({'name':output.name,'duration':validation.get('duration',duration)})
                    continue
                thumbnail=output.with_suffix('.jpg')
                from .thumbnails import create as make_thumbnail
                progress.begin('thumbnail','RENDERING',operation=operation)
                thumbnail_report=make_thumbnail(output,thumbnail,tick=progress.tick) if not thumbnail.is_file() else {'method':'reused_existing_frame'}
                progress.done()
                outputs.append({'name':output.name,'title':candidate['title'],'approved':False,'duration':validation.get('duration',duration),'edit_duration':duration,'thumbnail':{'name':thumbnail.name,**thumbnail_report},'validation':validation})
                if clip_request.captions and output.with_suffix('.ass').is_file():
                    outputs[-1]['caption_artifact']=output.with_suffix('.ass').name
                if clip_request.cta_text:
                    outputs[-1]['cta']=clip_request.cta_text
                retained=save_edit_transcript(root,f'edit-clip-{i+1}{output_suffix}.json',clip_transcript,candidate['start_seconds'],candidate['end_seconds'])
                if retained:
                    outputs[-1]['edit_transcript']=retained
                digest=validation.get('media_fingerprint',{}).get('sha256') or media.media_fingerprint(output)['sha256']
                outputs[-1].update(render_id=f'{jid}:{i+1}',render_version=generation,output_hash=digest,hook=clip_request.hook,hook_candidates=hook_candidates,series={'id':jid,'title':candidate.get('series_title',candidate['title']),'part':candidate['part'],'parts':candidate['parts'],'previous_part':candidate['part']-1 if candidate['part']>1 else None,'next_part':candidate['part']+1 if candidate['part']<candidate['parts'] else None} if candidate.get('part') else None)
                clip_tasks[str(i)] = {
                    'index': i, 'clip': i + 1, 'status': 'reused' if clip_reused else 'completed',
                    'source_id': progress.source_id,
                    'interval': [round(offset + candidate['start_seconds'], 3), round(offset + candidate['end_seconds'], 3)],
                    'output_name': output.name, 'output_hash': digest,
                }
                # Preserve any already-validated outputs from prior partial attempts when reporting live outputs.
                merged_outputs = list(outputs)
                seen_names = {o['name'] for o in merged_outputs}
                for prior_name, prior_item in prior_outputs_by_name.items():
                    if prior_name not in seen_names and (root / prior_name).is_file():
                        merged_outputs.append(prior_item)
                update(result={
                    'outputs': merged_outputs,
                    'clips_completed': max(len(merged_outputs), validated_count),
                    'clips_total': len(candidates),
                    'planned_outputs': len(candidates),
                    'validated_outputs': max(len(merged_outputs), validated_count),
                    'failed_outputs': len(failed_clips),
                    'remaining_outputs': max(0, len(candidates) - max(len(merged_outputs), validated_count) - len(failed_clips)),
                    'clip_tasks': clip_tasks,
                })
            except InterruptedError:
                raise
            except Exception as clip_error:
                from .diagnostics import SYSTEMIC_CODES, classify_exception
                info = classify_exception(clip_error, progress.active or 'rendering')
                if not isolate_clips or isinstance(clip_error, NeedsReview) or info['code'] in SYSTEMIC_CODES:
                    raise
                progress.done(status='failed', message=info['message'], error_code=info['code'])
                failed_entry = {
                    'index': i, 'clip': i + 1, 'status': 'failed',
                    'source_id': progress.source_id,
                    'interval': [round(offset + candidate['start_seconds'], 3), round(offset + candidate['end_seconds'], 3)],
                    'error_code': info['code'], 'confidence': info['confidence'],
                    'message': info['message'], 'action': info['action'],
                    'retryable': info['retryable'],
                }
                if info.get('diagnostic'):
                    failed_entry['diagnostic'] = info['diagnostic']
                clip_tasks[str(i)] = failed_entry
                failed_clips.append(failed_entry)
                if batch_mode:
                    progress.update_batch('retrieval', retrieved_count, len(failed_clips))
                    progress.update_batch('rendering', rendered_count, len(failed_clips))
                    progress.update_batch('validation', validated_count, len(failed_clips))
                update(result={
                    'outputs': outputs,
                    'clips_completed': len(outputs),
                    'clips_total': len(candidates),
                    'planned_outputs': len(candidates),
                    'validated_outputs': len(outputs),
                    'failed_outputs': len(failed_clips),
                    'remaining_outputs': max(0, len(candidates) - len(outputs) - len(failed_clips)),
                    'failed_clips': failed_clips,
                    'clip_tasks': clip_tasks,
                    'partial_completion': len(outputs) > 0,
                })
        # Clean up temporary coalesced retrieval blocks once all clips are sliced.
        for block_file in downloaded_blocks.values():
            if block_file is not None:
                block_file.unlink(missing_ok=True)
        if batch_mode:
            progress.finish_batch('retrieval', retrieved_count, len(failed_clips))
            progress.finish_batch('rendering', rendered_count, len(failed_clips))
            progress.finish_batch('validation', validated_count, len(failed_clips))
        if failed_clips:
            failed_nums = ', '.join(f"#{f['clip']} ({f['interval'][0]:.1f}-{f['interval'][1]:.1f}s)" for f in failed_clips[:6])
            summary_msg = (
                f"{len(outputs)}/{len(scenes)} clips validated and preserved; "
                f"{len(failed_clips)} clip(s) failed ({failed_nums}). "
                f"Retry individual failed clips or retry the job without repeating completed clips."
            )
            all_retryable = all(f.get('retryable') for f in failed_clips)
            auto_retry = all_retryable and not job['result'].get('retry_clip_indices') and int(job['result'].get('retries', 0)) < 3
            failure_payload = {
                'code': failed_clips[0]['error_code'] if (auto_retry or not outputs) else 'PARTIAL_CLIP_FAILURE',
                'stage': 'rendering',
                'message': summary_msg[:500],
                'retryable': all_retryable if auto_retry else any(f.get('retryable') for f in failed_clips),
                'failed_clips': failed_clips,
            }
            update('QUEUED' if auto_retry else 'BLOCKED', error=summary_msg[:500], result={
                'outputs': outputs,
                'clip_tasks': clip_tasks,
                'failed_clips': failed_clips,
                'partial_completion': len(outputs) > 0,
                'planned_outputs': len(scenes),
                'validated_outputs': len(outputs),
                'failed_outputs': len(failed_clips),
                'remaining_outputs': len(failed_clips),
                'failure': failure_payload,
                'retry_clip_indices': None,
            })
            return
        if not preview:
            update(result={'partial_completion': False, 'failed_clips': [], 'failed_outputs': 0,
                           'remaining_outputs': 0, 'retry_clip_indices': None})
        progress.source_id = None
        if not preview and (compiling or request.gameplay_only):
            transcript['segments'].sort(key=lambda segment:segment['start'])
            transcript['text'] = ' '.join(s['text'] for s in transcript['segments'])
            write_json_atomic(root/'transcript.json',transcript,ensure_ascii=True)
            transcript_artifacts(root,transcript,timeline['duration_ms']/1000 if compiling else end-request.start,replace=True)
            update(result={'language':transcript['language']})

        def finish_preview(files):
            width,height=media.delivery_dimensions(request,True)
            update('REVIEW',result={'preview_pending':None,'cache_hits':progress.cache_hits,
                                    'preview':{'revision':timeline['revision'],'files':files,'width':width,'height':height}})

        if request.mode=='longs' and (len(outputs)>1 or cards):
            playlist=[*scenes]
            video_paths=[root/o['name'] for o in outputs]
            source_paths=list(raw_sources.values())
            for kind,card in cards.items():
                key=render_timeline.fingerprint([card.settings.model_dump(),request.output_height,preview])[:24]
                path=root/f'card-{kind}-{key}.mp4'
                progress.begin('rendering','RENDERING',operation=f'card-{kind}')
                if not path.is_file():
                    media.render_card(path,card,request,progress.tick,preview=preview)
                progress.done()
                index=int(card.settings.after_cold_open) if kind=='intro' else len(playlist)
                playlist.insert(index,card)
                video_paths.insert(index,path)
                source_paths.insert(index,path)
            progress.begin('rendering','RENDERING',operation='assemble-long')
            final=root/('proxy-long.mp4' if preview else f'long{output_suffix}.mp4')
            media.assemble_timeline(video_paths,final,playlist,request,progress.tick,reencode=bool(cards),preview=preview)
            progress.done()
            progress.begin('validation','RENDERING',operation='assemble-long')
            duration=timeline['duration_ms']/1000 if cards else sum(o['duration'] for o in outputs)-sum(s.overlap_ms for s in scenes)/1000
            validation=media.validate_output(final,duration,request=request,preview=preview)
            if not preview:
                fingerprint=media.media_fingerprint(final,request)
                write_json_atomic(final.with_suffix('.validation.json'),{**validation,'media_fingerprint':fingerprint})
            progress.done()
            if preview:
                finish_preview([final.name])
                return
            progress.begin('retrieval','RENDERING',operation='assemble-edit-source')
            raw=root/f'long-source{output_suffix}.mp4';media.assemble_timeline(source_paths,raw,playlist,request,progress.tick,reencode=bool(cards))
            progress.done()
            raw_sources[final.name]=raw
            progress.begin('thumbnail','RENDERING',operation='assemble-long')
            thumb=final.with_suffix('.jpg');thumbnail_report=make_thumbnail(final,thumb,tick=progress.tick)
            progress.done()
            from .compilation import append_transcript
            edit_speech=empty_transcript()
            for item,scene in zip(outputs,scenes):
                if item.get('edit_transcript'):
                    part=json.loads((root/item['edit_transcript']).read_text(encoding='utf-8'))
                    append_transcript(edit_speech,part,0,item['edit_duration'],scene.start_ms/1000)
            edit_duration=timeline['duration_ms']/1000
            retained=save_edit_transcript(root,f'edit-long{output_suffix}.json',edit_speech,0,edit_duration)
            outputs=[{'name':final.name,'title':metadata['title'],'approved':False,'duration':validation['duration'],'edit_duration':edit_duration,'validation':validation,'thumbnail':{'name':thumb.name,**thumbnail_report}}]
            if retained:
                outputs[0]['edit_transcript']=retained
            outputs[0].update(render_id=f'{jid}:long',render_version=generation,output_hash=fingerprint['sha256'])
        if preview:
            finish_preview([item['name'] for item in outputs])
            return
        if compiling:
            actual = outputs[0]['duration']
            target = result['target_duration']
            update(result={'actual_duration':actual,'duration_shortfall':actual<target*.95,
                           'within_target_duration':target*.95<=actual<=target*1.05})
        from . import metadata as publishing_metadata
        from .editorial import assess
        evidence_ranges = compilation_ranges if compiling else candidates
        contexts=[publishing_metadata.context(transcript,request,metadata,evidence_ranges if request.mode=='longs' else evidence_ranges[i:i+1],output,source_url) for i,output in enumerate(outputs)]
        prior_outputs=job['result'].get('previous_timeline_outputs') or job['result'].get('outputs',[])
        previous=[o.get('publishing_metadata') for o in prior_outputs]
        progress.begin('metadata','ANALYZING',len(outputs),'clips')
        drafts=publishing_metadata.generate_outputs(contexts,request.llm_model,previous,progress.tick)
        if request.series_mode=='connected' and drafts:
            for output in outputs:output['series']['title']=drafts[0]['title'].rsplit(' · ',1)[0]
        progress.done();progress.begin('editorial','ANALYZING',len(outputs),'clips')
        assessed=[]
        for i,(output,draft,ctx) in enumerate(zip(outputs,drafts,contexts)):
            output['publishing_metadata']=draft;output['title']=draft['title']
            if draft.get('thumbnail_text'):
                output['thumbnail'].update(make_thumbnail(root/output['name'],root/output['thumbnail']['name'],draft['thumbnail_text'],progress.tick))
            output['editorial']=assess(output,transcript,evidence_ranges if request.mode=='longs' else evidence_ranges[i:i+1],request,draft,assessed,request.metadata_preferences)
            assessed.append(output['editorial']);progress.tick(i+1,len(outputs))
        progress.done()
        update(result={'outputs':outputs,'publishing_state':'AWAITING_EDITORIAL_REVIEW','cache_hits':progress.cache_hits})
        from .reproducibility import record
        progress.begin('validation','RENDERING',operation='reproducibility')
        if not peaks.samples:
            peaks.sample()
        provenance_sources=sources if compiling else {'source-1':{'source':source,'metadata':metadata}}
        evidence=record(jid,timeline,provenance_sources,request,scenes,background,assets,hook_bindings,outputs,progress,peaks)
        write_json_atomic(root/'reproducibility.json',evidence,ensure_ascii=True)
        progress.done()
        update(result={'reproducibility':{'file':'reproducibility.json','timeline_sha256':evidence['timeline_sha256'],
                                         'application_commit':evidence['application_commit'],'resources':evidence['resources']}})
        metadata_obj={'job_id':jid,'request':request.model_dump(),'source':metadata,'language':transcript['language'],'candidates':candidates,'outputs':outputs}
        if request.save_drive:
            plan=delivery.prepare(root,request.mode,metadata_obj,raw_sources)
            update(result={'delivery_state':'PENDING','delivery_plan':plan,'delivery_worker':job['worker']})
            deliver(plan,verify_local=False)
        else:
            for output in outputs:
                if output['name'] in raw_sources:output['edit_source']={'local':raw_sources[output['name']].name}
            update(result={'outputs':outputs,'previous_timeline_outputs':None})
            write_json_atomic(root/'metadata.json',metadata_obj,ensure_ascii=True);progress.done('drive','skipped','Local export selected')
            update('READY')
    except InterruptedError:return
    except Exception as error:
        retryable = isinstance(error, media.MediaFailure) and error.retryable and stage!='UPLOADING'
        if stage=='UPLOADING' or isinstance(error,delivery.DeliveryError):
            code = 'DELIVERY_FAILED'
        elif isinstance(error, media.MediaFailure):
            code = error.code
        elif isinstance(error, NeedsReview):
            code = 'EDITORIAL_REVIEW_REQUIRED'
        elif isinstance(error, ValueError):
            code = 'INVALID_INPUT'
        else:
            code = 'STAGE_FAILED'
        from .diagnostics import MediaProcessError, sanitize
        safe=sanitize(str(error) if isinstance(error,(ValueError,RuntimeError,TimeoutError))
              else f'{type(error).__name__} in {stage}; inspect configuration and retry')[:500]
        failure_stage='drive' if code=='DELIVERY_FAILED' else progress.active or stage
        failure={'code':code,'stage':failure_stage,'message':safe,'retryable':retryable}
        failure_result={'failure':failure}
        if code=='DELIVERY_FAILED':
            failure_result['delivery_state']='FAILED'
        try:
            progress.done(status='failed',message=safe,error_code=code)
            if isinstance(error, MediaProcessError):
                failure_result['process_failure'] = error.diagnostic
            state = 'QUEUED' if retryable else 'BLOCKED' if code=='DELIVERY_FAILED' or isinstance(error,NeedsReview) else 'FAILED'
            update(state,error=safe,result=failure_result)
        except InterruptedError:pass
    finally:
        MODEL_PROGRESS.reset(model_context)
        cancel_event.set();heartbeat.join(timeout=1)
