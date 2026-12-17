import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock
import pytest
import httpx
from openai import AsyncOpenAI
from app.models.contracts import AnalysisConfig, SwingContext, Measurement
from app.services.analysis_service import mock_report
from app.services.openai_service import OpenAIService, AnalysisFailure, record_video_reads, record_usage


class Response:
    def __init__(self, output, id='resp-1', status='completed'):
        self.data = {'id': id, 'status': status, 'output': output, 'usage': {'input_tokens': 100, 'output_tokens': 40,
                     'input_tokens_details': {'cached_tokens': 10}, 'output_tokens_details': {'reasoning_tokens': 20}}}
    def model_dump(self, **kwargs):
        return self.data

    @property
    def http_response(self):
        return SimpleNamespace(json=lambda: self.data)


def client(responses):
    return SimpleNamespace(files=SimpleNamespace(create=AsyncMock(return_value=SimpleNamespace(id='file-test')),
                                                 delete=AsyncMock()), responses=SimpleNamespace(with_raw_response=SimpleNamespace(create=AsyncMock(side_effect=responses))))


def final_response():
    report = mock_report('test', 3, SwingContext())
    return Response([{'type': 'message', 'content': [{'type': 'output_text', 'text': report.model_dump_json()}]}], id='resp-final')


async def test_client_video_and_multiple_function_calls(settings, registry, diagnostics, video):
    first = Response([
        {'type': 'video_metadata_call', 'call_id': 'm', 'execution': 'client', 'video_id': 'swing'},
        {'type': 'video_read_call', 'call_id': 'v', 'execution': 'client', 'video_id': 'swing', 'start_seconds': 0,
         'end_seconds': 1, 'modalities': ['frames'], 'frames': {'fps': 10, 'size': {'width': 160, 'height': 120}}},
        {'type': 'function_call', 'call_id': 'f1', 'name': 'get_joint_angle', 'arguments': '{"timestamp":0.2,"joint":"left_elbow"}'},
        {'type': 'function_call', 'call_id': 'f2', 'name': 'get_pose_quality', 'arguments': '{"start":0,"end":1}'}])
    fake = client([first, final_response()])
    report = await OpenAIService(settings, fake).analyze(video, 'test', SwingContext(), AnalysisConfig(mode='C'), registry, diagnostics)
    assert report.analysis_id == 'test'
    initial = fake.responses.with_raw_response.create.call_args_list[0].kwargs
    assert initial['model'] == 'gpt-6.3-astra'
    assert initial['tools'][0] == {'type': 'video_read', 'execution': 'client'}
    assert initial['input'][0]['content'][0] == {'type': 'input_video_reference', 'execution': 'client', 'video_id': 'swing'}
    assert initial['text']['format']['strict'] is True
    followup = fake.responses.with_raw_response.create.call_args_list[1].kwargs
    assert followup['previous_response_id'] == 'resp-1'
    assert [i['type'] for i in followup['input']] == ['video_metadata_call_output', 'video_read_call_output',
                                                       'function_call_output', 'function_call_output']
    assert followup['input'][0]['output']['source_fps'] == 30
    frames = followup['input'][1]['output']['frames']
    assert [f['timestamp_seconds'] for f in frames] == pytest.approx([i/10 for i in range(10)])
    assert all(f['image_url'].startswith('data:image/jpeg;base64,/9j/') for f in frames)
    assert json.loads(followup['input'][2]['output'])['data']['value'] == pytest.approx(90)
    assert diagnostics.input_tokens == 200
    assert diagnostics.video_reads[-1]['delivered_frame_timestamps'] == pytest.approx([i/10 for i in range(10)])
    assert 'base64' not in diagnostics.model_dump_json()
    fake.files.create.assert_not_awaited()


@pytest.mark.parametrize('limit', ['iterations', 'calls'])
async def test_budget_forces_report_instead_of_failing(settings, registry, diagnostics, video, limit):
    settings.max_analysis_iterations = 2 if limit == 'iterations' else 5
    settings.max_tool_calls = 24 if limit == 'iterations' else 1
    call = {'type': 'function_call', 'call_id': 'f1', 'name': 'get_video_metadata', 'arguments': '{}'}
    fake = client([Response([call, {**call, 'call_id': 'f2'}]), final_response()])
    report = await OpenAIService(settings, fake).analyze(video, 'test', SwingContext(), AnalysisConfig(mode='C'), registry, diagnostics)
    assert report.analysis_id == 'test'
    final = fake.responses.with_raw_response.create.call_args_list[1].kwargs
    assert final['tool_choice'] == 'none'
    assert [i.get('type', i.get('role')) for i in final['input']] == ['function_call_output', 'function_call_output', 'user']
    outputs = [json.loads(i['output']) for i in final['input'][:2]]
    assert (outputs[1].get('status') == 'unavailable') == (limit == 'calls')
    assert any('budget' in w for w in diagnostics.warnings)


async def test_tools_after_final_round_fail(settings, registry, diagnostics, video):
    settings.max_analysis_iterations = 2
    call = {'type': 'function_call', 'call_id': 'f1', 'name': 'get_video_metadata', 'arguments': '{}'}
    fake = client([Response([call]), Response([{**call, 'call_id': 'f2'}])])
    with pytest.raises(AnalysisFailure, match='kept requesting'):
        await OpenAIService(settings, fake).analyze(video, 'test', SwingContext(), AnalysisConfig(mode='C'), registry, diagnostics)


@pytest.mark.parametrize('response', [Response([], status='incomplete'), Response([{'type':'message','content':[{'type':'refusal','refusal':'No'}]}])])
async def test_incomplete_and_refusal(settings, registry, diagnostics, video, response):
    fake = client([response])
    with pytest.raises(AnalysisFailure):
        await OpenAIService(settings, fake).analyze(video, 'test', SwingContext(), AnalysisConfig(mode='C'), registry, diagnostics)


async def test_provider_failure_cleanup(settings, registry, diagnostics, video):
    fake = client([RuntimeError('upstream unavailable')])
    with pytest.raises(RuntimeError):
        await OpenAIService(settings, fake).analyze(video, 'test', SwingContext(), AnalysisConfig(mode='C'), registry, diagnostics)


async def test_cancel_cleanup(settings, registry, diagnostics, video):
    event = asyncio.Event()
    async def wait(**kwargs):
        event.set()
        await asyncio.sleep(60)
    fake = client(wait)
    task = asyncio.create_task(OpenAIService(settings, fake).analyze(video, 'test', SwingContext(), AnalysisConfig(mode='C'), registry, diagnostics))
    await event.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError): await task


def test_coverage_and_configurable_cost(settings, diagnostics):
    diagnostics.video_reads = []
    record_video_reads([{'type':'video_read_call','call_id':'x','start_seconds':0,'end_seconds':2},
                        {'type':'video_read_call_output','call_id':'x','output':'decode unavailable'}], diagnostics)
    assert diagnostics.video_reads[0]['coverage'] == 'unknown'
    record_video_reads([{'type':'video_read_call_output','call_id':'x','output':{'audio':{'start_seconds':.1}}}], diagnostics)
    assert diagnostics.video_reads[0]['coverage'] == 'unknown'
    settings.input_price_per_million, settings.cached_input_price_per_million, settings.output_price_per_million = 2, 1, 4
    record_usage(Response([]).data, diagnostics, settings)
    assert diagnostics.estimated_cost_usd == pytest.approx((90*2+10+40*4)/1_000_000)


async def test_official_sdk_serializes_client_video(settings, registry, diagnostics, video):
    requests = []
    def handle(request):
        requests.append(request)
        body = json.loads(request.content)
        if len(requests) == 1:
            assert body['input'][0]['content'][0] == {'type': 'input_video_reference', 'execution': 'client', 'video_id': 'swing'}
            assert body['tools'][0] == {'type': 'video_read', 'execution': 'client'}
            return httpx.Response(200, json=Response([{'type':'video_read_call','id':'vrc_1','call_id':'sdk-video','execution':'client',
                'status':'completed','video_id':'swing','start_seconds':0.25,'end_seconds':0.5,'modalities':['frames'],
                'frames':{'fps':8,'size':{'width':64,'height':48}},'compression':0.05}]).data)
        item = body['input'][0]
        assert item['type'] == 'video_read_call_output' and item['call_id'] == 'sdk-video' and item['execution'] == 'client'
        assert [f['timestamp_seconds'] for f in item['output']['frames']] == pytest.approx([8/30, 11/30], abs=1e-6)
        return httpx.Response(200, json=final_response().data)
    async with AsyncOpenAI(api_key='test-only', http_client=httpx.AsyncClient(transport=httpx.MockTransport(handle))) as sdk:
        report = await OpenAIService(settings, sdk).analyze(video, 'test', SwingContext(), AnalysisConfig(mode='C'), registry, diagnostics)
    assert report.analysis_id == 'test'
    assert diagnostics.video_reads[-1]['delivered_frame_timestamps'] == pytest.approx([8/30, 11/30], abs=1e-6)
    assert [r.url.path for r in requests] == ['/v1/responses', '/v1/responses']


def test_select_timestamps_uses_real_frames():
    from app.services.client_video import select_timestamps
    times = [i/60 for i in range(180)]
    assert select_timestamps(times, 1, 1.1, None) == pytest.approx([i/60 for i in range(60, 66)])
    assert select_timestamps(times, 0, 0.5, 240) == pytest.approx([i/60 for i in range(30)])
    assert select_timestamps(times, 0, 1, 2) == [0, 0.5]


async def test_client_video_rejections(settings, metadata, video):
    from app.services.client_video import read_output
    settings.max_frames_per_video_read = 5
    many = await read_output({'call_id': 'a', 'start_seconds': 0, 'end_seconds': 1}, video, metadata, settings, [])
    assert 'limit is 5' in many['output']
    bad = await read_output({'call_id': 'b', 'start_seconds': 2, 'end_seconds': 1}, video, metadata, settings, [])
    assert bad['output'].startswith('Invalid interval') and bad['status'] == 'completed'


async def test_repair_continues_conversation_without_tools(settings, registry, diagnostics):
    diagnostics.response_ids = ['resp-final']
    fake = client([final_response()])
    report = await OpenAIService(settings, fake).repair(['Unsupported numerical claim in finding f1: "…45 degrees…"'],
                                                        'test', AnalysisConfig(mode='C'), registry, diagnostics)
    assert report.analysis_id == 'test'
    request = fake.responses.with_raw_response.create.call_args.kwargs
    assert request['previous_response_id'] == 'resp-final' and request['tool_choice'] == 'none'
    assert '45 degrees' in request['input'][0]['content'][0]['text']
    assert diagnostics.response_ids[-1] == 'resp-final'
