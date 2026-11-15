"""Shared static report layout, independent of demonstration data and engines."""
from html import escape

STYLES = "*{box-sizing:border-box}body{font:14px/1.8 'Microsoft YaHei',sans-serif;color:#213444;background:#f3f5f7;margin:0}main{max-width:1050px;padding:36px 42px;margin:24px auto;background:#fff;border:1px solid #dce4e9}h1{font-size:27px;margin:12px 0}h2{margin-top:28px;padding-bottom:8px;border-bottom:1px solid #e4eaee;font-size:17px}table{border-collapse:collapse;width:100%;font-size:12px}td,th{padding:10px;text-align:left;border-bottom:1px solid #dce4e9;overflow-wrap:anywhere}th{background:#f3f7f9;color:#607b8c;font-weight:500}.notice{border-left:3px solid #c4a260;background:#fff8ec;padding:10px 14px;font-size:12px;color:#88703d}.meta{color:#728796;font-size:11px}small{color:#7a8e9c}button{padding:8px 13px;cursor:pointer;border:1px solid #c7dce6;background:#edf5f9;color:#087eab}a{color:#087eab;text-underline-offset:3px}.scroll{overflow:auto}details{margin:20px 0}summary{cursor:pointer;color:#547184}pre{white-space:pre-wrap;overflow-wrap:anywhere;font:11px/1.8 Consolas,monospace}footer{margin-top:28px;border-top:1px solid #e4eaee;padding-top:14px;color:#7a8e9c;font-size:11px}.toolbar{display:flex;align-items:center;justify-content:space-between;gap:14px;font-size:12px}.eyebrow{font:10px Consolas,monospace;color:#087eab;letter-spacing:1.7px;margin-top:26px}.good{color:#23745c}.bad{color:#ae5448}@media(max-width:650px){main{margin:0;padding:22px 16px;border:0}h1{font-size:23px}table{font-size:11px}td,th{padding:8px}}@media print{body{background:white}main{max-width:none;padding:0;border:0;margin:0}.screen{display:none}tr{break-inside:avoid}h2{break-after:avoid}}"

def document(title, content, back='/projects', notice='', identity='', created=''):
    e=lambda value:escape(str(value),quote=True)
    return ('<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
        '<title>'+e(title)+'</title><style>'+STYLES+'</style></head><body><main>'
        '<div class="toolbar screen"><a href="'+e(back)+'">← 返回工作台</a><button onclick="window.print()">打印 / 保存PDF</button></div>'
        '<h1>'+e(title)+'</h1><p class="meta">'+e(created)+' · '+e(identity)+'</p>'
        '<p class="notice">'+e(notice)+'</p>'+content+'</main></body></html>')
