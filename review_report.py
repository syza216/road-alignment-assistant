"""Readable, printable snapshots; uploaded text is escaped as data."""
from html import escape
from rule_engine import evaluate_curve


def render_review_report(report):
    check=report['formal_check'];case=report['case'];card=report['candidate_rule'];state=report['review']
    h=lambda value:escape(str(value if value is not None else '未知'))
    names={'PASS':'本项达到一般值','FAIL':'本项低于一般值','NEEDS_REVIEW':'需要复核'}
    rows=[]
    for curve,result in zip(case['curves'],check['results']):
        calc=result['conditional_calculation']
        rows.append('<tr>'+''.join('<td>'+h(value)+'</td>' for value in (
            curve['curve_id'],curve['handle'],curve['radius_m_inferred'],
            calc['threshold_m'] if calc else None,result['result']+' / '+names[result['result']]))+'</tr>')
    pending=''.join('<li>'+h(p)+'</li>' for p in state['pending_items']) or '<li>本项所需复核记录已齐全。</li>'
    history=''.join('<tr>'+''.join('<td>'+h(value)+'</td>' for value in (
        e['created_at'],{'rule':'规则','drawing':'图纸单位与用途','conditions':'真实条件'}[e['target']],
        '确认记录' if e['action']=='CONFIRM' else '要求重新复核',e['reviewer'],e['details'].get('note','')))+'</tr>' for e in state['history'])
    if not history:history='<tr><td colspan="5">暂无人工复核记录。</td></tr>'
    scenarios=[]
    for speed in (60,80):
        if str(speed) not in card['thresholds_m_by_speed_kmh']:continue
        calculations=[evaluate_curve(c,card,speed)['conditional_calculation'] for c in case['curves']]
        above=sum(c is not None and c['outcome']=='MEETS_GENERAL_VALUE' for c in calculations)
        below=sum(c is not None and c['outcome']=='BELOW_GENERAL_VALUE' for c in calculations)
        scenarios.append(f'<li>假设 {speed} km/h：{above} 处达到一般值，{below} 处低于一般值。这不是本路线真实速度。</li>')
    source=card['source'];pdf_page=int(source['pdf_page'])
    css='''*{box-sizing:border-box}body{font:14px/1.8 "Microsoft YaHei",sans-serif;color:#213547;background:#eef2f5;margin:0}main{max-width:1000px;margin:30px auto;background:#fff;padding:42px;border:1px solid #d8e2e8}h1{font-size:26px;margin:5px 0 12px}h2{font-size:17px;border-bottom:1px solid #dbe2e7;padding-bottom:7px;margin-top:28px}p{margin:8px 0}.eyebrow{font-size:11px;letter-spacing:1px;color:#087eab}.status{padding:16px;background:#fff6e5;border-left:4px solid #c28a33}.scope{font-size:12px;color:#667c8b}table{width:100%;border-collapse:collapse;margin:14px 0;font-size:12px}td,th{border:1px solid #dbe2e7;padding:9px;text-align:left;overflow-wrap:anywhere}th{background:#f0f5f8}.hash{font:11px/1.7 Consolas,monospace;overflow-wrap:anywhere}.toolbar{display:flex;justify-content:space-between;gap:12px;margin-bottom:24px}.toolbar button,.toolbar a{padding:8px 13px;color:#087eab;background:#edf5f9;border:1px solid #c6dce7;font-size:12px;text-decoration:none;cursor:pointer}.muted{color:#6c8190;font-size:11px}@media(max-width:700px){main{margin:0;padding:22px 16px}h1{font-size:22px}table{font-size:10px}td,th{padding:7px}.toolbar{flex-wrap:wrap}}@media print{@page{size:A4;margin:16mm}body{background:white}main{border:0;margin:0;padding:0}.toolbar{display:none}h2{break-after:avoid}tr{break-inside:avoid}}'''
    css+='.status.PASS{background:#edf8f1;border-color:#389167}.status.FAIL{background:#fff0ed;border-color:#c25b4d}'
    return f'''<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>圆曲线半径核对报告 {h(report['report_id'][:8])}</title><style>{css}</style></head><body><main>
<div class="toolbar"><a href="/">返回个人工具</a><button type="button" onclick="window.print()">打印 / 保存为 PDF</button><a href="/api/review/reports/{h(report['report_id'])}/export">下载报告 HTML</a><a href="/api/review/reports/{h(report['report_id'])}/data">下载原始 JSON</a></div>
<p class="eyebrow">ROAD ALIGNMENT / CHECK REPORT</p><h1>圆曲线半径核对报告</h1>
<p class="muted">生成时间：{h(report['created_at'])} · 报告编号：{h(report['report_id'])}</p>
<div class="status {h(check['result'])}"><strong>实际条件核对：{h(check['result'])} / {h(names[check['result']])}</strong><p>实际设计速度：{h(check['actual_design_speed_kmh'])} km/h</p><p class="scope">{h(check['scope'])}</p></div>
<h2>1. 待核事项</h2><ul>{pending}</ul>
<h2>2. 图纸参数和本项结果</h2><p>{h(case['title'])} · 图层 {h(case['route_layer'])} · {h(case['segment_count'])} 段路线</p>
<p class="scope">半径单位在人工确认前标为推定 m。几何长 {h(round(case['length_raw'],6))} 图纸单位，与桩号长度 {h(case['station_length_m'])} m 对照。演示下拉框的速度没有用于本项实际核对。</p>
<table><thead><tr><th>曲线</th><th>CAD 编号</th><th>半径（推定 m）</th><th>实际条件一般值（m）</th><th>本项状态</th></tr></thead><tbody>{''.join(rows)}</tbody></table>
<h2>3. 规范依据与人工复核</h2><p>{h(source['standard'])} · 条款 {h(source['clause'])} / 表 {h(source['table'])} · PDF 第 {h(pdf_page)} 页 / 印刷第 {h(source['printed_page'])} 页</p>
<p><a href="/api/evidence/{pdf_page}">查看本地原页</a> · 本卡仅整理正常情况下的一般值。低于一般值还需另核极限值及采用条件。</p>
<p class="scope">候选卡原件状态：{h(card['state'])}；本次核对使用状态：{h(check['rule_snapshot']['state'])}。原候选卡作为历史材料保留，人工确认以本报告的记录为准。</p>
<table><thead><tr><th>时间</th><th>对象</th><th>操作</th><th>复核人（自行填写）</th><th>说明</th></tr></thead><tbody>{history}</tbody></table>
<p class="scope">记录保存所填写的姓名、声明及依据，未进行身份认证。草稿不会批准规则。需要重新复核时新增记录，保留旧记录。</p>
<h2>4. 条件演示附录</h2><ul>{''.join(scenarios)}</ul><p class="scope">这些假设计算不代替实际设计说明，也不能证明整条路线全部合规。</p>
<h2>5. 来源摘要</h2><p class="hash">DXF SHA256：{h(case['source']['sha256'])}<br>规范 PDF SHA256：{h(source['sha256'])}<br>复核记录版本：{h(state['revision'])}<br>报告 JSON 内容摘要：{h(report['content_sha256'])}</p>
<p class="muted">范围：圆曲线半径一般值核对；整条路线的其他指标不在本报告内。</p>
</main></body></html>'''
