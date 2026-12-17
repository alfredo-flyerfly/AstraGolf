import json
import pytest
from app.models.contracts import SwingContext, Measurement
from app.services.analysis_service import mock_report
from app.services.validation_service import validate_report, ReportValidationError
from app.tools.registry import ToolRegistry


def test_mode_isolation(poses, metadata):
    a = ToolRegistry(poses, metadata, SwingContext(), 'A')
    b = ToolRegistry(poses, metadata, SwingContext(), 'B')
    assert 'get_pose_at_time' not in a.names
    assert 'lookup_drills' not in b.names
    assert a.execute('get_pose_at_time', '{"timestamp":0}')['status'] == 'unavailable'


@pytest.mark.parametrize('name,args', [('unknown', '{}'), ('get_pose_at_time', '{'), ('get_pose_at_time', '{"timestamp":4}'),
                                     ('get_pose_at_time', '{"timestamp":0,"analysis_id":"other"}'),
                                     ('get_pose_series', '{"start":2,"end":1,"sampling_interval":0.1,"landmarks":[]}'),
                                     ('get_pose_at_time', '{"timestamp":NaN}')])
def test_bad_arguments_are_tool_errors(registry, name, args):
    assert registry.execute(name, args)['status'] == 'unavailable'


def test_trajectories_and_library(registry):
    result = registry.execute('get_pose_series', '{"start":0,"end":1,"sampling_interval":0.1,"landmarks":["nose"]}')
    assert len(result['data']['samples']) == 11
    assert result['data']['interpolated'] is False
    assert len(registry.library['tendencies']) >= 20
    assert len(registry.library['drills']) >= 20
    assert registry.execute('lookup_swing_tendency', '{"query":"early extension"}')['data'][0]['id'] == 'early_extension'


def test_valid_fixture(registry, diagnostics):
    report = mock_report('test', 3, SwingContext())
    assert validate_report(report, 'test', 3, registry, diagnostics, simulated=True) == report


@pytest.mark.parametrize('corruption', ['timestamp', 'evidence_id', 'position_order', 'measurement_id', 'tool_result', 'prose_number', 'finding_type'])
def test_reject_fabrication(registry, diagnostics, corruption):
    report = mock_report('test', 3, SwingContext())
    if corruption == 'timestamp': report.evidence[0].timestamp = 99
    elif corruption == 'evidence_id': report.findings[0].evidence_ids = ['missing']
    elif corruption == 'position_order': report.positions[0].timestamp = 2.9
    elif corruption == 'measurement_id': report.evidence[0].measurement_ids = ['fake']
    elif corruption == 'finding_type': report.strengths = [report.primary_improvement]
    elif corruption == 'prose_number': report.findings[0].description = 'Your elbow flexion is 43 degrees.'
    elif corruption == 'tool_result':
        report.measurements = [registry.engine.measure('left_elbow', .2, 'nonexistent')]
    with pytest.raises(ReportValidationError):
        validate_report(report, 'test', 3, registry, diagnostics, simulated=True)


def test_altered_measurement_and_cross_analysis(registry, diagnostics, poses, metadata):
    result = registry.execute('get_joint_angle', '{"timestamp":0.2,"joint":"left_elbow"}')
    report = mock_report('test', 3, SwingContext())
    report.measurements = [Measurement.model_validate(result['data'])]
    validate_report(report, 'test', 3, registry, diagnostics, simulated=True)
    report.measurements[0].value = 91
    with pytest.raises(ReportValidationError): validate_report(report, 'test', 3, registry, diagnostics, simulated=True)
    report.measurements[0].value = 90
    other = ToolRegistry(poses, metadata, SwingContext(), 'C')
    with pytest.raises(ReportValidationError): validate_report(report, 'test', 3, other, diagnostics, simulated=True)


def test_unknown_video_coverage_disclosed(registry, diagnostics):
    diagnostics.video_reads = [{'call_id': 'v', 'coverage': 'unknown'}]
    report = validate_report(mock_report('test', 3, SwingContext()), 'test', 3, registry, diagnostics)
    assert 'coverage is unknown' in report.analysis_limitations[-1]
    diagnostics.video_reads = []
    with pytest.raises(ReportValidationError): validate_report(report, 'test', 3, registry, diagnostics)


def test_clip_timestamps_in_prose_are_references(registry, diagnostics):
    report = mock_report('test', 3, SwingContext())
    report.findings[0].description = 'Impact happens around 1.10 seconds, after the top at 0.7s.'
    validate_report(report, 'test', 3, registry, diagnostics, simulated=True)
    report.findings[0].description = 'Your backswing takes 0.85 seconds.'
    with pytest.raises(ReportValidationError) as error:
        validate_report(report, 'test', 3, registry, diagnostics, simulated=True)
    assert 'finding demo-strength' in error.value.issues[0] and 'takes 0.85 seconds' in error.value.issues[0]
