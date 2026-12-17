"""Image-plane geometry, never calibrated 3D biomechanics."""
import math
from bisect import bisect_left
from uuid import uuid4
from app.models.contracts import Landmark, Measurement, Interval, PoseSeries, VideoMetadata

THRESHOLD = 0.5
MAX_GAP = 0.075
DERIVED = {'shoulder_center': ('left_shoulder', 'right_shoulder'),
           'pelvis_center': ('left_hip', 'right_hip'), 'hand_center': ('left_wrist', 'right_wrist')}


def distance(a, b):
    return math.hypot(b[0] - a[0], b[1] - a[1])


def vector_angle(a, b):
    denom = math.hypot(*a) * math.hypot(*b)
    if denom < 1e-9:
        return None
    return math.degrees(math.acos(max(-1, min(1, (a[0]*b[0]+a[1]*b[1])/denom))))


def joint_angle(a, b, c):
    return vector_angle((a[0]-b[0], a[1]-b[1]), (c[0]-b[0], c[1]-b[1]))


def signed_inclination(a, b):
    if distance(a, b) < 1e-9:
        return None
    return (math.degrees(math.atan2(b[1]-a[1], b[0]-a[0]))+90) % 180-90


def normalized_displacement(a, b, reference, axis='distance'):
    if reference < 1e-6:
        return None
    return {'x': b[0]-a[0], 'y': b[1]-a[1], 'distance': distance(a, b)}[axis]/reference


def interpolate(a, b, time, max_gap=MAX_GAP):
    """Optional helper only; raw tracking is never silently interpolated."""
    if b[0] <= a[0] or b[0]-a[0] > max_gap or not a[0] <= time <= b[0]:
        return None
    weight = (time-a[0])/(b[0]-a[0])
    return tuple(x+(y-x)*weight for x, y in zip(a[1], b[1]))


def movement_direction(a, b):
    return None if distance(a, b) < 1e-9 else math.degrees(math.atan2(b[1]-a[1], b[0]-a[0]))


class SwingMeasurementService:
    def __init__(self, poses: PoseSeries, metadata: VideoMetadata, camera: str):
        self.poses, self.metadata, self.camera = poses, metadata, camera
        self.times = [p.timestamp for p in poses.frames]

    def nearest(self, timestamp):
        if not self.times:
            return None
        index = bisect_left(self.times, timestamp)
        candidates = self.poses.frames[max(0, index-1):index+1]
        frame = min(candidates, key=lambda p: abs(p.timestamp-timestamp))
        if abs(frame.timestamp-timestamp) > MAX_GAP or frame.quality in ('ambiguous', 'missing'):
            return None
        return frame

    def landmarks(self, frame):
        points = {p.id: p for p in frame.landmarks if p.confidence >= THRESHOLD} if frame else {}
        for name, (a, b) in DERIVED.items():
            # Always recompute centers from actual component landmarks.
            points.pop(name, None)
            if a in points and b in points:
                p, q = points[a], points[b]
                points[name] = Landmark(id=name, x=(p.x+q.x)/2, y=(p.y+q.y)/2,
                                        confidence=min(p.confidence, q.confidence))
        return points

    def xy(self, point):
        return point.x * self.metadata.width/self.metadata.height, point.y

    def baseline(self, timestamp):
        points = self.landmarks(self.nearest(timestamp)) if timestamp is not None else {}
        a, b = points.get('shoulder_center'), points.get('pelvis_center')
        return (distance(self.xy(a), self.xy(b)), min(a.confidence, b.confidence)) if a and b else (0, 0)

    def measure(self, metric, timestamp, result_id, address_timestamp=None):
        frame = self.nearest(timestamp)
        points = self.landmarks(frame)
        names, cameras, unit = [], [], 'degrees'
        value, confidence = None, 0.0
        limits = ['Projected 2D image-plane quantity; perspective and occlusion affect interpretation.']
        method = ''
        if metric in ('torso_inclination', 'lateral_torso_tilt'):
            names = ['pelvis_center', 'shoulder_center']
            cameras = ['down_the_line'] if metric == 'torso_inclination' else ['face_on']
            method = 'Signed angle of pelvis-to-shoulder axis from image vertical; aspect corrected.'
            if all(n in points for n in names):
                a, b = (self.xy(points[n]) for n in names)
                if distance(a, b) > 1e-6:
                    value = math.degrees(math.atan2(b[0]-a[0], a[1]-b[1]))
        elif metric in ('shoulder_inclination', 'pelvis_inclination'):
            body = 'shoulder' if metric == 'shoulder_inclination' else 'hip'
            names = [f'left_{body}', f'right_{body}']
            method = 'Signed unoriented line inclination from image horizontal, range [-90,90); aspect corrected.'
            if all(n in points for n in names):
                value = signed_inclination(*(self.xy(points[n]) for n in names))
        elif metric in ('left_elbow', 'right_elbow', 'left_knee', 'right_knee'):
            side, joint = metric.split('_')
            chain = ['shoulder', 'elbow', 'wrist'] if joint == 'elbow' else ['hip', 'knee', 'ankle']
            names = [f'{side}_{n}' for n in chain]
            method = '180 minus image-plane internal joint angle; straight limb has zero projected flexion.'
            if all(n in points for n in names):
                internal = joint_angle(*(self.xy(points[n]) for n in names))
                value = 180-internal if internal is not None else None
        elif metric in ('head_displacement', 'pelvis_displacement', 'hand_displacement', 'hip_depth_displacement', 'relative_hand_height'):
            name = {'head_displacement': 'nose', 'pelvis_displacement': 'pelvis_center',
                    'hand_displacement': 'hand_center', 'hip_depth_displacement': 'pelvis_center',
                    'relative_hand_height': 'hand_center'}[metric]
            names, unit = [name], 'address_torso_lengths'
            base_frame = self.nearest(address_timestamp) if address_timestamp is not None else None
            baseline_points = self.landmarks(base_frame)
            reference, baseline_confidence = self.baseline(address_timestamp)
            method = 'Displacement / torso length at explicitly supplied visible address timestamp; aspect corrected.'
            if metric == 'hip_depth_displacement':
                cameras = ['down_the_line']
                limits.append('Signed screen-x pelvis proxy, not anatomical depth; camera side changes sign.')
            if metric == 'relative_hand_height':
                names = ['hand_center', 'pelvis_center']
                method = 'Pelvis y minus hand y / address torso length; positive means hands above pelvis.'
                if reference > 1e-6 and all(n in points for n in names):
                    value = (points['pelvis_center'].y-points['hand_center'].y)/reference
            elif reference > 1e-6 and name in points and name in baseline_points:
                value = normalized_displacement(self.xy(baseline_points[name]), self.xy(points[name]), reference,
                                                'x' if metric == 'hip_depth_displacement' else 'distance')
            if value is not None:
                confidence = min(baseline_confidence, *(points[n].confidence for n in names))
            else:
                limits.append('A reliable, visible address baseline is required.')
        else:
            raise ValueError('Unsupported metric')
        if cameras and self.camera not in cameras:
            value = None
            limits.append('Camera angle does not support this metric.')
        if value is not None and confidence == 0:
            confidence = min(points[n].confidence for n in names)
        if value is None:
            confidence = 0
            limits.append('Unavailable: missing, low-confidence, degenerate, or temporally distant landmarks.')
        return Measurement(id=f'm-{uuid4().hex[:12]}', metric_type=metric, name=metric.replace('_', ' ').capitalize(),
                           value=value, unit=unit, timestamp=frame.timestamp if frame else timestamp, interval=None,
                           calculation_method=method, camera_requirements=cameras, confidence=confidence,
                           landmark_ids=names, limitations=limits, source_tool_result_id=result_id)

    def displacement(self, landmark, start, end, axis, address_timestamp, result_id):
        first, last = self.nearest(start), self.nearest(end)
        a, b = self.landmarks(first).get(landmark), self.landmarks(last).get(landmark)
        reference, quality = self.baseline(address_timestamp)
        value = normalized_displacement(self.xy(a), self.xy(b), reference, axis) if a and b else None
        return Measurement(id=f'm-{uuid4().hex[:12]}', metric_type='landmark_displacement', name=f'{landmark} {axis} displacement',
                           value=value, unit='address_torso_lengths', timestamp=None,
                           interval=Interval(start=first.timestamp if first else start, end=last.timestamp if last else end),
                           calculation_method='End minus start, normalized to explicit address torso length, aspect corrected.',
                           camera_requirements=[], confidence=min(a.confidence, b.confidence, quality) if value is not None else 0,
                           landmark_ids=[landmark], limitations=['2D projection; screen-axis signs are not anatomical directions.'] +
                           ([] if value is not None else ['Unavailable: reliable landmarks and address baseline required.']),
                           source_tool_result_id=result_id)

    def quality(self, start=0, end=None):
        frames = [p for p in self.poses.frames if start <= p.timestamp <= (end if end is not None else self.metadata.duration)]
        counts = {}
        confidences = []
        for frame in frames:
            for p in self.landmarks(frame).values() if frame.quality not in ('missing', 'ambiguous') else []:
                counts[p.id] = counts.get(p.id, 0)+1
                confidences.append(p.confidence)
        expected = ['nose', 'neck']+[f'{s}_{j}' for s in ('left', 'right') for j in ('shoulder', 'elbow', 'wrist', 'hip', 'knee', 'ankle')]
        return {'sample_count': len(frames), 'coverage': {n: counts.get(n, 0)/max(1, len(frames)) for n in expected},
                'confidence_min': min(confidences, default=0), 'confidence_mean': sum(confidences)/max(1, len(confidences)),
                'missing_landmarks': [n for n in expected if not counts.get(n)],
                'unreliable_timestamps': [f.timestamp for f in frames if f.quality != 'good'][:120],
                'tracking_gaps': [{'start': a.timestamp, 'end': b.timestamp} for a, b in zip(frames, frames[1:]) if b.timestamp-a.timestamp > MAX_GAP][:120],
                'warnings': self.poses.warnings}
