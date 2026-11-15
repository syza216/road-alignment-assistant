"""Create a self-authored reproducible example in an EMPTY external runtime.

This is product example data, not a normative JTG source or a human approval.
Nothing is uploaded, no model is called, and existing user databases are refused.
"""
from pathlib import Path
from contextlib import redirect_stdout
from hashlib import sha256
import argparse
import io
import json
import sys

from runtime_paths import RUNTIME, prepare_runtime
from retrieval_common import atomic_json

SPEEDS = [120,100,80,60,40,30,20]
VALUES = {
    'horizontal_radius': [1100,750,450,250,120,75,40],
    'horizontal_curve_length': [640,540,440,320,220,170,120],
    'max_grade': [3,4,5,5,6,7,8],
    'min_grade_length': [320,270,220,180,140,110,70],
    'crest_radius': [18000,11000,5000,2200,800,500,250],
    'sag_radius': [6500,5000,3300,1700,800,500,250],
    'vertical_curve_length': [270,230,190,140,110,80,60],
}
NOTICE = '合成示例 DEMO-ROAD-001：只用于复现工具流程；所有数值为演示设定，不是公路规范。'


def generate_entries():
    from rule_builder import SPECS, TITLES, SCOPES
    entries={}
    for metric,(table,row,start,level,related) in SPECS.items():
        for identity in [table,*related]:
            if identity not in entries:
                kind=identity.split('-')[0].upper()
                entries[identity]={'id':identity,'kind':kind,'role':'PRIMARY' if kind!='NOTE' else 'CONDITION',
                    'title':'示例 '+identity,'text':NOTICE,'metric_ids':[],
                    'quality_state':'GENERATED_EXAMPLE','independent_human_review':False,
                    'change_reason':'由本工具示例生成器制作，保留生成的原页与数值。','relations':[],
                    'sources':[]}
            entries[identity]['metric_ids'].append(metric)
        e=entries[table];e['title']='示例数值表 '+table.removeprefix('table-')
        e['table_grid']=e.get('table_grid',[['指标','类别'][:start]+[str(s) for s in SPEEDS]])
        while len(e['table_grid'])<=row:e['table_grid'].append(['示例保留行']*len(e['table_grid'][0]))
        e['table_grid'][row]=([TITLES[metric],level][:start]+[str(v) for v in VALUES[metric]])
        e['text']+='\n'+TITLES[metric]+'；单位 '+('%' if metric=='max_grade' else 'm')+'。'
        for identity in related:
            entries[identity]['text']+='\n'+TITLES[metric]+'：'+SCOPES[metric]
        primary=next(i for i in related if i.startswith('clause-'))
        entries[primary]['relations'].append({'target':table,'type':'REQUIRES'})
        for identity in related: e['relations'].append({'target':identity,'type':'REQUIRES'})
    for e in entries.values():
        e['metric_ids']=sorted(set(e['metric_ids']))
        e['relations']=list({(r['target'],r['type']):r for r in e['relations']}.values())
        # One supplementary source is a table but not a numeric threshold table.
        if e['kind']=='TABLE' and 'table_grid' not in e:e['table_grid']=[['条件','处理'],['特殊情况','不在本示例的数值计算范围内']]
    metrics=[{'id':metric,'title':TITLES[metric],'entry_ids':[table,*related],
        'required_inputs':['设计速度','输入数值与单位','对应适用条件'],
        'limitations':[NOTICE,SCOPES[metric]]} for metric,(table,row,start,level,related) in SPECS.items()]
    return list(entries.values()),metrics


def make_pdf(entries, path):
    import pymupdf
    document=pymupdf.open()
    for i,e in enumerate(entries,1):
        page=document.new_page(width=842,height=595)
        page.insert_text((38,34),'DEMO-ROAD-001 / GENERATED EXAMPLE / NOT A ROAD STANDARD',fontsize=13)
        page.insert_text((38,63),e['title'],fontname='china-s',fontsize=15)
        remaining=page.insert_textbox(pymupdf.Rect(38,82,804,335),e['text'],fontname='china-s',fontsize=10,lineheight=1.5)
        if remaining<0:raise ValueError('示例正文超出页面：'+e['id'])
        if e.get('table_grid'):
            grid=e['table_grid'];count=len(grid[0]);h=min(28,180/len(grid))
            widths=([160,90]+[516/7]*7) if count==9 else ([190]+[576/7]*7) if count==8 else [766/count]*count
            for row,values in enumerate(grid):
                for col,v in enumerate(values):
                    left=38+sum(widths[:col]);box=pymupdf.Rect(left,350+row*h,left+widths[col],350+(row+1)*h)
                    page.draw_rect(box,color=(.65,.72,.76),width=.5)
                    if page.insert_textbox(box+(4,3,-4,-2),v,fontname='china-s',fontsize=8)<0:raise ValueError('示例表格单元格超出页面：'+e['id']+' / '+v)
        page.insert_text((38,570),f'Generated source / page {i}',fontsize=10)
    path.write_bytes(document.tobytes(garbage=4,deflate=True,no_new_id=True));document.close()


def make_design(folder):
    from design_schema import DesignData
    basis={'kind':'ASSUMED','evidence_ref':'合成示例条件，非实际工程数据'}
    conditions={'design_speed_kmh':60,'normal_conditions':True,'elevation_m':100.0,'icy_snow_region':False,
        'segment_context':'OPEN_ROAD','approved_exception':False,'length_unit':'m'}
    measures=[]
    for metric in VALUES:
        threshold=VALUES[metric][3]
        item={'id':metric,'metric':metric,'value':float(threshold if metric!='max_grade' else 4),
            'unit':'%' if metric=='max_grade' else 'm','unit_basis':basis,
            'source':{'kind':'JSON','file_name':'example-design.json','role_basis':basis}}
        if metric=='horizontal_curve_length':item.update(deflection_angle_deg=20.0,includes_transitions=True)
        if metric=='min_grade_length':
            item['grade_segment_kind']='ORDINARY'
            # The synthetic file explicitly names this category; it is not an
            # approval of a real road. The dataset and conditions stay simulated.
            item['source']['role_basis']={'kind':'FILE_DECLARED',
                'evidence_ref':'example-design.json: min_grade_length.grade_segment_kind=ORDINARY（合成示例）'}
        measures.append(item)
    measures.append({**measures[0],'id':'radius-below-example-limit','value':150.0})
    value=DesignData.model_validate({'schema_version':2,'case_id':'synthetic-example','title':'合成示例 · 七类参数',
        'description':NOTICE,'mode':'SIMULATION','conditions':conditions,
        'provenance':{'conditions.'+k:basis for k in conditions},'measurements':measures}).model_dump()
    atomic_json(folder/'example-design.json',value)
    from design_import import export_csv
    # The JSON is the canonical example; CSV is generated by the application's exporter.
    (folder/'example-design.csv').write_text(export_csv(value),encoding='utf-8-sig')


def make_dxf(folder):
    import ezdxf
    doc=ezdxf.new('R2010');doc.units=6;doc.layers.new('ROAD_CENTERLINE',dxfattribs={'color':1})
    m=doc.modelspace();attr={'layer':'ROAD_CENTERLINE'}
    m.add_line((-100,0),(0,0),dxfattribs=attr)
    m.add_arc((0,300),300,270,360,dxfattribs=attr)
    m.add_line((300,300),(300,400),dxfattribs=attr)
    m.add_text('SYNTHETIC EXAMPLE - units m - not an engineering drawing',dxfattribs={'height':8,'insert':(-100,-45)})
    doc.saveas(folder/'example-plan.dxf')
    doc=ezdxf.new('R2010');doc.units=6;m=doc.modelspace()
    for i,t in enumerate(['SYNTHETIC PROFILE / units m','i=4.0% L=220m','i=-6.0% L=190m','R=2400 T=80','R=1800 T=90']):
        m.add_text(t,dxfattribs={'height':2,'insert':(0,100-i*10)})
    doc.saveas(folder/'example-profile.dxf')


def main():
    argparse.ArgumentParser(description='在空运行目录建立自制示例、知识库和候选规则；不修改已有数据。').parse_args()
    if any((RUNTIME/name).exists() for name in ('documents','rule-library','projects','example-install.json')):
        raise SystemExit('此运行目录已有数据。请设置 CAD_ASSISTANT_RUNTIME 为另一个空目录后运行。')
    prepare_runtime();folder=RUNTIME/'examples';folder.mkdir(exist_ok=True)
    entries,metrics=generate_entries();pdf=folder/'example-standard.pdf';make_pdf(entries,pdf)
    from document_store import DocumentStore
    from document_worker import execute
    from document_corpus import CorpusStore,make_source
    from knowledge_store import ChunkStore
    from local_settings import settings
    documents=DocumentStore(RUNTIME/'documents')
    document,_=documents.register(pdf.read_bytes(),pdf.name,title='合成示例规则资料（非公路规范）',standard_code='DEMO-ROAD-001',edition='1',source_description=NOTICE)
    doc_id=document['id'];job=documents.create_run(doc_id,list(range(1,len(entries)+1)),'native')
    with redirect_stdout(io.StringIO()):execute(documents,job['id'])
    for i,e in enumerate(entries,1):
        documents.update_mapping(doc_id,i,printed_page=str(i),content_kind='MAIN_TEXT',actor='USER_RECORDED',basis='由示例生成器写入的页码，非人工复核记录')
        data=documents.page(doc_id,i,job['id']);parsed=data['parse']
        if not parsed or not parsed['blocks']:raise ValueError('示例原页解析失败：'+str(i))
        e['sources']=[make_source(documents,doc_id,i,job['id'],list(range(len(parsed['blocks']))))]
    corpus={'schema_version':1,'document_id':doc_id,'source_sha256':document['sha256'],
        'scope_state':'COURSE_SEVEN_METRICS_READY_FOR_CHUNKING','formal_rules_activated':0,
        'independent_human_review':False,'cloud_calls':0,'open_items':[], 'entries':entries,'metrics':metrics,
        'exclusions':[],'notice':NOTICE}
    CorpusStore(documents).publish(doc_id,corpus)
    snapshot=ChunkStore(documents).publish(doc_id)
    current=settings();current['rule_document_id']=doc_id;atomic_json(RUNTIME/'settings.json',current)
    # Import after writing the selected rule document. No VERIFY/ACTIVATE event is fabricated.
    from rule_store import RuleStore
    from rule_builder import build_rules
    rules=RuleStore();rules.publish(build_rules(snapshot),'安装合成示例规则，非真实规范审批')
    make_design(folder);make_dxf(folder)
    result={'document_id':doc_id,'rules':7,'example_folder':str(folder),'notice':NOTICE,'cloud_calls':0,
        'source_sha256':sha256(pdf.read_bytes()).hexdigest()}
    atomic_json(RUNTIME/'example-install.json',result)
    print(json.dumps(result,ensure_ascii=False,indent=2))
    print('从网页“导入文件”选择 examples/example-design.json 或 example-plan.dxf。项目初始为空。')


if __name__=='__main__':main()
