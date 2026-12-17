import asyncio
import json
import math
from fractions import Fraction
from pathlib import Path
from app.config import Settings
from app.models.contracts import VideoMetadata


async def process(*args, timeout=30, max_bytes=16_000_000):
    """No shell; local files only. Kill and reap on timeout/cancellation."""
    proc = await asyncio.create_subprocess_exec(*args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try:
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout)
    except BaseException:
        if proc.returncode is None:
            proc.kill()
        await proc.wait()
        raise
    if proc.returncode or len(stdout) > max_bytes:
        raise ValueError('Media could not be decoded or exceeds inspection limits.')
    return stdout


def parse_probe(data, settings):
    videos = [s for s in data.get('streams', []) if s.get('codec_type') == 'video' and not s.get('disposition', {}).get('attached_pic')]
    if len(videos) != 1:
        raise ValueError('Upload must contain exactly one video track.')
    video = videos[0]
    if video.get('codec_name') not in ('h264', 'hevc', 'mpeg4'):
        raise ValueError('Use an H.264 or HEVC MOV/MP4 video.')
    if not set(data.get('format', {}).get('format_name', '').split(',')) & {'mov', 'mp4'}:
        raise ValueError('Upload must be a MOV or MP4 container.')
    duration = float(video.get('duration') or data.get('format', {}).get('duration', 0))
    if not math.isfinite(duration) or not 0.5 <= duration <= settings.max_video_duration_seconds:
        raise ValueError(f'Trim the clip to 0.5–{settings.max_video_duration_seconds:g} seconds.')
    width, height = int(video['width']), int(video['height'])
    if width*height > 3840*2160 or min(width, height) < 32:
        raise ValueError('Video dimensions must be between 32 pixels and 4K.')
    rotation = next((float(s['rotation']) for s in video.get('side_data_list', []) if 'rotation' in s), float(video.get('tags', {}).get('rotate', 0)))
    if abs(rotation) % 180 > 45:
        width, height = height, width
    def rate(key):
        try:
            return float(Fraction(video.get(key, '0/1')))
        except (ValueError, ZeroDivisionError):
            return 0
    return VideoMetadata(duration=duration, width=width, height=height, nominal_fps=rate('r_frame_rate'),
                         effective_fps=rate('avg_frame_rate'), rotation_degrees=rotation,
                         has_audio=any(s.get('codec_type') == 'audio' for s in data['streams']),
                         timing_notes=['Playback timestamps verified by FFprobe; original capture timing is unknown.'])


async def probe(path: Path, settings: Settings):
    data = json.loads(await process(settings.ffprobe_binary, '-v', 'error', '-protocol_whitelist', 'file,pipe',
                                    '-show_streams', '-show_format', '-of', 'json', str(path)))
    metadata = parse_probe(data, settings)
    frames = json.loads(await process(settings.ffprobe_binary, '-v', 'error', '-protocol_whitelist', 'file,pipe',
                                     '-select_streams', 'v:0', '-show_frames', '-show_entries', 'frame=best_effort_timestamp_time',
                                     '-of', 'json', str(path)))
    pts = [float(f['best_effort_timestamp_time']) for f in frames.get('frames', []) if 'best_effort_timestamp_time' in f]
    if not pts or any(not math.isfinite(t) for t in pts):
        raise ValueError('No decodable video frames.')
    # Prepared iOS exports start at zero; reject misaligned external inputs rather than guessing.
    if abs(pts[0]) > 0.1:
        raise ValueError('Video timeline must start at zero. Re-export the trimmed clip.')
    metadata.frame_timestamps = sorted(set(max(0, t) for t in pts if t <= metadata.duration))
    return metadata


async def prepare_mp4(source, destination, settings):
    # Stream copy preserves original sample times and high-frame-rate footage.
    await process(settings.ffmpeg_binary, '-v', 'error', '-protocol_whitelist', 'file,pipe', '-i', str(source),
                  '-map', '0:v:0', '-map', '0:a:0?', '-c', 'copy', '-movflags', '+faststart', '-y', str(destination))
    return await probe(destination, settings)
