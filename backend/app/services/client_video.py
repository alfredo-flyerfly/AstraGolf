"""Client-executed video_read: the backend decodes the requested frames itself.

Hosted (server) video_read cannot be combined with custom function tools, so the model
asks us for metadata and segments and we answer with real decoded frames from the clip.
"""
import base64
import bisect
import math
import tempfile
from pathlib import Path
from app.services.video_service import process

VIDEO_ID = 'swing'
DEFAULT_LONG_EDGE = 1280
MATCH_EPSILON = 0.001


def metadata_output(call, metadata):
    return {'type': 'video_metadata_call_output', 'execution': 'client', 'call_id': call['call_id'],
            'output': {'duration_seconds': metadata.duration, 'width': metadata.width, 'height': metadata.height,
                       'source_fps': metadata.nominal_fps or metadata.effective_fps, 'has_audio': metadata.has_audio}}


def select_timestamps(timestamps, start, end, fps):
    """Real frame times in [start, end), nearest to each fps sample, strictly increasing."""
    window = [t for t in timestamps if start <= t < end]
    if not window or not fps or fps <= 0:
        return window
    chosen, k = [], 0
    while (target := start+k/fps) < end:
        i = bisect.bisect_left(window, target)
        nearest = min((window[j] for j in (i-1, i) if 0 <= j < len(window)), key=lambda t: abs(t-target))
        if not chosen or nearest > chosen[-1]:
            chosen.append(nearest)
        k += 1
    return chosen


def _number(value):
    return value if isinstance(value, (int, float)) and math.isfinite(value) else None


def _crop(crop, metadata, warnings):
    if not isinstance(crop, dict):
        return None
    x, y = _number(crop.get('x', crop.get('left'))), _number(crop.get('y', crop.get('top')))
    w, h = _number(crop.get('width')), _number(crop.get('height'))
    if None in (x, y, w, h):
        warnings.append(f'video_read crop ignored; unrecognized fields {sorted(crop)}.')
        return None
    x, y = max(0, int(x)), max(0, int(y))
    w, h = min(int(w), metadata.width-x), min(int(h), metadata.height-y)
    return (x, y, w, h) if w >= 8 and h >= 8 else None


def _size(size, region):
    if isinstance(size, dict) and _number(size.get('width')) and _number(size.get('height')):
        return max(16, min(3840, int(size['width']))), max(16, min(3840, int(size['height'])))
    w, h = region
    scale = min(1, DEFAULT_LONG_EDGE/max(w, h))
    return max(16, round(w*scale)), max(16, round(h*scale))


async def read_output(call, path: Path, metadata, settings, warnings):
    """Build the video_read_call_output for one client video_read_call. Never raises for bad requests."""
    def answer(output):
        return {'type': 'video_read_call_output', 'execution': 'client', 'call_id': call['call_id'],
                'status': 'completed', 'output': output}

    start, end = _number(call.get('start_seconds')), _number(call.get('end_seconds'))
    start = 0.0 if start is None else max(0.0, float(start))
    end = metadata.duration if end is None else min(float(end), metadata.duration+1e-6)
    if end <= start:
        return answer(f'Invalid interval; the video spans 0 to {metadata.duration:.3f} seconds.')
    frames_request = call.get('frames') if isinstance(call.get('frames'), dict) else {}
    modalities = call.get('modalities') or ['frames']
    output = {}
    if 'frames' in modalities:
        times = select_timestamps(metadata.frame_timestamps, start, end, _number(frames_request.get('fps')))
        limit = settings.max_frames_per_video_read
        if len(times) > limit:
            return answer(f'That read needs {len(times)} frames; the limit is {limit} per read. '
                          'Request a shorter interval or a lower fps.')
        if times:
            crop = _crop(frames_request.get('crop'), metadata, warnings)
            width, height = _size(frames_request.get('size'), crop[2:] if crop else (metadata.width, metadata.height))
            try:
                images = await _extract_jpegs(path, times, crop, width, height, settings)
            except Exception:
                return answer('Frames could not be decoded for this interval. Try a different interval.')
            output['frames'] = [{'timestamp_seconds': round(t, 6), 'image_url': 'data:image/jpeg;base64,'+b64}
                                for t, b64 in zip(times, images)]
    if 'audio' in modalities and metadata.has_audio and end-start >= 0.0125:
        try:
            wav = await process(settings.ffmpeg_binary, '-v', 'error', '-protocol_whitelist', 'file,pipe', '-ss', f'{start:.6f}',
                                '-t', f'{end-start:.6f}', '-i', str(path), '-vn', '-ac', '1', '-ar', '16000', '-f', 'wav', 'pipe:1')
            output['audio'] = {'start_seconds': start, 'audio_url': 'data:audio/wav;base64,'+base64.b64encode(wav).decode()}
        except Exception:
            warnings.append('Audio could not be decoded for a video_read; frames were returned without it.')
    if not output:
        return answer('No frames exist in that interval. Request a wider interval.')
    return answer(output)


async def _extract_jpegs(path, times, crop, width, height, settings):
    expression = '+'.join(f'between(t,{t-MATCH_EPSILON:.6f},{t+MATCH_EPSILON:.6f})' for t in times)
    filters = [f'select=\'{expression}\'']
    if crop:
        filters.append('crop={2}:{3}:{0}:{1}'.format(*crop))
    filters.append(f'scale={width}:{height}')
    with tempfile.TemporaryDirectory(prefix='frames-', dir=path.parent) as directory:
        await process(settings.ffmpeg_binary, '-v', 'error', '-protocol_whitelist', 'file,pipe', '-i', str(path),
                      '-vf', ','.join(filters), '-fps_mode', 'passthrough', '-q:v', '3',
                      str(Path(directory)/'f%04d.jpg'), timeout=60)
        files = sorted(Path(directory).glob('f*.jpg'))
        if len(files) != len(times):
            raise ValueError(f'Decoded {len(files)} frames for {len(times)} requested timestamps.')
        return [base64.b64encode(f.read_bytes()).decode() for f in files]
