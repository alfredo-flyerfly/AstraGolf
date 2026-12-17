from pathlib import Path
from app.models.contracts import Report, NativeReport

KNOWLEDGE = Path(__file__).parents[1]/'knowledge'


def mock_report(analysis_id, duration, context, native=False):
    model, name = (NativeReport, 'mock-report-native.json') if native else (Report, 'mock-report.json')
    report = model.model_validate_json((KNOWLEDGE/name).read_text())
    report.analysis_id = analysis_id
    report.camera_angle, report.handedness, report.club_type = context.camera_angle, context.handedness, context.club_type
    scale = duration/3
    items = [*report.positions, *report.evidence]
    if native:
        items += report.native.key_moments
        tempo = report.native.tempo
        tempo.takeaway_start, tempo.top, tempo.impact = (t*scale if t is not None else None for t in (tempo.takeaway_start, tempo.top, tempo.impact))
    for item in items:
        if item.timestamp is not None:
            item.timestamp *= scale
    return report
