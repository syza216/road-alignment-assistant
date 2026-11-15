"""Read-only local readiness report. No API secrets, installation or model requests."""
import importlib.metadata as metadata
import json,sys
from runtime_paths import RUNTIME,SOURCE

def inspect():
    packages={}
    for name in ('fastapi','uvicorn','pydantic','numpy','ezdxf','PyMuPDF','psutil'):
        try:packages[name]=metadata.version(name)
        except metadata.PackageNotFoundError:packages[name]=None
    result={'python':sys.version.split()[0],'python_executable':sys.executable,
        'source':str(SOURCE),'runtime':str(RUNTIME),'packages':packages,'cloud_calls':0,'checks':{}}
    checks=result['checks']
    checks['source_runtime_separated']=not RUNTIME.is_relative_to(SOURCE)
    try:
        from rule_store import STORE
        b=STORE.bundle();result['rules']=b['summary'];checks['rule_sources_current']=not b['summary']['stale']
    except Exception as e:checks['rule_sources_current']=False;result['rule_error']=str(e)[:500]
    try:
        from cad_convert import converter_info
        result['cad_converter']=converter_info()
    except Exception as e:result['cad_converter_error']=str(e)[:500]
    try:
        from semantic_index import model_info
        info=model_info();result['embedding']={k:info[k] for k in ('model','digest') if k in info};checks['local_embedding_available']=True
    except Exception as e:checks['local_embedding_available']=False;result['embedding_error']=str(e)[:500]
    try:
        from policy_lab import load_dataset
        d,h=load_dataset();result['acceptance_dataset']={'sha256':h,'questions':len(d['questions']),'numeric_cases':len(d['numeric_cases'])};checks['dataset_intact']=True
    except Exception as e:checks['dataset_intact']=False;result['dataset_error']=str(e)[:500]
    try:
        from project_assistant import provider
        result['report_ai']=provider()
        checks['report_ai_configured']=result['report_ai']['configured'] and result['report_ai']['key_available']
    except Exception as e:checks['report_ai_configured']=False;result['report_ai_error']=str(e)[:500]
    result['ready_for_core_tool']=all(packages.values()) and checks['source_runtime_separated']
    result['ready_for_rule_checks']=result['ready_for_core_tool'] and checks.get('rule_sources_current',False)
    result['optional_features']={'dwg':result.get('cad_converter',{}).get('available',False),
        'vector_search':checks.get('local_embedding_available',False),'strategy_evaluation':checks.get('dataset_intact',False),
        'report_ai':checks.get('report_ai_configured',False)}
    result['notice']='核心检查与可选服务分别列出；本次诊断未调用对话模型。'
    return result

if __name__=='__main__':print(json.dumps(inspect(),ensure_ascii=False,indent=2))
