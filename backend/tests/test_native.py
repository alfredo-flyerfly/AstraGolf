"""Native mode (N): Astra's own video understanding, no function tools. Mocked transports only."""
import json
from pathlib import Path
import pytest
from pydantic import ValidationError
from app.models.contracts import AnalysisConfig, SwingContext, NativeReport, Report, JobSnapshot, Diagnostics, PoseSeries, VideoMetadata, Measurement
from app.services.analysis_service import mock_report
from app.services.job_service import JobService
from app.services.openai_service import OpenAIService, AnalysisFailure, PROMPTS
from app.services.validation_service import validate_report, ReportValidationError
from app.tools.registry import strict_schema
from tests.test_openai import Response, client

ROOT = Path(__file__).resolve().parents[2]


def native_final(text=None, id='resp-final'):
    text = text or mock_report('test', 3, SwingContext(), native=True).model_dump_json()
    return Response([{'type': 'message', 'content': [{'type': 'output_text', 'text': text}]}], id=id)


def requests(fake):
    return [call.kwargs for call in fake.responses.with_raw_response.create.call_args_list]


@pytest.fixture
def native_diagnostics():
    return Diagnostics(model='gpt-6.3-astra', mode='N', reasoning_effort='high', simulated=False)


async def test_native_server_request_has_hosted_video_and_no_tools(settings, registry, native_diagnostics, video):
    settings.native_video_execution = 'server'
    hosted = [{'type': 'video_read_call', 'id': 'vr_1', 'call_id': 'hosted-1', 'execution': 'server', 'status': 'completed',
               'start_seconds': 0.8, 'end_seconds': 1.2, 'modalities': ['frames', 'audio'], 'frames': {'fps': 60}},
              {'type': 'video_read_call_output', 'call_id': 'hosted-1', 'execution': 'server',
               'output': {'frames': [{'timestamp_seconds': 0.8, 'image_url': 'data:image/jpeg;base64,AAAA'}]}}]
    final = native_final()
    final.data['output'] = hosted + final.data['output']
    fake = client([final])
    service = OpenAIService(settings, fake)
    report = await service.analyze(video, 'test', SwingContext(handedness='right', camera_angle='down_the_line'),
                                   AnalysisConfig(), registry, native_diagnostics)
    assert isinstance(report, NativeReport) and report.native.coach_notes
    fake.files.create.assert_awaited_once()
    assert fake.files.create.call_args.kwargs['purpose'] == 'user_data'
    [request] = requests(fake)  # Hosted reads are run by OpenAI: one request, nothing answered.
    assert request['tools'] == [{'type': 'video_read', 'execution': 'server'}]
    assert request['input'][0]['content'][0] == {'type': 'input_video_reference', 'execution': 'server', 'file_id': 'file-test'}
    data = json.loads(request['input'][0]['content'][1]['text'])
    assert 'pose_quality' not in data and data['analysis_mode'] == 'N' and data['context']['handedness'] == 'right'
    assert request['instructions'] == PROMPTS['swing-coach-native-1.0']
    assert 'native' in request['text']['format']['schema']['properties']
    assert request['text']['format']['strict'] is True and request['reasoning'] == {'effort': 'high'}
    assert native_diagnostics.video_execution == 'server'
    assert native_diagnostics.video_reads[0]['delivered_frame_timestamps'] == [0.8]
    assert native_diagnostics.video_reads[0]['request']['modalities'] == ['frames', 'audio']
    assert native_diagnostics.rounds[0]['activity'][0].startswith('hosted video_read 0.8-1.2s @60fps')
    archive = json.dumps(native_diagnostics._archive)
    assert 'AAAA' not in archive and '<omitted image/jpeg' in archive and 'coach_notes' in archive
    # The upload outlives analyze() so a correction round can still see the video; release() deletes it.
    fake.files.delete.assert_not_awaited()
    await service.release('test', native_diagnostics)
    fake.files.delete.assert_awaited_once_with('file-test')
    assert service.uploads == {}


async def test_native_client_reads_over_several_rounds_without_tools(settings, registry, native_diagnostics, video):
    settings.native_video_execution = 'client'
    first = Response([{'type': 'video_metadata_call', 'call_id': 'm', 'execution': 'client', 'video_id': 'swing'},
                      {'type': 'video_read_call', 'call_id': 'v1', 'execution': 'client', 'video_id': 'swing',
                       'start_seconds': 0, 'end_seconds': 3, 'modalities': ['frames'], 'frames': {'fps': 4}}], id='resp-1')
    second = Response([{'type': 'video_read_call', 'call_id': 'v2', 'execution': 'client', 'video_id': 'swing',
                        'start_seconds': 1, 'end_seconds': 1.25, 'modalities': ['frames'],
                        'frames': {'fps': 60, 'size': {'width': 64, 'height': 64}, 'crop': {'x': 0, 'y': 0, 'width': 160, 'height': 160}}}], id='resp-2')
    fake = client([first, second, native_final()])
    service = OpenAIService(settings, fake)
    report = await service.analyze(video, 'test', SwingContext(), AnalysisConfig(), registry, native_diagnostics)
    assert isinstance(report, NativeReport)
    sent = requests(fake)
    assert len(sent) == 3
    assert all(r['tools'] == [{'type': 'video_read', 'execution': 'client'}] for r in sent)
    assert sent[0]['input'][0]['content'][0] == {'type': 'input_video_reference', 'execution': 'client', 'video_id': 'swing'}
    assert [i['type'] for i in sent[1]['input']] == ['video_metadata_call_output', 'video_read_call_output']
    assert sent[2]['previous_response_id'] == 'resp-2'
    assert [f['timestamp_seconds'] for f in sent[2]['input'][0]['output']['frames']] == pytest.approx([i/30 for i in range(30, 38)])
    fake.files.create.assert_not_awaited()
    assert [r['call_id'] for r in native_diagnostics.video_reads] == ['v1', 'v2']
    assert len(native_diagnostics.rounds) == 3 and native_diagnostics.tool_calls == []
    assert 'base64,' not in json.dumps(native_diagnostics._archive)
    await service.release('test', native_diagnostics)
    fake.files.delete.assert_not_awaited()


async def test_native_function_call_fails_loudly(settings, registry, native_diagnostics, video):
    settings.native_video_execution = 'client'
    fake = client([Response([{'type': 'function_call', 'call_id': 'f', 'name': 'get_joint_angle', 'arguments': '{}'}])])
    with pytest.raises(AnalysisFailure, match='native mode'):
        await OpenAIService(settings, fake).analyze(video, 'test', SwingContext(), AnalysisConfig(), registry, native_diagnostics)


async def test_unparseable_paid_report_text_is_saved(settings, video, tmp_path):
    settings.diagnostics_dir = str(tmp_path)
    settings.native_video_execution = 'server'
    broken = '{"schema_version": "1.1", "summary": "Good tempo and a'
    fake = client([native_final(broken)])
    service = JobService(settings, OpenAIService(settings, fake))
    config = AnalysisConfig(mock=False)
    job = service.reserve(config)
    (job.directory/'upload.bin').write_bytes(video.read_bytes())
    service.start(job, SwingContext(), PoseSeries(), VideoMetadata(duration=3, width=320, height=240, nominal_fps=60, effective_fps=60), config)
    await job.task
    assert job.snapshot.status == 'failed'
    assert 'raw report text is kept' in job.snapshot.error.message
    saved = json.loads(next(tmp_path.glob('*.json')).read_text())
    assert saved['api_archive']['report_texts'] == [broken]
    assert saved['api_archive']['responses'][0]['id'] == 'resp-final'
    assert saved['diagnostics']['prompt_version'] == 'swing-coach-native-1.0' and saved['diagnostics']['schema_version'] == '1.1'
    fake.files.delete.assert_awaited_once_with('file-test')  # Hosted upload removed even on failure.


async def test_incomplete_response_keeps_partial_text(settings, registry, native_diagnostics, video):
    settings.native_video_execution = 'client'
    partial = native_final('{"schema_version": "1.1"')
    partial.data['status'] = 'incomplete'
    with pytest.raises(AnalysisFailure, match='incomplete'):
        await OpenAIService(settings, client([partial])).analyze(video, 'test', SwingContext(), AnalysisConfig(), registry, native_diagnostics)
    assert native_diagnostics._archive['report_texts'] == ['{"schema_version": "1.1"']


def test_native_schema_round_trip_and_sync():
    native = mock_report('test', 3, SwingContext(), native=True)
    standard = mock_report('test', 3, SwingContext())
    for report, kind in [(native, NativeReport), (standard, Report)]:
        snapshot = JobSnapshot(analysis_id='test', status='completed', stage='Completed', report=report,
                               diagnostics=Diagnostics(model='m', mode='N', reasoning_effort='high', simulated=True))
        dumped = snapshot.model_dump(mode='json')
        assert ('native' in dumped['report']) == (kind is NativeReport)
        assert type(JobSnapshot.model_validate(dumped).report) is kind
    with pytest.raises(ValidationError):
        Report.model_validate(native.model_dump())  # 1.0 forbids the native block.
    assert json.loads((ROOT/'shared/schemas/report-1.1.json').read_text()) == strict_schema(NativeReport.model_json_schema())
    for folder in ('shared/fixtures', 'AstraGolf/Resources', 'backend/app/knowledge'):
        NativeReport.model_validate_json((ROOT/folder/'mock-report-native.json').read_text())


def test_native_validation_fixes_cosmetic_issues(registry, native_diagnostics):
    report = mock_report('wrong-id', 3, SwingContext(), native=True)
    result = registry.execute('get_joint_angle', '{"timestamp":0.2,"joint":"left_elbow"}')
    report.measurements = [Measurement.model_validate(result['data'])]
    e = report.evidence[0]
    e.source_type, e.relevant_landmarks, e.measurement_ids = 'pose_tracking', ['nose'], [report.measurements[0].id]
    e.timestamp = 3.04  # Rounding past the clip end.
    report.positions[0].evidence_ids.append('missing')
    report.positions[1].visible = False
    report.strengths.append(report.primary_improvement)  # An improvement listed as a strength.
    report.findings[0].description = 'Your hips turn 45 degrees.'  # Prose numbers are not policed without tools.
    report.positions.reverse()
    report.native.key_moments[0].timestamp = 7  # Outside the clip: dropped, not fatal.
    validated = validate_report(report, 'test', 3, registry, native_diagnostics, native=True)
    assert validated.analysis_id == 'test' and validated.measurements == []
    assert [p.id for p in validated.positions] == [f'P{i}' for i in range(1, 11)]
    assert validated.evidence[0].source_type == 'native_video' and validated.evidence[0].timestamp == 3
    assert validated.positions[1].visible and 'missing' not in validated.positions[0].evidence_ids
    assert validated.strengths == ['demo-strength'] and validated.native.key_moments[0].timestamp is None
    cleanup = [w for w in native_diagnostics.warnings if w.startswith('Report cleanup')]
    assert len(cleanup) >= 6
    assert any('No video_read calls' in w for w in native_diagnostics.warnings)  # Warned, not failed.


@pytest.mark.parametrize('corruption', ['duplicate_evidence', 'position_far_outside', 'positions_out_of_time_order', 'finding_without_evidence'])
def test_native_validation_still_rejects_structural_problems(registry, native_diagnostics, corruption):
    report = mock_report('test', 3, SwingContext(), native=True)
    if corruption == 'duplicate_evidence': report.evidence.append(report.evidence[0].model_copy())
    elif corruption == 'position_far_outside': report.positions[9].timestamp = 9
    elif corruption == 'positions_out_of_time_order': report.positions[0].timestamp = 2.9
    elif corruption == 'finding_without_evidence': report.findings[0].evidence_ids = ['missing']
    with pytest.raises(ReportValidationError):
        validate_report(report, 'test', 3, registry, native_diagnostics, native=True)


def test_mock_job_defaults_to_native(video, settings):
    from fastapi.testclient import TestClient
    from app.main import create_app
    from tests.test_api_and_video import payload, wait
    with TestClient(create_app(settings)) as http:
        snapshot = wait(http, http.post('/v1/analyses', **payload(video)).json()['analysis_id'])
        assert snapshot['status'] == 'completed', snapshot
        assert snapshot['report']['schema_version'] == '1.1' and snapshot['report']['native']['coach_notes']
        assert snapshot['diagnostics']['mode'] == 'N' and snapshot['diagnostics']['prompt_version'] == 'swing-coach-native-1.0'
        snapshot = wait(http, http.post('/v1/analyses', **payload(video, mode='C')).json()['analysis_id'])
        assert snapshot['report']['schema_version'] == '1.0' and 'native' not in snapshot['report']


async def test_official_sdk_serializes_hosted_native_request(settings, registry, native_diagnostics, video):
    import httpx
    from openai import AsyncOpenAI
    settings.native_video_execution = 'server'
    seen = []
    def handle(request):
        seen.append((request.method, request.url.path))
        if request.url.path == '/v1/files' and request.method == 'POST':
            assert b'name="purpose"\r\n\r\nuser_data' in request.content
            return httpx.Response(200, json={'id': 'file-sdk', 'object': 'file', 'bytes': 1, 'created_at': 0,
                                             'filename': 'video.mp4', 'purpose': 'user_data', 'status': 'processed'})
        if request.url.path == '/v1/responses':
            body = json.loads(request.content)
            assert body['input'][0]['content'][0] == {'type': 'input_video_reference', 'execution': 'server', 'file_id': 'file-sdk'}
            assert body['tools'] == [{'type': 'video_read', 'execution': 'server'}]
            assert body['text']['format']['name'] == 'swing_report'
            return httpx.Response(200, json=native_final().data)
        if request.url.path == '/v1/files/file-sdk' and request.method == 'DELETE':
            return httpx.Response(200, json={'id': 'file-sdk', 'object': 'file', 'deleted': True})
        raise AssertionError(request.url)
    async with AsyncOpenAI(api_key='test-only', http_client=httpx.AsyncClient(transport=httpx.MockTransport(handle))) as sdk:
        service = OpenAIService(settings, sdk)
        report = await service.analyze(video, 'test', SwingContext(), AnalysisConfig(), registry, native_diagnostics)
        await service.release('test', native_diagnostics)
    assert isinstance(report, NativeReport)
    assert seen == [('POST', '/v1/files'), ('POST', '/v1/responses'), ('DELETE', '/v1/files/file-sdk')]
    assert not any('deletion' in w for w in native_diagnostics.warnings)
