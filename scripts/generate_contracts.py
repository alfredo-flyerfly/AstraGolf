"""Run from repo root with backend/.venv/bin/python. No network or API use."""
import json
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'backend'))
from app.models.contracts import Report, NativeReport
from app.tools.registry import strict_schema
root = Path(__file__).resolve().parents[1]
positions = []
labels = ['Address','Takeaway','Lead arm parallel, backswing','Top','Lead arm parallel, downswing','Delivery','Impact','Post-impact','Follow-through','Finish']
for i,(label,t) in enumerate(zip(labels,[0.1,0.4,0.7,1.1,1.3,1.4,1.5,1.65,2.1,2.7]),1):
    positions.append(dict(id=f'P{i}',timestamp=t,uncertainty=None,confidence=0,description=f'SIMULATED navigation marker: {label}.',observations=['Illustrative marker only; this position was not detected in your video.'],evidence_ids=['demo-e1'] if i==10 else [],visible=True))
fixture = dict(schema_version='1.0',analysis_id='00000000-0000-0000-0000-000000000001',summary='SIMULATED REPORT — your uploaded swing has not been assessed. This fixture demonstrates evidence navigation, coaching cards and drills.',camera_angle='unknown',handedness='unknown',club_type='unknown',video_quality=dict(rating='limited',limitations=['Mock fixture; recording quality was not assessed.'],complete_swing=None),positions=positions,strengths=['demo-strength'],primary_improvement='demo-focus',secondary_improvements=[],findings=[
    dict(id='demo-strength',title='Example strength: a controlled finish',category='follow_through',finding_type='strength',description='A live report would describe the observed finish here and link supporting video evidence. This is a simulated example.',confidence=0,priority=2,position_ids=['P10'],evidence_ids=['demo-e1'],potential_causes=[],alternative_explanations=['No assessment has been made.'],performance_effects=['A repeatable finish can help evaluate balance.'],recommended_correction='',drill_ids=[]),
    dict(id='demo-focus',title='Example focus: finish control',category='follow_through',finding_type='improvement',description='This example shows how a priority improvement connects to a specific practice task. It is not a finding about your swing.',confidence=0,priority=1,position_ids=['P10'],evidence_ids=['demo-e1'],potential_causes=['A live assessment would distinguish plausible contributors from observations.'],alternative_explanations=['Finish style may be intentional.'],performance_effects=['A stable finish may support repeatable practice.'],recommended_correction='Example only: make comfortable half swings and review finish stability.',drill_ids=['demo-drill'])],measurements=[],evidence=[dict(id='demo-e1',source_type='native_video',timestamp=2.7,interval=None,position_id='P10',observation='SIMULATED evidence marker, not a visual observation of this recording.',measurement_ids=[],relevant_landmarks=[],confidence=0,annotations=[])],drills=[dict(id='demo-drill',title='Example: hold a comfortable finish',purpose='Demonstrate a drill with observable success criteria.',instructions=['Use a clear, level practice area.','Make a comfortable half swing.','Allow a natural finish and pause before resetting.'],repetitions='Two sets of five gentle rehearsals.',equipment=['Golf club'],success_criteria=['Finish remains comfortable and stable without an unintended step.'],finding_ids=['demo-focus'])],practice_focus='Explore the report interface. Switch off Mock Analysis only when you want to send your video for live analysis.',follow_up_questions=['Which part of your swing would you like a live analysis to investigate?'],analysis_limitations=['SIMULATED: no golf coaching conclusions were drawn from this video.','Mock timestamps are scaled navigation examples. Local skeleton overlays, when present, are real Vision detections.'])
report=Report.model_validate(fixture)
def unseen(note='SIMULATED: not observed.'):
    return dict(assessment=note,confidence=0,timestamp=None,interval=None)
native=dict(fixture,schema_version='1.1',native=dict(
    coach_notes='SIMULATED COACH NOTES. A live native report puts the coach\'s free-form narrative here: what stands out in the swing, how the pieces connect, and what to work on first.',
    key_moments=[dict(label='Impact (example)',timestamp=1.5,interval=None,inspection='SIMULATED: a live report says how closely this moment was inspected.',observation='SIMULATED key moment; tap to jump to this time.',confidence=0)],
    position_details=[dict(position_id='P10',body='SIMULATED body note for this position.',club='SIMULATED club note for this position.',notes=['Illustrative only.'])],
    club=dict(**{k:unseen() for k in ('shaft_plane','clubface','club_path','low_point','strike')},notes=['SIMULATED: club observations appear here.']),
    body=dict(**{k:unseen() for k in ('posture','pivot','sequencing','weight_shift','head','arms','wrists','balance')},notes=['SIMULATED: body observations appear here.']),
    ball_flight=unseen(None),impact_sound=unseen(None),
    tempo=dict(takeaway_start=None,top=None,impact=None,backswing_frames=None,downswing_frames=None,frame_basis='SIMULATED: no frames were counted.',backswing_to_downswing_ratio=None,assessment=None,confidence=0),
    capture=dict(view='SIMULATED: camera view not assessed.',framing='Not assessed.',lighting_and_blur='Not assessed.',temporal_detail='Not assessed.',audio='Not assessed.',occlusions=[],filming_tips=['A live report gives filming tips here.']),
    not_visible=['SIMULATED: nothing in this video was assessed.']))
native_report=NativeReport.model_validate(native)
for name,model in [('mock-report.json',report),('mock-report-native.json',native_report)]:
    for target in [root/'shared/fixtures',root/'AstraGolf/Resources',root/'backend/app/knowledge']:
        (target/name).write_text(model.model_dump_json(indent=2)+'\n')
(root/'shared/schemas/report-1.0.json').write_text(json.dumps(strict_schema(Report.model_json_schema()),indent=2)+'\n')
(root/'shared/schemas/report-1.1.json').write_text(json.dumps(strict_schema(NativeReport.model_json_schema()),indent=2)+'\n')
print('Wrote shared schemas 1.0 and 1.1 and synchronized mock fixtures (standard and native).')
