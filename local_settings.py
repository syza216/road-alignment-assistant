"""Portable local configuration; no credentials are stored in source files."""
import json
import os
import re
import sqlite3
from urllib.parse import urlparse
from runtime_paths import RUNTIME


def settings():
    path = RUNTIME / 'settings.json'
    if not path.is_file():
        return {}
    value = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(value, dict):
        raise ValueError('settings.json 必须是一个 JSON 对象。')
    return value


def embedding_url():
    url = os.environ.get('CAD_ASSISTANT_EMBEDDING_URL', settings().get('embedding_url', 'http://127.0.0.1:11435')).rstrip('/')
    parsed = urlparse(url)
    if parsed.scheme != 'http' or parsed.hostname not in ('127.0.0.1', 'localhost', '::1') or parsed.username or parsed.password or parsed.path or parsed.query or parsed.fragment:
        raise ValueError('向量服务地址必须是本机 HTTP 地址，例如 http://127.0.0.1:11434。')
    return url


def rule_document(rule_database=None):
    selected=settings().get('rule_document_id')
    if selected:
        if not re.fullmatch(r'doc-[0-9a-f]{24}',selected):raise ValueError('规则规范编号格式无效。')
        return selected
    # Existing rules already identify their PDF. Do not guess a sample document.
    database=rule_database or RUNTIME/'rule-library/rules.sqlite3'
    if database.is_file():
        db=sqlite3.connect(database)
        try:
            rows=db.execute('SELECT body_json FROM rule_versions r WHERE version=(SELECT MAX(version) FROM rule_versions WHERE rule_id=r.rule_id)').fetchall()
            ids={json.loads(row[0])['document_id'] for row in rows}
        except sqlite3.OperationalError:ids=set()
        finally:db.close()
        if len(ids)==1:return ids.pop()
        if len(ids)>1:raise ValueError('规则库含多个规范，请通过 configure.py --rule-document 指定当前规范。')
    return None
