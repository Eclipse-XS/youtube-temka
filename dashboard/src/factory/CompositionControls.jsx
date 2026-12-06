import React,{useEffect,useRef,useState} from 'react';
import {brandKitPath,loadLegacyChannelStyle,saveBrandKit} from './channelStyle.js';

const layouts={
  auto:['Auto','Автоматичний вибір кадрування'],
  action_crop:['Action-Aware Crop','Стеження за основною дією в кадрі'],
  face_crop:['Face-Aware Crop','Стеження за обличчям / спікером'],
  center_crop:['Center Crop','Центральна частина кадру'],
  blur_background:['Blurred Sides','Повний кадр на розмитому фоні'],
  full_frame:['Full Frame','Повний кадр без обрізання'],
  split_screen:['Split Screen','Основне відео зверху, фонове знизу'],
};
const legacyToStrategy = { auto: 'auto', smart: 'face_crop', crop: 'center_crop', blur: 'blur_background', gameplay: 'split_screen' };
const strategyToLegacy = { auto: 'auto', action_crop: 'smart', face_crop: 'smart', center_crop: 'crop', blur_background: 'blur', full_frame: 'blur', original: 'blur', split_screen: 'gameplay' };
const textModes={none:'No Text',subtitles:'Subtitles',static_hook:'Static Hook',hook_subtitles:'Hook + Subtitles',custom:'Custom Text'};
const captionStyles={pop:'Pop',karaoke:'Karaoke',clean:'Clean',gameplay_minimal:'Gameplay Minimal',
  gaming_comic:'Gaming Comic',bold_karaoke:'Bold Karaoke',one_word:'Одне слово',two_to_three_words:'До трьох слів',
  boxed_reaction:'Boxed Reaction',clean_longs:'Clean Longs',action_labels:'Мітки дій',captions_off:'Вимкнені'};

export function LayoutPreview({form,thumbnail,video}) {
  const strategy = form.framing_strategy || legacyToStrategy[form.preset] || 'auto';
  const wide=form.mode==='longs',split=!wide&&(strategy==='split_screen'||form.preset==='gameplay'),blur=!wide&&(strategy==='blur_background'||strategy==='full_frame'||form.preset==='blur');
  const hookTop={top:12,center:45,bottom:65}[form.hook_position || 'top'];
  const logoPos = form.logo_position || 'top_right';
  const logoStyle = {
    opacity: form.logo_opacity ?? 1,
    width: `${Math.round((form.logo_size ?? 0.125) * 100)}%`,
    top: logoPos.startsWith('top') ? '6%' : 'auto',
    bottom: logoPos.startsWith('bottom') ? '6%' : 'auto',
    left: logoPos.endsWith('left') ? '6%' : 'auto',
    right: logoPos.endsWith('right') ? '6%' : 'auto',
  };
  const frame=thumbnail ? <img src={thumbnail} alt="Кадр джерела"/> : video ? <video src={video} muted playsInline preload="metadata" controls/> : <span>Додайте джерело для перегляду кадру</span>;
  return <figure className="layout-preview"><div className={`layout-frame ${wide?'wide':''} ${blur?'blurred':''} ${split?'split':''}`}>
    <div className="main-frame" style={split?{height:`${(form.split_ratio||.5)*100}%`}:undefined}>{frame}</div>{split&&<div className="secondary-frame" style={{height:`${(1-(form.split_ratio||.5))*100}%`}}>{form.background_mode==='none'?'Додаткове відео вимкнене':form.background?<img src={`/api/library/backgrounds/${form.background}/frame`} alt="Кадр додаткового відео"/>:'Додаткове відео з бібліотеки'}</div>}
    {['static_hook','hook_subtitles','custom'].includes(form.text_mode)&&<strong className="preview-hook" style={{
      top:`${Math.max(5,Math.min(85,hookTop+100*(form.hook_y||0)/(wide ? form.output_height || 720 : 1920)))}%`,
      marginLeft:`${100*(form.hook_x||0)/(wide ? (form.output_height || 720)*16/9 : 1080)}%`,
      color:form.hook_color||'#fff',background:form.hook_box===false?'transparent':`rgba(0,0,0,${form.hook_box_opacity ?? .65})`,
      padding:`${(form.hook_padding ?? 14)/6}px`,whiteSpace:form.hook_wrap===false?'pre':'pre-wrap',
      fontFamily:{sans:'sans-serif',serif:'serif',mono:'monospace'}[form.hook_font||'sans'],fontSize:Math.max(9,(form.hook_font_size||48)/6)
    }}>{form.hook||'Заголовок відео'}</strong>}
    {(form.text_mode?['subtitles','hook_subtitles'].includes(form.text_mode):form.captions)&&<span className="preview-subtitles">Приклад субтитрів</span>}
    {form.logo_asset&&<span className="preview-logo" style={logoStyle}><img src={`/api/library/logos/${form.logo_asset}`} alt="Лого" style={{width:'100%'}}/></span>}
  </div><figcaption>Approximate layout preview · {layouts[strategy]?.[1] || strategy}. Фактична композиція перевіряється на рендері FFmpeg.</figcaption></figure>;
}

export default function CompositionControls({form,set,api,backgrounds=[],channels=[],thumbnail,video}) {
  const [assets,setAssets]=useState([]);
  const [kit,setKit]=useState(null);
  const [kitMessage,setKitMessage]=useState('');
  const [savingKit,setSavingKit]=useState(false);
  const channel=form.publish_channel;
  const mode=form.mode;
  const selection=useRef(null);
  selection.current=`${channel}/${mode}`;
  const activeKit=kit && kit.channel===channel && kit.mode===mode ? kit : null;
  const captions=form.caption_appearance || {};
  const setCaption=(key,value)=>set('caption_appearance',{...captions,[key]:value});
  useEffect(()=>{fetch('/api/library').then(r=>r.ok?r.json():[]).then(setAssets).catch(()=>{});},[]);
  useEffect(()=>{
    if(!channel)return;
    const request=new AbortController();
    api(brandKitPath(channel,mode),{signal:request.signal}).then(setKit).catch(error=>{
      if(!request.signal.aborted)setKitMessage(error.message);
    });
    return ()=>request.abort();
  },[api,channel,mode]);

  function applyStyle() {
    const settings=activeKit.revision?activeKit.settings:loadLegacyChannelStyle(channel);
    for(const [key,value] of Object.entries(settings)) {
      if (['intro','outro'].includes(key) && (mode!=='longs'||form.silence_removal)) continue;
      if (key==='audio_mode' && value==='voiceover' && form.workflow==='compilation') continue;
      set(key,value);
    }
    set('brand_kit_revision',activeKit.revision||null);
    setKitMessage(activeKit.revision?`Застосовано ревізію ${activeKit.revision}.`:'Застосовано стиль із цього браузера.');
  }

  async function saveStyle() {
    const context=selection.current;
    setSavingKit(true);
    setKitMessage('');
    try {
      const settings=Object.fromEntries(activeKit.fields.filter(key=>form[key]!==undefined).map(key=>[key,form[key]]));
      const saved=await saveBrandKit(api,activeKit,settings);
      if(selection.current!==context)return;
      setKit(saved);
      set('brand_kit_revision',saved.revision);
      setKitMessage(`Ревізію ${saved.revision} збережено на сервері.`);
    } catch(error) {
      setKitMessage(error.message);
    } finally {
      setSavingKit(false);
    }
  }

  return <section className="composition-controls"><div className="grid">
    <label>Канал / профіль<select disabled={savingKit} value={channel||''} onChange={e=>{
      const channel=channels.find(c=>c.id===e.target.value);set('publish_channel',channel?.id||null);set('publish_automatic',false);
      set('brand_kit_revision',null);
      setKitMessage('');
      if(channel?.preferences?.metadata_language)set('metadata_language',channel.preferences.metadata_language);
      if(channel?.preferences?.editing_preset)set('preset',channel.preferences.editing_preset);
    }}><option value="">Без публікації · ручний перегляд</option>{channels.map(c=><option key={c.id} value={c.id}>{c.preferences?.profile_name||c.title} · {c.preferences?.metadata_language||'auto'}</option>)}</select></label>
    {channel&&<div>
      {activeKit && <>
        {(activeKit.revision>0 || Object.keys(loadLegacyChannelStyle(channel)).length>0) &&
          <button type="button" disabled={savingKit} onClick={applyStyle}>
            {activeKit.revision?`Застосувати стиль · ревізія ${activeKit.revision}`:'Завантажити стиль із цього браузера'}
          </button>}
        <button type="button" onClick={saveStyle}
          disabled={savingKit || (activeKit.revision>0 && form.brand_kit_revision!==activeKit.revision)}>
          Зберегти стиль каналу · {mode==='longs'?'Longs':'Shorts'}
        </button>
      </>}
      {kitMessage&&<small role="status">{kitMessage}</small>}
    </div>}
    <label>Текст<select value={form.text_mode||(form.captions?'subtitles':'none')} onChange={e=>{set('text_mode',e.target.value);set('captions',['subtitles','hook_subtitles'].includes(e.target.value));if(['none','subtitles'].includes(e.target.value))set('hook','');}}>{Object.entries(textModes).map(([id,name])=><option key={id} value={id}>{name}</option>)}</select></label>
    {(form.captions || form.text_mode==='subtitles' || form.text_mode==='hook_subtitles' || form.caption_style==='captions_off') && <label>Стиль субтитрів
      <select value={form.caption_style || 'pop'} onChange={e=>set('caption_style',e.target.value)}>
        {Object.entries(captionStyles).map(([key,label])=><option key={key} value={key}>{label}</option>)}
      </select>
    </label>}
    {form.mode==='shorts'&&<label>Візуальне кадрування<select value={form.framing_strategy||legacyToStrategy[form.preset]||'auto'} onChange={e=>{set('framing_strategy',e.target.value);set('preset',strategyToLegacy[e.target.value]||'auto');}}>{Object.entries(layouts).map(([id,[label]])=><option key={id} value={id}>{label}</option>)}</select></label>}
    <label>Логотип Brand Kit<select value={form.logo_asset||''} onChange={e=>set('logo_asset',e.target.value||null)}><option value="">Без логотипа</option>{assets.filter(a=>a.kind==='logos'&&a.availability==='AVAILABLE').map(a=><option key={a.name} value={a.name}>{a.name}</option>)}</select></label>
    {form.logo_asset&&<>
      <label>Позиція лого<select value={form.logo_position||'top_right'} onChange={e=>set('logo_position',e.target.value)}>
        <option value="top_right">Зверху справа</option><option value="top_left">Зверху зліва</option>
        <option value="bottom_right">Знизу справа</option><option value="bottom_left">Знизу зліва</option>
      </select></label>
      <label>Розмір лого<input type="number" min="0.05" max="0.3" step="0.01" value={form.logo_size ?? 0.125} onChange={e=>set('logo_size',+e.target.value)}/></label>
      <label>Непрозорість лого<input type="number" min="0.1" max="1" step="0.05" value={form.logo_opacity ?? 1} onChange={e=>set('logo_opacity',+e.target.value)}/></label>
      <label>Анімація лого<select value={form.logo_animation||'none'} onChange={e=>set('logo_animation',e.target.value)}>
        <option value="none">Без анімації</option><option value="fade">Плавна поява</option>
      </select></label>
    </>}
    {form.mode==='shorts'&&<label>Додаткове відео<select value={['none','random'].includes(form.background_mode)?form.background_mode:form.background||'auto'} onChange={e=>{set('background_mode',['none','auto','random'].includes(e.target.value)?e.target.value:'specific');set('background',['none','auto','random'].includes(e.target.value)?null:e.target.value);}}><option value="none">Без додаткового відео</option><option value="auto">Автовибір з бібліотеки</option><option value="random">Випадковий із категорії</option>{backgrounds.map(name=><option key={name}>{name}</option>)}</select></label>}
    {form.mode==='shorts'&&form.background_mode==='random'&&<label>Категорія фону<select value={form.background_category||''} onChange={e=>set('background_category',e.target.value||null)}><option value="">Усі дозволені</option>{[...new Set(assets.filter(a=>a.kind==='backgrounds').map(a=>a.category))].map(c=><option key={c}>{c}</option>)}</select></label>}
  </div>
  {['static_hook','hook_subtitles','custom'].includes(form.text_mode)&&<fieldset>
    <legend>Заголовок</legend>
    <div className="grid">
      <label>Текст<textarea maxLength={120} value={form.hook||''} placeholder="Залиште порожнім для AI-кандидатів" onChange={e=>set('hook',e.target.value)}/></label>
      <label>Початок, сек<input type="number" min="0" max="600" step=".1" value={form.hook_start ?? 0} onChange={e=>set('hook_start',+e.target.value)}/></label>
      <label>Тривалість, сек<input type="number" min=".5" max="30" step=".5" disabled={!!form.hook_pinned} value={form.hook_duration||3} onChange={e=>set('hook_duration',+e.target.value)}/></label>
      <label>Позиція<select value={form.hook_position||'top'} onChange={e=>set('hook_position',e.target.value)}><option value="top">Зверху</option><option value="center">По центру</option><option value="bottom">Знизу</option></select></label>
      <label>Зсув X, пікселі<input type="number" min="-480" max="480" value={form.hook_x ?? 0} onChange={e=>set('hook_x',+e.target.value)}/></label>
      <label>Зсув Y, пікселі<input type="number" min="-480" max="480" value={form.hook_y ?? 0} onChange={e=>set('hook_y',+e.target.value)}/></label>
      <label>Непрозорість підкладки<input type="number" min="0" max="1" step=".05" disabled={form.hook_box===false} value={form.hook_box_opacity ?? .65} onChange={e=>set('hook_box_opacity',+e.target.value)}/></label>
      <label>Внутрішній відступ, пікселі<input type="number" min="0" max="48" disabled={form.hook_box===false} value={form.hook_padding ?? 14} onChange={e=>set('hook_padding',+e.target.value)}/></label>
    </div>
    <label className="check"><input type="checkbox" checked={!!form.hook_pinned} onChange={e=>set('hook_pinned',e.target.checked)}/> Показувати до кінця кліпу</label>
    <label className="check"><input type="checkbox" checked={form.hook_wrap!==false} onChange={e=>set('hook_wrap',e.target.checked)}/> Автоматично переносити рядки</label>
  </fieldset>}
  {(form.captions || form.text_mode==='subtitles' || form.text_mode==='hook_subtitles') && form.caption_style!=='captions_off' && <details>
    <summary>Оформлення субтитрів</summary>
    <div className="grid">
      <label>Шрифт<select value={captions.font || ''} onChange={e=>setCaption('font',e.target.value || null)}>
        <option value="">Зі стилю</option><option value="sans">Sans</option><option value="serif">Serif</option><option value="mono">Mono</option>
      </select></label>
      <label>Позиція<select value={captions.position || ''} onChange={e=>setCaption('position',e.target.value || null)}>
        <option value="">Зі стилю</option><option value="top">Зверху</option><option value="middle">По центру</option><option value="bottom">Знизу</option>
      </select></label>
      {[
        ['size','Розмір',12,48,1], ['words','Слів у групі',1,12,1],
        ['duration','Максимальна тривалість групи, сек',.5,8,.1], ['outline','Обведення',0,8,1],
        ['box_opacity','Непрозорість підкладки',0,1,.05]
      ].map(([key,label,min,max,step])=><label key={key}>{label}
        <input type="number" min={min} max={max} step={step} value={captions[key] ?? ''} placeholder="Зі стилю"
          onChange={e=>setCaption(key,e.target.value===''?null:+e.target.value)} />
      </label>)}
      {[['color','Колір тексту','#ffffff'],['active_color','Колір поточного слова','#ffd700']].map(([key,label,fallback])=><label key={key}>{label}
        <input type="color" value={captions[key] || fallback} onChange={e=>setCaption(key,e.target.value)} />
      </label>)}
    </div>
    <button type="button" onClick={()=>set('caption_appearance',{})}>Відновити параметри стилю</button>
  </details>}
  <LayoutPreview form={form} thumbnail={thumbnail} video={video}/>
  <details><summary>Оформлення тексту та переклад</summary><div className="grid"><label>Шрифт<select value={form.hook_font||'sans'} onChange={e=>set('hook_font',e.target.value)}><option value="sans">Sans</option><option value="serif">Serif</option><option value="mono">Mono</option></select></label><label>Колір<input type="color" value={form.hook_color||'#ffffff'} onChange={e=>set('hook_color',e.target.value)}/></label><label>Розмір шрифту<input type="number" min="18" max="96" value={form.hook_font_size||48} onChange={e=>set('hook_font_size',+e.target.value)}/></label><label>Обведення<input type="number" min="0" max="8" value={form.hook_outline??2} onChange={e=>set('hook_outline',+e.target.value)}/></label><label>Переклад субтитрів<select value={form.subtitle_language||''} onChange={e=>set('subtitle_language',e.target.value||null)}><option value="">Мова оригіналу</option>{['en','es','pt-BR','de','ru','uk'].map(l=><option key={l}>{l}</option>)}</select></label></div>{[['hook_box','Підкладка'],['hook_shadow','Тінь']].map(([key,label])=><label className="check" key={key}><input type="checkbox" checked={form[key]??true} onChange={e=>set(key,e.target.checked)}/>{label}</label>)}<p>Переклад зберігає часові межі фраз і потребує редакторської перевірки.</p></details>
  </section>;
}
