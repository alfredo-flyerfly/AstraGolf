#!/usr/bin/env python3
"""Free preflight: confirms backend/.env has a working key with access to the configured model.

Only calls GET /v1/models/{model}; no video upload, no tokens billed.
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'backend'))
from app.config import Settings
import openai

settings = Settings(_env_file=ROOT/'backend'/'.env')
if not settings.openai_api_key:
    sys.exit('OPENAI_API_KEY is empty in backend/.env')
print(f'Key: {settings.openai_api_key[:7]}…{settings.openai_api_key[-4:]}  Model: {settings.openai_model}')
client = openai.OpenAI(api_key=settings.openai_api_key, max_retries=0, timeout=20)
try:
    model = client.models.retrieve(settings.openai_model)
except openai.AuthenticationError:
    sys.exit('Key rejected (401). Re-copy it, and check it was not revoked.')
except openai.PermissionDeniedError as e:
    sys.exit(f'Key valid but lacks permission (403): {e.message}. Check the key’s project permissions (Models: Read, Responses/Files: Write).')
except openai.NotFoundError:
    sys.exit(f'Key valid, but {settings.openai_model} is not visible to this project. Check the project’s model allowlist and org billing.')
print(f'OK: {model.id} is accessible (owned_by={model.owned_by}).')
