"""Teaching cases and diagnosis; normative evidence stays separately identified."""
from functools import lru_cache
import json
from pathlib import Path
from knowledge_store import ChunkStore
from retrieval_common import fingerprint
from runtime_paths import SOURCE
from rag_terms import METRICS

FILE=SOURCE/'cases/design-issues-v1.json'

@lru_cache(maxsize=4)
def _load(path,mtime):
    data=json.loads(Path(path).read_text(encoding='utf8'));rows=data['cases']
    if not 15<=len(rows)<=20 or len({r['id'] for r in rows})!=len(rows):raise ValueError('案例数量或编号无效。')
    if data['independent_human_review'] is not False:raise ValueError('案例不能冒充独立标准答案。')
    for r in rows:
        if not all(r.get(k) for k in ('id','title','metric','category','trigger','diagnosis','measures','limits','source_entry_ids')):raise ValueError('案例字段不完整。')
    return data

def load_cases():return _load(str(FILE),FILE.stat().st_mtime_ns)


def case_search_terms(cases):
    """Scope queries to registered engineering topics, including their aliases."""
    aliases={
        'horizontal_radius':('半径','圆曲线','弯道','转弯'),
        'horizontal_curve_length':('平曲线','平面弯道','缓和曲线','回旋线','转角'),
        'max_grade':('纵坡','坡度','高原','冰雪','积雪','冰冻'),
        'min_grade_length':('坡长','坡段','变坡点'),
        'crest_radius':('凸形','竖曲线'),
        'sag_radius':('凹形','竖曲线'),
        'vertical_curve_length':('竖曲线',),
    }
    categories={'UNIT':('单位','毫米','厘米'),'MISSING':('设计速度',)}
    terms=set()
    for case in cases:
        terms.add(case['title'])
        terms.add(METRICS[case['metric']])
        terms.update(aliases.get(case['metric'],()))
        terms.update(categories.get(case['category'],()))
        extra=case.get('aliases',[])
        if not isinstance(extra,list) or any(not isinstance(s,str) or not s.strip() for s in extra):
            raise ValueError('案例检索别名必须是非空文字列表。')
        terms.update(s.strip() for s in extra)
    return sorted(terms)


class IssueChunks(ChunkStore):
    retrieval_scope='CASES'
    def load(self,document_id):
        core=super().load(document_id)
        if core is None:return None
        data=load_cases();parents={p['entry_id']:p for p in core['parents']};case_parents=[];chunks=[];relations=[]
        for case in data['cases']:
            if not set(case['source_entry_ids'])<=parents.keys():raise ValueError('案例引用未登记的条款：'+case['id'])
            text=(case['title']+'\n问题：'+case['trigger']+'\n诊断：'+case['diagnosis']+'\n示例：'+json.dumps(case['example'],ensure_ascii=False)
                +'\n建议：'+'；'.join(case['measures'])+'\n限制：'+case['limits']+'\n资料性质：教学案例，非规范原文。')
            identity='case-'+case['id'];locations=[]
            for ref in case['source_entry_ids']:
                for location in parents[ref]['source_locations']:
                    if location not in locations:locations.append(location)
                relations.append({'source':identity,'target':ref,'type':'CASE_NORMATIVE_REFERENCE','reason':'案例引用依据，案例不在规范原文中'})
            parent={'entry_id':identity,'title':case['title']+'（教学案例）','kind':'TEACHING_CASE','role':'REFERENCE_ONLY',
                'curated_text':text,'source_locations':locations,'review_state':'UNVERIFIED','independent_human_review':False,
                'case_id':case['id'],'authorship':data['authorship'],'change_reason':'课程设计问题案例','raw_source_blocks':[],
                'source_file':'cases/design-issues-v1.json'}
            case_parents.append(parent)
            chunks.append({'chunk_id':'issue-'+fingerprint(case)[:24],'entry_id':identity,'title':parent['title'],'kind':'TEACHING_CASE',
                'metric_ids':[case['metric']],'retrieval_text':text,'source_locations':locations,'review_state':'UNVERIFIED'})
        payload={'document_id':document_id,'document_version':core['document_version'],'chunker_version':'issue-semantic-v1',
            'parents':case_parents+core['parents'],'chunks':chunks,'relations':relations+core['relations'],'exclusions':core['exclusions'],
            'search_terms':case_search_terms(data['cases']),
            'title':data['title'],'review_state':'UNVERIFIED','formal_rules_activated':0,'reference_only':True,
            'notice':'教学案例及建议；原页链接是所引用规范依据的位置，不代表案例写在规范中。',
            'out_of_scope_notice':'案例库只覆盖登记的18类线形及输入质量问题，未找到对应范围。'}
        return payload|{'revision':fingerprint(payload)}

def failure_guidance(report):
    if report.get('rule_snapshot'):
        from course_assessment import assess
        failures={r['id'] for r in assess(report)['results'] if r['result']=='FAIL'}
    else:failures={r['id'] for r in report.get('results',[]) if r.get('outcome') in ('BELOW_MIN','ABOVE_MAX') or r.get('formal_result')=='FAIL'}
    result=[]
    snapshots={(r['rule_id'],r['version']):r for r in report.get('rule_snapshot',[])}
    evidence={p['entry_id']:p for p in report.get('evidence_snapshot',[])}
    for row in report.get('results',[]):
        if row['id'] not in failures:continue
        metric=row['metric'];category='ABOVE_MAX' if metric=='max_grade' else 'BELOW_MIN'
        candidates=[c for c in load_cases()['cases'] if c['metric']==metric and c['category']==category]
        if metric=='max_grade' and row.get('input_value') is not None and row['input_value']<0:candidates=[c for c in load_cases()['cases'] if c['id']=='DI-06']
        case=candidates[0] if candidates else None
        calc=row.get('reference_comparison') or row.get('calculation') or row.get('candidate_rule') or {}
        src=row.get('design_source') or next((m.get('source',{}) for m in report['input'].get('measurements',[]) if m['id']==row['id']),{})
        where=' / '.join(str(x) for x in [src.get('file_name'),row['id'],('行 '+str(src['row'])) if src.get('row') else None,*src.get('entity_path',[])] if x)
        rule=row.get('source') or {};binding=row.get('rule_binding') or {}
        clause_ids=list(binding.get('source_entry_ids',case['source_entry_ids'] if case else []))
        record=snapshots.get((binding.get('rule_id'),binding.get('version')),{})
        body=record.get('body',{})
        references=[]
        # Resolve every location from this report's frozen evidence, never the live library.
        for identity in clause_ids:
            parent=evidence.get(identity,{})
            locations=[s for s in body.get('source_locations',[]) if s['entry_id']==identity]
            if not locations:locations=parent.get('source_locations',[])
            if not locations and identity=='table-'+str(rule.get('table','')) and rule.get('pdf_page'):
                locations=[rule]
            label=parent.get('title') or identity.replace('table-','表 ').replace('clause-','条文 ').replace('note-','表注 ')
            seen=set()
            for location in locations:
                key=(location.get('pdf_page'),str(location.get('printed_page','')))
                if not key[0] or key in seen:continue
                seen.add(key)
                references.append({'entry_id':identity,'label':label,'document_id':body.get('document_id') or rule.get('document_id'),
                    'pdf_page':key[0],'printed_page':key[1]})
            if not seen:references.append({'entry_id':identity,'label':label,'document_id':None,'pdf_page':None,'printed_page':None})
        result.append({'id':row['id'],'title':row.get('title',metric),'location':where,'source':rule,
            'clause_ids':clause_ids,'source_references':references,
            'case_id':case['id'] if case else None,'current':row.get('input_value'),'input_unit':row.get('input_unit'),
            'normalized_value':calc.get('value',row.get('normalized_value')),'threshold':calc.get('threshold'),
            'comparator':calc.get('comparator'),'rule_unit':calc.get('unit'),
            'diagnosis':case['diagnosis'] if case else '给定条件下未达到所采用规则值。',
            'measures':case['measures'] if case else ['核对输入及单位、条件，调整设计后复算。'],
            'limits':case['limits'] if case else '建议不自动修改原设计。'})
    return result
