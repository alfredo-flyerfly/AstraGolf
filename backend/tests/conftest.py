import json
import shutil
import subprocess
from pathlib import Path
import pytest
from app.config import Settings
from app.models.contracts import PoseSeries, PoseFrame, Landmark, VideoMetadata, SwingContext, Diagnostics
from app.tools.registry import ToolRegistry


@pytest.fixture
def settings():
    return Settings(_env_file=None, ffmpeg_binary=shutil.which('ffmpeg') or '/opt/homebrew/bin/ffmpeg',
                    ffprobe_binary=shutil.which('ffprobe') or '/opt/homebrew/bin/ffprobe')


@pytest.fixture
def metadata():
    return VideoMetadata(duration=3, width=1000, height=1000, nominal_fps=30, effective_fps=30,
                         frame_timestamps=[i/30 for i in range(90)])


@pytest.fixture
def poses():
    points = {'nose': (.5, .1), 'neck': (.5, .2), 'left_shoulder': (.4, .25), 'right_shoulder': (.6, .25),
              'left_elbow': (.4, .45), 'left_wrist': (.6, .45), 'right_elbow': (.6, .45), 'right_wrist': (.8, .45),
              'left_hip': (.4, .6), 'right_hip': (.6, .6), 'left_knee': (.4, .75), 'right_knee': (.6, .75),
              'left_ankle': (.4, .95), 'right_ankle': (.6, .95)}
    return PoseSeries(frames=[PoseFrame(timestamp=i/30, frame_id=f'frame-{i}', quality='good',
                                       landmarks=[Landmark(id=n, x=x, y=y, confidence=.9) for n, (x, y) in points.items()]) for i in range(90)])


@pytest.fixture
def registry(poses, metadata):
    return ToolRegistry(poses, metadata, SwingContext(camera_angle='down_the_line'), 'C')


@pytest.fixture
def diagnostics():
    return Diagnostics(model='gpt-6.3-astra', mode='C', reasoning_effort='high', simulated=False,
                       video_reads=[{'call_id': 'video-1', 'coverage': 'reported_frames', 'delivered_frame_timestamps': [0, 1, 2]}])


@pytest.fixture(scope='session')
def video(tmp_path_factory):
    directory = tmp_path_factory.mktemp('media')
    path = directory/'source.mp4'
    ffmpeg = shutil.which('ffmpeg') or '/opt/homebrew/bin/ffmpeg'
    if not Path(ffmpeg).exists():
        pytest.skip('FFmpeg required for real media integration tests')
    subprocess.run([ffmpeg, '-v', 'error', '-f', 'lavfi', '-i', 'testsrc2=size=320x240:rate=60',
                    '-t', '3', '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-y', str(path)], check=True)
    return path
