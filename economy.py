"""Small-model budget, success cache and usage ledger; no automatic retries."""
from datetime import datetime,timedelta,timezone
from pathlib import Path
from threading import RLock
import json

from runtime_paths import RUNTIME
from evidence_search import fingerprint

SHANGHAI=timezone(timedelta(hours=8))
DAILY_LIMIT=5
OUTPUT_LIMIT=512
INPUT_CHAR_LIMIT=2200
CACHE_REVISION='flash-economy-v1'
USAGE=RUNTIME/'usage'
CACHE=RUNTIME/'cache'/'explanations'
LOCK=RLock()


class BudgetError(ValueError):
    def __init__(self,message,attempted=False,usage=None):
        super().__init__(message);self.attempted=attempted;self.usage=usage


def ledger_path():
    return USAGE/('deepseek-'+datetime.now(SHANGHAI).date().isoformat()+'.json')


def read_ledger():
    path=ledger_path()
    if path.exists():
        value=json.loads(path.read_text(encoding='utf-8'))
        if not isinstance(value.get('requests'),list):raise ValueError('用量记录无效。')
        return value
    return {'date':datetime.now(SHANGHAI).date().isoformat(),'requests':[]}


def save_ledger(value):
    USAGE.mkdir(parents=True,exist_ok=True)
    ledger_path().write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding='utf-8')


def usage_status():
    with LOCK:
        try:ledger=read_ledger()
        except (OSError,ValueError):
            return {'daily_limit':DAILY_LIMIT,'daily_requests_used':None,'daily_remaining':0,
                    'max_output_tokens':OUTPUT_LIMIT,'max_input_characters':INPUT_CHAR_LIMIT,'ledger_available':False}
        return {'daily_limit':DAILY_LIMIT,'daily_requests_used':len(ledger['requests']),
                'daily_remaining':max(0,DAILY_LIMIT-len(ledger['requests'])),
                'max_output_tokens':OUTPUT_LIMIT,'max_input_characters':INPUT_CHAR_LIMIT,
                'known_total_tokens':sum((r.get('usage') or {}).get('total_tokens',0) for r in ledger['requests']),
                'requests_without_token_usage':sum(r.get('usage') is None for r in ledger['requests']),
                'ledger_available':True,'default_mode':'LOCAL_ONLY','automatic_retries':0}


def answer_with_budget(question,context,retrieved,config):
    from explanation import make_payload,call_deepseek,validate_response,ExplanationError,SYSTEM_PROMPT
    payload=make_payload(question,context,retrieved)
    sent_ids={c['evidence_id'] for c in payload['evidence']}
    sent_retrieval={'matches':[c for c in retrieved['matches'] if c['evidence_id'] in sent_ids]}
    result=complete_with_budget(payload,config,SYSTEM_PROMPT,
        lambda raw:validate_response(raw,payload['immutable_calculation'],sent_retrieval),CACHE_REVISION,
        [(c['evidence_id'],c.get('source_sha256')) for c in sent_retrieval['matches']])
    return result|{'sent_evidence_ids':sorted(sent_ids)}


def complete_with_budget(payload,config,system_prompt,validate,revision,binding):
    """All project and legacy requests share one daily budget and lock."""
    from explanation import call_deepseek,ExplanationError
    cache_key=fingerprint({'payload':payload,'model':config['model'],'revision':revision,
                          'prompt':system_prompt,'binding':binding})
    path=CACHE/(cache_key+'.json')
    with LOCK:
        if path.exists():
            try:
                saved=json.loads(path.read_text(encoding='utf-8'))
                checked=validate(saved['raw'])
                return {**checked,'cache_hit':True,'cloud_request_attempted':False,
                        'usage_this_request':{'total_tokens':0}}
            except (OSError,ValueError,KeyError):pass
        input_chars=len(system_prompt)+len(json.dumps(payload,ensure_ascii=False,separators=(',',':')))
        if input_chars>INPUT_CHAR_LIMIT:
            raise BudgetError('问题或上下文过长，已保留本地摘要；请缩短问题后再使用云端说明。')
        try:ledger=read_ledger()
        except (OSError,ValueError):raise BudgetError('用量记录不可用，已停止新云端调用并保留本地摘要。') from None
        if len(ledger['requests'])>=DAILY_LIMIT:
            raise BudgetError('今天已达到5次新请求上限；已有缓存和本地检索继续可用。')
        record={'created_at':datetime.now(SHANGHAI).isoformat(timespec='seconds'),
                'model':config['model'],'input_characters':input_chars,'max_output_tokens':OUTPUT_LIMIT,
                'cache_key':cache_key,'usage':None,'state':'ATTEMPTED'}
        ledger['requests'].append(record);save_ledger(ledger)
        try:
            response=call_deepseek(payload,config,system_prompt)
            record['usage']=response.get('usage');record['state']='RECEIVED';save_ledger(ledger)
            checked=validate(response['content'])
            CACHE.mkdir(parents=True,exist_ok=True)
            path.write_text(json.dumps({'raw':response['content'],'model':config['model'],
                'created_at':record['created_at'],'usage':record['usage']},ensure_ascii=False,indent=2),encoding='utf-8')
            record['state']='VALIDATED';save_ledger(ledger)
            return {**checked,'cache_hit':False,'cloud_request_attempted':True,
                    'usage_this_request':record['usage']}
        except (ExplanationError,OSError,ValueError,KeyError) as error:
            record['state']='FAILED_OR_REJECTED';save_ledger(ledger)
            raise BudgetError(str(error) if isinstance(error,ExplanationError) else '云端说明未完成，保留本地摘要；不会自动重试。',True,record['usage']) from None
