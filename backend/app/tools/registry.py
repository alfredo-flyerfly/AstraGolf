import json
from pathlib import Path
from typing import Literal
from uuid import uuid4
from pydantic import Field
from app.models.contracts import Model, Time, LandmarkID, Interval, Measurement
from app.services.measurement_service import SwingMeasurementService, MAX_GAP

Metric = Literal['torso_inclination', 'lateral_torso_tilt', 'shoulder_inclination', 'pelvis_inclination',
                 'left_elbow', 'right_elbow', 'left_knee', 'right_knee', 'head_displacement',
                 'pelvis_displacement', 'hand_displacement', 'hip_depth_displacement', 'relative_hand_height']


class Empty(Model):
    pass


class AtTime(Model):
    timestamp: Time


class Window(Model):
    start: Time
    end: Time


class Series(Window):
    sampling_interval: float = Field(ge=0.033, le=5, allow_inf_nan=False)


class PoseArgs(Series):
    landmarks: list[LandmarkID] = Field(max_length=17)


class JointArgs(AtTime):
    joint: Literal['left_elbow', 'right_elbow', 'left_knee', 'right_knee']


class DisplacementArgs(Window):
    landmark: LandmarkID
    axis: Literal['x', 'y', 'distance']
    normalization: Literal['address_torso_length']
    address_timestamp: Time | None


class MetricArgs(Series):
    metric: Metric
    address_timestamp: Time | None


class TendencyArgs(Model):
    query: str = Field(min_length=1, max_length=100)


class DrillArgs(Model):
    tendency_ids: list[str] = Field(min_length=1, max_length=5)
    club_type: str | None
    skill_level: str | None


class TempoArgs(Model):
    address: Time
    top: Time
    impact: Time


DEFINITIONS = {
    'get_video_metadata': (Empty, 'Verified uploaded video metadata and playback timing; capture timing may be unknown.'),
    'get_frame_metadata': (AtTime, 'Nearest decoded frame timestamp and dimensions, not an image. Use native video_read to see it.'),
    'get_pose_at_time': (AtTime, 'Nearest reliable pose within 75 ms, with actual timestamp and confidence.'),
    'get_pose_series': (PoseArgs, 'Bounded raw landmark trajectory; no interpolation across gaps.'),
    'get_joint_angle': (JointArgs, 'Projected joint flexion in degrees (zero = straight), from measured landmarks.'),
    'get_landmark_displacement': (DisplacementArgs, 'Image-plane displacement normalized by torso length at explicit visible address.'),
    'get_measurement_series': (MetricArgs, 'Reproducible projected metrics. Supply address_timestamp for normalized measures; unavailable is explicit.'),
    'get_pose_quality': (Window, 'Coverage, missing landmarks, confidence and tracking gaps in a time interval.'),
    'get_tempo': (TempoArgs, 'Physical backswing/downswing durations and ratio only if capture timing is verified; otherwise unavailable.'),
    'lookup_swing_tendency': (TendencyArgs, 'Search provisional local coaching guidance; hypotheses are not diagnoses.'),
    'lookup_drills': (DrillArgs, 'Find targeted practice drills for selected tendencies; review suitability with the visual evidence.'),
}


def strict_schema(schema):
    """Make all properties required; optional fields are nullable, not omitted."""
    schema = json.loads(json.dumps(schema))
    def visit(node):
        if isinstance(node, dict):
            node.pop('default', None)
            if node.get('type') == 'object':
                node['additionalProperties'] = False
                node['required'] = list(node.get('properties', {}))
            for value in node.values():
                visit(value)
        elif isinstance(node, list):
            for value in node:
                visit(value)
    visit(schema)
    return schema


class ToolRegistry:
    def __init__(self, poses, metadata, context, mode):
        self.engine = SwingMeasurementService(poses, metadata, context.camera_angle)
        self.metadata = metadata
        self.mode = mode
        self.measurements = {}
        self.results = {}
        self.library = json.loads((Path(__file__).parents[1]/'knowledge'/'coaching-v1.json').read_text())

    @property
    def names(self):
        base = ['get_video_metadata', 'get_frame_metadata']
        if self.mode not in ('A', 'N'):
            base += ['get_pose_at_time', 'get_pose_series', 'get_joint_angle', 'get_landmark_displacement',
                     'get_measurement_series', 'get_pose_quality', 'get_tempo']
        if self.mode == 'C':
            base += ['lookup_swing_tendency', 'lookup_drills']
        return base

    def schemas(self):
        return [{'type': 'function', 'name': n, 'description': DEFINITIONS[n][1], 'strict': True,
                 'parameters': strict_schema(DEFINITIONS[n][0].model_json_schema())} for n in self.names]

    def execute(self, name, arguments):
        result_id = 'tool-'+uuid4().hex
        try:
            if name not in self.names:
                raise ValueError('Unknown or disabled tool')
            if len(arguments) > 8000:
                raise ValueError('Arguments too large')
            args = DEFINITIONS[name][0].model_validate_json(arguments)
            data = args.model_dump()
            for key in ('timestamp', 'start', 'end', 'address_timestamp', 'address', 'top', 'impact'):
                if data.get(key) is not None and data[key] > self.metadata.duration:
                    raise ValueError('Timestamp outside clip')
            if 'start' in data and data['end'] < data['start']:
                raise ValueError('End precedes start')
            output = self._run(name, data, result_id)
            result = {'result_id': result_id, 'status': 'ok', 'data': output}
            if len(json.dumps(result)) > 64000:
                raise ValueError('Result too large; request a shorter interval or fewer landmarks')
        except (ValueError, KeyError, TypeError) as error:
            result = {'result_id': result_id, 'status': 'unavailable', 'reason': str(error)[:400]}
        self.results[result_id] = result
        return result

    def record(self, measurement):
        self.measurements[measurement.id] = measurement
        return measurement.model_dump()

    def times(self, args):
        count = int((args['end']-args['start'])/args['sampling_interval'])+1
        if count > 120:
            raise ValueError('At most 120 samples per call; increase sampling_interval')
        return [args['start']+i*args['sampling_interval'] for i in range(count)]

    def _run(self, name, a, result_id):
        if name == 'get_video_metadata':
            return self.metadata.model_dump(exclude={'frame_timestamps'})
        if name == 'get_frame_metadata':
            if not self.metadata.frame_timestamps:
                raise ValueError('Decoded frame timing unavailable')
            i, t = min(enumerate(self.metadata.frame_timestamps), key=lambda p: abs(p[1]-a['timestamp']))
            return {'frame_id': f'frame-{i}', 'timestamp': t, 'delta_seconds': t-a['timestamp'],
                    'width': self.metadata.width, 'height': self.metadata.height}
        if name == 'get_pose_at_time':
            p = self.engine.nearest(a['timestamp'])
            if p is None:
                raise ValueError('No reliable pose within 75 ms; no interpolation performed')
            return {**p.model_dump(), 'delta_seconds': p.timestamp-a['timestamp']}
        if name == 'get_pose_series':
            output, seen = [], set()
            for t in self.times(a):
                p = self.engine.nearest(t)
                if p and p.timestamp not in seen:
                    seen.add(p.timestamp)
                    output.append({'timestamp': p.timestamp, 'frame_id': p.frame_id,
                                   'landmarks': [x.model_dump() for n, x in self.engine.landmarks(p).items() if n in a['landmarks']]})
            return {'samples': output, 'interpolated': False, 'max_nearest_gap': MAX_GAP}
        if name == 'get_pose_quality':
            return self.engine.quality(a['start'], a['end'])
        if name == 'get_joint_angle':
            return self.record(self.engine.measure(a['joint'], a['timestamp'], result_id))
        if name == 'get_measurement_series':
            return [self.record(self.engine.measure(a['metric'], t, result_id, a['address_timestamp'])) for t in self.times(a)]
        if name == 'get_landmark_displacement':
            return self.record(self.engine.displacement(a['landmark'], a['start'], a['end'], a['axis'], a['address_timestamp'], result_id))
        if name == 'get_tempo':
            if not a['address'] < a['top'] < a['impact']:
                raise ValueError('Require address < top < impact')
            known = self.metadata.timing_basis == 'capture_verified'
            values = [a['top']-a['address'], a['impact']-a['top'], (a['top']-a['address'])/(a['impact']-a['top'])]
            return [self.record(Measurement(id='m-'+uuid4().hex[:12], metric_type=metric, name=metric.replace('_', ' '),
                                           value=value if known else None, unit=unit, timestamp=None,
                                           interval=Interval(start=a['address'], end=a['impact']),
                                           calculation_method='Differences between model-identified positions; only valid with verified capture timing.',
                                           camera_requirements=[], confidence=0.5 if known else 0, landmark_ids=[],
                                           limitations=['Position uncertainty propagates to tempo.'] if known else ['Capture/playback timing relationship unknown; no physical tempo reported.'],
                                           source_tool_result_id=result_id))
                    for metric, value, unit in zip(['backswing_duration', 'downswing_duration', 'tempo_ratio'], values, ['seconds', 'seconds', 'ratio'])]
        if name == 'lookup_swing_tendency':
            query = a['query'].lower().replace('_', ' ')
            return [t for t in self.library['tendencies'] if query in (t['id']+' '+t['name']+' '+t['definition']).lower().replace('_', ' ')][:5]
        if name == 'lookup_drills':
            return [d for d in self.library['drills'] if set(d['applicable_tendencies']) & set(a['tendency_ids'])][:5]
        raise ValueError('Unsupported tool')
