"""Checkpoint and deliver a completed job package without repeating local work."""
import hashlib
import json
import re
from copy import deepcopy

from jsonfile import write_json_atomic


class DeliveryError(ValueError):
    pass


def preflight():
    """Verify Google Drive OAuth refresh and destination without modifying credentials."""
    import os
    import httpx
    from .drive import BASE, Drive, OAuthRefreshError

    drive = None
    try:
        drive = Drive()
        parent = os.environ.get('DRIVE_PARENT_ID')
        if parent and hasattr(drive, 'private_destination'):
            drive.private_destination(parent)
        if hasattr(drive, 'request'):
            drive.request('GET', BASE + '/files', params={'pageSize': 1, 'fields': 'files(id)'})
        return {'authorized': True, 'status': 'CONNECTED', 'reason': None}
    except OAuthRefreshError as error:
        if error.reason == 'invalid_grant':
            raise DeliveryError('Drive OAuth refresh token expired or revoked (invalid_grant). Renew Drive authorization or switch to local export.') from None
        raise DeliveryError(f'Drive OAuth refresh failed ({error.reason or error.status}). Reconnect Drive or switch to local export.') from None
    except ValueError as error:
        msg = str(error)
        if 'invalid_grant' in msg or 'expired' in msg or 'TLS' in msg or 'scope' in msg:
            raise DeliveryError(msg) from None
        raise DeliveryError('Drive authorization or destination is unavailable. Reconnect Drive or select local export.') from None
    except (OSError, KeyError, TypeError, httpx.HTTPError):
        raise DeliveryError('Drive authorization or destination is unavailable. Reconnect Drive or select local export.') from None
    finally:
        if drive is not None:
            drive.close()


def artifact_path(root, name):
    if not isinstance(name, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,199}', name):
        raise DeliveryError('Invalid filename in the saved Drive delivery package')
    path = root / name
    resolved_root = root.resolve()
    if (root.is_symlink() or resolved_root != root.parent.resolve() / root.name or path.is_symlink()
            or path.resolve().parent != resolved_root or not path.is_file()):
        raise DeliveryError(f'Saved Drive delivery file is missing or unsafe: {name}. Restore it before retrying.')
    return path


def describe(root, name):
    path = artifact_path(root, name)
    try:
        size = path.stat().st_size
        with path.open('rb') as source:
            checksum = hashlib.file_digest(source, 'sha256').hexdigest()
    except OSError as error:
        raise DeliveryError(f'Could not read saved Drive delivery file: {name}. Restore it before retrying.') from error
    if size <= 0:
        raise DeliveryError(f'Saved Drive delivery file is empty: {name}. Restore it before retrying.')
    return {'name': name, 'size': size, 'sha256': checksum}


def prepare(root, mode, metadata, raw_sources):
    """Capture the exact validated outputs and their local sidecars before networking."""
    outputs = deepcopy(metadata['outputs'])
    if not outputs:
        raise DeliveryError('A Drive delivery package requires at least one validated output')
    files = {}
    required = {'transcript.json', 'reproducibility.json', 'timeline.json'}
    sidecars = {path.name for path in root.iterdir()
                if not path.name.startswith('proxy-') and path.name.endswith(('.srt', '.vtt', '.ass', '.validation.json'))}
    for output in outputs:
        if output.get('publishing_metadata'):
            output['publishing_metadata'].pop('_provenance', None)
        name = output['name']
        video = describe(root, name)
        if output.get('validation', {}).get('validated') is not True or output.get('output_hash') != video['sha256']:
            raise DeliveryError(f'Drive delivery requires the exact validated output: {name}')
        output_files = {'video': video}
        if output.get('thumbnail'):
            output_files['thumbnail'] = describe(root, output['thumbnail']['name'])
        if name in raw_sources:
            raw = raw_sources[name]
            if raw.parent != root:
                raise DeliveryError(f'Editable source for {name} is outside the saved Drive delivery package')
            output_files['editable'] = describe(root, raw.name)
        files[name] = output_files
        required.update(output[role] for role in ('edit_transcript', 'caption_artifact') if output.get(role))
    artifacts = []
    for name in sorted(required | sidecars):
        path = root / name
        if name in required or (path.is_file() and path.stat().st_size > 0):
            artifacts.append(describe(root, name))
    metadata_path = root / 'metadata.json'
    if metadata_path.is_symlink() or not metadata_path.is_file():
        write_json_atomic(metadata_path, metadata, ensure_ascii=True)
    return {'version': 1, 'mode': mode, 'outputs': outputs, 'files': files, 'artifacts': artifacts,
            'metadata': {key: value for key, value in metadata.items() if key != 'outputs'}}


def stable_reference(remote):
    return {'id': remote['id'], 'size': str(remote['size']), 'md5Checksum': remote['md5Checksum']}


def metadata_outputs(outputs):
    """Keep delivered metadata reproducible even if Drive updates a web link."""
    result = deepcopy(outputs)
    for output in result:
        output['drive'] = stable_reference(output['drive'])
        if output.get('thumbnail'):
            output['thumbnail']['drive'] = stable_reference(output['thumbnail']['drive'])
        if output.get('edit_source'):
            output['edit_source'] = stable_reference(output['edit_source'])
    return result


def saved_metadata_outputs(path, jid, outputs):
    """Keep exact bytes already eligible for the stable remote metadata identity."""
    if path.is_symlink() or not path.is_file():
        return None

    def identity(output):
        return (output['name'], output['output_hash'], stable_reference(output['drive']),
                stable_reference(output['thumbnail']['drive']) if output.get('thumbnail') else None,
                stable_reference(output['edit_source']) if output.get('edit_source') else None)

    try:
        previous = json.loads(path.read_bytes())
        if previous['job_id'] != jid or [identity(item) for item in previous['outputs']] != [identity(item) for item in outputs]:
            return None
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None
    for saved, verified in zip(previous['outputs'], outputs):
        saved['drive'] = verified['drive']
        if saved.get('thumbnail'):
            saved['thumbnail']['drive'] = verified['thumbnail']['drive']
        if saved.get('edit_source'):
            saved['edit_source'] = verified['edit_source']
    return previous['outputs']


def package_assets(plan):
    if not isinstance(plan, dict) or plan.get('version') != 1 or plan.get('mode') not in ('shorts', 'longs'):
        raise DeliveryError('Unsupported saved Drive delivery package')
    return [asset for files in plan['files'].values() for asset in files.values()] + plan['artifacts']


def verify_assets(root, assets):
    for asset in assets:
        if describe(root, asset['name']) != asset:
            raise DeliveryError(f"Saved Drive delivery file changed: {asset['name']}. Restore it before retrying.")


def local_outputs(root, plan, outputs):
    try:
        assets = package_assets(plan)
        if not outputs or [item['name'] for item in outputs] != [item['name'] for item in plan['outputs']]:
            raise DeliveryError('The saved package does not contain all job outputs')
        for output in outputs:
            video = plan['files'][output['name']]['video']
            if (video['name'] != output['name'] or video['sha256'] != output['output_hash']
                    or output.get('validation', {}).get('validated') is not True):
                raise DeliveryError('The saved package does not match the validated export')
        verify_assets(root, assets)
        completed = deepcopy(outputs)
        for output in completed:
            editable = plan['files'][output['name']].get('editable')
            if editable:
                output['edit_source'] = {'local': editable['name']}
        return completed
    except (KeyError, TypeError, AttributeError) as error:
        raise DeliveryError('The saved local package is incomplete') from error


def upload(root, jid, plan, progress, update, *, verify_local=True):
    from .drive import Drive

    assets = package_assets(plan)
    outputs = deepcopy(plan['outputs'])
    total = len(assets) + 1
    message = 'Checking saved local files' if verify_local else 'Opening the verified Drive package'
    progress.begin('drive', 'UPLOADING', total, 'files', message=message)
    progress.tick(0, total)
    if verify_local:
        verify_assets(root, assets)

    drive = Drive()
    try:
        folders = drive.job_folders(jid)
        completed = 0

        def upload_file(name, folder, key):
            nonlocal completed
            progress.counters['drive']['message'] = 'Verifying ' + name

            def report_bytes(current=None, total=None):
                update(result={'upload_asset': {'name': name, 'current': current, 'total': total}})

            path = artifact_path(root, name)
            remote = drive.upload(path, folders[folder], jid + '-' + key, report_bytes)
            completed += 1
            progress.tick(completed, total)
            return remote

        for output in outputs:
            name = output['name']
            files = plan['files'][name]
            output['drive'] = upload_file(name, plan['mode'], name)
            if 'thumbnail' in files:
                thumbnail = files['thumbnail']['name']
                output['thumbnail']['drive'] = upload_file(thumbnail, 'thumbnails', thumbnail)
            if 'editable' in files:
                output['edit_source'] = upload_file(files['editable']['name'], 'sources', 'edit-' + name)
            update(result={'outputs': outputs})

        metadata_path = root / 'metadata.json'
        prior_outputs = saved_metadata_outputs(metadata_path, jid, outputs)
        if prior_outputs is None:
            metadata = {**plan['metadata'], 'outputs': metadata_outputs(outputs)}
            write_json_atomic(metadata_path, metadata, ensure_ascii=True, sort_keys=True)
        else:
            outputs = prior_outputs
        artifacts = {}
        for name in [asset['name'] for asset in plan['artifacts']] + ['metadata.json']:
            folder = 'job' if name.endswith('.json') else 'subtitles'
            artifacts[name] = upload_file(name, folder, name)
            update(result={'artifacts': artifacts})
        update(result={'outputs': outputs, 'artifacts': artifacts, 'cloud_verified': True, 'upload_asset': None})
    finally:
        drive.close()
    progress.done()
