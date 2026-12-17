import json
import shutil
from contextlib import asynccontextmanager
from fastapi import FastAPI, HTTPException, Request
from pydantic import ValidationError
from app.config import get_settings
from app.models.contracts import SwingContext, PoseSeries, VideoMetadata, AnalysisConfig, JobSnapshot
from app.services.job_service import JobService


def create_app(settings=None, provider=None):
    settings = settings or get_settings()
    jobs = JobService(settings, provider)

    @asynccontextmanager
    async def lifespan(app):
        yield
        await jobs.close()

    app = FastAPI(title='SwingLab API', version='1.0', lifespan=lifespan)
    app.state.jobs = jobs

    @app.middleware('http')
    async def bounded_request(request, call_next):
        limit = settings.max_video_size_mb*1024*1024+8*1024*1024
        length = request.headers.get('content-length')
        if length and (not length.isdigit() or int(length) > limit):
            from fastapi.responses import JSONResponse
            return JSONResponse({'detail': 'Upload too large.'}, status_code=413)
        # Also bound chunked bodies before the multipart parser spools them to disk.
        received = 0
        original_receive = request._receive
        async def receive():
            nonlocal received
            message = await original_receive()
            received += len(message.get('body', b''))
            if received > limit:
                raise HTTPException(413, 'Upload too large.')
            return message
        request._receive = receive
        return await call_next(request)

    @app.get('/health')
    async def health():
        return {'status': 'ok', 'api_key_configured': bool(settings.openai_api_key), 'model': settings.openai_model,
                'ffmpeg_available': bool(shutil.which(settings.ffmpeg_binary)),
                'ffprobe_available': bool(shutil.which(settings.ffprobe_binary)), 'durable_jobs': False,
                'max_video_duration_seconds': settings.max_video_duration_seconds, 'max_video_size_mb': settings.max_video_size_mb}

    @app.post('/v1/analyses', response_model=JobSnapshot, status_code=202)
    async def create(request: Request):
        job = None
        try:
            async with request.form(max_files=1, max_fields=4, max_part_size=6*1024*1024) as form:
                if set(form.keys()) != {'video', 'context', 'poses', 'metadata', 'configuration'}:
                    raise HTTPException(422, 'Expected video, context, poses, metadata and configuration multipart fields.')
                context = SwingContext.model_validate_json(form['context'])
                poses = PoseSeries.model_validate_json(form['poses'])
                metadata = VideoMetadata.model_validate_json(form['metadata'])
                config = AnalysisConfig.model_validate_json(form['configuration'])
                if 'reasoning_effort' not in config.model_fields_set:
                    config.reasoning_effort = settings.openai_reasoning_effort
                if not config.mock and not settings.openai_api_key:
                    raise HTTPException(503, 'Configure OPENAI_API_KEY on the backend, or explicitly select Mock Analysis.')
                try:
                    job = jobs.reserve(config)
                except ValueError as error:
                    raise HTTPException(429, str(error)) from error
                upload = form['video']
                if not hasattr(upload, 'read'):
                    raise HTTPException(422, 'Video must be a file part.')
                size = 0
                with (job.directory/'upload.bin').open('wb') as destination:
                    while chunk := await upload.read(1024*1024):
                        size += len(chunk)
                        if size > settings.max_video_size_mb*1024*1024:
                            raise HTTPException(413, 'Video exceeds the configured size limit.')
                        destination.write(chunk)
                if size < 32:
                    raise HTTPException(422, 'Video file is empty or invalid.')
                jobs.start(job, context, poses, metadata, config)
                return job.snapshot
        except (ValidationError, TypeError, ValueError) as error:
            if job:
                jobs.discard(job)
            raise HTTPException(422, 'Invalid request metadata or analysis configuration.') from error
        except BaseException:
            if job and job.task is None:
                jobs.discard(job)
            raise

    @app.get('/v1/analyses/{analysis_id}', response_model=JobSnapshot)
    async def get(analysis_id: str):
        jobs.reap()
        if analysis_id not in jobs.jobs:
            raise HTTPException(404, 'Analysis not found or expired. Re-submit the saved video.')
        return jobs.jobs[analysis_id].snapshot

    @app.delete('/v1/analyses/{analysis_id}', response_model=JobSnapshot)
    async def delete(analysis_id: str):
        snapshot = await jobs.cancel(analysis_id)
        if snapshot is None:
            raise HTTPException(404, 'Analysis not found.')
        return snapshot

    return app


app = create_app()
