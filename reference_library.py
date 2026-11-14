"""Source-checked reference supplements, isolated from the seven-metric corpus."""
from copy import deepcopy
import json
from pathlib import Path
import re

from document_corpus import CorpusStore, require
from document_store import atomic_json, fingerprint
from knowledge_store import ChunkStore
from runtime_paths import RUNTIME


class ReferenceChunks(ChunkStore):
    def __init__(self, documents, root=None):
        super().__init__(documents)
        self.root = Path(root or RUNTIME / 'knowledge/reference')

    def folder(self, document_id):
        self.documents.get(document_id, include_pages=False)
        return self.root / document_id

    def validate(self, document_id, data):
        require(data.get('schema_version') == 1 and data.get('document_id') == document_id, '补充资料版本或文档不符')
        require(data.get('review_state') == 'UNVERIFIED' and data.get('formal_rules_activated') == 0
                and data.get('independent_human_review') is False and data.get('cloud_calls') == 0,
                '补充资料不能升级审核权限')
        require(data.get('search_terms') and all(isinstance(v, str) and v for v in data['search_terms']), '补充范围缺少关键词')
        entries = data.get('entries', [])
        require(0 < len(entries) <= 50, '补充条目数量无效')
        ids = {e.get('id') for e in entries}
        require(len(ids) == len(entries), '补充编号重复')
        for entry in entries:
            require(entry.get('role') == 'REFERENCE_ONLY' and entry.get('metric_ids') == [], '补充资料只能用于参考')
            require(all(r['target'] in ids for r in entry.get('relations', [])), '补充关系越过独立范围')
            require(len(entry.get('text', '')) <= 1800, '补充条款过长，需要按语义重新整理')
        # Reuse the existing strict table/source checks without publishing to the core corpus.
        base = deepcopy(CorpusStore(self.documents).load(document_id))
        require(base is not None, '先登记本规范的基础资料')
        require(base['source_sha256'] == data.get('document_version'), '补充规范原件不一致')
        require(not ids.intersection(e['id'] for e in base['entries']), '补充编号与主资料重复')
        base['entries'].extend(entries)
        CorpusStore(self.documents).validate(document_id, base)
        return data

    def publish(self, document_id, data):
        data = deepcopy(data)
        self.validate(document_id, data)
        revision = fingerprint(data)
        folder = self.folder(document_id)
        path = folder / (revision + '.json')
        if path.exists():
            require(json.loads(path.read_text(encoding='utf-8')) == data, '补充资料版本冲突')
        else:
            atomic_json(path, data)
        atomic_json(folder / 'active.json', {'revision': revision})
        return self.load(document_id)

    def load(self, document_id):
        folder = self.folder(document_id)
        pointer = folder / 'active.json'
        if not pointer.is_file():
            return None
        revision = json.loads(pointer.read_text(encoding='utf-8')).get('revision', '')
        require(isinstance(revision, str) and re.fullmatch(r'[0-9a-f]{64}', revision), '补充资料指针无效')
        data = json.loads((folder / (revision + '.json')).read_text(encoding='utf-8'))
        require(fingerprint(data) == revision, '补充资料摘要变化')
        self.validate(document_id, data)
        parents, chunks, relations = [], [], []
        for entry in data['entries']:
            text = entry['title'] + '\n' + entry['text']
            if entry.get('table_grid'):
                text += '\n' + '\n'.join(' | '.join(v or '' for v in row) for row in entry['table_grid'])
            chunk_id = 'reference-' + fingerprint({'entry': entry, 'text': text})[:24]
            parent = {'entry_id': entry['id'], 'title': entry['title'], 'kind': entry['kind'],
                'role': 'REFERENCE_ONLY', 'curated_text': entry['text'], 'source_locations': entry['sources'],
                'review_state': 'UNVERIFIED', 'independent_human_review': False,
                'change_reason': entry['change_reason'], 'discovery': data.get('discovery'),
                'raw_source_blocks': entry['raw_source_blocks']}
            for key in ('table_grid', 'merges'):
                if key in entry:
                    parent[key] = entry[key]
            parents.append(parent)
            chunks.append({'chunk_id': chunk_id, 'entry_id': entry['id'], 'title': entry['title'],
                'kind': entry['kind'], 'metric_ids': [], 'retrieval_text': text,
                'source_locations': entry['sources'], 'review_state': 'UNVERIFIED'})
            relations.extend({'source': entry['id'], **r} for r in entry.get('relations', []))
        return {'document_id': document_id, 'document_version': data['document_version'], 'revision': revision,
            'chunker_version': 'reference-semantic-v1', 'parents': parents, 'chunks': chunks,
            'relations': relations, 'exclusions': [], 'search_terms': data['search_terms'],
            'review_state': 'UNVERIFIED', 'formal_rules_activated': 0, 'reference_only': True,
            'title': data['title']}
