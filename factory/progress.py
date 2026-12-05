"""Measured stage and aggregate-batch checkpoints shared by local and remote workers."""
import time
from contextvars import ContextVar


MODEL_PROGRESS = ContextVar('factory_model_progress', default=None)

STAGES=[('source','Source Analysis'),('extraction','Download / Extraction'),('transcription','Transcription'),('language','Language Detection'),('highlights','AI Highlight Selection'),('hooks','Hook Candidates'),('retrieval','Video Retrieval'),('captions_audio','Audio / Caption Processing'),('rendering','Rendering'),('validation','Output Validation'),('metadata','Metadata Generation'),('editorial','Editorial Validation'),('drive','Drive Upload / Verification')]


class Progress:
    def __init__(self,update):
        self.update=update
        self.active=None
        self.counters={}
        self.batches={}
        self.source_id=None
        self.last_tick=0.0
        self.model_requests=0
        self.model_limits=None
        self.model_usage={}
        self.installed_models=None
        self.cache_hits={}
        self.stage_seconds={}
        self.inference_metrics=[]

    def reused(self, stage):
        self.cache_hits[stage]=self.cache_hits.get(stage,0)+1

    def begin_batch(self, key, total_items, unit='clips', *, completed=0, failed=0, message=None):
        """Track aggregate multi-item stage progress so clip 1 never marks the stage completed."""
        self.batches[key]={'total':total_items,'completed':completed,'failed':failed,'unit':unit}
        self.update(stage_update={
            'key':key,'status':'running','current':completed,'total':total_items,'unit':unit,
            'message':message or f'{completed}/{total_items} {unit}',
            'source_id':self.source_id,'project':True,
        })

    def update_batch(self, key, completed, failed=0, current_label=None):
        batch=self.batches.get(key)
        if not batch:
            return
        batch['completed']=max(batch['completed'],completed)
        batch['failed']=failed
        total=batch['total']
        unit=batch['unit']
        parts=[f"{batch['completed']}/{total} {unit}"]
        if failed:
            parts.append(f'{failed} failed')
        if current_label:
            parts.append(current_label)
        self.update(stage_update={
            'key':key,'status':'running','current':batch['completed'],'total':total,'unit':unit,
            'message':' · '.join(parts),'source_id':self.source_id,'project':True,
        })

    def finish_batch(self, key, completed=None, failed=None, message=None):
        batch=self.batches.pop(key,None)
        if not batch:
            return
        done_count=batch['completed'] if completed is None else max(batch['completed'],completed)
        fail_count=batch['failed'] if failed is None else failed
        total=batch['total']
        unit=batch['unit']
        status='failed' if fail_count>0 or done_count<total else 'completed'
        summary=message or (f'{done_count}/{total} {unit} completed; {fail_count} failed' if fail_count else f'{done_count}/{total} {unit} completed')
        self.update(stage_update={
            'key':key,'status':status,'current':done_count,'total':total,'unit':unit,
            'message':summary,'source_id':self.source_id,'project':True,
        })

    def begin(self,key,state=None,total=None,unit=None,message=None,*,operation=None,**details):
        self.active=key
        self.last_tick=time.monotonic()
        self.model_requests=0
        in_batch=key in self.batches
        s={'key':key,'status':'running','current':None,'total':total,'unit':unit,'message':message,
           'source_id':self.source_id,'operation_id':operation or key,'details':details,
           'started_at':self.last_tick,'project':not in_batch}
        self.counters[key]=s
        self.update(state,result={'active_stage':key},stage_update=s)
        if in_batch and message:
            batch=self.batches[key]
            self.update_batch(key,batch['completed'],batch['failed'],message)

    def tick(self,current=None,total=None):
        if not self.active:
            self.update()
            return
        s=self.counters[self.active]
        if current is not None:s['current']=current
        if total is not None:s['total']=total
        now=time.monotonic()
        if now-self.last_tick<1:
            return
        in_batch=self.active in self.batches
        self.update(current=s.get('current'),total=s.get('total'),
                    stage_update={**s,'project':not in_batch})
        if in_batch and s.get('current') is not None and s.get('total'):
            pct=min(100,int(round(100*s['current']/s['total'])))
            batch=self.batches[self.active]
            label=f"{s.get('message') or s.get('operation_id','item')} ({pct}%)"
            self.update_batch(self.active,batch['completed'],batch['failed'],label)
        self.last_tick=now

    def done(self,key=None,status='completed',message=None,*,error_code=None):
        key=key or self.active
        if not key:return
        in_batch=key in self.batches
        s={**self.counters.get(key,{'key':key,'source_id':self.source_id,'operation_id':key}),
           'status':status,'error_code':error_code,'project':not in_batch}
        if message is not None:s['message']=message
        if status=='completed' and s.get('total') is not None:s['current']=s['total']
        started=s.pop('started_at',None)
        if started is not None:
            self.stage_seconds[key]=self.stage_seconds.get(key,0)+time.monotonic()-started
        self.update(stage_update=s)
        self.counters.pop(key,None)
        if key==self.active:self.active=None

    def next_model_request(self):
        self.model_requests+=1
        group=self.counters.get(self.active,{})
        return f"{group.get('operation_id','inference')}-model-{self.model_requests}"

    def limit_models(self,request,previous_usage):
        self.model_limits={'text':request.max_text_model_calls,'visual':request.max_visual_model_calls,
                           'context':request.max_model_context_tokens,'output':request.max_model_output_tokens,
                           'seconds':request.max_model_seconds}
        self.model_usage={key:previous_usage.get(key,0) for key in self.model_limits}

    def reserve_model(self,model_type,context,output):
        if self.model_limits is None:
            return float('inf')
        cost={model_type:1,'context':context,'output':output}
        remaining=self.model_limits['seconds']-self.model_usage['seconds']
        if remaining<=0 or any(self.model_usage[key]+value>self.model_limits[key] for key,value in cost.items()):
            return 0
        for key,value in cost.items():
            self.model_usage[key]+=value
        return remaining

    def model(self,operation,status,details,*,error_code=None):
        if status in ('completed','failed','skipped'):
            self.inference_metrics.append({'operation':operation,'source_id':self.source_id,
                                           'status':status,'error_code':error_code,**details})
        self.update(stage_update={'key':self.active or 'inference','source_id':self.source_id,
                                 'operation_id':operation,'status':status,'project':False,
                                 'error_code':error_code,'details':details})
