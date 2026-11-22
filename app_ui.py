"""Render current product pages with one application version."""
import re
from html import escape, unescape
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from fastapi import Request
from fastapi.responses import HTMLResponse, RedirectResponse

from runtime_paths import SOURCE

APP_VERSION = '0.24.10'


def _check_scope_html(metrics, modules):
    """Describe installed capabilities; project/report selections remain separate."""
    summary = f'{len(metrics)} 类基础指标 · {len(modules)} 类细则分支'
    h = '<h2>当前检查范围</h2><p class="scope-total">' + summary + '</p>'
    h += '<p>基础指标包括' + escape('、'.join(metrics.values())) + '。细则是在这些指标下增加的条件与组合检查。</p>'
    h += '<div class="scope-groups">'
    for title, horizontal in [('平面细则', True), ('纵断面细则', False)]:
        selected = [m for m in modules if any(k.startswith('horizontal_') for k in m['metrics']) == horizontal]
        h += '<div><h3>' + title + '</h3><ul>' + ''.join('<li><a href="/rules?module=' + escape(m['id'], quote=True) + '">' + escape(m['title']) + '</a></li>' for m in selected) + '</ul></div>'
    from section_rules import rule_html
    h += '</div><details id="section-scope"><summary>标准横断面核对</summary><p>在标准横断面读取页选择已确认的二级公路设计速度，核对能与部位明确对应的标注。</p>' + rule_html() + '</details>'
    h += '<details class="scope-details"><summary>查看各细则的适用条件与规范页码</summary><div class="scope-table-wrap"><table><thead><tr><th>细则</th><th>适用范围</th><th>原文位置</th></tr></thead><tbody>'
    for module in modules:
        location = module['location']
        page = f'PDF {location["pdf_page"]} / 印刷 {location["printed_page"]}'
        h += '<tr><td>' + escape(module['title']) + '</td><td>' + escape(module['scope']) + '</td><td>' + escape(module['table']) + '<br>' + escape(page) + '</td></tr>'
    h += '</tbody></table></div></details>'
    h += '<p class="scope-note">实际比较取决于已读取的图纸参数、设计条件和当前规范版本。</p>'
    return h


def _asset_version(match):
    parts = urlsplit(unescape(match['url']))
    query = [(key, value) for key, value in parse_qsl(parts.query, keep_blank_values=True) if key != 'v']
    query.append(('v', APP_VERSION))
    url = urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))
    return match['prefix'] + match['quote'] + escape(url, quote=True) + match['quote']


def render_html(text: str) -> HTMLResponse:
    """Render current page capabilities and assets; leave report snapshots untouched."""
    if '<!-- CHECK_SCOPE' in text:
        from design_schema import METRICS
        from detail_checks import catalog
        modules = catalog()['modules']
        text = text.replace('<!-- CHECK_SCOPE_SUMMARY -->', f'{len(METRICS)} 类基础指标 · {len(modules)} 类细则分支')
        if '<!-- CHECK_SCOPE -->' in text:
            text = text.replace('<!-- CHECK_SCOPE -->', _check_scope_html(METRICS, modules))
    text = re.sub(
        r'(?P<prefix>\b(?:src|href)\s*=\s*)(?P<quote>[\"\x27])'
        r'(?P<url>/static/[^\"\x27?]+\.(?:css|js)(?:\?[^\"\x27]*)?)(?P=quote)',
        _asset_version, text, flags=re.IGNORECASE,
    )

    def footer_version(match):
        return re.sub(r'(?<=>)[^<]+', lambda node: re.sub(
            r'\bv\d+\.\d+\.\d+(?:[-+][\w.-]+)?\b', 'v' + APP_VERSION, node[0]
        ), match[0])

    text = re.sub(r'<footer\b[^>]*>.*?</footer>', footer_version, text, flags=re.IGNORECASE | re.DOTALL)
    text = re.sub(r'<meta\b[^>]*\bname=[\"\x27]app-version[\"\x27][^>]*>', '', text, flags=re.IGNORECASE)
    text = re.sub(r'<head\b[^>]*>', lambda match: match[0] + f'<meta name="app-version" content="{APP_VERSION}">', text, count=1, flags=re.IGNORECASE)
    return HTMLResponse(text, headers={'Cache-Control': 'no-store'})


def render_page(name: str) -> HTMLResponse:
    """Render a named HTML template in the product's static directory."""
    if Path(name).name != name or not name.endswith('.html'):
        raise ValueError('Expected a page filename')
    return render_html((SOURCE / 'static' / name).read_text(encoding='utf-8'))


def report_navigation(html, *, interactive=True, export_base='http://127.0.0.1:9630', project_id=None):
    """Keep report references in separate tabs. A saved HTML file still points to the local application."""
    def link(match):
        tag = match[0]
        if project_id and 'href="/documents?' in tag:
            tag = re.sub(r'(href="/documents\?[^"]*)"',lambda m:m[1]+'&amp;project='+escape(project_id,quote=True)+'"',tag)
        if not interactive:
            tag = tag.replace('href="/', 'href="' + escape(str(export_base).rstrip('/'), quote=True) + '/', 1)
        if ' target=' not in tag:
            tag = tag.replace('<a ', '<a target="_blank" rel="noopener" ', 1)
        return tag

    html = re.sub(r'<a\b[^<>]*?\bhref="(?:/(?!/)|https?://)[^"]*"[^<>]*>', link, html)
    if interactive:
        script = f'<script defer src="/static/shell.js?v={APP_VERSION}"></script>'
        html = html.replace('</body>', script+'</body>', 1) if '</body>' in html else html+script
    return html


def redirect_page(request: Request, path: str, **updates) -> RedirectResponse:
    """Keep existing context on compatibility redirects, replacing named keys."""
    query = [(key, value) for key, value in parse_qsl(request.url.query, keep_blank_values=True) if key not in updates]
    query.extend((key, str(value)) for key, value in updates.items())
    return RedirectResponse(path + ('?' + urlencode(query) if query else ''), status_code=307)
