"""CPU face trajectory, motion-saliency action trajectory, and FFmpeg camera path."""
from pathlib import Path
import shutil
import tempfile


def load_face_cascade(cv2):
    """Load OpenCV Haar cascade safely even when the venv sits inside a non-ASCII Windows path."""
    src = Path(cv2.data.haarcascades) / 'haarcascade_frontalface_default.xml'
    detector = cv2.CascadeClassifier(str(src))
    if not detector.empty():
        return detector
    if src.is_file():
        ascii_copy = Path(tempfile.gettempdir()) / 'factory-haarcascade_frontalface_default.xml'
        if not ascii_copy.is_file() or ascii_copy.stat().st_size != src.stat().st_size:
            shutil.copyfile(src, ascii_copy)
        detector = cv2.CascadeClassifier(str(ascii_copy))
        if not detector.empty():
            return detector
    return None


def dedupe_sendcmd_lines(xs, fps, target='crop@c'):
    # Reused from MIT OpenShorts reframe_v2.py; LICENSE/NOTICE retained.
    lines = []
    previous = None
    for index, x in enumerate(xs):
        if x != previous:
            lines.append(f'{index / fps:.4f} {target} x {x};')
            previous = x
    return lines


def trajectory(source, duration):
    try:
        import cv2
    except ImportError:
        return None, {'strategy': 'blur_fallback', 'reason': 'Face detector unavailable'}
    capture = cv2.VideoCapture(str(source), cv2.CAP_FFMPEG, [cv2.CAP_PROP_N_THREADS, 2])
    width = int(capture.get(cv2.CAP_PROP_FRAME_WIDTH))
    height = int(capture.get(cv2.CAP_PROP_FRAME_HEIGHT))
    if not width or not height:
        capture.release()
        return None, {'strategy': 'blur_fallback', 'reason': 'No decodable video'}
    crop_w = min(width, int(height * 9 / 16)) // 2 * 2
    crop_h = min(height, int(crop_w * 16 / 9)) // 2 * 2
    detector = load_face_cascade(cv2)
    if detector is None:
        capture.release()
        return None, {'strategy': 'blur_fallback', 'reason': 'Face detector model unavailable'}
    camera = (width - crop_w) / 2
    positions = []
    detections = 0
    try:
        for index in range(max(1, int(duration * 2) + 1)):
            capture.set(cv2.CAP_PROP_POS_MSEC, index * 500)
            ok, frame = capture.read()
            if not ok:
                break
            ratio = min(1, 640 / width)
            small = cv2.resize(frame, None, fx=ratio, fy=ratio)
            faces = detector.detectMultiScale(cv2.cvtColor(small, cv2.COLOR_BGR2GRAY), 1.1, 5, minSize=(24, 24))
            if len(faces):
                x, y, w, h = max(faces, key=lambda f: float(f[2]) * f[3])
                target = max(0, min(width - crop_w, (x + w / 2) / ratio - crop_w / 2))
                detections += 1
                movement = max(-crop_w * .125, min(crop_w * .125, (target - camera) * .35))
                camera += movement
            positions.append(int(round(camera / 2)) * 2)
    finally:
        capture.release()
    if not detections:
        return None, {'strategy': 'blur_fallback', 'reason': 'No reliable face detected', 'samples': len(positions)}
    return (crop_w, crop_h, positions), {'strategy': 'face_tracking', 'samples': len(positions), 'detections': detections}


def action_trajectory(source, duration, action_focus=None):
    """Action-aware horizontal crop trajectory using motion saliency + optional semantic focus anchor.

    Uses FFmpeg + numpy (zero OpenCV dependency) so it works consistently on local and Docker workers.
    Preserves gameplay payoffs and falls back cleanly to blurred background when motion
    is too diffuse or absent (avoiding blind destructive cropping).
    """
    import subprocess
    import av
    import numpy as np
    from .media import ffmpeg

    try:
        with av.open(str(source)) as container:
            if not container.streams.video:
                return None, {'strategy': 'blur_fallback', 'reason': 'No decodable video'}
            stream = container.streams.video[0]
            width, height = int(stream.width), int(stream.height)
    except Exception:
        return None, {'strategy': 'blur_fallback', 'reason': 'No decodable video'}
    if not width or not height or width <= height:
        return None, {'strategy': 'blur_fallback', 'reason': 'Source is already vertical or undecodable'}
    crop_w = min(width, int(height * 9 / 16)) // 2 * 2
    crop_h = min(height, int(crop_w * 16 / 9)) // 2 * 2
    if crop_w >= width - 4:
        return None, {'strategy': 'full_frame', 'reason': 'Source aspect already matches vertical frame'}

    anchor_x = (
        max(0.0, min(float(width - crop_w), float(action_focus['x']) * width - crop_w / 2.0))
        if isinstance(action_focus, dict) and action_focus.get('x') is not None
        else (width - crop_w) / 2.0
    )
    camera = anchor_x
    positions = []
    confident_samples = 0
    prev_gray = None
    try:
        raw = subprocess.check_output(
            [ffmpeg(), '-hide_banner', '-loglevel', 'error', '-i', str(source),
             '-t', str(max(0.5, float(duration))), '-vf', 'fps=2,scale=160:90,format=gray',
             '-an', '-f', 'rawvideo', 'pipe:1'],
            timeout=30,
        )
    except Exception:
        return None, {'strategy': 'blur_fallback', 'reason': 'Action saliency extraction failed'}

    frame_bytes = 160 * 90
    total_frames = len(raw) // frame_bytes
    xs = np.arange(160, dtype=np.float32)
    for idx in range(total_frames):
        chunk = raw[idx * frame_bytes:(idx + 1) * frame_bytes]
        gray = np.frombuffer(chunk, dtype=np.uint8).reshape(90, 160).astype(np.float32)
        if prev_gray is not None:
            diff = np.abs(gray - prev_gray)
            # Ignore top/bottom 10% HUD strips when locating gameplay action horizontally.
            core = diff[9:81, :]
            col_energy = core.mean(axis=0)
            total_energy = float(col_energy.sum())
            peak_energy = float(col_energy.max()) if col_energy.size else 0.0
            mean_energy = float(col_energy.mean()) if col_energy.size else 0.0
            if total_energy > 25.0 and peak_energy >= max(2.0, mean_energy * 1.5):
                centroid_norm = float((col_energy * xs).sum() / total_energy) / 160.0
                target = max(0.0, min(float(width - crop_w), centroid_norm * width - crop_w / 2.0))
                delta = max(-crop_w * 0.10, min(crop_w * 0.10, (target - camera) * 0.30))
                camera += delta
                confident_samples += 1
        prev_gray = gray
        positions.append(int(round(camera / 2.0)) * 2)
    if confident_samples == 0 and not (isinstance(action_focus, dict) and action_focus.get('x') is not None):
        return None, {
            'strategy': 'blur_fallback',
            'reason': 'Action saliency was diffuse; preserved full frame with blurred background.',
            'samples': len(positions),
        }
    return (crop_w, crop_h, positions), {
        'strategy': 'action_tracking',
        'samples': len(positions),
        'confident_samples': confident_samples,
        'anchor_used': bool(isinstance(action_focus, dict) and action_focus.get('x') is not None),
    }
