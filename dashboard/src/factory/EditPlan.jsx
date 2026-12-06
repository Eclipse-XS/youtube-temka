import React, { useState } from "react";
import CaptionTrackEditor from "./CaptionTrackEditor.jsx";
import {brandKitPath,saveBrandKit} from "./channelStyle.js";

const soundKinds = {
  impact: "Удар",
  comedic_accent: "Комедійний акцент",
  whoosh: "Свист",
  bass_hit: "Басовий акцент",
  suspense: "Напружений акцент",
};

const effectKinds = {
  punch_in:"Наближення", animated_zoom:"Плавне наближення", crop:"Кадрування",
  freeze_frame:"Стоп-кадр", slow_motion:"Уповільнення", replay:"Повтор",
  text_overlay:"Текст поверх відео", image_overlay:"Зображення поверх відео",
  video_overlay:"Друге відео поверх кадру", visual_accent:"Кольорова рамка",
  gain:"Зміна гучності", audio_fade:"Плавна зміна гучності",
};

function CardEditor({label,card,onChange,coldOpen=false}) {
  const update=(key,value)=>onChange({...card,[key]:value});
  return <fieldset>
    <legend>{label}</legend>
    <label><input type="checkbox" checked={!!card} onChange={e=>onChange(e.target.checked?
      {title:"",duration:2,background:"#14172a",foreground:"#ffffff",font:"sans",animation:"slide"}:null)}/>
      Додати до відео
    </label>
    {card && <div className="grid">
      <label>Текст<input maxLength="100" value={card.title} onChange={e=>update("title",e.target.value)}/></label>
      <label>Тривалість, сек<input type="number" min=".5" max="8" step=".1" value={card.duration}
        onChange={e=>update("duration",+e.target.value)}/></label>
      <label>Фон<input type="color" value={card.background} onChange={e=>update("background",e.target.value)}/></label>
      <label>Колір тексту<input type="color" value={card.foreground} onChange={e=>update("foreground",e.target.value)}/></label>
      <label>Шрифт<select value={card.font} onChange={e=>update("font",e.target.value)}>
        <option value="sans">Без засічок</option><option value="serif">Із засічками</option>
        <option value="mono">Моноширинний</option>
      </select></label>
      <label>Анімація<select value={card.animation} onChange={e=>update("animation",e.target.value)}>
        <option value="slide">Зсув</option><option value="fade">Плавна поява</option>
      </select></label>
      {coldOpen && <label><input type="checkbox" checked={!!card.after_cold_open}
        onChange={e=>update("after_cold_open",e.target.checked)}/> Після першої сцени</label>}
    </div>}
  </fieldset>;
}

export default function EditPlan({ job, api, post, act, onSaved }) {
  const plan = job.result.edit_plan;
  const [segments,setSegmentsRaw] = useState(plan.segments);
  const [undoStack,setUndoStack] = useState([]);
  const [redoStack,setRedoStack] = useState([]);
  const [activeSceneId,setActiveSceneId] = useState(plan.segments[0]?.id ?? null);
  const [target,setTarget] = useState(plan.target_duration);
  const [preview,setPreview] = useState(null);
  const [saving,setSaving] = useState(false);
  const [library,setLibrary] = useState(null);
  const [intro,setIntro] = useState(("intro" in plan?plan.intro:job.request.intro)??null);
  const [outro,setOutro] = useState(("outro" in plan?plan.outro:job.request.outro)??null);
  const [chapterTitles,setChapterTitles] = useState(plan.chapter_titles??job.request.chapter_titles??false);
  const [styleSaved,setStyleSaved] = useState(null);
  const path = "/jobs/"+job.id;
  const setSegments = (updater) => {
    setSegmentsRaw((prev) => {
      const next = typeof updater === "function" ? updater(prev) : updater;
      if (next !== prev) {
        setUndoStack((stack) => [...stack.slice(-24), prev]);
        setRedoStack([]);
      }
      return next;
    });
  };
  const undo = () => {
    if (!undoStack.length) return;
    const previous = undoStack[undoStack.length - 1];
    setUndoStack((s) => s.slice(0, -1));
    setRedoStack((s) => [...s.slice(-24), segments]);
    setSegmentsRaw(previous);
  };
  const redo = () => {
    if (!redoStack.length) return;
    const next = redoStack[redoStack.length - 1];
    setRedoStack((s) => s.slice(0, -1));
    setUndoStack((s) => [...s.slice(-24), segments]);
    setSegmentsRaw(next);
  };
  const hasUnsavedEdits = JSON.stringify(segments) !== JSON.stringify(plan.segments) || target !== plan.target_duration;
  const previewFresh = job.result.preview?.revision === plan.revision && !hasUnsavedEdits;
  const length = segments.reduce((sum,s)=>sum+s.end_seconds-s.start_seconds-
    (s.transition==="crossfade"?(s.transition_duration??.5):0),(intro?.duration||0)+(outro?.duration||0));
  const change = (id,key,value) => setSegments(items=>items.map(s=>s.id===id?{...s,[key]:value}:s));
  const changeSound = (segment,index,key,value) => change(segment.id,"sounds",
    segment.sounds.map((sound,i)=>i===index?{...sound,[key]:value}:sound));
  const changeEffect = (segment,index,fields) => change(segment.id,"effects",
    segment.effects.map((effect,i)=>i===index?{...effect,...fields}:effect));
  const save = (action) => act(async () => {
    setSaving(true);
    try {
      const body = {revision:plan.revision,target_duration:target,intro,outro,chapter_titles:chapterTitles,segments:segments.map(
        ({id,start_seconds,end_seconds,transition,transition_duration,hook,sounds,effects,caption_track})=>
          ({id,start_seconds,end_seconds,transition,transition_duration,hook,sounds,effects,caption_track}))};
      if (action) await post(path+"/"+action,body);
      else await api(path+"/edit-plan",{method:"PATCH",body:JSON.stringify(body)});
      setUndoStack([]);
      setRedoStack([]);
      await onSaved();
    } finally {
      setSaving(false);
    }
  });
  return <section>
    <h2>План монтажу · ревізія {plan.revision}</h2>
    <p>
      {length.toFixed(1)} сек · {segments.length} фрагментів ·{" "}
      <strong>{previewFresh ? `Відеопрев’ю актуальне (rev ${plan.revision})` : hasUnsavedEdits ? "Є незбережені зміни" : "Орієнтовний план (без свіжого відеопрев’ю)"}</strong>
    </p>
    <div className="actions">
      <button type="button" disabled={!undoStack.length} onClick={undo}>Скасувати дію ({undoStack.length})</button>
      <button type="button" disabled={!redoStack.length} onClick={redo}>Повернути ({redoStack.length})</button>
    </div>
    <div aria-label="Таймлайн сцен" style={{display:"flex",gap:"4px",overflowX:"auto",padding:"8px 0",margin:"8px 0",borderTop:"1px solid rgba(255,255,255,0.12)",borderBottom:"1px solid rgba(255,255,255,0.12)"}}>
      {segments.map((s, idx) => {
        const dur = Math.max(0.5, s.end_seconds - s.start_seconds);
        const pct = Math.max(6, Math.round((dur / Math.max(1, length)) * 100));
        const selected = activeSceneId === s.id;
        return (
          <button
            key={s.id}
            type="button"
            onClick={() => {
              setActiveSceneId(s.id);
              document.getElementById(`scene-card-${s.id}`)?.scrollIntoView({ behavior: "smooth", block: "nearest" });
            }}
            style={{
              flex: `${pct} 0 auto`,
              minWidth: "84px",
              textAlign: "left",
              padding: "6px 8px",
              border: selected ? "2px solid #7c8cff" : "1px solid rgba(255,255,255,0.2)",
              borderRadius: "6px",
              fontSize: "12px",
            }}
          >
            <b>#{idx + 1}</b> · {dur.toFixed(1)}с<br />
            <small>{s.source_id} · {s.transition}{(s.effects?.length || 0) > 0 ? ` · ${s.effects.length}fx` : ""}{(s.sounds?.length || 0) > 0 ? ` · ${s.sounds.length}sfx` : ""}</small>
          </button>
        );
      })}
    </div>
    {job.result.source_balance && (
      <details>
        <summary>Баланс джерел ({job.result.source_balance.mode}) · {job.result.source_balance.all_within_tolerance ? "в межах ±20%" : "є відхилення"}</summary>
        <ul>
          {Object.entries(job.result.source_balance.sources || {}).map(([sid, info]) => (
            <li key={sid}>
              <b>{sid}</b>: {info.selected_seconds}с / ціль {info.target_seconds}с ({info.deviation_pct >= 0 ? "+" : ""}{info.deviation_pct}%)
              {info.shortfall_reason ? ` · ${info.shortfall_reason}` : ""}
            </li>
          ))}
        </ul>
      </details>
    )}
    {job.result.preview?.revision===plan.revision && <details open>
      <summary>Rendered timeline proxy · ревізія {plan.revision}{hasUnsavedEdits ? " (застаріле після локальних правок)" : ""}</summary>
      {job.result.preview.files.map(name=><video key={name} controls preload="metadata"
        src={`/api${path}/files/${name}?revision=${plan.revision}`}/>)}
    </details>}
    {target!==null && <label>Цільова тривалість, сек
      <input type="number" min="10" max="3600" value={target} onChange={e=>setTarget(+e.target.value)}/>
    </label>}
    {job.request.mode==="longs" && !job.request.silence_removal && <details>
      <summary>Заставка й кінцівка</summary>
      <CardEditor label="Заставка" card={intro} onChange={setIntro} coldOpen/>
      <CardEditor label="Кінцівка" card={outro} onChange={setOutro}/>
      {job.result.narrative_plan && <label><input type="checkbox" checked={chapterTitles}
        onChange={e=>setChapterTitles(e.target.checked)}/> Показувати назви розділів</label>}
      {job.request.publish_channel && <>
        <button type="button" onClick={()=>act(async()=>{
          const kit=await api(brandKitPath(job.request.publish_channel,'longs'));
          const saved=await saveBrandKit(api,kit,{...kit.settings,intro,outro,chapter_titles:chapterTitles});
          setStyleSaved(saved.revision);
        })}>Зберегти оформлення для каналу</button>
        {styleSaved && <small role="status">Ревізію {styleSaved} збережено на сервері.</small>}
      </>}
    </details>}
    {segments.map((s,index) => {
      const source = plan.sources[s.source_id];
      const start = s.start_seconds+s.source_offset, end = s.end_seconds+s.source_offset;
      const duration = end-start;
      const local = source.source.startsWith("upload:");
      let sourceLink;
      if (!local && source.source.startsWith("https://")) {
        const url = new URL(source.source);
        url.searchParams.set("t",Math.floor(start)+"s");
        sourceLink = url.toString();
      }
      return <article className="candidate" id={`scene-card-${s.id}`} key={s.id}>
        <b>{s.title}</b>
        <p>{source.title} · {start.toFixed(1)}–{end.toFixed(1)} сек у джерелі</p>
        <small>{s.score==null?"":'Оцінка '+s.score.toFixed(1)+' · '}{s.reason}</small>
        {!!s.edit_decisions?.length && (
          <details>
            <summary>Рішення Edit Director ({s.edit_decisions.length})</summary>
            <ul>
              {s.edit_decisions.map((d, di) => (
                <li key={di}>
                  <code>{d.effect_type}</code> ({d.start}–{d.end} с) · {d.purpose} <small>({d.evidence})</small>
                </li>
              ))}
            </ul>
          </details>
        )}
        <div className="grid">
          <label>Початок від початку аналізу, сек
            <input type="number" min="0" step=".1" value={s.start_seconds}
              onChange={e=>change(s.id,"start_seconds",+e.target.value)}/>
          </label>
          <label>Кінець від початку аналізу, сек
            <input type="number" min="0" step=".1" value={s.end_seconds}
              onChange={e=>change(s.id,"end_seconds",+e.target.value)}/>
          </label>
          <label>Перехід
            <select value={s.transition} onChange={e=>change(s.id,"transition",e.target.value)}>
              <option value="cut">Прямий монтаж</option><option value="fade">Затемнення</option>
              {job.request.mode==="longs" && index>0 && !job.request.silence_removal &&
                <option value="crossfade">Плавне накладання з попередньою сценою</option>}
            </select>
          </label>
          {s.transition!=="cut" && <label>Тривалість переходу, сек
            <input type="number" min=".1" max="2" step=".1" value={s.transition_duration??""}
              placeholder={s.transition==="crossfade"?"0.5":"0.25"}
              onChange={e=>change(s.id,"transition_duration",e.target.value===""?null:+e.target.value)}/>
          </label>}
        </div>
        <details>
          <summary>Напис і звукові ефекти</summary>
          <label>Напис
            <select value={s.hook==null?"inherit":s.hook.disabled?"off":"manual"} onChange={e=>change(s.id,"hook",
              e.target.value==="inherit"?null:e.target.value==="off"?{text:"",disabled:true}:
                {text:job.request.hook||"",start:0,end:null})}>
              <option value="inherit">Як у завданні</option><option value="manual">Власний напис</option>
              <option value="off">Без напису</option>
            </select>
          </label>
          {s.hook && !s.hook.disabled && <div className="grid">
            <label>Текст
              <input maxLength="120" value={s.hook.text} onChange={e=>change(s.id,"hook",{...s.hook,text:e.target.value})}/>
            </label>
            <label>Показати на секунді
              <input type="number" min="0" max={duration} step=".1" value={s.hook.start}
                onChange={e=>change(s.id,"hook",{...s.hook,start:+e.target.value})}/>
            </label>
            <label>Приховати на секунді
              <input type="number" min=".1" max={duration} step=".1" value={s.hook.end??""} placeholder="До кінця сцени"
                onChange={e=>change(s.id,"hook",{...s.hook,end:e.target.value===""?null:+e.target.value})}/>
            </label>
          </div>}
          {(s.sounds||[]).map((sound,i)=><div className="grid" key={i}>
            <label>Ефект
              <select value={sound.kind} onChange={e=>changeSound(s,i,"kind",e.target.value)}>
                {Object.entries(soundKinds).map(([kind,label])=><option key={kind} value={kind}>{label}</option>)}
              </select>
            </label>
            <label>Початок, сек
              <input type="number" min="0" max={duration} step=".1" value={sound.start}
                onChange={e=>changeSound(s,i,"start",+e.target.value)}/>
            </label>
            <label>Гучність
              <input type="number" min="0" max="1" step=".05" value={sound.gain}
                onChange={e=>changeSound(s,i,"gain",+e.target.value)}/>
            </label>
            <button type="button" onClick={()=>change(s.id,"sounds",s.sounds.filter((_,index)=>index!==i))}>Прибрати ефект</button>
          </div>)}
          <button type="button" disabled={s.sounds?.length>=8} onClick={()=>change(s.id,"sounds",
            [...(s.sounds||[]),{kind:"impact",start:0,gain:.25}])}>Додати звук</button>
        </details>
        {!job.request.silence_removal && <details onToggle={e=>{
          if (e.target.open && library===null) act(async()=>setLibrary(await api("/library")));
        }}>
          <summary>Ефекти монтажу</summary>
          {(s.effects||[]).map((effect,i)=>{
            const spatial=["punch_in","animated_zoom","crop"].includes(effect.kind);
            const overlay={image_overlay:"logos",video_overlay:"backgrounds"}[effect.kind];
            const numeric=(key,label,min,max,step,initial)=><label key={key}>{label}
              <input type="number" min={min} max={max} step={step} value={effect[key]??initial}
                onChange={e=>changeEffect(s,i,{[key]:+e.target.value})}/>
            </label>;
            return <div className="grid" key={effect.id||i}>
              <label>Тип ефекту
                <select value={effect.kind} onChange={e=>changeEffect(s,i,{kind:e.target.value,asset:null})}>
                  {Object.entries(effectKinds).map(([kind,label])=><option key={kind} value={kind}>{label}</option>)}
                </select>
              </label>
              {numeric("start","Початок, сек",0,duration,.1,0)}
              {numeric("end","Кінець, сек",.1,duration,.1,1)}
              {spatial && numeric("scale","Масштаб",1.01,3,.05,1.3)}
              {(spatial||overlay||effect.kind==="text_overlay") && <>
                {numeric("x","Горизонтальна позиція",0,1,.05,.5)}
                {numeric("y","Вертикальна позиція",0,1,.05,.5)}
              </>}
              {effect.kind==="slow_motion" && numeric("rate","Швидкість",.25,.95,.05,.5)}
              {effect.kind==="replay" && numeric("replay_start","Початок оригіналу, сек",0,effect.start,.1,0)}
              {effect.kind==="gain" && numeric("gain","Множник гучності",0,2,.05,.5)}
              {effect.kind==="audio_fade" && <label>Напрямок
                <select value={effect.fade_direction||"in"} onChange={e=>changeEffect(s,i,{fade_direction:e.target.value})}>
                  <option value="in">Наростання</option><option value="out">Затихання</option>
                </select>
              </label>}
              {effect.kind==="text_overlay" && <label>Текст
                <input maxLength="120" value={effect.text||""} onChange={e=>changeEffect(s,i,{text:e.target.value})}/>
              </label>}
              {["text_overlay","visual_accent"].includes(effect.kind) && <label>Колір
                <input type="color" value={effect.color||"#ffffff"} onChange={e=>changeEffect(s,i,{color:e.target.value})}/>
              </label>}
              {overlay && <label>Файл із бібліотеки
                <select value={effect.asset||""} onChange={e=>changeEffect(s,i,{asset:e.target.value||null})}>
                  <option value="">Виберіть файл</option>
                  {(library||[]).filter(item=>item.kind===overlay&&item.availability==="AVAILABLE").map(item=>
                    <option key={item.name} value={item.name}>{item.name}</option>)}
                </select>
              </label>}
              <button type="button" onClick={()=>change(s.id,"effects",s.effects.filter((_,index)=>index!==i))}>Прибрати ефект</button>
            </div>;
          })}
          <button type="button" disabled={s.effects?.length>=12} onClick={()=>change(s.id,"effects",
            [...(s.effects||[]),{kind:"punch_in",start:2,end:3,replay_start:0}])}>Додати ефект</button>
        </details>}
        {!job.request.silence_removal && <CaptionTrackEditor track={s.caption_track} revision={s.caption_revision}
          duration={duration} onChange={value=>change(s.id,"caption_track",value)}
          loadCues={()=>act(async()=>{
            const data=await api(`${path}/edit-plan/${s.id}/captions`);
            change(s.id,"caption_track",{...s.caption_track,cues:data.cues});
          })}/>}
        <div className="actions">
          <button type="button" disabled={!index} onClick={()=>setSegments(items=>{
            const ordered=[...items];
            [ordered[index-1],ordered[index]]=[ordered[index],ordered[index-1]];
            if (ordered[0].transition==="crossfade") ordered[0]={...ordered[0],transition:"cut"};
            return ordered;
          })}>Вище</button>
          <button type="button" disabled={segments.length===1}
            onClick={()=>setSegments(items=>items.filter(item=>item.id!==s.id).map((item,i)=>
              i===0&&item.transition==="crossfade"?{...item,transition:"cut"}:item))}>Прибрати</button>
          {local && <button type="button" onClick={()=>setPreview(preview===s.id?null:s.id)}>Переглянути</button>}
          {sourceLink && <a href={sourceLink} target="_blank" rel="noreferrer">Відкрити джерело</a>}
        </div>
        {local && preview===s.id && <video controls preload="metadata"
          src={"/api/source-preview/"+encodeURIComponent(source.source.slice(7))+"#t="+Math.max(0,start)+","+end}/>}
      </article>;
    })}
    <div className="actions">
      <button type="button" disabled={saving} onClick={()=>save()}>Зберегти план</button>
      <button type="button" disabled={saving} onClick={()=>save("preview")}>Створити відеопрев’ю</button>
      <button type="button" className="primary" disabled={saving} onClick={()=>save("render")}>Схвалити й рендерити</button>
    </div>
  </section>;
}
