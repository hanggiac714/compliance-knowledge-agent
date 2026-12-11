"""Replays actual development model payloads into a separate synthetic review queue.

Corrections use author labels, not an independent human review. No publication.
"""
import json
from pathlib import Path
import tempfile
from compliance_agent.settings import ROOT
from compliance_agent.document_intake import store_file
from compliance_agent.contracts import PolicyVersion,Clause
from compliance_agent.ingestion import IngestionQueue


def main():
    evaluation=json.loads((ROOT/'reports/career-extraction-quality.json').read_text(encoding='utf-8'))
    if evaluation['processed']!=evaluation['total']:raise RuntimeError('extraction_run_incomplete')
    labels=json.loads((ROOT/'data/eval/career-v1/extraction-labels.json').read_text(encoding='utf-8'))
    reference=json.loads((ROOT/'data/eval/career-v1/reviewed-dataset.json').read_text(encoding='utf-8'))
    scratch=Path(tempfile.mkdtemp(prefix='career-review-',dir=ROOT/'data/runtime'))
    queue=IngestionQueue(scratch/'review.sqlite3',ROOT);rows=[]
    for label in labels:
        row=next(r for r in evaluation['rows'] if r['id']==label['id'])
        if not row['completed']:
            rows.append(dict(id=label['id'],state='model_failed_not_approved',error_type=row['error_type']))
            continue
        source=ROOT/label['source_uri'];version=PolicyVersion(id='VER-REVIEW-'+label['id'],policy_id='POL-REVIEW-'+label['id'],effective_from='2026-01-01',status='active')
        data,_=store_file(ROOT,source.name,source.read_bytes(),version,label['matter'])
        data=data.model_copy(update={'clauses':[c for c in data.clauses if label['matter'] in c.text]})
        job=queue.register(data)[0]
        queue.process(lambda text:row['payload'],limit=1)
        item=queue.get(job)
        if item['state']!='pending_review':
            rows.append(dict(id=label['id'],state=item['state'],error_type=item['error_type']))
            continue
        candidate=Clause.model_validate(item['result']['candidate'])
        wanted=next(c for c in reference['clauses'] if c['id']=='CLAUSE-'+label['id'])
        keys=['approval_roles','approval_steps','required_materials','amount_condition','applicable_departments','applicable_business_roles','exceptions','dependencies']
        corrected=Clause.model_validate(candidate.model_dump(mode='json') | {key:wanted[key] for key in keys})
        changed=corrected!=candidate
        reason='开发者按已知合成原文核对并修正候选字段；非独立人工标注'
        queue.approve(job,corrected,'synthetic-content-reviewer',reason=reason)
        after=queue.get(job);history=queue.history(job)
        rows.append(dict(id=label['id'],state=after['state'],changed=changed,reason_recorded=bool(history['review_changes']) if changed else None,
                         original_retained=after['snapshot']==item['snapshot']))
    approved=[r for r in rows if r['state']=='approved']
    # Replay an actual earlier model mistake: department text was folded into a
    # business-role value. This exercises real correction persistence even when
    # the latest successful payloads happen to need no corrections.
    prior=json.loads((ROOT/'reports/career-extraction-round2.json').read_text(encoding='utf-8'))
    previous=next(r for r in prior['rows'] if r['id']=='CAREER-005')
    label=next(r for r in labels if r['id']=='CAREER-005')
    source=ROOT/label['source_uri']
    data,_=store_file(ROOT,source.name,source.read_bytes(),PolicyVersion(id='VER-CORRECTION-DEMO',policy_id='POL-CORRECTION-DEMO',effective_from='2026-01-01',status='active'),label['matter'])
    correction_job=queue.register(data)[0]
    queue.process(lambda text:previous['payload'],limit=1,job_id=correction_job)
    candidate=Clause.model_validate(queue.get(correction_job)['result']['candidate'])
    corrected=candidate.model_copy(update={'applicable_business_roles':label['expected']['applicable_business_roles']})
    if corrected==candidate:raise RuntimeError('prior_payload_no_longer_demonstrates_correction')
    reason_required=False
    try:queue.approve(correction_job,corrected,'synthetic-reviewer')
    except ValueError as error:reason_required=str(error)=='review_correction_reason_required'
    queue.approve(correction_job,corrected,'synthetic-reviewer',reason='原文部门与岗位分别建模，移除候选岗位中的部门前缀')
    correction_history=queue.history(correction_job)['review_changes']
    checks=dict(all_documents_accounted=len(rows)==20,
                no_failed_model_result_approved=all(r['state']!='approved' for r in rows if r.get('error_type')),
                every_correction_audited=all(r['reason_recorded'] for r in approved if r['changed']),
                source_snapshot_preserved=all(r['original_retained'] for r in approved),
                no_publication_performed=all(queue.get(r['id'])['state']!='published' for r in queue.list_jobs()),
                at_least_one_reviewed=bool(approved))
    checks['actual_prior_model_error_correction_reason_enforced']=reason_required
    checks['actual_prior_model_error_correction_persisted']=len(correction_history)==1 and correction_history[0]['before_json']!=correction_history[0]['after_json']
    report=dict(passed=all(checks.values()),checks=checks,total=len(rows),approved=len(approved),rows=rows,
                review_origin='scripted corrections from developer-authored labels, not independent human assessment',
                extraction_failed_count=sum(not r['completed'] for r in evaluation['rows']))
    (ROOT/'reports/career-review-flow.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(dict(passed=report['passed'],checks=checks,total=len(rows),approved=len(approved))))
    assert report['passed']


if __name__=='__main__':main()
