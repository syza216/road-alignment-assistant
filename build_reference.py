"""Publish the visually checked D20 superelevation reference set; never rules."""
import argparse
import json

from document_api import STORE
from document_corpus import make_source
from reference_library import ReferenceChunks
from semantic_index import SemanticIndex
from runtime_paths import RUNTIME

DOCUMENT = 'doc-51eda3788aa1939df57196a1'
PDF_SHA = '51eda3788aa1939df57196a1b426ddea480ea35bbc659ffddc5a099f4c74c709'


def prepare(documents=STORE, root=None):
    registration = documents.get(DOCUMENT, include_pages=False)
    if registration['sha256'] != PDF_SHA or not registration['source_intact']:
        raise ValueError('本整理记录仅适用于已核对摘要的原规范。')
    # Page 43 was visually checked on 2026-11-13, including its printed footer.
    mapping = documents.mapping(DOCUMENT, 43)
    if mapping['printed_page'] is None:
        documents.update_mapping(DOCUMENT, 43, printed_page='33', content_kind='MAIN_TEXT',
            actor='ASSISTANT_VISUAL', basis='2026-11-13对照原页页脚“—33—”；补充资料来源定位，非独立人工复核。')
    elif mapping['printed_page'] != '33':
        raise ValueError('PDF43现有印刷页码与本次原页核对冲突。')
    pages = {n: documents.page(DOCUMENT, n) for n in [42, 43]}
    entries = []

    def entry(identity, title, kind, text, page, indices, links, grid=None, merges=None, bbox=None, reason='对照原页整理正文，保留原始解析与条款适用条件。'):
        parsed = pages[page]['parse']
        # Explicit text probes stop block-index drift on a future parser run.
        source = make_source(documents, DOCUMENT, page, parsed['parse_run_id'], indices, bbox=bbox)
        raw = [parsed['blocks'][i] for i in indices]
        result = {'id': identity, 'title': title, 'kind': kind, 'role': 'REFERENCE_ONLY',
            'text': text, 'metric_ids': [], 'quality_state': 'ASSISTANT_VISUAL_CHECKED',
            'independent_human_review': False, 'sources': [source], 'change_reason': reason,
            'relations': [{'type': 'REQUIRES', 'target': target} for target in links],
            'raw_source_blocks': [{k: b[k] for k in ('block_id','type','bbox','raw_text','raw_content_sha256')} for b in raw]}
        if grid is not None:
            result.update(table_grid=grid, merges=merges or [])
        entries.append(result)

    probes = [(42,6,'7.4.1'),(42,8,'5500'),(43,5,'7.5.1'),(43,7,'8或10'),(43,9,'10%'),(43,10,'7.5.2'),(43,12,'超高值')]
    for page, index, text in probes:
        if text not in pages[page]['parse']['blocks'][index]['raw_text']:
            raise ValueError('解析块顺序已变化，需要重新核对补充来源。')

    entry('ref-clause-7.4.1','7.4.1 回旋线设置与不设超高半径','CLAUSE',
        '高速公路、一级公路、二级公路、三级公路的直线同小于表7.4.1不设超高的圆曲线最小半径径相连接处，应设置回旋线。四级公路的直线同小于表7.4.1不设超高的圆曲线最小半径径相连接处，可不设置回旋线，但应设置超高、加宽过渡段。',
        42,[6],['ref-table-7.4.1'])
    entry('ref-table-7.4.1','表7.4.1 不设超高的圆曲线最小半径','TABLE',
        '设计速度单位为km/h，半径单位为m；按路拱横坡是否大于2%分别取表中参考值。',
        42,[7,8],['ref-clause-7.4.1'],
        [['路拱条件 / 设计速度（km/h）','120','100','80','60','40','30','20'],
         ['路拱≤2%：半径（m）','5500','4000','2500','1500','600','350','150'],
         ['路拱>2%：半径（m）','7500','5250','3350','1900','800','450','200']],
        reason='原表二维列头与14个半径逐项对照PDF42；将重复半径类别并入行标题，速度列和路拱边界保持原义。')
    entry('ref-clause-7.5.1','7.5.1 圆曲线超高设置及上下限','CLAUSE',
        '圆曲线半径小于表7.4.1规定的不设超高圆曲线最小半径时，应在曲线上设置超高，并符合下列规定：\n1 各级公路圆曲线部分的最大超高值应符合表7.5.1规定。\n2 各级公路圆曲线部分的最小超高值应与该公路直线部分的正常路拱横坡度值一致。',
        43,[5,6,7,8],['ref-table-7.4.1','ref-table-7.5.1','ref-note-7.5.1'],bbox=[55,235,525,328],
        reason='第2款被原解析混入表格块；按原页恢复完整条款，原始混排块保留。')
    entry('ref-table-7.5.1','表7.5.1 各级公路圆曲线最大超高值','TABLE',
        '最大超高值的单位为%；一般地区的8或10必须同时查看表后附注，不能无条件采用10%。',
        43,[7],['ref-clause-7.5.1','ref-note-7.5.1'],
        [['地区 / 公路技术等级','高速公路、一级公路','二级公路、三级公路、四级公路'],
         ['一般地区（%）','8或10','8'],['积雪冰冻地区（%）','6',None],['城镇区域（%）','4',None]],
        merges=[[2,1,1,2],[3,1,1,2]],bbox=[56,331,523,412],
        reason='依据PDF43原表恢复列头及合并单元格；B包同表的∞应为8。未覆盖外部原文或原始解析。')
    entry('ref-note-7.5.1','表7.5.1 附注：8%与10%的采用条件','NOTE',
        '一般地区公路，圆曲线最大超高应采用8%；以通行中、小型客车为主的高速公路和一级公路，最大超高可采用10%。',
        43,[9],['ref-table-7.5.1'],reason='补齐B包对应表格块未携带的附注；原页明确车辆类型与公路等级前提。')
    entry('ref-clause-7.5.2','7.5.2 接近城镇且混合交通量较大路段','CLAUSE',
        '二级公路、三级公路、四级公路接近城镇且混合交通量较大的路段，车速受到限制时，其最大超高值可按表7.5.2采用。',
        43,[10],['ref-table-7.5.2'])
    entry('ref-table-7.5.2','表7.5.2 车速受限制时最大超高值','TABLE',
        '本表仅与7.5.2规定的公路等级、接近城镇、混合交通量较大且车速受限制等条件一同使用。',
        43,[11,12],['ref-clause-7.5.2'],
        [['设计速度（km/h）','80','60','40','30','20'],['超高值（%）','6','4','2',None,None]],
        merges=[[1,3,1,3]],reason='对照PDF43恢复原解析遗漏的60km/h列4%，保留40/30/20共用2%的合并单元格。')
    payload = {'schema_version':1,'document_id':DOCUMENT,'document_version':PDF_SHA,
        'title':'圆曲线超高补充参考资料','review_state':'UNVERIFIED','formal_rules_activated':0,
        'independent_human_review':False,'cloud_calls':0,'entries':entries,
        'search_terms':['超高','路拱','回旋线','7.4.1','7.5.1','7.5.2'],
        'discovery':{'release':'lightrag-vectors-20261109',
            'archive_sha256':'2101df540f8b5e2b011053189b1109b7c21ee200ab5146ae8afe4b0c661501b1',
            'source_chunk_ids':['doc-8e5364327f4454d601667d7dc46e433c-chunk-024','doc-8e5364327f4454d601667d7dc46e433c-chunk-025'],
            'use':'DISCOVERY_ONLY; curated contents derive from the registered local PDF',
            'reviewed_on':'2026-11-13','reviewer':'ASSISTANT_VISUAL'}}
    return ReferenceChunks(documents,root).publish(DOCUMENT,payload)


if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--vectors',action='store_true')
    args=parser.parse_args()
    snapshot=prepare()
    result={'revision':snapshot['revision'],'entries':len(snapshot['chunks']),'cloud_calls':0,'formal_rules_activated':0}
    if args.vectors:
        result['index']=SemanticIndex(ReferenceChunks(STORE),RUNTIME/'knowledge/reference/semantic').build(DOCUMENT)
    print(json.dumps(result,ensure_ascii=False,indent=2))
