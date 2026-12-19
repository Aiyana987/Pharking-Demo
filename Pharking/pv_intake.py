"""Prepare evidence and intake questions, never an ICSR. Offline. No writes to the workbench."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
from paired_eval import unique_keys

FIELDS={'drug':'G.k.2.2','indication':'G.k.7.r.1','effect':'E.i.1.1a'}
STATUSES={'negated':'negative_evidence','reported':'review_mention','speculated':'review_uncertain','both':'review_conflict'}
def anchors(text,value):
    if not isinstance(value,str) or not value.strip():raise ValueError('Empty mention')
    hits=[]
    pos=text.find(value)
    while pos>=0:
        hits.append([pos,pos+len(value)])
        pos=text.find(value,pos+1)
    if not hits:raise ValueError('Quote not found')
    return dict(verbatim=value,source_ranges=hits,choose_occurrence=len(hits)>1)

def intake(text,answer,*,source_id,location,language=None,citation=None,model_id=None,target='*'):
    if not all(isinstance(v,str) and v.strip() for v in (text,source_id,location,target)):
        raise ValueError('Source reference required')
    if language is not None and not isinstance(language,str):raise ValueError('Invalid language hint')
    # Internal language hints are not E2B code values.
    lang=(language or '').strip().lower().replace('_','-').split('-')[0]
    unknown=lang in ('','und','mul','zxx','unknown') or not (lang.isascii() and lang.isalpha() and len(lang) in (2,3))
    if type(answer)!=dict or set(answer)!={'events'} or type(answer['events'])!=list:
        raise ValueError('Invalid extraction format')
    review=dict(format='pharking.intake-review.v1',purpose='human_review_only',submission_allowed=False,
        source=dict(id=source_id,location=location,language_hint=language,citation_unverified=citation,target=target,
                    input_sha256=sha256(text.encode('utf8')).hexdigest(),text=text,model=model_id,
                    offsets='zero-based Unicode code points, end exclusive'),
        checks={'identifiable_patient':'not_assessed','identifiable_reporter':'not_assessed',
                'suspect_or_interacting_product':'not_assessed','event_or_other_observation':'not_assessed'},
        workflow=['verify_source_and_patient_boundaries','check_possible_duplicates_and_followups',
                  'confirm_product_role_and_event_links','review_narrative_seriousness_and_outcome',
                  'verify_language_translation_and_coding','apply_receiver_and_region_specific_rules'],
        evidence=[],issues=[])
    for i,e in enumerate(answer['events'],1):
        if type(e)!=dict or set(e)!=set(FIELDS)|{'status'} or not isinstance(e['status'],str) or e['status'] not in STATUSES:
            raise ValueError('Unexpected event fields or status')
        mentions={}
        for field in FIELDS:
            if type(e[field])!=list:raise ValueError('Expected original term arrays')
            mentions[field]=[anchors(text,t) for t in e[field]]
        if not any(mentions.values()):raise ValueError('Empty event')
        if target!='*' and target not in e['drug']:raise ValueError('target')
        status=e['status']
        lane=STATUSES[status]
        flags=[]
        if not mentions['drug']:flags.append('product_missing')
        if not mentions['effect']:flags.append('no_effect_span')
        if len(e['drug'])>1 or len(e['effect'])>1:flags.append('confirm_grouping_no_auto_pairing')
        if any(m['choose_occurrence'] for vals in mentions.values() for m in vals):flags.append('resolve_repeated_text')
        if status in ('negated','both'):flags.append('never_promote_to_affirmed_event')
        elif mentions['effect']:flags.append('verify_event_type_including_possible_therapeutic_outcomes')
        if not mentions['effect'] and status=='reported':lane='review_treatment_only'
        # Keep all raw evidence, including the negative context. No product x event expansion.
        hints={k:v for k,v in FIELDS.items() if mentions[k] and status not in ('negated','both')}
        if 'effect' in hints:
            if unknown:hints['effect']='E.i.1 (language review required)'
            elif lang in ('en','eng'):hints['effect']='E.i.1.2'
            else:
                hints['verify_event_language']='E.i.1.1b'
                hints['verify_english_translation']='E.i.1.2'
        review['evidence'].append(dict(local_event=i,model_status=status,queue=lane,mentions=mentions,
                                       review_hints_only=hints,flags=flags))
    if not citation:review['issues'].append('missing_bibliographic_reference')
    if unknown:review['issues'].append('unconfirmed_language')
    if not review['evidence']:review['issues'].append('nothing_extracted_does_not_rule_out_case')
    return review

def example():
    text='随访表记录制剂癸后发生头晕，同时否认耳鸣。'
    answer=dict(events=[dict(drug=['制剂癸'],indication=[],effect=[v],status=s) for v,s in
                        [('头晕','reported'),('耳鸣','negated')]])
    return intake(text,answer,source_id='illustration-only',location='示例第 1 句',language='zh',model_id='user_example')
if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('--input',type=Path,help='JSON containing text, answer, source_id, location and optional source metadata')
    a=p.parse_args()
    obj=example() if not a.input else intake(**json.loads(a.input.read_text('utf8'),object_pairs_hook=unique_keys))
    print(json.dumps(obj,ensure_ascii=False,indent=2))
