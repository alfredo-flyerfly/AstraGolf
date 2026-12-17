import asyncio
import json
import time
from unittest.mock import AsyncMock
import pytest
from fastapi.testclient import TestClient
from app.main import create_app
from app.models.contracts import AnalysisConfig, SwingContext, PoseSeries, VideoMetadata
from app.services.video_service import probe, parse_probe
from app.services.job_service import JobService


def payload(video, **config):
    return {'files': {'video': ('../../untrusted.mov', video.read_bytes(), 'text/plain')}, 'data': {
        'context': '{}', 'poses': '{}',
        'metadata': json.dumps({'duration': 3, 'width': 320, 'height': 240, 'nominal_fps': 60, 'effective_fps': 60}),
        'configuration': json.dumps({'mock': True, **config})}}


def wait(client, id):
    deadline = time.monotonic()+15
    while time.monotonic() < deadline:
        response = client.get('/v1/analyses/'+id)
        assert response.status_code == 200
        snapshot = response.json()
        if snapshot['status'] in ('completed', 'failed', 'cancelled'):
            return snapshot
        time.sleep(.02)
    raise AssertionError('Job did not terminate')


async def test_ffprobe_real_frame_timing(video, settings):
    metadata = await probe(video, settings)
    assert metadata.duration == pytest.approx(3)
    assert metadata.nominal_fps == 60
    assert len(metadata.frame_timestamps) == 180
    assert metadata.frame_timestamps[1] == pytest.approx(1/60, abs=1e-5)
    assert metadata.timing_basis == 'unknown'


def test_metadata_rotation_and_limits(settings):
    data = {'format': {'format_name': 'mov,mp4', 'duration': '3'}, 'streams': [
        {'codec_type':'video','codec_name':'h264','width':1920,'height':1080,'r_frame_rate':'120/1','avg_frame_rate':'60/1',
         'side_data_list':[{'rotation':90}]}]}
    result = parse_probe(data, settings)
    assert (result.width, result.height) == (1080,1920)
    assert result.nominal_fps == 120 and result.effective_fps == 60
    data['format']['duration'] = 'NaN'
    with pytest.raises(ValueError): parse_probe(data, settings)


def test_full_mock_job_and_delete(video, settings):
    app = create_app(settings)
    with TestClient(app) as client:
        assert client.get('/health').json()['ffprobe_available']
        response = client.post('/v1/analyses', **payload(video))
        assert response.status_code == 202, response.text
        id = response.json()['analysis_id']
        directory = app.state.jobs.jobs[id].directory
        snapshot = wait(client, id)
        assert snapshot['status'] == 'completed', snapshot
        assert snapshot['diagnostics']['simulated']
        assert snapshot['report']['analysis_id'] == id
        assert not directory.exists()
        assert client.delete('/v1/analyses/'+id).status_code == 200
        assert client.get('/v1/analyses/'+id).status_code == 404


def test_no_silent_mock_fallback(video, settings):
    settings.openai_api_key = ''
    with TestClient(create_app(settings)) as client:
        response = client.post('/v1/analyses', **payload(video, mock=False))
        assert response.status_code == 503


def test_bad_uploads_and_metadata(video, settings):
    app = create_app(settings)
    with TestClient(app) as client:
        request = payload(video)
        request['data']['context'] = '{"camera_angle":"invented"}'
        assert client.post('/v1/analyses', **request).status_code == 422
        request = payload(video)
        request['files']['video'] = ('movie.mp4', b'not a video'*10, 'video/mp4')
        response = client.post('/v1/analyses', **request)
        snapshot = wait(client, response.json()['analysis_id'])
        assert snapshot['status'] == 'failed'
        assert all(not j.directory.exists() for j in app.state.jobs.jobs.values())
        assert client.post('/v1/analyses', content=b'', headers={'content-length': str(1000*1024*1024)}).status_code == 413


def test_pose_alignment_rejected(video, settings):
    with TestClient(create_app(settings)) as client:
        request = payload(video)
        request['data']['poses'] = json.dumps({'frames':[{'timestamp':4,'frame_id':'bad','landmarks':[],'quality':'missing'}]})
        response = client.post('/v1/analyses', **request)
        snapshot = wait(client, response.json()['analysis_id'])
        assert snapshot['status'] == 'failed'
        assert 'align' in snapshot['error']['message']


def test_missing_job(settings):
    with TestClient(create_app(settings)) as client:
        assert client.get('/v1/analyses/not-a-job').status_code == 404
        assert client.delete('/v1/analyses/not-a-job').status_code == 404


async def test_capacity_and_cancellation(video, settings):
    settings.max_active_jobs = 1
    service = JobService(settings)
    job = service.reserve(AnalysisConfig(mock=True))
    with pytest.raises(ValueError, match='busy'): service.reserve(AnalysisConfig(mock=True))
    (job.directory/'upload.bin').write_bytes(video.read_bytes())
    service.start(job, SwingContext(), PoseSeries(), VideoMetadata(duration=3,width=320,height=240,nominal_fps=60,effective_fps=60), AnalysisConfig(mock=True))
    await asyncio.sleep(.01)
    snapshot = await service.cancel(job.snapshot.analysis_id)
    assert snapshot.status == 'cancelled'
    assert not job.directory.exists()


async def test_job_timeout_and_provider_failure(video, settings):
    settings.analysis_timeout_seconds = .01
    service = JobService(settings)
    job = service.reserve(AnalysisConfig(mock=True))
    (job.directory/'upload.bin').write_bytes(video.read_bytes())
    service.start(job, SwingContext(), PoseSeries(), VideoMetadata(duration=3,width=320,height=240,nominal_fps=60,effective_fps=60), AnalysisConfig(mock=True))
    await job.task
    assert job.snapshot.status == 'failed'
    assert job.snapshot.error.code == 'timeout'
    assert not job.directory.exists()


async def test_rejected_report_gets_one_correction_and_is_saved(video, settings, tmp_path):
    from app.services.analysis_service import mock_report
    settings.diagnostics_dir = str(tmp_path)
    class Provider:
        repairs = []
        async def analyze(self, path, analysis_id, context, config, registry, diagnostics):
            diagnostics.video_reads.append({'call_id': 'v', 'coverage': 'reported_frames', 'delivered_frame_timestamps': [0]})
            diagnostics.response_ids.append('resp-1')
            report = mock_report(analysis_id, 3, context)
            report.findings[0].description = 'Your hips turn 45 degrees.'
            return report
        async def repair(self, issues, analysis_id, config, registry, diagnostics):
            self.repairs.append(issues)
            return mock_report(analysis_id, 3, SwingContext())
    provider = Provider()
    service = JobService(settings, provider)
    config = AnalysisConfig(mode='C', mock=False)
    job = service.reserve(config)
    (job.directory/'upload.bin').write_bytes(video.read_bytes())
    service.start(job, SwingContext(), PoseSeries(), VideoMetadata(duration=3,width=320,height=240,nominal_fps=60,effective_fps=60), config)
    await job.task
    assert job.snapshot.status == 'completed', job.snapshot.error
    assert '45 degrees' in provider.repairs[0][0]
    saved = json.loads(next(tmp_path.glob('*.json')).read_text())
    assert saved['rejected_reports'][0]['findings'][0]['description'] == 'Your hips turn 45 degrees.'
