import asyncio
import shutil
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4
from openai import APIError
from pydantic import ValidationError
from app.models.contracts import Diagnostics, JobSnapshot, JobError
from app.services.video_service import probe, prepare_mp4
from app.services.analysis_service import mock_report
from app.services.openai_service import OpenAIService, AnalysisFailure
from app.services.validation_service import validate_report, ReportValidationError
from app.tools.registry import ToolRegistry


@dataclass
class Job:
    snapshot: JobSnapshot
    directory: Path
    created_at: float
    task: asyncio.Task | None = None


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
                                                       reasoning_effort=config.reasoning_effort, simulated=config.mock))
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
                report = mock_report(snap.analysis_id, metadata.duration, context) if config.mock else await self.provider.analyze(
                    job.directory/'video.mp4', snap.analysis_id, context, config, registry, snap.diagnostics)
                snap.status, snap.stage = 'validating', 'Generating coaching report'
                snap.report = validate_report(report, snap.analysis_id, metadata.duration, registry, snap.diagnostics, config.mock)
                snap.status, snap.stage = 'completed', 'Completed'
        except asyncio.CancelledError:
            snap.status, snap.stage = 'cancelled', 'Cancelled'
        except ReportValidationError as error:
            snap.diagnostics.validation_issues = error.issues
            snap.status, snap.stage = 'failed', 'Report validation failed'
            snap.error = JobError(code='invalid_report', message='The report contained unsupported evidence or measurements. Retry the analysis.')
        except TimeoutError:
            snap.status, snap.stage = 'failed', 'Analysis timed out'
            snap.error = JobError(code='timeout', message='Analysis exceeded its time limit. Try a shorter clip or lower reasoning effort.')
        except APIError as error:
            snap.status, snap.stage = 'failed', 'OpenAI request failed'
            status = getattr(error, 'status_code', None)
            message = 'Check backend API credentials and model access.' if status in (401, 403, 404) else 'OpenAI could not complete the request. Check backend connectivity and quota, then retry.'
            snap.error = JobError(code='openai_error', message=message)
        except FileNotFoundError:
            snap.status, snap.stage = 'failed', 'Media tools unavailable'
            snap.error = JobError(code='media_tools_missing', message='Install FFmpeg and FFprobe on the backend and restart it.')
        except (ValueError, ValidationError, AnalysisFailure) as error:
            snap.status, snap.stage = 'failed', 'Analysis failed'
            snap.error = JobError(code='analysis_failed', message=str(error)[:500])
        except Exception:
            snap.status, snap.stage = 'failed', 'Analysis failed'
            snap.error = JobError(code='internal_error', message='The backend could not finish this analysis. Retry, or check the backend installation.')
        finally:
            snap.diagnostics.latency_seconds = time.monotonic()-started
            shutil.rmtree(job.directory, ignore_errors=True)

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
