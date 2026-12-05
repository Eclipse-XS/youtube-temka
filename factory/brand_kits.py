"""Versioned channel styling shared by the controller and workers."""
import json
import time
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Path
from pydantic import BaseModel, Field, ValidationError

from . import store
from .assets import asset_path
from .models import JobRequest


router = APIRouter()
Channel = Annotated[str, Path(pattern=r'^[A-Za-z0-9_-]{1,100}$')]
Mode = Literal['shorts', 'longs']
STYLE_FIELDS = {
    'hook_font', 'hook_font_size', 'hook_color', 'hook_outline', 'hook_position', 'hook_x', 'hook_y',
    'hook_box', 'hook_box_opacity', 'hook_padding', 'hook_shadow', 'hook_wrap', 'hook_start', 'hook_duration',
    'hook_pinned', 'caption_style', 'caption_appearance', 'transition', 'audio_mode', 'music_asset',
    'editing_intensity', 'logo_asset', 'logo_position', 'logo_size', 'logo_opacity', 'logo_margin',
    'logo_animation', 'intro', 'outro', 'chapter_titles', 'preset', 'framing_strategy', 'content_profile',
    'source_balance_mode', 'cta_text', 'split_ratio', 'metadata_preferences',
}


class RevisionUpdate(BaseModel):
    revision: int = Field(ge=0)
    settings: dict = Field(max_length=len(STYLE_FIELDS))


def _latest(db, channel, mode):
    return db.execute('''SELECT revision,settings FROM brand_kits WHERE channel=? AND mode=?
                         ORDER BY revision DESC LIMIT 1''', (channel, mode)).fetchone()


def _serialize(channel, mode, row):
    return {'channel': channel, 'mode': mode, 'revision': row['revision'] if row else 0,
            'settings': json.loads(row['settings']) if row else {}, 'fields': sorted(STYLE_FIELDS)}


@router.get('/api/channels/{channel}/brand-kit/{mode}')
def get_kit(channel: Channel, mode: Mode):
    with store.connect() as db:
        if not db.execute('SELECT 1 FROM channels WHERE id=?', (channel,)).fetchone():
            raise HTTPException(404, 'Channel is not configured')
        return _serialize(channel, mode, _latest(db, channel, mode))


@router.put('/api/channels/{channel}/brand-kit/{mode}')
def save_kit(channel: Channel, mode: Mode, body: RevisionUpdate):
    if not body.settings.keys() <= STYLE_FIELDS:
        raise HTTPException(422, 'The brand kit contains unsupported settings')
    try:
        settings = JobRequest(source='upload:brand-kit.mp4', rights_confirmed=True, mode=mode,
                              **body.settings).model_dump(mode='json', include=set(body.settings))
        for field, kind in (('logo_asset', 'logos'), ('music_asset', 'music')):
            if settings.get(field):
                asset_path(kind, settings[field])
    except ValidationError as error:
        raise HTTPException(422, error.errors()[0]['msg']) from None
    except ValueError as error:
        raise HTTPException(422, str(error)) from None
    with store.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        if not db.execute('SELECT 1 FROM channels WHERE id=?', (channel,)).fetchone():
            raise HTTPException(404, 'Channel is not configured')
        row = _latest(db, channel, mode)
        current = _serialize(channel, mode, row)
        if body.revision != current['revision']:
            raise HTTPException(409, 'Brand kit was updated. Reload before saving.')
        if row and settings == current['settings']:
            return current
        revision = body.revision + 1
        db.execute('INSERT INTO brand_kits VALUES(?,?,?,?,?)',
                   (channel, mode, revision, json.dumps(settings, ensure_ascii=False), time.time()))
    return {**current, 'revision': revision, 'settings': settings}


def apply_kit(request):
    """Snapshot the selected revision while preserving explicit job overrides."""
    if request.brand_kit_revision is None:
        return request
    with store.connect() as db:
        row = db.execute('SELECT settings FROM brand_kits WHERE channel=? AND mode=? AND revision=?',
                         (request.publish_channel, request.mode, request.brand_kit_revision)).fetchone()
    if not row:
        raise HTTPException(422, 'The selected brand kit revision is unavailable')
    defaults = {k: v for k, v in json.loads(row['settings']).items() if k not in request.model_fields_set}
    if not defaults:
        return request
    try:
        return JobRequest.model_validate({**request.model_dump(), **defaults})
    except ValidationError as error:
        raise HTTPException(422, error.errors()[0]['msg']) from None
