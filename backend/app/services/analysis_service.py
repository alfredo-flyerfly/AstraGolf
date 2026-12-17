from pathlib import Path
from app.models.contracts import Report


def mock_report(analysis_id, duration, context):
    report = Report.model_validate_json((Path(__file__).parents[1]/'knowledge'/'mock-report.json').read_text())
    report.analysis_id = analysis_id
    report.camera_angle, report.handedness, report.club_type = context.camera_angle, context.handedness, context.club_type
    for item in [*report.positions, *report.evidence]:
        if item.timestamp is not None:
            item.timestamp *= duration/3
    return report
