import asyncio
import json
import logging
import shutil
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from uuid import uuid4
from openai import APIError
from pydantic import ValidationError
from app.models.contracts import Diagnostics, JobSnapshot, JobError
from app.services.video_service import probe, prepare_mp4
from app.services.analysis_service import mock_report
from app.services.openai_service import OpenAIService, AnalysisFailure, prompt_version
from app.services.validation_service import validate_report, ReportValidationError
from app.tools.registry import ToolRegistry

log = logging.getLogger('uvicorn.error')


@dataclass
class Job:
    snapshot: JobSnapshot
    directory: Path
    created_at: float
    task: asyncio.Task | None = None
    rejected_reports: list = field(default_factory=list)


class JobService:
    """Single-process development store. Replace behind this boundary for durable jobs."""
    def __init__(self, settings, provider=None):
        self.settings = settings
        self.provider = provider or OpenAIService(settings)
        self.jobs = {}

    def reap(self):
        for key, job in list(self.jobs.items()):
            if job.task and job.task.done() and time.monotonic()-job.created_at > self.settings.job_ttl_seconds:
                shutil.rmtree(job.directory, ignore_errors=True)
                del self.jobs[key]

    def active_count(self):
        self.reap()
        return sum(j.task is None or not j.task.done() for j in self.jobs.values())

    def reserve(self, config):
        if self.active_count() >= self.settings.max_active_jobs:
            raise ValueError('Backend is busy. Try again after the current analysis finishes.')
        key = str(uuid4())
        directory = Path(tempfile.mkdtemp(prefix='swinglab-'))
        snapshot = JobSnapshot(analysis_id=key, status='queued', stage='Preparing video',
                               diagnostics=Diagnostics(model=self.settings.openai_model, mode=config.mode,
                                                       reasoning_effort=config.reasoning_effort, simulated=config.mock,
                                                       prompt_version=prompt_version(config),
                                                       schema_version='1.1' if config.mode == 'N' else '1.0'))
        job = Job(snapshot, directory, time.monotonic())
        self.jobs[key] = job
        return job

    def discard(self, job):
        shutil.rmtree(job.directory, ignore_errors=True)
        self.jobs.pop(job.snapshot.analysis_id, None)

    def start(self, job, context, poses, client_metadata, config):
        job.task = asyncio.create_task(self.run(job, context, poses, client_metadata, config))

    async def run(self, job, context, poses, client_metadata, config):
        snap = job.snapshot
        started = time.monotonic()
        try:
            async with asyncio.timeout(self.settings.analysis_timeout_seconds):
                snap.status, snap.stage = 'preparing', 'Preparing video'
                original = await probe(job.directory/'upload.bin', self.settings)
                metadata = await prepare_mp4(job.directory/'upload.bin', job.directory/'video.mp4', self.settings)
                if abs(original.duration-metadata.duration) > 0.1:
                    raise ValueError('Video remux changed the timeline; re-export the clip.')
                if abs(client_metadata.duration-metadata.duration) > 0.1 or (client_metadata.width, client_metadata.height) != (metadata.width, metadata.height):
                    raise ValueError('Client video metadata does not match the uploaded clip. Re-prepare the video.')
                if any(frame.timestamp > metadata.duration or
                       min((abs(t-frame.timestamp) for t in metadata.frame_timestamps), default=1) > 0.025
                       for frame in poses.frames):
                    raise ValueError('Pose timestamps do not align with the uploaded video.')
                # Original capture timing cannot be independently verified from a playback export.
                registry = ToolRegistry(poses, metadata, context, config.mode)
                snap.status, snap.stage = 'analyzing', 'Reviewing swing mechanics'
                native = config.mode == 'N'
                report = mock_report(snap.analysis_id, metadata.duration, context, native) if config.mock else await self.provider.analyze(
                    job.directory/'video.mp4', snap.analysis_id, context, config, registry, snap.diagnostics)
                snap.status, snap.stage = 'validating', 'Generating coaching report'
                def check(candidate):
                    try:
                        return validate_report(candidate, snap.analysis_id, metadata.duration, registry, snap.diagnostics,
                                               config.mock, native)
                    except ReportValidationError:
                        job.rejected_reports.append(candidate.model_dump(mode='json'))
                        raise
                try:
                    snap.report = check(report)
                except ReportValidationError as error:
                    if config.mock or not hasattr(self.provider, 'repair'):
                        raise
                    log.warning('Report %s failed validation; requesting one correction:\n  %s',
                                snap.analysis_id[:8], '\n  '.join(error.issues))
                    snap.diagnostics.warnings.append(f'First report rejected ({len(error.issues)} issues); one correction requested: '
                                                     + '; '.join(error.issues)[:1500])
                    snap.stage = 'Correcting coaching report'
                    snap.report = check(await self.provider.repair(error.issues, snap.analysis_id, config, registry, snap.diagnostics))
                snap.status, snap.stage = 'completed', 'Completed'
        except asyncio.CancelledError:
            snap.status, snap.stage = 'cancelled', 'Cancelled'
        except ReportValidationError as error:
            snap.diagnostics.validation_issues = error.issues
            log.warning('Report %s rejected:\n  %s', snap.analysis_id[:8], '\n  '.join(error.issues))
            snap.status, snap.stage = 'failed', 'Report validation failed'
            snap.error = JobError(code='invalid_report', message='The report contained unsupported evidence or measurements. Retry the analysis.')
        except TimeoutError:
            snap.status, snap.stage = 'failed', 'Analysis timed out'
            snap.error = JobError(code='timeout', message='Analysis exceeded its time limit. Try a shorter clip or lower reasoning effort.')
        except APIError as error:
            snap.status, snap.stage = 'failed', 'OpenAI request failed'
            status = getattr(error, 'status_code', None)
            code = getattr(error, 'code', None)
            log.warning('OpenAI request failed: status=%s code=%s request_id=%s completed_responses=%d message=%s',
                        status, code, getattr(error, 'request_id', None), len(snap.diagnostics.response_ids), error.message)
            hint = ('Check backend API credentials and model access.' if status in (401, 403, 404)
                    else 'Add API credits or raise the project budget.' if code == 'insufficient_quota'
                    else 'OpenAI could not complete the request.')
            detail = f"OpenAI {status or 'connection error'}{' ' + code if code else ''}: {error.message}"
            snap.error = JobError(code='openai_error', message=f'{hint} ({detail})'[:500])
        except FileNotFoundError:
            snap.status, snap.stage = 'failed', 'Media tools unavailable'
            snap.error = JobError(code='media_tools_missing', message='Install FFmpeg and FFprobe on the backend and restart it.')
        except ValidationError as error:
            snap.status, snap.stage = 'failed', 'Analysis failed'
            message = str(error)
            if error.title in ('Report', 'NativeReport'):
                log.warning('Analysis %s returned an unreadable report: %s', snap.analysis_id[:8], error)
                saved = ' The raw report text is kept in the backend diagnostics file.' if snap.diagnostics._archive['report_texts'] else ''
                message = f'The report did not match the schema ({error.error_count()} errors).{saved} {message}'
            snap.error = JobError(code='analysis_failed', message=message[:500])
        except (ValueError, AnalysisFailure) as error:
            snap.status, snap.stage = 'failed', 'Analysis failed'
            snap.error = JobError(code='analysis_failed', message=str(error)[:500])
        except Exception:
            log.exception('Analysis %s failed unexpectedly', snap.analysis_id)
            snap.status, snap.stage = 'failed', 'Analysis failed'
            snap.error = JobError(code='internal_error', message='The backend could not finish this analysis. Retry, or check the backend installation.')
        finally:
            snap.diagnostics.latency_seconds = time.monotonic()-started
            shutil.rmtree(job.directory, ignore_errors=True)
            if not config.mock and hasattr(self.provider, 'release'):
                await self.provider.release(snap.analysis_id, snap.diagnostics)
            if not config.mock:
                d = snap.diagnostics
                log.info('Analysis %s (mode %s, %s video) %s in %.1fs: %d responses, %d tool calls, %d video reads, tokens in=%d out=%d, est %s%s',
                         snap.analysis_id[:8], d.mode, d.video_execution or '-', snap.status, d.latency_seconds, len(d.response_ids), len(d.tool_calls), len(d.video_reads),
                         d.input_tokens, d.output_tokens, f'${d.estimated_cost_usd:.3f}' if d.estimated_cost_usd is not None else 'n/a',
                         f' error={snap.error.message}' if snap.error else '')
                self.save_diagnostics(snap, job.rejected_reports)

    def save_diagnostics(self, snap, rejected_reports=()):
        if not self.settings.diagnostics_dir:
            return
        try:
            directory = Path(self.settings.diagnostics_dir)
            directory.mkdir(parents=True, exist_ok=True)
            target = directory/f'{time.strftime("%Y%m%d-%H%M%S")}-{snap.analysis_id[:8]}.json'
            data = snap.model_dump(mode='json')
            if rejected_reports:
                data['rejected_reports'] = list(rejected_reports)
            # Everything the API returned except media: requests, raw responses and report texts.
            data['api_archive'] = snap.diagnostics._archive
            target.write_text(json.dumps(data, indent=2))
            log.info('Diagnostics saved to %s', target.resolve())
        except OSError as error:
            log.warning('Could not save diagnostics: %s', error)

    async def cancel(self, key):
        job = self.jobs.get(key)
        if job is None:
            return None
        if job.task and not job.task.done():
            job.task.cancel()
            try:
                await job.task
            except asyncio.CancelledError:
                pass  # Task may have been cancelled before its run/finally started.
        # DELETE also erases retained reports/diagnostics for completed jobs.
        job.snapshot.status, job.snapshot.stage = 'cancelled', 'Cancelled and deleted'
        job.snapshot.report = None
        job.snapshot.diagnostics.tool_calls = []
        job.snapshot.diagnostics.video_reads = []
        shutil.rmtree(job.directory, ignore_errors=True)
        result = job.snapshot
        self.jobs.pop(key, None)
        return result

    async def close(self):
        await asyncio.gather(*(self.cancel(key) for key in list(self.jobs)))
