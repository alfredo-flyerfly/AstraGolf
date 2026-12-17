#!/usr/bin/env python3
"""One explicitly initiated run; ordinary tests never make paid API requests."""
import argparse
import asyncio
import json
import sys
import time
from pathlib import Path
import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'backend'))
from app.config import Settings
from app.services.video_service import probe


def read_object(path, key, default):
    if path is None:
        return default
    data = json.loads(Path(path).read_text())
    return data.get(key, data)


async def run(video, base_url, mode, effort, live, poses=None, context=None):
    settings = Settings(_env_file=ROOT/'backend'/'.env')
    metadata = await probe(Path(video), settings)
    pose_data = read_object(poses, 'poses', {'frames': []})
    context_data = read_object(context, 'context', {})
    started = time.monotonic()
    async with httpx.AsyncClient(timeout=180) as client:
        with Path(video).open('rb') as file:
            response = await client.post(base_url.rstrip('/')+'/v1/analyses', files={'video': ('swing.mp4', file, 'video/mp4')}, data={
                'context': json.dumps(context_data), 'poses': json.dumps(pose_data), 'metadata': metadata.model_dump_json(),
                'configuration': json.dumps({'mode': mode, 'reasoning_effort': effort, 'mock': not live})})
        response.raise_for_status()
        snapshot = response.json()
        id = snapshot['analysis_id']
        try:
            while snapshot['status'] not in ('completed', 'failed', 'cancelled'):
                if time.monotonic()-started > 600:
                    raise TimeoutError('Client wait exceeded ten minutes')
                await asyncio.sleep(.5)
                response = await client.get(base_url.rstrip('/')+'/v1/analyses/'+id)
                response.raise_for_status()
                snapshot = response.json()
            snapshot['client_total_seconds'] = time.monotonic()-started
            return snapshot
        except BaseException:
            await client.delete(base_url.rstrip('/')+'/v1/analyses/'+id)
            raise


def parser():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('video', type=Path)
    p.add_argument('--base-url', default='http://localhost:8000')
    p.add_argument('--mode', choices=['N', 'A', 'B', 'C'], default='N', help='N native video only (default); A/B/C tool-assisted.')
    p.add_argument('--effort', choices=['low', 'medium', 'high', 'xhigh', 'max'], default='high')
    p.add_argument('--live', action='store_true', help='Send video to OpenAI and incur API usage. Default is a simulated report.')
    p.add_argument('--poses', type=Path, help='PoseSeries JSON or app-exported SavedSwing JSON. Must match this exact trimmed video.')
    p.add_argument('--context', type=Path, help='SwingContext JSON or app-exported SavedSwing JSON.')
    p.add_argument('--output', type=Path, default=Path('evaluation-results/analysis.json'))
    return p


if __name__ == '__main__':
    args = parser().parse_args()
    result = asyncio.run(run(args.video, args.base_url, args.mode, args.effort, args.live, args.poses, args.context))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2)+'\n')
    print(f"{result['status']}: {args.output}")
    if result['status'] != 'completed':
        print(result.get('error'))
        sys.exit(1)
