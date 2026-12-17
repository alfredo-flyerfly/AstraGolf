import asyncio
import json
import logging
import time
from pathlib import Path
from openai import AsyncOpenAI
from app.models.contracts import Report, NativeReport
from app.tools.registry import strict_schema
from app.services import client_video

PROMPTS = {name: (Path(__file__).parents[1]/'prompts'/f'{name}.txt').read_text()
           for name in ('swing-coach-1.0', 'swing-coach-native-1.0')}
FINALIZE = ('The evidence budget for this analysis is used up. Do not request more tools or video. '
            'Produce the final swing_report now from the evidence already gathered, and state in limitations '
            'what further inspection would have checked.')
REPAIR = ('Your swing_report failed backend validation with these issues:\n{issues}\n'
          'Return the complete corrected swing_report. Keep supported content unchanged. For unsupported numbers in prose, '
          'use qualitative wording, or cite evidence linked to the exact tool measurement. Fix any broken references. '
          'Do not request more tools or video.')
NATIVE_REPAIR = ('Your swing_report failed backend consistency checks with these issues:\n{issues}\n'
                 'Return the complete corrected swing_report with every observation kept. Fix only the listed problems '
                 '(IDs, references, timestamps inside the clip, position order). Do not request more video.')
log = logging.getLogger('uvicorn.error')


class AnalysisFailure(Exception):
    pass


def is_native(config):
    return config.mode == 'N'


def prompt_version(config):
    return 'swing-coach-native-1.0' if is_native(config) else 'swing-coach-1.0'


def report_model(config):
    return NativeReport if is_native(config) else Report


def scrub(value):
    """Copy of an API payload with media (data URLs) replaced by a short placeholder."""
    if isinstance(value, dict):
        return {k: scrub(v) for k, v in value.items()}
    if isinstance(value, list):
        return [scrub(v) for v in value]
    if isinstance(value, str) and value.startswith('data:'):
        return f'<omitted {value[5:value.find(";")] if ";" in value[:80] else "media"}, {len(value)} chars>'
    return value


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
        if item.get('execution'):
            record['execution'] = item['execution']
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
        elif isinstance(item.get('output'), str):
            record['message'] = item['output'][:300]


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
        self.uploads = {}  # analysis_id -> OpenAI file id, deleted by release()

    def _client(self):
        return self.client or AsyncOpenAI(api_key=self.settings.openai_api_key,
                                          timeout=self.settings.request_timeout_seconds, max_retries=0)

    async def analyze(self, path, analysis_id, context, config, registry, diagnostics):
        own_client = self.client is None
        client = self._client()
        native = is_native(config)
        # Hosted video_read cannot be combined with custom function tools, so tool modes always use
        # client execution. Native mode has no function tools and uses the configured execution.
        execution = self.settings.native_video_execution if native else 'client'
        diagnostics.video_execution = execution
        try:
            if execution == 'server':
                with path.open('rb') as video:
                    uploaded = await client.files.create(file=video, purpose='user_data')
                self.uploads[analysis_id] = uploaded.id
                reference = {'type': 'input_video_reference', 'execution': 'server', 'file_id': uploaded.id}
            else:
                reference = {'type': 'input_video_reference', 'execution': 'client', 'video_id': client_video.VIDEO_ID}
            data = {'analysis_id': analysis_id, 'context': context.model_dump(),
                    'video_metadata': registry.metadata.model_dump(exclude={'frame_timestamps'}), 'analysis_mode': config.mode}
            if not native:
                data['pose_quality'] = registry.engine.quality() if config.mode != 'A' else None
            input_items = [{'role': 'user', 'content': [reference, {'type': 'input_text', 'text': json.dumps(data)}]}]
            previous = None
            total_calls = 0
            finalizing = False
            for iteration in range(1, self.settings.max_analysis_iterations+1):
                request = self._request(config, registry, input_items, previous, finalizing, execution)
                response = await self._send(client, request, diagnostics, analysis_id,
                                            f'round {iteration}' + (' (final)' if finalizing else ''), execution)
                previous = response['id']
                output = response.get('output', [])
                calls = [item for item in output if _needs_handoff(item, execution)]
                if response.get('status') != 'completed':
                    reason = (response.get('incomplete_details') or {}).get('reason')
                    _archive_text(output, diagnostics)  # Keep any partial report text that was paid for.
                    raise AnalysisFailure(f'OpenAI returned an incomplete response ({reason or "unknown reason"}). '
                                          'Try a shorter clip or increase MAX_OUTPUT_TOKENS.')
                if calls:
                    if finalizing:
                        raise AnalysisFailure('The model kept requesting evidence after the analysis budget was used.')
                    input_items = []
                    # Answer every call (each needs an output), in call order as the video guide requires.
                    for call in calls:
                        exhausted = total_calls >= self.settings.max_tool_calls
                        total_calls += 1
                        input_items.append(await self._answer(call, path, registry, diagnostics, exhausted, native))
                    # Never discard paid work: when the budget runs out, require the report next round.
                    if total_calls >= self.settings.max_tool_calls or iteration+1 >= self.settings.max_analysis_iterations:
                        finalizing = True
                        diagnostics.warnings.append(f'Evidence budget reached after {iteration} rounds and {total_calls} calls; '
                                                    'report was requested from evidence gathered so far.')
                        input_items.append({'role': 'user', 'content': [{'type': 'input_text', 'text': FINALIZE}]})
                    continue
                return _report(output, report_model(config), diagnostics)
            raise AnalysisFailure('Analysis iteration limit reached. Retry with a shorter clip or narrower concern.')
        finally:
            if own_client:
                await client.close()

    async def _send(self, client, request, diagnostics, analysis_id, label, execution):
        started = time.monotonic()
        archive = diagnostics._archive
        # Instructions and schema are versioned in the repository; keep everything else, minus media.
        archive['requests'].append(scrub({k: v for k, v in request.items() if k not in ('instructions', 'text')}))
        # Use the official SDK's raw-response interface: some generated output unions
        # lag native video types. Preserve the documented JSON without coercing it
        # into an older union. Conversation state stays in previous_response_id.
        response = (await client.responses.with_raw_response.create(**request)).http_response.json()
        archive['responses'].append(scrub(response))
        diagnostics.response_ids.append(response['id'])
        record_usage(response, diagnostics, self.settings)
        output = response.get('output', [])
        record_video_reads(output, diagnostics)
        calls = [item for item in output if _needs_handoff(item, execution)]
        hosted = [item for item in output if item.get('type') == 'video_read_call' and not _needs_handoff(item, execution)]
        described = [*map(_describe, calls), *(f'hosted {_describe(item)}' for item in hosted)]
        diagnostics.rounds.append({'label': label, 'response_id': response['id'], 'status': response.get('status'),
                                   'latency_seconds': round(time.monotonic()-started, 2), 'usage': response.get('usage'),
                                   'activity': described})
        cost = f'${diagnostics.estimated_cost_usd:.3f}' if diagnostics.estimated_cost_usd is not None else 'n/a'
        log.info('[%s] %s (%.0fs): %s | tokens in=%d out=%d (reasoning %d) | est %s', analysis_id[:8], label,
                 time.monotonic()-started, ', '.join(described + ([] if calls else ['report'])),
                 diagnostics.input_tokens, diagnostics.output_tokens, diagnostics.reasoning_tokens, cost)
        return response

    def _request(self, config, registry, input_items, previous, final, execution):
        tools = [{'type': 'video_read', 'execution': execution}]
        if not is_native(config):
            tools += registry.schemas()
        request = dict(model=self.settings.openai_model, instructions=PROMPTS[prompt_version(config)],
                       reasoning={'effort': config.reasoning_effort}, tools=tools,
                       input=input_items, max_output_tokens=self.settings.max_output_tokens,
                       text={'format': {'type': 'json_schema', 'name': 'swing_report', 'strict': True,
                                        'schema': strict_schema(report_model(config).model_json_schema())}})
        if previous:
            request['previous_response_id'] = previous
        if final:
            request['tool_choice'] = 'none'
        return request

    async def repair(self, issues, analysis_id, config, registry, diagnostics):
        """One correction round on the stored conversation: cheaper than discarding a paid analysis."""
        own_client = self.client is None
        client = self._client()
        execution = diagnostics.video_execution or 'client'
        try:
            listed = '\n'.join(f'- {issue}' for issue in dict.fromkeys(issues))
            template = NATIVE_REPAIR if is_native(config) else REPAIR
            request = self._request(config, registry, [{'role': 'user', 'content': [
                {'type': 'input_text', 'text': template.format(issues=listed)}]}], diagnostics.response_ids[-1], True, execution)
            response = await self._send(client, request, diagnostics, analysis_id, 'correction round', execution)
            if response.get('status') != 'completed':
                _archive_text(response.get('output', []), diagnostics)
                raise AnalysisFailure('OpenAI returned an incomplete corrected report.')
            return _report(response.get('output', []), report_model(config), diagnostics)
        finally:
            if own_client:
                await client.close()

    async def release(self, analysis_id, diagnostics):
        """Delete the hosted video upload once the job (including any correction round) is over."""
        file_id = self.uploads.pop(analysis_id, None)
        if file_id is None:
            return
        own_client = self.client is None
        client = self._client()
        try:
            # Shield deletion from the surrounding analysis cancellation. Still bounded.
            await asyncio.shield(asyncio.wait_for(client.files.delete(file_id), timeout=10))
        except (Exception, asyncio.CancelledError):
            diagnostics.warnings.append(f'OpenAI file {file_id} deletion could not be confirmed; check project file storage.')
        finally:
            if own_client:
                await client.close()

    async def _answer(self, call, path, registry, diagnostics, exhausted=False, native=False):
        kind = call['type']
        if kind == 'function_call' and native:
            raise AnalysisFailure(f'The model called a function tool ({call.get("name", "?")[:60]}) in native mode, where none exist.')
        if exhausted:
            if kind == 'function_call':
                return {'type': 'function_call_output', 'call_id': call['call_id'],
                        'output': json.dumps({'status': 'unavailable', 'reason': 'Analysis tool budget reached.'})}
            if kind == 'video_read_call':
                return {'type': 'video_read_call_output', 'execution': 'client', 'call_id': call['call_id'],
                        'status': 'completed', 'output': 'Video read budget reached; use frames already delivered.'}
        if kind == 'function_call':
            result = registry.execute(call['name'], call['arguments'])
            diagnostics.tool_calls.append({'name': call['name'], 'call_id': call['call_id'],
                                           'arguments': json.loads(call['arguments']) if len(call['arguments']) < 8000 and _valid_json(call['arguments']) else {},
                                           'result': result})
            return {'type': 'function_call_output', 'call_id': call['call_id'], 'output': json.dumps(result)}
        if kind == 'video_read_call':
            answer = await client_video.read_output(call, path, registry.metadata, self.settings, diagnostics.warnings)
            record_video_reads([answer], diagnostics)  # Keeps timestamps only, never media.
            return answer
        if kind.startswith('video_metadata'):
            return client_video.metadata_output(call, registry.metadata)
        raise AnalysisFailure(f'The model requested an unsupported client tool ({kind[:60]}).')


def _texts(output):
    contents = [part for item in output if item.get('type') == 'message' for part in item.get('content', [])]
    return contents, ''.join(part.get('text', '') for part in contents if part.get('type') == 'output_text')


def _archive_text(output, diagnostics):
    text = _texts(output)[1]
    if text:
        diagnostics._archive['report_texts'].append(text)


def _report(output, model, diagnostics):
    contents, text = _texts(output)
    if text:
        # Saved before parsing: a paid report is never lost, even if it does not parse.
        diagnostics._archive['report_texts'].append(text)
    if any(part.get('type') == 'refusal' for part in contents):
        raise AnalysisFailure('The model declined to analyze this video. Try clear golf swing footage.')
    if not text:
        raise AnalysisFailure('No structured coaching report was returned.')
    return model.model_validate_json(text)


def _describe(call):
    kind = call.get('type', '?')
    if kind == 'function_call':
        return call.get('name', 'function')
    if kind == 'video_read_call':
        frames = call.get('frames') if isinstance(call.get('frames'), dict) else {}
        size = frames.get('size') if isinstance(frames.get('size'), dict) else {}
        return (f"video_read {call.get('start_seconds')}-{call.get('end_seconds')}s @{frames.get('fps')}fps"
                f"{' %sx%s' % (size.get('width'), size.get('height')) if size else ''}{' crop' if frames.get('crop') else ''}"
                f" {'+'.join(call.get('modalities') or [])}")
    return kind


def _needs_handoff(item, execution='client'):
    kind = item.get('type', '')
    if kind == 'function_call':
        return True
    # Client video calls only. Hosted (server) calls are run by OpenAI, and our own *_output items are not answered.
    if execution != 'client':
        return False
    return kind.startswith('video_') and kind.endswith('_call') and item.get('execution', 'client') == 'client'


def _valid_json(text):
    try:
        json.loads(text)
        return True
    except ValueError:
        return False
