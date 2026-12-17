import re
from app.models.contracts import Report


class ReportValidationError(ValueError):
    def __init__(self, issues):
        self.issues = issues
        super().__init__('; '.join(issues[:6]))


def validate_report(report: Report, analysis_id, duration, registry, diagnostics, simulated=False):
    issues = []
    def require(condition, message):
        if not condition:
            issues.append(message)
    require(report.analysis_id == analysis_id, 'Analysis ID mismatch')
    collections = [report.positions, report.findings, report.measurements, report.evidence, report.drills]
    for items in collections:
        require(len({x.id for x in items}) == len(items), 'Duplicate identifiers')
    positions, findings, measurements, evidence, drills = [{x.id: x for x in items} for items in collections]
    def references(ids, known, kind):
        for value in ids:
            require(value in known, f'Unknown {kind} reference: {value}')
    def timing(item):
        if item.timestamp is not None:
            require(0 <= item.timestamp <= duration, 'Timestamp outside clip')
        interval = getattr(item, 'interval', None) or getattr(item, 'uncertainty', None)
        if interval:
            require(0 <= interval.start <= interval.end <= duration, 'Interval outside clip')
            if item.timestamp is not None:
                require(interval.start <= item.timestamp <= interval.end, 'Timestamp outside uncertainty interval')
    last_time, last_number = -1, 0
    for p in report.positions:
        timing(p)
        number = int(p.id[1:])
        require(number > last_number, 'Positions not in P1–P10 order')
        last_number = number
        require(p.visible == (p.timestamp is not None), 'Position visibility/timestamp mismatch')
        if p.timestamp is not None:
            require(p.timestamp >= last_time, 'Position timestamps not chronological')
            last_time = p.timestamp
        references(p.evidence_ids, evidence, 'evidence')
    references(report.strengths, findings, 'finding')
    references(report.secondary_improvements, findings, 'finding')
    references([report.primary_improvement] if report.primary_improvement else [], findings, 'finding')
    for key in report.strengths:
        require(key not in findings or findings[key].finding_type == 'strength', 'Strength ID is not a strength')
    for key in report.secondary_improvements + ([report.primary_improvement] if report.primary_improvement else []):
        require(key not in findings or findings[key].finding_type == 'improvement', 'Improvement ID is not an improvement')
    for m in report.measurements:
        timing(m)
        actual = registry.measurements.get(m.id)
        require(actual is not None and actual.model_dump() == m.model_dump(), 'Unsupported numerical claim or altered measurement: '+m.id)
        require(registry.results.get(m.source_tool_result_id, {}).get('status') == 'ok', 'Nonexistent or unsuccessful tool result')
    for e in report.evidence:
        timing(e)
        require(e.timestamp is not None or e.interval is not None, 'Evidence needs a timestamp or interval')
        references(e.measurement_ids, measurements, 'measurement')
        references([e.position_id] if e.position_id else [], positions, 'position')
        if e.source_type == 'deterministic_measurement':
            require(bool(e.measurement_ids), 'Deterministic evidence has no measurements')
            for mid in e.measurement_ids:
                if mid in measurements:
                    m = measurements[mid]
                    start = e.interval.start if e.interval else e.timestamp
                    end = e.interval.end if e.interval else e.timestamp
                    if m.timestamp is not None and start is not None:
                        require(start-0.075 <= m.timestamp <= end+0.075, 'Measurement evidence timestamp mismatch')
        if e.source_type == 'pose_tracking' or any(a.landmarks for a in e.annotations):
            time = e.timestamp if e.timestamp is not None else e.interval.start
            frame = registry.engine.nearest(time)
            landmarks = registry.engine.landmarks(frame)
            require(frame is not None, 'Pose evidence has no reliable sample')
            references(e.relevant_landmarks, landmarks, 'landmark')
            for annotation in e.annotations:
                references(annotation.landmarks, landmarks, 'landmark')
        for annotation in e.annotations:
            count = len(annotation.points) or len(annotation.landmarks)
            minimum = {'line': 2, 'reference_line': 2, 'angle': 3, 'point': 1, 'landmark': 1, 'text': 1}[annotation.kind]
            require(count >= minimum, 'Insufficient annotation geometry')
    for f in report.findings:
        require(bool(f.evidence_ids), 'Finding lacks supporting evidence')
        references(f.evidence_ids, evidence, 'evidence')
        references(f.position_ids, positions, 'position')
        references(f.drill_ids, drills, 'drill')
    for d in report.drills:
        references(d.finding_ids, findings, 'finding')
    # Reject explicit numerical biomechanics in prose unless the same value exists in linked evidence.
    # Clip times ("at 1.00 seconds") are references, not claims: allow seconds that match a report timestamp.
    numerical = re.compile(r'(-?\d+(?:\.\d+)?)\s*(°|degrees?\b|cm\b|inches\b|mph\b|m/s\b|%|torso lengths?\b|s\b|secs?\b|seconds?\b|:1\b)', re.I)
    times = []
    for x in [*report.positions, *report.evidence, *report.measurements]:
        span = getattr(x, 'interval', None) or getattr(x, 'uncertainty', None)
        times += [t for t in (x.timestamp, span.start if span else None, span.end if span else None) if t is not None]
    def check_text(text, ids, label):
        allowed = [measurements[m].value for e in ids if e in evidence for m in evidence[e].measurement_ids if m in measurements]
        for match in numerical.finditer(text):
            number = float(match.group(1))
            if any(v is not None and abs(number-v) < 0.011 for v in allowed):
                continue
            if match.group(2).lower().startswith('s') and any(abs(number-t) <= 0.02 for t in times):
                continue
            snippet = text[max(0, match.start()-50):match.end()+15].strip()
            issues.append(f'Unsupported numerical claim in {label}: "…{snippet}…"')
    for f in report.findings:
        check_text(' '.join([f.title, f.description, f.recommended_correction, *f.potential_causes, *f.alternative_explanations, *f.performance_effects]), f.evidence_ids, f'finding {f.id}')
    for e in report.evidence:
        check_text(e.observation, [e.id], f'evidence {e.id}')
    check_text(report.summary+' '+report.practice_focus, list(evidence), 'summary/practice focus')
    if not simulated:
        require(bool(diagnostics.video_reads), 'No native video read activity was returned')
        if any(read.get('coverage') == 'unknown' for read in diagnostics.video_reads):
            limitation = 'Some hosted video-read outputs did not expose delivered frames; exact visual coverage is unknown.'
            if limitation not in report.analysis_limitations:
                report.analysis_limitations.append(limitation)
    if issues:
        raise ReportValidationError(issues)
    return report
