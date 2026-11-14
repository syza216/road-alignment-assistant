"""Portable local configuration; no credentials are stored in source files."""
import json
import os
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


def rule_document():
    return settings().get('rule_document_id', 'doc-51eda3788aa1939df57196a1')
