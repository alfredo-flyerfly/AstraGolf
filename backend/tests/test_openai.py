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


async def test_native_video_and_multiple_function_calls(settings, registry, diagnostics, video):
    first = Response([
        {'type': 'video_read_call', 'call_id': 'v', 'start_seconds': 0, 'end_seconds': 3},
        {'type': 'video_read_call_output', 'call_id': 'v', 'output': {'frames': [{'timestamp_seconds': .1, 'image_url': 'SECRET_MEDIA'}]}},
        {'type': 'function_call', 'call_id': 'f1', 'name': 'get_joint_angle', 'arguments': '{"timestamp":0.2,"joint":"left_elbow"}'},
        {'type': 'function_call', 'call_id': 'f2', 'name': 'get_pose_quality', 'arguments': '{"start":0,"end":1}'}])
    fake = client([first, final_response()])
    report = await OpenAIService(settings, fake).analyze(video, 'test', SwingContext(), AnalysisConfig(), registry, diagnostics)
    assert report.analysis_id == 'test'
    initial = fake.responses.with_raw_response.create.call_args_list[0].kwargs
    assert initial['model'] == 'gpt-6.3-astra'
    assert initial['tools'][0] == {'type': 'video_read', 'execution': 'server'}
    assert initial['input'][0]['content'][0] == {'type': 'input_video_reference', 'execution': 'server', 'file_id': 'file-test'}
    assert initial['text']['format']['strict'] is True
    followup = fake.responses.with_raw_response.create.call_args_list[1].kwargs
    assert followup['previous_response_id'] == 'resp-1'
    assert len(followup['input']) == 2
    assert followup['input'][0]['type'] == 'function_call_output'
    assert json.loads(followup['input'][0]['output'])['data']['value'] == pytest.approx(90)
    assert diagnostics.input_tokens == 200
    assert 'SECRET_MEDIA' not in diagnostics.model_dump_json()
    fake.files.create.assert_awaited_once()
    assert fake.files.create.call_args.kwargs['purpose'] == 'user_data'
    fake.files.delete.assert_awaited_once_with('file-test')


@pytest.mark.parametrize('limit', ['iterations', 'calls'])
async def test_limits_and_cleanup(settings, registry, diagnostics, video, limit):
    settings.max_analysis_iterations = 1
    settings.max_tool_calls = 1
    call = {'type': 'function_call', 'call_id': 'f1', 'name': 'get_video_metadata', 'arguments': '{}'}
    fake = client([Response([call] if limit == 'iterations' else [call, {**call, 'call_id': 'f2'}])])
    with pytest.raises(AnalysisFailure, match='limit'):
        await OpenAIService(settings, fake).analyze(video, 'test', SwingContext(), AnalysisConfig(), registry, diagnostics)
    fake.files.delete.assert_awaited_once()


@pytest.mark.parametrize('response', [Response([], status='incomplete'), Response([{'type':'message','content':[{'type':'refusal','refusal':'No'}]}])])
async def test_incomplete_and_refusal(settings, registry, diagnostics, video, response):
    fake = client([response])
    with pytest.raises(AnalysisFailure):
        await OpenAIService(settings, fake).analyze(video, 'test', SwingContext(), AnalysisConfig(), registry, diagnostics)
    fake.files.delete.assert_awaited_once()


async def test_provider_failure_cleanup(settings, registry, diagnostics, video):
    fake = client([RuntimeError('upstream unavailable')])
    with pytest.raises(RuntimeError):
        await OpenAIService(settings, fake).analyze(video, 'test', SwingContext(), AnalysisConfig(), registry, diagnostics)
    fake.files.delete.assert_awaited_once()


async def test_cancel_cleanup(settings, registry, diagnostics, video):
    event = asyncio.Event()
    async def wait(**kwargs):
        event.set()
        await asyncio.sleep(60)
    fake = client(wait)
    task = asyncio.create_task(OpenAIService(settings, fake).analyze(video, 'test', SwingContext(), AnalysisConfig(), registry, diagnostics))
    await event.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError): await task
    fake.files.delete.assert_awaited_once()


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


async def test_official_sdk_serializes_hosted_video(settings, registry, diagnostics, video):
    requests = []
    def handle(request):
        requests.append(request)
        if request.method == 'POST' and request.url.path == '/v1/files':
            assert b'user_data' in request.content
            return httpx.Response(200, json={'id':'file-test','object':'file','bytes':100,'created_at':1,'filename':'swing.mp4','purpose':'user_data'})
        if request.method == 'DELETE':
            return httpx.Response(200, json={'id':'file-test','object':'file','deleted':True})
        body = json.loads(request.content)
        assert body['input'][0]['content'][0]['type'] == 'input_video_reference'
        assert body['tools'][0]['execution'] == 'server'
        result = final_response().data
        result['output'].insert(0, {'type':'video_read_call','call_id':'sdk-video','execution':'server','status':'completed','start_seconds':0,'end_seconds':3})
        result['output'].insert(1, {'type':'video_read_call_output','call_id':'sdk-video','execution':'server','status':'completed','output':{'frames':[{'timestamp_seconds':0.25,'image_url':'hidden'}]}})
        return httpx.Response(200, json=result)
    async with AsyncOpenAI(api_key='test-only', http_client=httpx.AsyncClient(transport=httpx.MockTransport(handle))) as sdk:
        report = await OpenAIService(settings, sdk).analyze(video, 'test', SwingContext(), AnalysisConfig(), registry, diagnostics)
    assert report.analysis_id == 'test'
    assert diagnostics.video_reads[-1]['delivered_frame_timestamps'] == [.25]
    assert [r.method for r in requests] == ['POST', 'POST', 'DELETE']
