#!/usr/bin/env python3
"""Compare explicitly requested A/B/C runs; these metrics do not establish coaching accuracy."""
import asyncio
import json
from pathlib import Path
from analyze import parser, run


def metrics(snapshot):
    report = snapshot.get('report') or {}
    diagnostics = snapshot['diagnostics']
    evidence = {e['id'] for e in report.get('evidence', [])}
    findings = report.get('findings', [])
    supported = sum(bool(f['evidence_ids']) and set(f['evidence_ids']) <= evidence for f in findings)
    issues = diagnostics.get('validation_issues', [])
    return {'status': snapshot['status'], 'simulated': diagnostics['simulated'],
            'supported_findings_by_reference_validation': supported,
            'unsupported_numerical_claims_detected': sum('numerical' in issue for issue in issues),
            'identified_positions': [p['id'] for p in report.get('positions', []) if p['timestamp'] is not None],
            'evidence_coverage_fraction': supported/len(findings) if findings else None,
            'primary_improvement': next((f['title'] for f in findings if f['id'] == report.get('primary_improvement')), None),
            'processing_seconds': diagnostics['latency_seconds'], 'input_tokens': diagnostics['input_tokens'],
            'output_tokens': diagnostics['output_tokens'], 'reasoning_tokens': diagnostics['reasoning_tokens'],
            'estimated_cost_usd': diagnostics['estimated_cost_usd'], 'model': diagnostics['model'],
            'reasoning_effort': diagnostics['reasoning_effort'], 'video_read_count': len(diagnostics['video_reads']),
            'custom_tool_count': len(diagnostics['tool_calls'])}


async def main():
    p = parser()
    p.description = __doc__
    p.add_argument('--modes', default='N,A,B,C', help='Comma-separated modes to compare. With --live, one paid run each.')
    args = p.parse_args()
    modes = [m.strip() for m in args.modes.split(',') if m.strip()]
    if not set(modes) <= {'N', 'A', 'B', 'C'}:
        p.error('--modes accepts N, A, B and C')
    destination = args.output.parent
    destination.mkdir(parents=True, exist_ok=True)
    summary = {}
    for mode in modes:
        snapshot = await run(args.video, args.base_url, mode, args.effort, args.live, args.poses, args.context)
        (destination/f'mode-{mode}.json').write_text(json.dumps(snapshot, indent=2)+'\n')
        summary[mode] = metrics(snapshot)
        print(f"Mode {mode}: {snapshot['status']}")
    (destination/'comparison.json').write_text(json.dumps(summary, indent=2)+'\n')


if __name__ == '__main__':
    asyncio.run(main())
