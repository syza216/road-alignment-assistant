"""Local human review records. Drafts and simulations never grant approval."""
from copy import deepcopy
from datetime import datetime,timedelta,timezone
from pathlib import Path
from threading import RLock
from uuid import uuid4
import json

from evidence_search import fingerprint
from rule_engine import content_digest,evaluate_curve,validate_rule

LOCK=RLock()
EMPTY='0'*64
TARGETS=('rule','drawing','conditions')
SHANGHAI=timezone(timedelta(hours=8))


class ReviewError(ValueError):pass
class ReviewConflict(ReviewError):pass


def bindings_for(case,card):
    return {'case_sha256':case['source']['sha256'],'rule_content_sha256':content_digest(card),
            'standard_sha256':card['source']['sha256'],'route_layer':case['route_layer']}


class ReviewStore:
    def __init__(self,folder):
        from runtime_paths import SOURCE
        self.folder=Path(folder).resolve()
        if self.folder==SOURCE or self.folder.is_relative_to(SOURCE):
            raise ReviewError('复核数据必须保存在源码之外。')
    def history(self):
        with LOCK:return self._history()
    def _history(self):
        events=[];previous=EMPTY
        for index,path in enumerate(sorted((self.folder/'events').glob('*.json')),1):
            try:
                event=json.loads(path.read_text(encoding='utf-8'))
                if (not isinstance(event,dict) or event.get('target') not in TARGETS
                        or event.get('action') not in ('CONFIRM','MARK_RECHECK')
                        or not all(isinstance(event.get(k),dict) for k in ('bindings','checklist','details'))):
                    raise ValueError()
                content={k:v for k,v in event.items() if k!='event_sha256'}
                if (event['sequence']!=index or event['previous_sha256']!=previous
                        or event['event_sha256']!=fingerprint(content)):
                    raise ValueError()
            except (OSError,ValueError,KeyError,TypeError):
                raise ReviewError('复核记录不完整或摘要不匹配，需保留复核状态并人工检查记录。') from None
            previous=event['event_sha256'];events.append(event)
        return events
    def save_draft(self,draft):
        self.folder.mkdir(parents=True,exist_ok=True)
        record={'state':'DRAFT','saved_at':datetime.now(SHANGHAI).isoformat(timespec='seconds'),
                'approval_effect':False,'fields':draft}
        with LOCK:(self.folder/'draft.json').write_text(json.dumps(record,ensure_ascii=False,indent=2),encoding='utf-8')
        return record
    def draft(self):
        try:return json.loads((self.folder/'draft.json').read_text(encoding='utf-8'))
        except (OSError,ValueError):return {'state':'DRAFT','approval_effect':False,'fields':{}}
    def append(self,payload,case,card):
        if payload['human_attestation'] is not True:
            raise ReviewError('需要由实际复核人勾选本人核对声明；未知内容请保存为草稿。')
        reviewer=payload['reviewer'].strip()
        if not reviewer:raise ReviewError('请填写实际复核人；程序不会代签。')
        expected=bindings_for(case,card)
        if payload['expected_bindings']!=expected:
            raise ReviewConflict('图纸或规则已变化，请刷新依据后重新复核。')
        target=payload['target'];action=payload['action']
        if target not in TARGETS or action not in ('CONFIRM','MARK_RECHECK'):
            raise ReviewError('不支持的复核操作。')
        checks=payload.get('checklist',{})
        details={'note':payload.get('note','').strip()}
        if action=='MARK_RECHECK':
            if len(details['note'])<3:raise ReviewError('请写明需要重新复核的原因。')
        elif target=='rule':
            if not all(checks.get(k) is True for k in ('values','units','applicability','pages')):
                raise ReviewError('请逐项核对数值、单位、适用条件和两种页码；不确定时保存草稿。')
            validate_rule(card)
            details.update(rule_id=card['rule_id'],source=card['source'])
        elif target=='drawing':
            if not all(checks.get(k) is True for k in ('meters','centerline')):
                raise ReviewError('米制与中心线用途需要分别确认。')
            details.update(unit='m',route_layer=case['route_layer'])
        else:
            speed=payload.get('actual_speed_kmh')
            basis=payload.get('condition_basis','UNKNOWN')
            if speed is not None and (isinstance(speed,bool) or str(speed) not in card['thresholds_m_by_speed_kmh']):
                raise ReviewError('实际速度不在本规则支持范围内。')
            if basis not in ('UNKNOWN','GENERAL_NORMAL','RESTRICTED'):
                raise ReviewError('一般值适用条件无效。')
            source=payload.get('source_reference','').strip()
            if speed is None and basis=='UNKNOWN':
                raise ReviewError('尚无可确认的真实条件；请先保存为草稿。')
            if payload.get('source_kind') not in ('TASK_SHEET','DESIGN_NOTES','TEACHER_CONFIRMATION','OTHER_DOCUMENT') or len(source)<6:
                raise ReviewError('请填写真实资料来源及页码或确认时间。')
            if any(word in source for word in ('假设','演示','不清楚','未知','待补')):
                raise ReviewError('假设或未知来源不能作为真实设计条件；可保存为草稿。')
            if checks.get('source_checked') is not True or (speed is not None and checks.get('actual_not_assumed') is not True):
                raise ReviewError('请核对真实来源，并确认填入的速度来自资料。')
            if basis!='UNKNOWN' and checks.get('basis_checked') is not True:
                raise ReviewError('请确认已核对一般值采用条件。')
            details.update(actual_speed_kmh=speed,condition_basis=basis,
                           source_kind=payload['source_kind'],source_reference=source)
        with LOCK:
            history=self.history();revision=history[-1]['event_sha256'] if history else EMPTY
            if payload['expected_revision']!=revision:
                raise ReviewConflict('已有新的复核记录，请刷新后再提交，避免覆盖他人的记录。')
            event={'event_id':uuid4().hex,'sequence':len(history)+1,'previous_sha256':revision,
                   'created_at':datetime.now(SHANGHAI).isoformat(timespec='seconds'),
                   'target':target,'action':action,'reviewer':reviewer,'human_attestation':True,
                   'bindings':expected,'checklist':checks,'details':details,
                   'identity_notice':'复核人由使用者填写，未进行身份认证。'}
            event['event_sha256']=fingerprint(event)
            folder=self.folder/'events';folder.mkdir(parents=True,exist_ok=True)
            with (folder/(f"{event['sequence']:06d}-"+event['event_id']+'.json')).open('x',encoding='utf-8') as stream:
                json.dump(event,stream,ensure_ascii=False,indent=2,allow_nan=False)
            return event


def review_state(store,case,card,source_integrity=True):
    expected=bindings_for(case,card);error=None
    try:history=store.history()
    except ReviewError as problem:history=[];error=str(problem)
    active={target:None for target in TARGETS};latest={}
    for event in history:
        target=event['target'];latest[target]=event
        active[target]=event if event['action']=='CONFIRM' else None
    statuses={}
    relevant={'rule':('rule_content_sha256','standard_sha256'),
              'drawing':('case_sha256','route_layer'),
              'conditions':tuple(expected)}
    for target in TARGETS:
        event=active[target]
        valid=bool(event and all(event['bindings'].get(k)==expected[k] for k in relevant[target]))
        statuses[target]={'state':'CONFIRMED' if valid else 'STALE' if event else 'RECHECK' if target in latest else 'UNCONFIRMED',
                          'valid':valid,'event':event if valid else None}
    condition=statuses['conditions']['event']
    details=condition['details'] if condition else {}
    speed=details.get('actual_speed_kmh');normal=details.get('condition_basis')=='GENERAL_NORMAL'
    blockers=[]
    if error:blockers.append(error)
    if not source_integrity:blockers.append('无法核对规范原件，或原件摘要已变化。')
    if not statuses['rule']['valid']:blockers.append('规范一般值规则尚无当前有效的人工复核。')
    if not statuses['drawing']['valid']:blockers.append('米制和中心线用途尚无当前有效的人工确认。')
    if speed is None:blockers.append('缺少来自真实资料的设计速度及出处。')
    if not normal:blockers.append('未确认适用正常情况的一般值；本版未实施极限值审查。')
    if not case.get('chain_connected') or case['units']['assessment']!='CONSISTENT_WITH_METERS':
        blockers.append('路线几何或米制推断不满足当前自动核对条件。')
    if not case['curves']:blockers.append('没有可用于核对的圆曲线。')
    return {'revision':history[-1]['event_sha256'] if history else EMPTY,
            'bindings':expected,'targets':statuses,'actual_design_speed_kmh':speed,
            'normal_conditions_confirmed':normal,'source_integrity':source_integrity,
            'ready':not blockers,'pending_items':blockers,'history':history,'store_error':error,
            'draft':store.draft()}


def formal_check(case,card,state):
    reviewed=deepcopy(card)
    rule=state['targets']['rule']['event']
    if rule:
        reviewed['state']='VERIFIED'
        reviewed['human_review']={'reviewer':rule['reviewer'],'reviewed_at':rule['created_at'],
            'confirmed_source_sha256':rule['bindings']['standard_sha256'],
            'confirmed_content_sha256':rule['bindings']['rule_content_sha256'],
            'event_id':rule['event_id'],
            'note':'原候选卡的准备说明保持历史原文；当前人工复核以本记录为准。'}
    results=[evaluate_curve(c,reviewed,state['actual_design_speed_kmh'],mode='confirmed',
             unit_confirmed=state['targets']['drawing']['valid'],role_confirmed=state['targets']['drawing']['valid'],
             normal_conditions_confirmed=state['normal_conditions_confirmed']) for c in case['curves']]
    if state['pending_items']:
        for result in results:
            result['result']='NEEDS_REVIEW'
            result['review_reasons']=list(dict.fromkeys(result['review_reasons']+state['pending_items']))
            if result['conditional_calculation']:result['conditional_calculation']['is_formal_conclusion']=False
    verdict=('NEEDS_REVIEW' if state['pending_items'] or not results or any(r['result']=='NEEDS_REVIEW' for r in results)
             else 'FAIL' if any(r['result']=='FAIL' for r in results) else 'PASS')
    return {'report_type':'ACTUAL_CONDITION_SINGLE_PARAMETER_CHECK','result':verdict,'results':results,
            'actual_design_speed_kmh':state['actual_design_speed_kmh'],
            'assumed_speed_used':False,'review_revision':state['revision'],
            'rule_snapshot':reviewed,'pending_items':state['pending_items'],
            'scope':'仅核对圆曲线半径的一般值；PASS/FAIL不代表整条道路全部指标的合规结论。'}
