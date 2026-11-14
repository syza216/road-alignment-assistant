"""Deterministic, source-pinned semantic slicing. No embeddings or LLM calls."""
from copy import deepcopy
from hashlib import sha256
from importlib.metadata import version
import os
import re

from document_store import fingerprint
from runtime_paths import RUNTIME

VERSION = 'semantic-v1.0.0'
CONFIG = {'text_target_min': 250, 'text_target_max': 500, 'text_hard_max': 800,
          'overlap_min': 40, 'overlap_max': 80, 'table_whole_max': 1200,
          'table_group_max': 1000, 'split_policy': 'NUMBERED_ITEM_THEN_COMPLETE_SENTENCE',
          'table_policy': 'FULL_HEADERS_AND_INHERITED_ROW_LABELS'}
VOCAB_FILE = 'fb374d419588a4632f3f557e76b4b70aebbca790'
VOCAB_SHA = '446a9538cb6c348e3516120d7c08b09f57c36495e2acfffe59a5bf8b0cfb1a2d'


class TokenCounter:
    def __init__(self):
        import tiktoken
        cache = RUNTIME / 'cache/tiktoken'
        path = cache / VOCAB_FILE
        if not path.is_file() or sha256(path.read_bytes()).hexdigest() != VOCAB_SHA:
            raise ValueError('本地分词词表缺失或摘要变化；请恢复固定词表，不进行在线下载。')
        os.environ['TIKTOKEN_CACHE_DIR'] = str(cache)
        self.encoding = tiktoken.get_encoding('o200k_base')
        self.metadata = {'library': 'tiktoken', 'version': version('tiktoken'), 'encoding': 'o200k_base',
                         'vocabulary_sha256': VOCAB_SHA, 'offline': True,
                         'purpose': 'M2切片长度计量；不等于BGE-M3分词数，也不构成模型调用。'}

    def count(self, text):
        return len(self.encoding.encode(text, disallowed_special=()))


def clause_path(identity):
    match = re.search(r'(\d+(?:\.\d+)+)', identity)
    if not match:
        raise ValueError('选定条款缺少明确的层级编号：' + identity)
    parts = match[1].split('.')
    return ['.'.join(parts[:n]) for n in range(1, len(parts)+1)]


def expand_cells(entry):
    grid = entry['table_grid']; cells = []
    owners = {(r,c):(r,c) for r,row in enumerate(grid) for c in range(len(row))}
    for r,c,rs,cs in entry.get('merges') or []:
        for y in range(r,r+rs):
            for x in range(c,c+cs): owners[y,x]=(r,c)
    expanded = []
    for r,row in enumerate(grid):
        expanded.append([])
        for c,_ in enumerate(row):
            y,x=owners[r,c]; value=grid[y][x]
            if value is None:
                raise ValueError('表格有未说明的空格，不猜测为0。')
            expanded[-1].append(value)
            cells.append({'row':r,'col':c,'raw_value':grid[r][c],'resolved_value':value,
                          'inherited_from':[y,x] if (y,x)!=(r,c) else None})
    return expanded,cells


def atomic_units(text):
    # Do not split decimal points, formulas, units, semicolon-linked conditions or list items.
    if re.search(r'\n\s*\d+[ 、）)]',text):
        return [u.strip() for u in re.split(r'\n(?=\s*\d+[ 、）)])',text) if u.strip()]
    return [u.strip() for u in re.findall(r'[^。！？]+[。！？]?|[。！？]',text) if u.strip()]


def slice_text(text, prefix, counter, config):
    if counter.count(prefix+'\n'+text) <= config['text_target_max']:
        return [{'text':prefix+'\n'+text,'unit_indices':[0],'overlap_unit_indices':[]}],[],[text]
    units=atomic_units(text); result=[]; issues=[]; pos=0; previous=[]
    lead=units[0] if units else ''
    while pos<len(units):
        overlap=[]
        for index in reversed(previous):
            candidate=[index]+overlap
            count=counter.count('\n'.join(units[i] for i in candidate))
            if count>config['overlap_max']:break
            overlap=candidate
            if count>=config['overlap_min']:break
        if overlap and counter.count('\n'.join(units[i] for i in overlap))<config['overlap_min']:overlap=[]
        context=prefix+('\n条款起句（原文上下文）：'+lead if lead and pos>0 else '')
        selected=[]
        while pos<len(units):
            indices=overlap+selected+[pos]
            candidate=context+'\n'+'\n'.join(units[i] for i in indices)
            length=counter.count(candidate)
            if length>config['text_target_max'] and selected:break
            if length>config['text_hard_max']:
                if overlap:overlap=[];continue
                issues.append({'code':'UNSPLITTABLE_TEXT','message':'完整款/句超过硬上限，保留父条款并阻止发布。','unit':pos})
                return result,issues,units
            selected.append(pos);pos+=1
            if length>=config['text_target_max']:break
        body=context+'\n'+'\n'.join(units[i] for i in overlap+selected)
        result.append({'text':body,'unit_indices':selected,'overlap_unit_indices':overlap})
        previous=selected
    return result,issues,units


def slice_table(entry,prefix,counter,config):
    grid,cells=expand_cells(entry)
    headers=entry.get('header_rows',1)
    if type(headers) is not int or not 1<=headers<len(grid):
        raise ValueError('表头行数无效。')
    if len({s['pdf_page'] for s in entry['sources']})>1 and entry.get('continuation_review')!='ASSISTANT_SOURCE_CHECKED':
        return [],[{'code':'POSSIBLE_CONTINUATION','message':'跨页表未确认表号、列头、单位及续表关系，不能自动拼接。'}],cells
    header_text='\n'.join(' | '.join(row) for row in grid[:headers])
    def render(indices):
        return prefix+'\n'+entry['text']+'\n表头（保留原单位与列顺序）：\n'+header_text+'\n数据行：\n'+'\n'.join(' | '.join(grid[r]) for r in indices)
    indices=list(range(headers,len(grid)))
    if counter.count(render(indices))<=config['table_whole_max']:
        return [{'text':render(indices),'row_indices':indices,'header_row_indices':list(range(headers))}],[],cells
    chunks=[];group=[]
    for row in indices:
        if counter.count(render(group+[row]))>config['table_group_max']:
            if group:chunks.append({'text':render(group),'row_indices':group,'header_row_indices':list(range(headers))});group=[]
            if counter.count(render([row]))>config['table_group_max']:
                return chunks,[{'code':'UNSPLITTABLE_TABLE_ROW','message':'单行连同完整表头超过上限，不能拆列或丢单位。','row':row}],cells
        group.append(row)
    if group:chunks.append({'text':render(group),'row_indices':group,'header_row_indices':list(range(headers))})
    return chunks,[],cells


def build_chunks(corpus,documents,counter=None,config=None):
    counter=counter or TokenCounter();config=deepcopy(config or CONFIG)
    if corpus.get('scope_state')!='COURSE_SEVEN_METRICS_READY_FOR_CHUNKING' or corpus.get('open_items'):
        raise ValueError('课程范围还有待补查依赖；先完成原页收口。')
    if corpus['independent_human_review'] or corpus['formal_rules_activated']!=0:
        raise ValueError('本切片模块不能授予正式规则或独立审核状态。')
    parents=[];chunks=[];issues=[];edges=[];cache={};used={}
    by_id={e['id']:e for e in corpus['entries']}
    for entry in corpus['entries']:
        if entry.get('quality_state') not in ('ASSISTANT_VISUAL_CHECKED','GENERATED_EXAMPLE'):
            raise ValueError('使用条目尚未对照原图：'+entry['id'])
        visible=entry['text']+' '.join(str(v) for row in entry.get('table_grid',[]) for v in row if v is not None)
        if re.search(r'[\ufffd\ue000-\uf8ff]',visible):
            issues.append({'entry_id':entry['id'],'code':'SUSPECT_CURATED_TEXT','message':'整理稿含乱码或私用字符，先返回原图修复。'})
        sources=[];raw=[];content_kinds=set()
        for s in entry['sources']:
            key=(s['pdf_page'],s['parse_run_id'])
            if key not in cache:cache[key]=documents.page(corpus['document_id'],*key)
            page=cache[key];content_kinds.add(page['mapping']['content_kind'])
            sources.append({**s,'coordinate_unit':'PDF_PT','page_width_pt':page['mapping']['width_pt'],
                            'page_height_pt':page['mapping']['height_pt']})
            blocks={b['block_id']:b for b in page['parse']['blocks']}
            for identity in s['block_ids']:
                block=blocks[identity];used.setdefault((key[0],key[1],identity),[]).append(entry['id'])
                raw.append({k:block[k] for k in ('block_id','type','raw_text','raw_content_sha256','bbox')})
        if len(content_kinds)>1:raise ValueError('正文与条文说明不能自动合成同一父条款。')
        kind='COMMENTARY' if content_kinds=={'COMMENTARY'} else entry['kind']
        if kind not in ('CLAUSE','TABLE','NOTE','DEFINITION','COMMENTARY'):raise ValueError('未知片段类型。')
        path=clause_path(entry['id'])
        parent={'document_id':corpus['document_id'],'document_version':corpus['source_sha256'],
                'entry_id':entry['id'],'title':entry['title'],'kind':kind,'role':entry['role'],
                'clause_path':path,'metric_ids':entry['metric_ids'],'curated_text':entry['text'],
                'raw_source_blocks':raw,'source_locations':sources,'review_state':'UNVERIFIED',
                'quality_state':entry['quality_state'],'independent_human_review':False}
        prefix=('合成示例 DEMO-ROAD-001；层级 ' if entry.get('quality_state')=='GENERATED_EXAMPLE' else 'JTG D20—2017；层级 ')+' → '.join(path)+'；'+entry['title']+'；用途 '+entry['role']
        if kind=='TABLE':
            parent.update(table_grid=entry['table_grid'],merges=entry.get('merges') or [])
            pieces,problems,cells=slice_table(entry,prefix,counter,config);parent['cells']=cells
        else:
            pieces,problems,units=slice_text(entry['text'],prefix,counter,config);parent['text_units']=units
        parent['content_sha256']=fingerprint(parent);parent['parent_id']='parent-'+parent['content_sha256'][:24]
        parent['chunk_ids']=[]
        for index,piece in enumerate(pieces):
            text=piece.pop('text')
            chunk={'document_id':corpus['document_id'],'document_version':corpus['source_sha256'],
                   'parent_id':parent['parent_id'],'entry_id':entry['id'],'title':entry['title'],'kind':kind,
                   'role':entry['role'],'clause_path':path,'metric_ids':entry['metric_ids'],
                   'retrieval_text':text,'retrieval_text_origin':'PROGRAM_SERIALIZATION_OF_CURATED_SOURCE',
                   'token_count':counter.count(text),'part':index+1,'parts':len(pieces),
                   'source_locations':sources,'review_state':'UNVERIFIED',
                   'quality_state':entry['quality_state'],'independent_human_review':False,
                   'chunker_version':VERSION,**piece}
            chunk['content_sha256']=fingerprint(chunk)
            chunk['chunk_id']='chunk-'+fingerprint({'chunk':chunk,'tokenizer':counter.metadata,'config':config})[:24]
            parent['chunk_ids'].append(chunk['chunk_id']);chunks.append(chunk)
        parents.append(parent)
        issues.extend({'entry_id':entry['id'],**p} for p in problems)
        for rel in entry['relations']:
            target=by_id.get(rel['target']);typ=rel['type']
            if typ=='REQUIRES' and target and target['kind']=='NOTE':typ='HAS_NOTE'
            if typ=='EXPLAINS':typ='SEE_ALSO'
            edge={'source':entry['id'],'target':rel['target'],'type':typ,'basis_entry_id':entry['id'],
                  'established_by':'CORPUS_EXPLICIT_RELATION','review_state':'UNVERIFIED'}
            edges.append(edge)
            if rel['type']=='REQUIRES' and entry['kind']=='CLAUSE' and target and target['kind']=='TABLE':
                edges.append({**edge,'source':rel['target'],'target':entry['id'],'type':'PARENT_CLAUSE',
                              'established_by':'PROGRAM_INVERSE_OF_EXPLICIT_REFERENCE'})
    coverage=[]
    for (number,run),page in sorted(cache.items()):
        for block in page['parse']['blocks']:
            linked=sorted(set(used.get((number,run,block['block_id']),[])))
            coverage.append({'pdf_page':number,'parse_run_id':run,'block_id':block['block_id'],
                             'entry_ids':linked,'state':'LINKED_TO_SELECTED_ENTRIES' if linked else 'EXCLUDED',
                             'reason':None if linked else '同页其他条款、未选表格、页眉页脚或水印；未列入原图核对后的课程范围。'})
    mappings=documents.get(corpus['document_id'])['pages']
    selected_pages={p for p,_ in cache}
    coverage_pages=[{'pdf_page':m['pdf_page'],'state':'SELECTED_PAGE' if m['pdf_page'] in selected_pages else 'OUTSIDE_SCOPE',
                     'reason':None if m['pdf_page'] in selected_pages else '未列入本次七类指标资料范围；保留M1原件及解析，不切片。'} for m in mappings]
    return {'schema_version':1,'document_id':corpus['document_id'],'document_version':corpus['source_sha256'],
            'corpus_revision':corpus['revision'],'chunker_version':VERSION,'config':config,
            'tokenizer':counter.metadata,'parents':parents,'chunks':chunks,'relations':edges,
            'source_block_coverage':coverage,'page_coverage':coverage_pages,'exclusions':corpus['exclusions'],
            'issues':issues,'status':'BLOCKED' if issues else 'READY_FOR_INDEXING',
            'review_state':'UNVERIFIED','independent_human_review':False,'formal_rules_activated':0,
            'cloud_calls':0,'embedding_calls':0,'lightrag_connected':False,
            'notice':'选定资料已按语义切片并保留原页及关联证据；未向量化、未接入LightRAG，不能据此宣布正式规则审核通过。'}
