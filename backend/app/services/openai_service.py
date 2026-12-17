import asyncio
import json
from pathlib import Path
from openai import AsyncOpenAI
from app.models.contracts import Report
from app.tools.registry import strict_schema

PROMPT = (Path(__file__).parents[1]/'prompts'/'swing-coach-1.0.txt').read_text()


class AnalysisFailure(Exception):
    pass


def record_video_reads(output, diagnostics):
    existing = {r['call_id']: r for r in diagnostics.video_reads}
    for item in output:
        kind = item.get('type')
        if kind not in ('video_read_call', 'video_read_call_output'):
            continue
        call_id = item.get('call_id', item.get('id', 'unknown'))
        record = existing.get(call_id)
        if record is None:
            record = {'call_id': call_id, 'coverage': 'unknown', 'delivered_frame_timestamps': []}
            diagnostics.video_reads.append(record)
            existing[call_id] = record
        if kind == 'video_read_call':
            # Whitelist metadata: never retain media payloads in diagnostics.
            record['request'] = {k: item[k] for k in ('start_seconds', 'end_seconds', 'frames', 'modalities', 'status') if k in item}
        elif isinstance(item.get('output'), dict):
            delivered = item['output']
            frames = delivered.get('frames')
            if isinstance(frames, list):
                record['delivered_frame_timestamps'] = [f['timestamp_seconds'] for f in frames if isinstance(f, dict) and isinstance(f.get('timestamp_seconds'), (int, float))]
                record['coverage'] = 'reported_frames'
            if isinstance(delivered.get('audio'), dict):
                record['audio_start_seconds'] = delivered['audio'].get('start_seconds')


def record_usage(response, diagnostics, settings):
    usage = response.get('usage') or {}
    diagnostics.input_tokens += usage.get('input_tokens', 0)
    diagnostics.output_tokens += usage.get('output_tokens', 0)
    diagnostics.cached_input_tokens += (usage.get('input_tokens_details') or {}).get('cached_tokens', 0)
    diagnostics.reasoning_tokens += (usage.get('output_tokens_details') or {}).get('reasoning_tokens', 0)
    rates = (settings.input_price_per_million, settings.cached_input_price_per_million, settings.output_price_per_million)
    if all(rate is not None for rate in rates):
        diagnostics.estimated_cost_usd = ((diagnostics.input_tokens-diagnostics.cached_input_tokens)*rates[0]
                                        + diagnostics.cached_input_tokens*rates[1]+diagnostics.output_tokens*rates[2])/1_000_000


class OpenAIService:
    def __init__(self, settings, client=None):
        self.settings = settings
        self.client = client

    async def analyze(self, path, analysis_id, context, config, registry, diagnostics):
        own_client = self.client is None
        client = self.client or AsyncOpenAI(api_key=self.settings.openai_api_key,
                                           timeout=self.settings.request_timeout_seconds, max_retries=0)
        uploaded = None
        try:
            with path.open('rb') as video:
                uploaded = await client.files.create(file=video, purpose='user_data')
            input_items = [{'role': 'user', 'content': [
                {'type': 'input_video_reference', 'execution': 'server', 'file_id': uploaded.id},
                {'type': 'input_text', 'text': json.dumps({
                    'analysis_id': analysis_id, 'context': context.model_dump(),
                    'video_metadata': registry.metadata.model_dump(exclude={'frame_timestamps'}),
                    'pose_quality': registry.engine.quality() if config.mode != 'A' else None,
                    'analysis_mode': config.mode})}]}]
            previous = None
            total_calls = 0
            for _ in range(self.settings.max_analysis_iterations):
                request = dict(model=self.settings.openai_model, instructions=PROMPT,
                               reasoning={'effort': config.reasoning_effort},
                               tools=[{'type': 'video_read', 'execution': 'server'}, *registry.schemas()],
                               input=input_items, max_output_tokens=self.settings.max_output_tokens,
                               text={'format': {'type': 'json_schema', 'name': 'swing_report', 'strict': True,
                                                'schema': strict_schema(Report.model_json_schema())}})
                if previous:
                    request['previous_response_id'] = previous
                # Use the official SDK's raw-response interface: some generated output unions
                # lag native video types. Preserve the documented JSON without coercing it
                # into an older union. Conversation state stays in previous_response_id.
                response = (await client.responses.with_raw_response.create(**request)).http_response.json()
                previous = response['id']
                diagnostics.response_ids.append(previous)
                record_usage(response, diagnostics, self.settings)
                output = response.get('output', [])
                record_video_reads(output, diagnostics)
                if response.get('status') != 'completed':
                    raise AnalysisFailure('OpenAI returned an incomplete response. Try a shorter clip or increase the configured token limit.')
                calls = [item for item in output if item.get('type') == 'function_call']
                if calls:
                    if total_calls+len(calls) > self.settings.max_tool_calls:
                        raise AnalysisFailure('Analytical tool-call limit reached. Retry with a narrower concern.')
                    input_items = []
                    for call in calls:
                        total_calls += 1
                        result = registry.execute(call['name'], call['arguments'])
                        diagnostics.tool_calls.append({'name': call['name'], 'call_id': call['call_id'],
                                                       'arguments': json.loads(call['arguments']) if len(call['arguments']) < 8000 and _valid_json(call['arguments']) else {},
                                                       'result': result})
                        input_items.append({'type': 'function_call_output', 'call_id': call['call_id'], 'output': json.dumps(result)})
                    continue
                contents = [part for item in output if item.get('type') == 'message' for part in item.get('content', [])]
                if any(part.get('type') == 'refusal' for part in contents):
                    raise AnalysisFailure('The model declined to analyze this video. Try clear golf swing footage.')
                text = ''.join(part['text'] for part in contents if part.get('type') == 'output_text')
                if not text:
                    raise AnalysisFailure('No structured coaching report was returned.')
                return Report.model_validate_json(text)
            raise AnalysisFailure('Analysis iteration limit reached. Retry with a shorter clip or narrower concern.')
        finally:
            if uploaded:
                try:
                    # Shield deletion from the surrounding analysis cancellation. Still bounded.
                    await asyncio.shield(asyncio.wait_for(client.files.delete(uploaded.id), timeout=10))
                except (Exception, asyncio.CancelledError):
                    diagnostics.warnings.append('OpenAI file deletion could not be confirmed; check project file storage.')
            if own_client:
                await client.close()


def _valid_json(text):
    try:
        json.loads(text)
        return True
    except ValueError:
        return False
