"""Current check citations, independent of the larger retrieval corpus."""
from detail_checks import catalog, source_fingerprint
from section_rules import RULES as SECTION_RULES, SOURCE_ANCHORS, STANDARD_SHA

GROUP_ORDER = {'横断面': 0, '平面线形': 1, '纵断面': 2}

def build_index(page_count, snapshot, bundle):
    document_sha = snapshot['document_version']
    parents = {p['entry_id']: p for p in snapshot['parents']}
    entries = {}

    def add(group, title, reference, location, scope, entry_id, box=None):
        page, printed = location['pdf_page'], location['printed_page']
        if not 1 <= page <= page_count:
            return
        key = (group, page)
        page_entry = entries.setdefault(key, {'group': group, 'pdf_page': page, 'printed_page': printed, 'topics': []})
        page_entry['topics'].append({'title': title, 'reference': reference, 'scope': scope,
                                     'entry_id': entry_id, 'page_box': box})

    for record in bundle['rules']:
        body = record['body']
        if not record['active'] or not record['source_current'] or body['document_sha256'] != document_sha:
            continue
        entry_id = body['thresholds'][0]['value_cell']['entry_id']
        parent = parents.get(entry_id)
        if not parent:
            continue
        group = '平面线形' if body['metric'].startswith('horizontal_') else '纵断面'
        add(group, body['title'], '表 ' + entry_id.removeprefix('table-'), parent['source_locations'][0], None, entry_id)

    details = catalog()['modules']
    for module in details:
        page_source = module.get('page_source')
        if page_source and page_source['document_version'] == document_sha:
            parents.setdefault(page_source['entry_id'], page_source)
    for module in details:
        if module['document_sha256'] != document_sha or module['review_state'] != 'VERIFIED':
            continue
        if not all(entry in parents and source_fingerprint(parents[entry]) == expected
                   and parents[entry]['document_version'] == document_sha
                   for entry, expected in module['entry_hashes'].items()):
            continue
        group = '平面线形' if any(metric.startswith('horizontal_') for metric in module['metrics']) else '纵断面'
        add(group, module['title'], module['table'], module['location'], module['scope'], module['location_entry'])

    if document_sha == STANDARD_SHA:
        for title, reference, page, scope in SECTION_RULES:
            entry_id, box = SOURCE_ANCHORS[reference]
            add('横断面', title, reference, {'pdf_page': page, 'printed_page': str(page - 10)}, scope, entry_id, box)

    return [entry for _, entry in sorted(entries.items(), key=lambda item: (GROUP_ORDER[item[0][0]], item[0][1]))]
