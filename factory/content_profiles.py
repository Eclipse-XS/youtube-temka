"""Versioned server-side Content Profiles separating content intelligence from channel identity."""
from copy import deepcopy
import json
import re
import time
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Path
from pydantic import BaseModel, Field, ValidationError

from . import store


router = APIRouter()
ProfileId = Annotated[str, Path(pattern=r'^[a-z0-9][a-z0-9_-]{1,63}$')]
SCHEMA_VERSION = 1

FramingStrategy = Literal[
    'original', 'full_frame', 'center_crop', 'action_crop',
    'face_crop', 'blur_background', 'split_screen', 'auto',
]
EditingIntensity = Literal['clean', 'focused', 'expressive', 'manual']
ProfileMaturity = Literal['specialized_validated', 'specialized', 'general_purpose', 'custom']


class DetectionSignals(BaseModel):
    global_motion: float = Field(default=0.5, ge=0, le=1)
    local_motion: float = Field(default=0.5, ge=0, le=1)
    audio_onset: float = Field(default=0.4, ge=0, le=1)
    reaction_burst: float = Field(default=0.3, ge=0, le=1)
    speech_semantics: float = Field(default=0.5, ge=0, le=1)
    pause_contrast: float = Field(default=0.2, ge=0, le=1)
    scene_boundaries: float = Field(default=0.4, ge=0, le=1)


class ContextWindow(BaseModel):
    pre_roll_seconds: float = Field(default=3.0, ge=0, le=30)
    post_roll_seconds: float = Field(default=3.0, ge=0, le=30)
    reaction_tail_seconds: float = Field(default=2.0, ge=0, le=20)


class ClipDurationPolicy(BaseModel):
    min_seconds: float = Field(default=15.0, ge=5, le=600)
    max_seconds: float = Field(default=60.0, ge=5, le=600)
    preferred_seconds: float = Field(default=28.0, ge=5, le=600)


class EditingStrategy(BaseModel):
    default_intensity: EditingIntensity = 'focused'
    allow_zoom: bool = True
    allow_replay: bool = False
    allow_slow_motion: bool = False
    allow_freeze_frame: bool = False
    allow_sfx: bool = False
    preferred_sfx: list[str] = Field(default_factory=list, max_length=8)
    max_zoom_scale: float = Field(default=1.28, ge=1.05, le=2.0)


class TransitionPolicy(BaseModel):
    same_theme: Literal['cut', 'fade', 'crossfade'] = 'cut'
    theme_shift: Literal['cut', 'fade', 'crossfade'] = 'crossfade'
    source_shift: Literal['cut', 'fade', 'crossfade'] = 'cut'
    chapter_boundary: Literal['cut', 'fade', 'crossfade'] = 'fade'
    crossfade_seconds: float = Field(default=0.45, ge=0.1, le=2.0)


class ModelBudgetPolicy(BaseModel):
    max_text_model_calls: int = Field(default=16, ge=0, le=96)
    max_visual_model_calls: int = Field(default=4, ge=0, le=24)
    low_signal_fraction: float = Field(default=0.25, ge=0, le=0.5)
    audio_signal_fraction: float = Field(default=0.2, ge=0, le=0.5)


class ContentProfileSpec(BaseModel):
    id: str = Field(pattern=r'^[a-z0-9][a-z0-9_-]{1,63}$')
    name: str = Field(min_length=2, max_length=100)
    description: str = Field(default='', max_length=400)
    maturity: ProfileMaturity = 'custom'
    ranking_mode: Literal['general_highlights', 'gameplay_only'] = 'general_highlights'
    source_category: Literal['auto', 'podcast', 'stream', 'gameplay', 'visual'] = 'auto'
    detection_signals: DetectionSignals = Field(default_factory=DetectionSignals)
    event_categories: list[str] = Field(default_factory=list, max_length=24)
    ranking_weights: dict[str, float] = Field(default_factory=dict)
    context: ContextWindow = Field(default_factory=ContextWindow)
    clip_duration: ClipDurationPolicy = Field(default_factory=ClipDurationPolicy)
    framing_strategy: FramingStrategy = 'auto'
    audio_mode: Literal['original', 'music', 'silent', 'voiceover'] = 'original'
    preserve_reactions: bool = True
    silence_removal_allowed: bool = False
    editing: EditingStrategy = Field(default_factory=EditingStrategy)
    captions_enabled: bool = True
    caption_style: str = 'clean'
    hook_mode: Literal['none', 'subtitles', 'static_hook', 'hook_subtitles', 'custom'] = 'hook_subtitles'
    transitions: TransitionPolicy = Field(default_factory=TransitionPolicy)
    model_budget: ModelBudgetPolicy = Field(default_factory=ModelBudgetPolicy)
    require_review_on_degraded: bool = True


BUILTIN_PROFILES: dict[str, dict] = {
    'gaming_comedy': {
        'id': 'gaming_comedy',
        'name': 'Gaming Comedy',
        'description': 'Comedic gameplay moments, physics anomalies, NPC behavior, fails, and reactions with comedic timing.',
        'maturity': 'specialized_validated',
        'ranking_mode': 'gameplay_only',
        'source_category': 'gameplay',
        'detection_signals': {
            'global_motion': 0.7, 'local_motion': 0.9, 'audio_onset': 0.75,
            'reaction_burst': 0.85, 'speech_semantics': 0.35, 'pause_contrast': 0.65, 'scene_boundaries': 0.5,
        },
        'event_categories': [
            'npc_behavior', 'ragdoll', 'physics_glitch', 'animation_glitch', 'absurd_interaction',
            'vehicle_crash', 'stunt_fail', 'police_chase_fail', 'unexpected_collision',
            'unexpected_survival', 'unexpected_death', 'combat_fail', 'visual_reaction',
        ],
        'ranking_weights': {
            'visible_payoff': 30, 'context_clarity': 20, 'comedic_contrast': 18,
            'event_completeness': 15, 'visual_comprehensibility': 10, 'technical_quality': 4, 'novelty': 3,
        },
        'context': {'pre_roll_seconds': 3.5, 'post_roll_seconds': 3.5, 'reaction_tail_seconds': 2.5},
        'clip_duration': {'min_seconds': 12.0, 'max_seconds': 55.0, 'preferred_seconds': 24.0},
        'framing_strategy': 'action_crop',
        'audio_mode': 'original',
        'preserve_reactions': True,
        'silence_removal_allowed': False,
        'editing': {
            'default_intensity': 'expressive', 'allow_zoom': True, 'allow_replay': True,
            'allow_slow_motion': True, 'allow_freeze_frame': True, 'allow_sfx': True,
            'preferred_sfx': ['impact', 'comedic_accent', 'whoosh', 'bass_hit', 'suspense'],
            'max_zoom_scale': 1.32,
        },
        'captions_enabled': True,
        'caption_style': 'gaming_comic',
        'hook_mode': 'hook_subtitles',
        'transitions': {'same_theme': 'cut', 'theme_shift': 'crossfade', 'source_shift': 'cut', 'chapter_boundary': 'fade', 'crossfade_seconds': 0.4},
        'model_budget': {'max_text_model_calls': 12, 'max_visual_model_calls': 8, 'low_signal_fraction': 0.25, 'audio_signal_fraction': 0.25},
        'require_review_on_degraded': True,
    },
    'general_gameplay': {
        'id': 'general_gameplay',
        'name': 'General Gameplay',
        'description': 'Action-oriented gameplay highlights across any genre with balanced visual and audio discovery.',
        'maturity': 'specialized',
        'ranking_mode': 'gameplay_only',
        'source_category': 'gameplay',
        'detection_signals': {
            'global_motion': 0.85, 'local_motion': 0.7, 'audio_onset': 0.7,
            'reaction_burst': 0.5, 'speech_semantics': 0.3, 'pause_contrast': 0.35, 'scene_boundaries': 0.6,
        },
        'event_categories': [
            'vehicle_crash', 'stunt_fail', 'combat_fail', 'unexpected_survival', 'unexpected_death',
            'unexpected_collision', 'physics_glitch', 'visual_reaction', 'absurd_interaction',
        ],
        'ranking_weights': {
            'visible_payoff': 32, 'context_clarity': 20, 'comedic_contrast': 10,
            'event_completeness': 18, 'visual_comprehensibility': 12, 'technical_quality': 5, 'novelty': 3,
        },
        'context': {'pre_roll_seconds': 3.0, 'post_roll_seconds': 3.0, 'reaction_tail_seconds': 2.0},
        'clip_duration': {'min_seconds': 15.0, 'max_seconds': 60.0, 'preferred_seconds': 30.0},
        'framing_strategy': 'action_crop',
        'audio_mode': 'original',
        'preserve_reactions': True,
        'silence_removal_allowed': False,
        'editing': {
            'default_intensity': 'focused', 'allow_zoom': True, 'allow_replay': True,
            'allow_slow_motion': True, 'allow_freeze_frame': False, 'allow_sfx': True,
            'preferred_sfx': ['impact', 'whoosh', 'bass_hit'], 'max_zoom_scale': 1.26,
        },
        'captions_enabled': True,
        'caption_style': 'gameplay_minimal',
        'hook_mode': 'hook_subtitles',
        'transitions': {'same_theme': 'cut', 'theme_shift': 'crossfade', 'source_shift': 'cut', 'chapter_boundary': 'fade', 'crossfade_seconds': 0.45},
        'model_budget': {'max_text_model_calls': 12, 'max_visual_model_calls': 6, 'low_signal_fraction': 0.2, 'audio_signal_fraction': 0.2},
        'require_review_on_degraded': True,
    },
    'competitive_gaming': {
        'id': 'competitive_gaming',
        'name': 'Competitive Gaming',
        'description': 'High-skill plays, clutches, eliminations, and HUD-preserving competitive framing.',
        'maturity': 'specialized',
        'ranking_mode': 'gameplay_only',
        'source_category': 'gameplay',
        'detection_signals': {
            'global_motion': 0.9, 'local_motion': 0.75, 'audio_onset': 0.85,
            'reaction_burst': 0.7, 'speech_semantics': 0.4, 'pause_contrast': 0.4, 'scene_boundaries': 0.65,
        },
        'event_categories': ['combat_fail', 'unexpected_survival', 'unexpected_death', 'stunt_fail', 'visual_reaction'],
        'ranking_weights': {
            'visible_payoff': 35, 'context_clarity': 20, 'comedic_contrast': 5,
            'event_completeness': 20, 'visual_comprehensibility': 12, 'technical_quality': 5, 'novelty': 3,
        },
        'context': {'pre_roll_seconds': 2.5, 'post_roll_seconds': 2.5, 'reaction_tail_seconds': 1.5},
        'clip_duration': {'min_seconds': 10.0, 'max_seconds': 45.0, 'preferred_seconds': 22.0},
        'framing_strategy': 'blur_background',
        'audio_mode': 'original',
        'preserve_reactions': True,
        'silence_removal_allowed': False,
        'editing': {
            'default_intensity': 'focused', 'allow_zoom': True, 'allow_replay': True,
            'allow_slow_motion': True, 'allow_freeze_frame': False, 'allow_sfx': True,
            'preferred_sfx': ['whoosh', 'bass_hit'], 'max_zoom_scale': 1.22,
        },
        'captions_enabled': False,
        'caption_style': 'gameplay_minimal',
        'hook_mode': 'static_hook',
        'transitions': {'same_theme': 'cut', 'theme_shift': 'cut', 'source_shift': 'fade', 'chapter_boundary': 'fade', 'crossfade_seconds': 0.3},
        'model_budget': {'max_text_model_calls': 8, 'max_visual_model_calls': 6, 'low_signal_fraction': 0.15, 'audio_signal_fraction': 0.3},
        'require_review_on_degraded': True,
    },
    'podcast_interview': {
        'id': 'podcast_interview',
        'name': 'Podcast / Interview',
        'description': 'Speech-first semantic highlight extraction with speaker framing, natural sentence cuts, and clean subtitles.',
        'maturity': 'specialized',
        'ranking_mode': 'general_highlights',
        'source_category': 'podcast',
        'detection_signals': {
            'global_motion': 0.1, 'local_motion': 0.1, 'audio_onset': 0.45,
            'reaction_burst': 0.6, 'speech_semantics': 1.0, 'pause_contrast': 0.6, 'scene_boundaries': 0.3,
        },
        'event_categories': ['insight', 'debate', 'story_punchline', 'emotional_peak', 'question_answer'],
        'ranking_weights': {
            'speech_clarity': 35, 'context_clarity': 25, 'event_completeness': 25,
            'technical_quality': 10, 'novelty': 5,
        },
        'context': {'pre_roll_seconds': 1.5, 'post_roll_seconds': 1.5, 'reaction_tail_seconds': 1.0},
        'clip_duration': {'min_seconds': 25.0, 'max_seconds': 90.0, 'preferred_seconds': 48.0},
        'framing_strategy': 'face_crop',
        'audio_mode': 'original',
        'preserve_reactions': True,
        'silence_removal_allowed': True,
        'editing': {
            'default_intensity': 'clean', 'allow_zoom': False, 'allow_replay': False,
            'allow_slow_motion': False, 'allow_freeze_frame': False, 'allow_sfx': False,
            'preferred_sfx': [], 'max_zoom_scale': 1.15,
        },
        'captions_enabled': True,
        'caption_style': 'pop',
        'hook_mode': 'hook_subtitles',
        'transitions': {'same_theme': 'cut', 'theme_shift': 'fade', 'source_shift': 'fade', 'chapter_boundary': 'fade', 'crossfade_seconds': 0.5},
        'model_budget': {'max_text_model_calls': 24, 'max_visual_model_calls': 0, 'low_signal_fraction': 0.0, 'audio_signal_fraction': 0.3},
        'require_review_on_degraded': True,
    },
    'stream_highlights': {
        'id': 'stream_highlights',
        'name': 'Stream Highlights',
        'description': 'Multimodal livestream moments combining vocal reactions, laughter spikes, speech semantics, and visual activity.',
        'maturity': 'specialized',
        'ranking_mode': 'general_highlights',
        'source_category': 'stream',
        'detection_signals': {
            'global_motion': 0.6, 'local_motion': 0.55, 'audio_onset': 0.85,
            'reaction_burst': 0.95, 'speech_semantics': 0.8, 'pause_contrast': 0.5, 'scene_boundaries': 0.5,
        },
        'event_categories': ['reaction', 'funny_moment', 'fail', 'highlight', 'chat_interaction'],
        'ranking_weights': {
            'visible_payoff': 25, 'speech_clarity': 25, 'comedic_contrast': 20,
            'event_completeness': 18, 'technical_quality': 7, 'novelty': 5,
        },
        'context': {'pre_roll_seconds': 3.0, 'post_roll_seconds': 3.0, 'reaction_tail_seconds': 2.5},
        'clip_duration': {'min_seconds': 15.0, 'max_seconds': 60.0, 'preferred_seconds': 32.0},
        'framing_strategy': 'auto',
        'audio_mode': 'original',
        'preserve_reactions': True,
        'silence_removal_allowed': False,
        'editing': {
            'default_intensity': 'focused', 'allow_zoom': True, 'allow_replay': False,
            'allow_slow_motion': False, 'allow_freeze_frame': False, 'allow_sfx': True,
            'preferred_sfx': ['comedic_accent', 'whoosh'], 'max_zoom_scale': 1.24,
        },
        'captions_enabled': True,
        'caption_style': 'bold_karaoke',
        'hook_mode': 'hook_subtitles',
        'transitions': {'same_theme': 'cut', 'theme_shift': 'crossfade', 'source_shift': 'cut', 'chapter_boundary': 'fade', 'crossfade_seconds': 0.4},
        'model_budget': {'max_text_model_calls': 20, 'max_visual_model_calls': 4, 'low_signal_fraction': 0.2, 'audio_signal_fraction': 0.35},
        'require_review_on_degraded': True,
    },
    'irl_reaction': {
        'id': 'irl_reaction',
        'name': 'IRL / Reaction',
        'description': 'Face-aware reaction and IRL moments prioritizing expressive audio bursts and visual contrast.',
        'maturity': 'general_purpose',
        'ranking_mode': 'general_highlights',
        'source_category': 'stream',
        'detection_signals': {
            'global_motion': 0.5, 'local_motion': 0.45, 'audio_onset': 0.85,
            'reaction_burst': 0.9, 'speech_semantics': 0.75, 'pause_contrast': 0.55, 'scene_boundaries': 0.45,
        },
        'event_categories': ['reaction', 'surprise', 'funny_moment', 'awkward_pause'],
        'ranking_weights': {
            'comedic_contrast': 30, 'speech_clarity': 25, 'event_completeness': 25,
            'visual_comprehensibility': 12, 'technical_quality': 8,
        },
        'context': {'pre_roll_seconds': 2.5, 'post_roll_seconds': 3.0, 'reaction_tail_seconds': 2.5},
        'clip_duration': {'min_seconds': 15.0, 'max_seconds': 60.0, 'preferred_seconds': 28.0},
        'framing_strategy': 'face_crop',
        'audio_mode': 'original',
        'preserve_reactions': True,
        'silence_removal_allowed': False,
        'editing': {
            'default_intensity': 'focused', 'allow_zoom': True, 'allow_replay': False,
            'allow_slow_motion': False, 'allow_freeze_frame': True, 'allow_sfx': True,
            'preferred_sfx': ['comedic_accent', 'suspense'], 'max_zoom_scale': 1.24,
        },
        'captions_enabled': True,
        'caption_style': 'boxed_reaction',
        'hook_mode': 'hook_subtitles',
        'transitions': {'same_theme': 'cut', 'theme_shift': 'crossfade', 'source_shift': 'cut', 'chapter_boundary': 'fade', 'crossfade_seconds': 0.4},
        'model_budget': {'max_text_model_calls': 18, 'max_visual_model_calls': 4, 'low_signal_fraction': 0.15, 'audio_signal_fraction': 0.35},
        'require_review_on_degraded': True,
    },
    'educational': {
        'id': 'educational',
        'name': 'Educational',
        'description': 'Clear explanations, complete arguments, readable captions, and zero distracting visual clutter.',
        'maturity': 'general_purpose',
        'ranking_mode': 'general_highlights',
        'source_category': 'podcast',
        'detection_signals': {
            'global_motion': 0.15, 'local_motion': 0.15, 'audio_onset': 0.25,
            'reaction_burst': 0.1, 'speech_semantics': 1.0, 'pause_contrast': 0.5, 'scene_boundaries': 0.55,
        },
        'event_categories': ['key_concept', 'demonstration', 'summary', 'takeaway'],
        'ranking_weights': {
            'speech_clarity': 40, 'context_clarity': 30, 'event_completeness': 20, 'technical_quality': 10,
        },
        'context': {'pre_roll_seconds': 1.5, 'post_roll_seconds': 1.5, 'reaction_tail_seconds': 0.5},
        'clip_duration': {'min_seconds': 25.0, 'max_seconds': 120.0, 'preferred_seconds': 55.0},
        'framing_strategy': 'full_frame',
        'audio_mode': 'original',
        'preserve_reactions': False,
        'silence_removal_allowed': True,
        'editing': {
            'default_intensity': 'clean', 'allow_zoom': False, 'allow_replay': False,
            'allow_slow_motion': False, 'allow_freeze_frame': False, 'allow_sfx': False,
            'preferred_sfx': [], 'max_zoom_scale': 1.12,
        },
        'captions_enabled': True,
        'caption_style': 'clean',
        'hook_mode': 'hook_subtitles',
        'transitions': {'same_theme': 'cut', 'theme_shift': 'fade', 'source_shift': 'fade', 'chapter_boundary': 'fade', 'crossfade_seconds': 0.5},
        'model_budget': {'max_text_model_calls': 24, 'max_visual_model_calls': 0, 'low_signal_fraction': 0.0, 'audio_signal_fraction': 0.15},
        'require_review_on_degraded': True,
    },
    'general_visual': {
        'id': 'general_visual',
        'name': 'General Visual Content',
        'description': 'Visual-first discovery for silent, scenic, sports, or non-speech recordings with safe framing.',
        'maturity': 'general_purpose',
        'ranking_mode': 'gameplay_only',
        'source_category': 'visual',
        'detection_signals': {
            'global_motion': 0.8, 'local_motion': 0.8, 'audio_onset': 0.5,
            'reaction_burst': 0.25, 'speech_semantics': 0.1, 'pause_contrast': 0.3, 'scene_boundaries': 0.75,
        },
        'event_categories': ['visual_reaction', 'unexpected_collision', 'physics_glitch', 'stunt_fail'],
        'ranking_weights': {
            'visible_payoff': 30, 'context_clarity': 20, 'event_completeness': 20,
            'visual_comprehensibility': 20, 'technical_quality': 10,
        },
        'context': {'pre_roll_seconds': 2.5, 'post_roll_seconds': 2.5, 'reaction_tail_seconds': 1.5},
        'clip_duration': {'min_seconds': 12.0, 'max_seconds': 60.0, 'preferred_seconds': 25.0},
        'framing_strategy': 'blur_background',
        'audio_mode': 'original',
        'preserve_reactions': False,
        'silence_removal_allowed': False,
        'editing': {
            'default_intensity': 'focused', 'allow_zoom': True, 'allow_replay': False,
            'allow_slow_motion': True, 'allow_freeze_frame': False, 'allow_sfx': False,
            'preferred_sfx': [], 'max_zoom_scale': 1.24,
        },
        'captions_enabled': False,
        'caption_style': 'captions_off',
        'hook_mode': 'static_hook',
        'transitions': {'same_theme': 'crossfade', 'theme_shift': 'fade', 'source_shift': 'crossfade', 'chapter_boundary': 'fade', 'crossfade_seconds': 0.5},
        'model_budget': {'max_text_model_calls': 8, 'max_visual_model_calls': 6, 'low_signal_fraction': 0.3, 'audio_signal_fraction': 0.15},
        'require_review_on_degraded': True,
    },
    'custom': {
        'id': 'custom',
        'name': 'Custom Profile',
        'description': 'Operator-configured analysis, framing, editing, and model budget policy.',
        'maturity': 'custom',
        'ranking_mode': 'general_highlights',
        'source_category': 'auto',
        'detection_signals': {
            'global_motion': 0.5, 'local_motion': 0.5, 'audio_onset': 0.5,
            'reaction_burst': 0.5, 'speech_semantics': 0.5, 'pause_contrast': 0.4, 'scene_boundaries': 0.5,
        },
        'event_categories': [],
        'ranking_weights': {
            'visible_payoff': 25, 'context_clarity': 20, 'comedic_contrast': 15,
            'event_completeness': 20, 'visual_comprehensibility': 10, 'technical_quality': 5, 'novelty': 5,
        },
        'context': {'pre_roll_seconds': 2.5, 'post_roll_seconds': 2.5, 'reaction_tail_seconds': 1.5},
        'clip_duration': {'min_seconds': 15.0, 'max_seconds': 60.0, 'preferred_seconds': 30.0},
        'framing_strategy': 'auto',
        'audio_mode': 'original',
        'preserve_reactions': True,
        'silence_removal_allowed': False,
        'editing': {
            'default_intensity': 'focused', 'allow_zoom': True, 'allow_replay': False,
            'allow_slow_motion': False, 'allow_freeze_frame': False, 'allow_sfx': False,
            'preferred_sfx': [], 'max_zoom_scale': 1.25,
        },
        'captions_enabled': True,
        'caption_style': 'pop',
        'hook_mode': 'hook_subtitles',
        'transitions': {'same_theme': 'cut', 'theme_shift': 'crossfade', 'source_shift': 'cut', 'chapter_boundary': 'fade', 'crossfade_seconds': 0.45},
        'model_budget': {'max_text_model_calls': 24, 'max_visual_model_calls': 4, 'low_signal_fraction': 0.2, 'audio_signal_fraction': 0.2},
        'require_review_on_degraded': True,
    },
}


def _ensure_table(db):
    db.execute('''CREATE TABLE IF NOT EXISTS content_profiles (
        id TEXT NOT NULL, revision INTEGER NOT NULL, spec TEXT NOT NULL,
        created REAL NOT NULL, PRIMARY KEY(id, revision))''')


def list_profiles():
    profiles = {}
    for pid, spec in BUILTIN_PROFILES.items():
        profiles[pid] = {'id': pid, 'revision': 1, 'builtin': True, 'schema_version': SCHEMA_VERSION,
                         'spec': ContentProfileSpec.model_validate(spec).model_dump()}
    with store.connect() as db:
        _ensure_table(db)
        rows = db.execute('''SELECT id, revision, spec, created FROM content_profiles
                             WHERE (id, revision) IN (SELECT id, MAX(revision) FROM content_profiles GROUP BY id)
                             ORDER BY id''').fetchall()
        for row in rows:
            pid = row['id']
            profiles[pid] = {'id': pid, 'revision': row['revision'], 'builtin': pid in BUILTIN_PROFILES,
                             'schema_version': SCHEMA_VERSION, 'updated_at': row['created'],
                             'spec': json.loads(row['spec'])}
    return list(profiles.values())


def get_profile(profile_id, revision=None):
    if not profile_id:
        return None
    if not re.fullmatch(r'[a-z0-9][a-z0-9_-]{1,63}', str(profile_id)):
        raise ValueError(f'Invalid content profile ID: {profile_id}')
    with store.connect() as db:
        _ensure_table(db)
        if revision is not None:
            row = db.execute('SELECT id, revision, spec, created FROM content_profiles WHERE id=? AND revision=?',
                             (profile_id, revision)).fetchone()
        else:
            row = db.execute('SELECT id, revision, spec, created FROM content_profiles WHERE id=? ORDER BY revision DESC LIMIT 1',
                             (profile_id,)).fetchone()
    if row is not None:
        return {'id': row['id'], 'revision': row['revision'], 'builtin': profile_id in BUILTIN_PROFILES,
                'schema_version': SCHEMA_VERSION, 'updated_at': row['created'], 'spec': json.loads(row['spec'])}
    if profile_id in BUILTIN_PROFILES and (revision is None or revision == 1):
        return {'id': profile_id, 'revision': 1, 'builtin': True, 'schema_version': SCHEMA_VERSION,
                'spec': ContentProfileSpec.model_validate(BUILTIN_PROFILES[profile_id]).model_dump()}
    return None


def resolve_spec(request):
    """Return the active ContentProfileSpec dict for any JobRequest (new or historical)."""
    pid = getattr(request, 'content_profile', None)
    rev = getattr(request, 'content_profile_revision', None)
    if pid:
        record = get_profile(pid, rev)
        if record:
            return deepcopy(record['spec'])
    if getattr(request, 'ranking_profile', None) == 'gameplay_only':
        focus = getattr(request, 'gameplay_focus', 'balanced')
        fallback = 'gaming_comedy' if focus in ('comedy', 'physics') else 'general_gameplay'
        return deepcopy(BUILTIN_PROFILES[fallback])
    cat = getattr(request, 'source_category', 'auto')
    mapping = {'podcast': 'podcast_interview', 'stream': 'stream_highlights',
               'gameplay': 'general_gameplay', 'visual': 'general_visual'}
    return deepcopy(BUILTIN_PROFILES[mapping.get(cat, 'custom')])


def framing_to_legacy_preset(strategy):
    """Map clear visual layout strategy names to FFmpeg render preset names."""
    return {
        'original': 'blur',
        'full_frame': 'blur',
        'blur_background': 'blur',
        'center_crop': 'crop',
        'face_crop': 'smart',
        'action_crop': 'action',
        'split_screen': 'gameplay',
        'auto': 'auto',
    }.get(strategy, 'auto')


def apply_profile(request):
    """Apply server-side Content Profile defaults while preserving explicit per-job overrides."""
    from .models import JobRequest

    pid = getattr(request, 'content_profile', None)
    if not pid:
        return request
    record = get_profile(pid, getattr(request, 'content_profile_revision', None))
    if not record:
        raise HTTPException(422, f'Unknown content profile: {pid}')
    spec = record['spec']
    explicit = set(request.model_fields_set)
    updates = {'content_profile_revision': record['revision']}
    profile_defaults = {
        'ranking_profile': spec['ranking_mode'],
        'source_category': spec['source_category'],
        'editing_intensity': spec['editing']['default_intensity'],
        'captions': spec['captions_enabled'],
        'caption_style': spec['caption_style'],
        'audio_mode': spec['audio_mode'],
        'framing_strategy': spec['framing_strategy'],
        'gameplay_low_signal_fraction': spec['model_budget']['low_signal_fraction'],
        'max_text_model_calls': spec['model_budget']['max_text_model_calls'],
        'max_visual_model_calls': spec['model_budget']['max_visual_model_calls'],
    }
    if request.workflow != 'story':
        profile_defaults['minimum'] = spec['clip_duration']['min_seconds']
        profile_defaults['maximum'] = spec['clip_duration']['max_seconds']
    for key, value in profile_defaults.items():
        if key not in explicit and key in JobRequest.model_fields:
            updates[key] = value
    if 'preset' not in explicit and 'framing_strategy' not in explicit:
        mapped = framing_to_legacy_preset(spec['framing_strategy'])
        if mapped != 'action':
            updates['preset'] = mapped
    merged = {**request.model_dump(), **updates}
    try:
        return JobRequest.model_validate(merged)
    except ValidationError as error:
        raise HTTPException(422, error.errors()[0]['msg']) from None


class ProfileSave(BaseModel):
    revision: int = Field(ge=0)
    spec: dict


@router.get('/api/content-profiles')
def api_list_profiles():
    return {'schema_version': SCHEMA_VERSION, 'profiles': list_profiles()}


@router.get('/api/content-profiles/{profile_id}')
def api_get_profile(profile_id: ProfileId):
    record = get_profile(profile_id)
    if not record:
        raise HTTPException(404, 'Content profile not found')
    return record


@router.put('/api/content-profiles/{profile_id}')
def api_save_profile(profile_id: ProfileId, body: ProfileSave):
    try:
        validated = ContentProfileSpec.model_validate({**body.spec, 'id': profile_id}).model_dump()
    except ValidationError as error:
        raise HTTPException(422, error.errors()[0]['msg']) from None
    with store.connect() as db:
        _ensure_table(db)
        db.execute('BEGIN IMMEDIATE')
        row = db.execute('SELECT revision, spec FROM content_profiles WHERE id=? ORDER BY revision DESC LIMIT 1',
                         (profile_id,)).fetchone()
        current_rev = row['revision'] if row else (1 if profile_id in BUILTIN_PROFILES else 0)
        if body.revision != current_rev:
            raise HTTPException(409, 'Content profile was updated. Reload before saving.')
        if row and json.loads(row['spec']) == validated:
            return {'id': profile_id, 'revision': current_rev, 'builtin': profile_id in BUILTIN_PROFILES,
                    'schema_version': SCHEMA_VERSION, 'spec': validated}
        next_rev = current_rev + 1
        now = time.time()
        db.execute('INSERT INTO content_profiles VALUES(?,?,?,?)',
                   (profile_id, next_rev, json.dumps(validated, ensure_ascii=False), now))
    return {'id': profile_id, 'revision': next_rev, 'builtin': profile_id in BUILTIN_PROFILES,
            'schema_version': SCHEMA_VERSION, 'updated_at': now, 'spec': validated}
