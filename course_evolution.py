"""A bounded, rule-driven strategy agent in the course sandbox, no model calls.

The only learnable action is adding related condition evidence. Normative
thresholds, CAD files and human approvals are outside this agent's authority.
"""
from datetime import datetime
from pathlib import Path
from threading import RLock
from uuid import uuid4
import json
import os

from course_rules import LAB
from course_evaluation import benchmark, retrieval_evaluation, numeric_evaluation
from evidence_search import fingerprint

LOCK = RLock()
BASE = {'id': 'baseline-v1', 'include_related_conditions': False}


def now():
    return datetime.now().astimezone().isoformat(timespec='seconds')


def atomic_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + '.' + uuid4().hex + '.tmp')
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False), encoding='utf-8')
    os.replace(temp, path)


def valid_policy(policy):
    if (set(policy) != {'id', 'include_related_conditions'} or
            not isinstance(policy['id'], str) or not isinstance(policy['include_related_conditions'], bool)):
        raise ValueError('实验策略只允许调整是否关联适用条件证据，不能携带规范阈值或代码。')


class StrategyStore:
    def __init__(self, directory):
        self.directory = Path(directory)

    def initialize(self):
        self.directory.mkdir(parents=True, exist_ok=True)
        if not (self.directory / 'active.json').exists():
            if any(self.directory.iterdir()):
                raise ValueError('已有实验策略记录但活动指针缺失，保留记录并停止自动初始化。')
            atomic_json(self.directory / 'events.json', [])
            atomic_json(self.directory / 'active.json', {'policy': BASE, 'last_event_sha256': '0' * 64})

    def status(self):
        with LOCK:
            self.initialize()
            events = json.loads((self.directory / 'events.json').read_text(encoding='utf-8'))
            previous = '0' * 64
            for event in events:
                body = {k: v for k, v in event.items() if k != 'sha256'}
                valid_policy(event['policy'])
                if event['previous_sha256'] != previous or event['sha256'] != fingerprint(body):
                    raise ValueError('实验策略记录摘要不一致，停止使用当前策略。')
                previous = event['sha256']
            active = json.loads((self.directory / 'active.json').read_text(encoding='utf-8'))
            valid_policy(active['policy'])
            if active['last_event_sha256'] != previous or (events and active['policy'] != events[-1]['policy']):
                raise ValueError('策略指针与历史不一致。')
            if not events and active['policy'] != BASE:
                raise ValueError('没有学习记录却出现非基线策略。')
            return {'policy': active['policy'], 'history': events,
                    'scope': '仅本课程实验集合的检索策略；不修改正式规则、图纸或人工记录。'}

    def record(self, policy, action, reason, report_id):
        valid_policy(policy)
        if action not in ('PROMOTE', 'ROLLBACK'):
            raise ValueError('不支持的策略操作。')
        with LOCK:
            state = self.status(); events = state['history']
            event = {'id': uuid4().hex, 'created_at': now(), 'action': action,
                     'from_policy': state['policy'], 'policy': policy, 'reason': reason,
                     'report_id': report_id, 'previous_sha256': events[-1]['sha256'] if events else '0' * 64}
            event['sha256'] = fingerprint(event)
            atomic_json(self.directory / 'events.json', events + [event])
            atomic_json(self.directory / 'active.json', {'policy': policy, 'last_event_sha256': event['sha256']})
            return self.status()

    def rollback(self, expected_policy_id):
        with LOCK:
            state = self.status()
            if state['policy']['id'] != expected_policy_id:
                raise ValueError('活动策略已变化，请刷新后再回退。')
            promotions = [e for e in state['history'] if e['action'] == 'PROMOTE' and e['policy'] == state['policy']]
            if not promotions:
                raise ValueError('当前基线没有更早的实验策略可回退。')
            event = promotions[-1]
            return self.record(event['from_policy'], 'ROLLBACK', '用户要求恢复该次启用前的实验策略。', event['report_id'])


STORE = StrategyStore(LAB / 'strategies')


def learn_from_development(evaluation, catalog):
    condition_ids = {c['id'] for c in catalog['chunks'] if c['kind'] == 'CONDITIONS'}
    feedback = [{'case_id': d['id'], 'question': d['question'],
                 'error_type': 'MISSING_RELATED_CONDITIONS', 'missing_ids': d['missing_ids']}
                for d in evaluation['details'] if set(d['missing_ids']) & condition_ids]
    if not feedback:
        return dict(BASE), feedback
    # One general action learned from labelled omissions; no question/answer
    # memorization, per-clause threshold edits, or holdout access in this function.
    return {'id': 'related-conditions-v1', 'include_related_conditions': True}, feedback


def run_experiment(catalog, store=STORE):
    with LOCK:
        data = benchmark(catalog)
        current = store.status()
        development_before = retrieval_evaluation(data['development'], catalog, BASE)
        candidate, feedback = learn_from_development(development_before, catalog)
        development_after = retrieval_evaluation(data['development'], catalog, candidate)
        # Candidate is frozen before any holdout labels are evaluated. These
        # results gate activation but are never fed to learn_from_development.
        candidate_sha = fingerprint(candidate)
        holdout_before = retrieval_evaluation(data['holdout'], catalog, BASE)
        holdout_after = retrieval_evaluation(data['holdout'], catalog, candidate)
        regression = retrieval_evaluation(data['regression'], catalog, candidate)
        numeric = numeric_evaluation(catalog)
        passed = (bool(feedback)
                  and development_after['complete_evidence_count'] > development_before['complete_evidence_count']
                  and holdout_after['complete_evidence_count'] == holdout_after['count']
                  and holdout_after['complete_evidence_count'] >= holdout_before['complete_evidence_count']
                  and regression['complete_evidence_count'] == regression['count']
                  and numeric['matched_cases'] == numeric['case_count']
                  and candidate_sha == fingerprint(candidate))
        report_id = uuid4().hex
        trace = [
            {'step': 'OBSERVE', 'detail': '只读取开发集漏引适用条件的反馈。', 'feedback_count': len(feedback)},
            {'step': 'PROPOSE', 'detail': '提出通用关联条件补检策略，不写入问题答案。', 'candidate': candidate},
            {'step': 'DEVELOPMENT_CHECK', 'detail': '在开发集比较改进；随后冻结候选摘要。', 'candidate_sha256': candidate_sha},
            {'step': 'HELDOUT_CHECK', 'detail': '检查未参与学习的条款和不同问题；只验收，不回传学习。'},
            {'step': 'REGRESSION_CHECK', 'detail': '重跑范围拒答及数值检查，确认规则内容未变。'},
            {'step': 'PROMOTE' if passed else 'REJECT', 'detail': '仅在实验沙箱启用通过全部门槛的策略。'}]
        report = {'id': report_id, 'report_type': 'COURSE_CONTROLLED_ADAPTATION', 'created_at': now(),
                  'catalog_sha256': fingerprint(catalog), 'baseline': BASE, 'candidate': candidate,
                  'candidate_sha256': candidate_sha, 'feedback': feedback, 'trace': trace,
                  'development': {'before': development_before, 'after': development_after},
                  'holdout': {'before': holdout_before, 'after': holdout_after},
                  'regression': regression, 'numeric': numeric, 'gates_passed': passed,
                  'benchmark_sha256': fingerprint(data), 'cloud_calls': 0,
                  'learning_method': 'DETERMINISTIC_FEEDBACK_DRIVEN_RETRIEVAL_POLICY',
                  'limitations': [data['baseline_notice'],
                      '候选规则和预期标签同由助手整理，未经独立人工审核；不把一致率当作工程准确率。',
                      '留出条款未参与策略拟合，但属于已知的小型知识集合；重复运行只是固定数据重放。',
                      '仅验证关联条件补检这一项可持久、可回退的策略适应，不是开放式大模型自主进化或重新训练。',
                      '不修改原CAD、规范数值、正式审查或人工确认。']}
        report_dir = LAB / 'experiments'; report_dir.mkdir(exist_ok=True)
        atomic_json(report_dir / (report_id + '.json'), report)
        if passed and current['policy'] != candidate:
            store.record(candidate, 'PROMOTE', '开发、留出、回归及数值门槛通过；仅用于课程沙箱。', report_id)
        policy_state = store.status()
        report['active_policy'] = policy_state['policy']
        report['strategy_history_snapshot'] = policy_state['history']
        atomic_json(report_dir / (report_id + '.json'), report)
        atomic_json(LAB / 'latest-experiment.json', {'id': report_id})
        return report
