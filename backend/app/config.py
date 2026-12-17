from functools import lru_cache
from typing import Literal
from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file='.env', extra='ignore')
    openai_api_key: str = ''
    openai_model: str = 'gpt-6.3-astra'
    openai_reasoning_effort: Literal['low', 'medium', 'high', 'xhigh', 'max'] = 'high'
    # Generous: a timed-out OpenAI request is still billed, and its report is lost.
    analysis_timeout_seconds: float = Field(780, ge=1, le=1800)
    request_timeout_seconds: float = Field(600, ge=1, le=900)
    # Native mode (N) video execution: server = OpenAI decodes the uploaded file (hosted video_read);
    # client = this backend decodes the frames the model asks for (guaranteed real 60 fps frames).
    native_video_execution: Literal['server', 'client'] = 'server'
    max_tool_calls: int = Field(24, ge=1, le=100)
    max_analysis_iterations: int = Field(12, ge=1, le=30)
    max_output_tokens: int = Field(32000, ge=100, le=64000)
    max_frames_per_video_read: int = Field(120, ge=1, le=600)
    max_video_duration_seconds: float = Field(12, ge=2, le=60)
    max_video_size_mb: int = Field(50, ge=1, le=200)
    max_active_jobs: int = Field(2, ge=1, le=8)
    job_ttl_seconds: float = Field(3600, ge=60)
    ffprobe_binary: str = 'ffprobe'
    diagnostics_dir: str = ''
    ffmpeg_binary: str = 'ffmpeg'
    input_price_per_million: float | None = Field(None, ge=0, allow_inf_nan=False)
    cached_input_price_per_million: float | None = Field(None, ge=0, allow_inf_nan=False)
    output_price_per_million: float | None = Field(None, ge=0, allow_inf_nan=False)

    @field_validator('input_price_per_million', 'cached_input_price_per_million', 'output_price_per_million', mode='before')
    @classmethod
    def empty_price(cls, v):
        return None if v == '' else v


@lru_cache
def get_settings():
    return Settings()
