from typing import Literal
from pydantic import BaseModel, Field, model_validator
from . import config


GameplayCategory = Literal['vehicle_crash', 'stunt_fail', 'physics_glitch', 'animation_glitch',
                           'unexpected_collision', 'police_chase_fail', 'unexpected_survival',
                           'unexpected_death', 'combat_fail', 'absurd_interaction', 'visual_reaction', 'unknown_event',
                           'npc_behavior', 'ragdoll']


class CompilationSource(BaseModel):
    source: str = Field(min_length=1, max_length=2048)
    source_id: str | None = Field(default=None, pattern=r'^source-[A-Za-z0-9_-]{1,32}$')
    start: float = Field(default=0, ge=0, le=86400, allow_inf_nan=False)
    end: float | None = Field(default=None, gt=0, le=86400, allow_inf_nan=False)
    language: str | None = Field(default=None, pattern=r'^[a-z]{2,3}$')
    priority: float = Field(default=1, ge=.5, le=2, allow_inf_nan=False)
    max_contribution: float | None = Field(default=None, ge=5, le=3600, allow_inf_nan=False)
    exclude: list[tuple[float,float]] = Field(default_factory=list,max_length=30)
    event_categories: list[GameplayCategory] = Field(default_factory=list, max_length=14)
    preferred_event_duration: float | None = Field(default=None, ge=5, le=600, allow_inf_nan=False)

    @model_validator(mode='after')
    def validate_interval(self):
        if self.end is not None and self.end <= self.start:
            raise ValueError('Source end must be after its start')
        if any(not self.start <= a < b <= (self.end or 86400) for a,b in self.exclude):
            raise ValueError('Excluded intervals must lie inside the selected source range')
        return self


class CaptionAppearance(BaseModel):
    font: Literal['sans','serif','mono'] | None = None
    size: int | None = Field(default=None,ge=12,le=48)
    color: str | None = Field(default=None,pattern=r'^#[0-9A-Fa-f]{6}$')
    active_color: str | None = Field(default=None,pattern=r'^#[0-9A-Fa-f]{6}$')
    position: Literal['top','middle','bottom'] | None = None
    outline: int | None = Field(default=None,ge=0,le=8)
    box_opacity: float | None = Field(default=None,ge=0,le=1,allow_inf_nan=False)
    words: int | None = Field(default=None,ge=1,le=12)
    duration: float | None = Field(default=None,ge=.5,le=8,allow_inf_nan=False)
    shadow: int | None = Field(default=None, ge=0, le=6)
    box_color: str | None = Field(default=None, pattern=r'^#[0-9A-Fa-f]{6}$')
    animation: Literal['none','pop','glow','box','highlight'] | None = None
    uppercase: bool | None = None
    reveal: bool | None = None


CaptionStyle = Literal['pop','karaoke','clean','gameplay_minimal','gaming_comic','bold_karaoke',
                       'one_word','two_to_three_words','boxed_reaction','clean_longs','action_labels','captions_off']


class CaptionWord(BaseModel):
    word: str = Field(min_length=1, max_length=100)
    start: float = Field(ge=0, le=600, allow_inf_nan=False)
    end: float = Field(gt=0, le=600, allow_inf_nan=False)


class CaptionCue(BaseModel):
    text: str = Field(min_length=1, max_length=300)
    start: float = Field(ge=0, le=600, allow_inf_nan=False)
    end: float = Field(gt=0, le=600, allow_inf_nan=False)
    words: list[CaptionWord] = Field(default_factory=list, max_length=60)

    @model_validator(mode='after')
    def validate_cue(self):
        if not self.text.strip() or self.start >= self.end:
            raise ValueError('Caption needs visible text and an increasing interval')
        previous = self.start
        for word in self.words:
            if not previous <= word.start < word.end <= self.end:
                raise ValueError('Caption words must be ordered and inside the cue')
            previous = word.end
        if self.words and ''.join(word.word for word in self.words).split() != self.text.split():
            raise ValueError('Timed words must match the caption text')
        return self


class TimelineCaptionTrack(BaseModel):
    mode: Literal['automatic','manual','off'] = 'automatic'
    style: CaptionStyle | None = None
    appearance: CaptionAppearance = Field(default_factory=CaptionAppearance)
    cues: list[CaptionCue] = Field(default_factory=list, max_length=400)


class TimelineHook(BaseModel):
    text: str = Field(max_length=120)
    start: float = Field(default=0, ge=0, le=600, allow_inf_nan=False)
    end: float | None = Field(default=None, gt=0, le=600, allow_inf_nan=False)
    disabled: bool = False


class TimelineSound(BaseModel):
    id: str | None = Field(default=None, pattern=r'^[a-f0-9]{32}$')
    kind: Literal['impact', 'comedic_accent', 'whoosh', 'bass_hit', 'suspense']
    start: float = Field(ge=0, le=600, allow_inf_nan=False)
    gain: float = Field(default=.25, ge=0, le=1, allow_inf_nan=False)


class TimelineEffect(BaseModel):
    id: str | None = Field(default=None, pattern=r'^[a-f0-9]{32}$')
    kind: Literal['punch_in', 'animated_zoom', 'crop', 'visual_accent', 'text_overlay', 'image_overlay',
                  'video_overlay', 'freeze_frame', 'slow_motion', 'replay', 'gain', 'audio_fade']
    start: float = Field(ge=0, le=600, allow_inf_nan=False)
    end: float = Field(gt=0, le=600, allow_inf_nan=False)
    scale: float = Field(default=1.3, gt=1, le=3, allow_inf_nan=False)
    x: float = Field(default=.5, ge=0, le=1, allow_inf_nan=False)
    y: float = Field(default=.5, ge=0, le=1, allow_inf_nan=False)
    rate: float = Field(default=.5, ge=.25, lt=1, allow_inf_nan=False)
    replay_start: float | None = Field(default=None, ge=0, le=600, allow_inf_nan=False)
    text: str = Field(default='', max_length=120)
    color: str = Field(default='#FFFFFF', pattern=r'^#[a-fA-F0-9]{6}$')
    asset: str | None = Field(default=None, pattern=r'^[a-zA-Z0-9_-]+\.(png|mp4)$')
    gain: float = Field(default=.5, ge=0, le=2, allow_inf_nan=False)
    fade_direction: Literal['in', 'out'] = 'in'


class TimelineCard(BaseModel):
    title: str = Field(min_length=1, max_length=100)
    duration: float = Field(default=2, ge=.5, le=8, allow_inf_nan=False)
    background: str = Field(default='#14172A', pattern=r'^#[a-fA-F0-9]{6}$')
    foreground: str = Field(default='#FFFFFF', pattern=r'^#[a-fA-F0-9]{6}$')
    font: Literal['sans', 'serif', 'mono'] = 'sans'
    animation: Literal['slide', 'fade'] = 'slide'
    after_cold_open: bool = False

    @model_validator(mode='after')
    def title_is_visible(self):
        if not self.title.strip():
            raise ValueError('Card title must include visible text')
        return self


class JobRequest(BaseModel):
    source: str = Field(min_length=1, max_length=2048)
    rights_confirmed: bool
    workflow: Literal['highlights', 'story', 'compilation'] | None = None
    sources: list[CompilationSource] = Field(default_factory=list, max_length=12)
    story_count: int | None = Field(default=None, ge=1, le=100)
    destination: Literal['youtube_shorts', 'video'] | None = None
    review_before_render: bool = False
    transition: Literal['cut','fade'] = 'cut'
    mode: Literal['shorts','longs'] = 'shorts'
    resolution: Literal[480,720,1080,'best'] = 720
    output_height: Literal[720,1080] = 720
    bitrate: int = Field(default=8000000,ge=1000000,le=50000000)
    caption_style: CaptionStyle = 'pop'
    caption_appearance: CaptionAppearance = Field(default_factory=CaptionAppearance)
    split_ratio: float = Field(default=.5,ge=.2,le=.8,allow_inf_nan=False)
    hook: str = Field(default='',max_length=120)
    text_mode: Literal['none','subtitles','static_hook','hook_subtitles','custom'] | None = None
    hook_start: float = Field(default=0,ge=0,le=600,allow_inf_nan=False)
    hook_duration: float = Field(default=3,ge=.5,le=30,allow_inf_nan=False)
    hook_pinned: bool = False
    hook_position: Literal['top','center','bottom'] = 'top'
    hook_x: int = Field(default=0,ge=-480,le=480)
    hook_y: int = Field(default=0,ge=-480,le=480)
    hook_font_size: int = Field(default=48,ge=18,le=96)
    hook_font: Literal['sans','serif','mono'] = 'sans'
    hook_color: str = Field(default='#FFFFFF',pattern=r'^#[0-9A-Fa-f]{6}$')
    hook_outline: int = Field(default=2,ge=0,le=8)
    hook_shadow: bool = True
    hook_box: bool = True
    hook_box_opacity: float = Field(default=.65,ge=0,le=1,allow_inf_nan=False)
    hook_padding: int = Field(default=14,ge=0,le=48)
    hook_wrap: bool = True
    subtitle_language: str | None = Field(default=None,pattern=r'^(en|es|pt-BR|de|ru|uk)$')
    series_mode: Literal['independent','connected'] = 'independent'
    series_overlap: float = Field(default=3,ge=0,le=5,allow_inf_nan=False)
    target_duration: float | None = Field(default=None,ge=10,le=3600,allow_inf_nan=False)
    logo_asset: str | None = Field(default=None,pattern=r'^[a-zA-Z0-9_-]+\.png$')
    logo_position: Literal['top_right','top_left','bottom_right','bottom_left'] = 'top_right'
    logo_size: float = Field(default=.125,ge=.05,le=.3,allow_inf_nan=False)
    logo_opacity: float = Field(default=1.0,ge=.1,le=1.0,allow_inf_nan=False)
    logo_margin: int = Field(default=32,ge=0,le=160)
    logo_animation: Literal['none','fade'] = 'none'
    cta_text: str = Field(default='',max_length=120)
    intro: TimelineCard | None = None
    outro: TimelineCard | None = None
    chapter_titles: bool = False
    background_mode: Literal['auto','none','specific','random'] = 'auto'
    background_category: str | None = Field(default=None,max_length=80)
    preserve_fps: bool = False
    asr_model: Literal['tiny','base','small','medium','large-v3','large-v3-turbo'] | None = None
    llm_model: str | None = Field(default=None,pattern=r'^[A-Za-z0-9][A-Za-z0-9._:/-]{0,99}$')
    start: float = Field(default=0, ge=0, allow_inf_nan=False)
    end: float | None = Field(default=1800, gt=0, le=86400, allow_inf_nan=False)
    count: int = Field(default=5, ge=1, le=120)
    minimum: float = Field(default=20, ge=5, le=600, allow_inf_nan=False)
    maximum: float = Field(default=60, ge=5, le=600, allow_inf_nan=False)
    preset: Literal['auto','smart','crop','blur','gameplay'] = 'auto'
    framing_strategy: Literal['auto','original','full_frame','center_crop','action_crop','face_crop','blur_background','split_screen'] | None = None
    content_profile: str | None = Field(default=None,pattern=r'^[a-z0-9][a-z0-9_-]{1,63}$')
    content_profile_revision: int | None = Field(default=None,ge=1)
    source_balance_mode: Literal['balanced','proportional','quality_first','weighted','chronological'] = 'balanced'
    audio_mode: Literal['original','music','silent','voiceover'] = 'original'
    music_asset: str | None = Field(default=None,pattern=r'^[a-zA-Z0-9_-]+\.(mp3|wav|mp4)$')
    tts_voice: Literal['af_heart','af_bella','am_michael','ef_dora','em_alex'] = 'af_heart'
    tts_text: str = Field(default='',max_length=5000)
    tts_speed: float = Field(default=1,ge=.85,le=1.15,allow_inf_nan=False)
    silence_removal: bool = False
    source_attribution: str = Field(default='',max_length=1000)
    source_category: Literal['auto','podcast','stream','gameplay','visual'] = 'auto'
    ranking_profile: Literal['general_highlights','gameplay_only'] = 'general_highlights'
    gameplay_focus: Literal['balanced','comedy','physics','stunts'] = 'balanced'
    editing_intensity: Literal['clean','manual','focused','expressive'] = 'manual'
    gameplay_scan_fps: Literal[1,2,4] = 2
    gameplay_low_signal_fraction: float = Field(default=.2,ge=0,le=.5,allow_inf_nan=False)
    gameplay_max_proposals: int | None = Field(default=None,ge=1,le=120)
    visual_model: str | None = Field(default=None,pattern=r'^[A-Za-z0-9][A-Za-z0-9._:/-]{0,99}$')
    max_text_model_calls: int = Field(default=24,ge=0,le=96)
    max_visual_model_calls: int = Field(default=4,ge=0,le=24)
    max_model_context_tokens: int = Field(default=131072,ge=0,le=524288)
    max_model_output_tokens: int = Field(default=32768,ge=0,le=131072)
    max_model_seconds: int = Field(default=600,ge=0,le=3600)
    background: str | None = Field(default=None, pattern=r'^[a-zA-Z0-9_-]+\.mp4$')
    language: str | None = Field(default=None, pattern=r'^[a-z]{2,3}$')
    metadata_language: str | None = Field(default=None,pattern=r'^[a-z]{2,3}(?:-[A-Za-z0-9]{2,8})*$')
    metadata_preferences: dict = Field(default_factory=dict)
    captions: bool = True
    save_drive: bool = True
    publish_channel: str | None = Field(default=None,pattern=r'^[A-Za-z0-9_-]{1,100}$')
    brand_kit_revision: int | None = Field(default=None, ge=1)
    publish_automatic: bool = False
    intervals: list[tuple[float,float]] = Field(default_factory=list, max_length=30)

    @property
    def gameplay_only(self):
        return self.ranking_profile=='gameplay_only' and self.workflow in ('highlights','compilation')

    @model_validator(mode='after')
    def validate_job(self):
        if not self.rights_confirmed:
            raise ValueError('Confirm rights to the source and selected background')
        if self.workflow == 'compilation':
            if len(self.sources) < 2 or self.sources[0].source != self.source:
                raise ValueError('Provide at least two sources with the first as the primary source')
            if len({(s.source, s.start, s.end) for s in self.sources}) != len(self.sources):
                raise ValueError('Remove duplicate source ranges from the compilation')
            source_ids = [s.source_id or f'source-{index}' for index,s in enumerate(self.sources,1)]
            if len(set(source_ids)) != len(source_ids):
                raise ValueError('Compilation source IDs must be unique')
            self.sources = [item.model_copy(update={'source_id':source_id}) for item,source_id in zip(self.sources,source_ids)]
            if self.intervals or self.destination == 'youtube_shorts':
                raise ValueError('Compilations use per-source ranges and regular video output')
            if self.audio_mode == 'voiceover':
                raise ValueError('Compilation supports original sound, music, or silent audio')
            self.mode = 'longs'
            self.preserve_fps = False
        elif self.sources:
            raise ValueError('Multiple sources require Longs Compilation')
        if self.workflow == 'story':
            if self.intervals or self.silence_removal:
                raise ValueError('Story parts cover the full range; remove manual clips and pause removal')
            if self.review_before_render:
                raise ValueError('Story boundaries are constrained by complete source coverage')
            self.mode = 'shorts'
            self.series_mode = 'connected'
        elif self.workflow:
            self.series_mode = 'independent'
        if (self.intro or self.outro) and (self.mode != 'longs' or self.silence_removal):
            raise ValueError('Intro and outro cards require Longs with pause removal disabled')
        if self.outro and self.outro.after_cold_open:
            raise ValueError('The outro follows the final scene')
        if self.destination == 'youtube_shorts' and (
            self.mode != 'shorts' or self.maximum > config.SHORTS_MAX_SECONDS
            or any(b-a > config.SHORTS_MAX_SECONDS for a,b in self.intervals)
        ):
            raise ValueError(f'YouTube Shorts require vertical output and at most {config.SHORTS_MAX_SECONDS} seconds per part; lower the maximum or select regular video')
        if self.text_mode is not None:
            self.captions=self.text_mode in ('subtitles','hook_subtitles')
            if self.text_mode in ('none','subtitles'):self.hook=''
        if self.caption_style=='captions_off':
            self.captions=False
        if self.text_mode=='custom' and not self.hook.strip():raise ValueError('Custom Text requires nonempty text')
        if self.series_mode=='connected' and self.mode!='shorts':raise ValueError('Connected Series requires Shorts')
        if self.series_mode=='connected' and self.series_overlap>=self.minimum:raise ValueError('Series overlap must be shorter than the minimum clip')
        if self.publish_automatic and not self.publish_channel:
            raise ValueError('Automatic publishing requires a selected authorized channel')
        if (self.end is not None and self.end <= self.start) or self.minimum > self.maximum:
            raise ValueError('Invalid interval or clip duration bounds')
        for a,b in self.intervals:
            import math
            if not math.isfinite(a+b) or not self.start <= a < b <= (self.end or 86400):
                raise ValueError('Longs intervals must lie inside the processing interval')
        if self.audio_mode=='voiceover' and self.language and self.language not in ('en','es'):
            raise ValueError('Licensed Kokoro voices currently support English/Spanish here. Use original audio for Ukrainian/Russian.')
        return self


class Candidate(BaseModel):
    start_seconds: float = Field(ge=0, allow_inf_nan=False)
    end_seconds: float = Field(gt=0, allow_inf_nan=False)
    score: float = Field(ge=0, le=100, allow_inf_nan=False)
    title: str = Field(min_length=1,max_length=150)
    language: str = Field(max_length=10)
    reason: str = Field(max_length=1000)
    confidence: float = Field(ge=0,le=1, allow_inf_nan=False)


class Ranking(BaseModel):
    candidates: list[Candidate] = Field(max_length=30)
    decision: Literal['highlights','unsuitable','visual_required'] | None = None
    explanation: str = Field(default='',max_length=500)
