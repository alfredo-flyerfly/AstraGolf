import json
import math
import pytest
from pydantic import ValidationError
from app.models.contracts import Landmark, PoseFrame, PoseSeries
from app.services.measurement_service import (distance, vector_angle, joint_angle, signed_inclination,
                                              normalized_displacement, interpolate, movement_direction,
                                              SwingMeasurementService)


def test_geometry():
    assert distance((0, 0), (3, 4)) == 5
    assert vector_angle((1, 0), (0, 1)) == 90
    assert joint_angle((0, 1), (0, 0), (1, 0)) == 90
    assert joint_angle((0, 0), (1, 0), (2, 0)) == 180
    assert joint_angle((0, 0), (0, 0), (1, 0)) is None
    assert signed_inclination((0, 0), (1, 1)) == 45
    assert signed_inclination((0, 0), (1, -1)) == -45
    assert normalized_displacement((0, 0), (3, 4), 10) == .5
    assert normalized_displacement((0, 0), (1, 0), 0) is None
    assert movement_direction((0, 0), (0, 1)) == 90
    assert movement_direction((1, 1), (1, 1)) is None


def test_small_gap_interpolation_only():
    assert interpolate((0, (0, 0)), (.05, (1, 1)), .025) == (.5, .5)
    assert interpolate((0, (0, 0)), (1, (1, 1)), .5) is None


def test_known_flexion_and_torso(registry):
    assert registry.engine.measure('left_elbow', .2, 'test').value == pytest.approx(90)
    assert registry.engine.measure('left_knee', .2, 'test').value == pytest.approx(0)
    assert registry.engine.measure('torso_inclination', .2, 'test').value == pytest.approx(0)
    assert registry.engine.measure('lateral_torso_tilt', .2, 'test').value is None
    assert registry.engine.measure('head_displacement', .2, 'test').value is None
    assert registry.engine.measure('head_displacement', .2, 'test', .1).value == 0


def test_aspect_corrected_geometry(metadata):
    metadata.width, metadata.height = 2000, 1000
    engine = SwingMeasurementService(PoseSeries(), metadata, 'unknown')
    assert engine.xy(Landmark(id='nose', x=.5, y=.5, confidence=1)) == (1, .5)


def test_low_confidence_and_ambiguous_rejected(poses, metadata):
    frame = poses.frames[0]
    frame.landmarks = [p.model_copy(update={'confidence': .1}) for p in frame.landmarks]
    engine = SwingMeasurementService(PoseSeries(frames=[frame]), metadata, 'down_the_line')
    assert engine.measure('left_elbow', 0, 't').value is None
    assert engine.nearest(.2) is None
    frame.quality = 'ambiguous'
    assert engine.nearest(0) is None


def test_pose_invariants():
    with pytest.raises(ValidationError):
        Landmark(id='nose', x=float('nan'), y=.5, confidence=1)
    with pytest.raises(ValidationError):
        Landmark(id='nose', x=2, y=.5, confidence=1)
    frame = PoseFrame(timestamp=0, frame_id='x', landmarks=[], quality='missing')
    with pytest.raises(ValidationError):
        PoseSeries(frames=[frame, frame])


@pytest.mark.parametrize('metric', ['torso_inclination', 'shoulder_inclination', 'pelvis_inclination', 'left_elbow', 'right_elbow',
                                     'left_knee', 'right_knee', 'head_displacement', 'pelvis_displacement', 'hand_displacement',
                                     'hip_depth_displacement', 'relative_hand_height'])
def test_metric_provenance(registry, metric):
    result = registry.execute('get_measurement_series', json.dumps({'metric': metric, 'start': .1, 'end': .2,
                              'sampling_interval': .1, 'address_timestamp': .1}))
    assert result['status'] == 'ok'
    for measurement in result['data']:
        assert measurement['source_tool_result_id'] == result['result_id']
        assert measurement['id'] in registry.measurements
        assert measurement['value'] is None or math.isfinite(measurement['value'])


def test_tempo_unknown_capture(registry):
    result = registry.execute('get_tempo', '{"address":0.1,"top":1,"impact":1.4}')
    assert all(m['value'] is None for m in result['data'])
