"""Explicit Liu Qili workbook profile -> v2 data and local source audit.

This CLI reads cells, never macros. It is not a universal CAD/spreadsheet recognizer.
Optional reader packages are needed only here, not by the web server.
"""
import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import re
import sys

from design_import import basis, export_csv
from design_schema import normalize_design

PROFILE = 'liu-qili-2026-v1'


def station(value):
    m = re.fullmatch(r'K(\d+)\+(\d+(?:\.\d+)?)', str(value).strip(), re.I)
    if not m:
        raise ValueError('无法识别的桩号：' + str(value))
    return int(m[1]) * 1000 + float(m[2])


def angle(value):
    m = re.fullmatch(r'(\d+)°(\d+)′(\d+(?:\.\d+)?)″\([YZ]\)', str(value))
    if not m or float(m[2]) >= 60 or float(m[3]) >= 60:
        raise ValueError('无法识别的转角：' + str(value))
    return int(m[1]) + int(m[2]) / 60 + float(m[3]) / 3600


def read_workbooks(horizontal, vertical):
    import xlrd
    import openpyxl
    book = xlrd.open_workbook(str(horizontal), on_demand=True)
    try:
        sheet = book.sheet_by_name('直曲表001')
        h = {xlrd.formula.colname(c) + str(r + 1): sheet.cell_value(r, c)
             for r in range(sheet.nrows) for c in range(sheet.ncols)}
    finally:
        book.release_resources()
    book = openpyxl.load_workbook(vertical, read_only=True, data_only=False, keep_links=False)
    try:
        sheet = book['纵坡竖曲线表001']
        v = {}
        for row in sheet:
            for cell in row:
                if cell.value is not None:
                    if cell.data_type == 'f':
                        raise ValueError('纵坡工作表含公式；需先检查公式及缓存值：' + cell.coordinate)
                    v[cell.coordinate] = cell.value
    finally:
        book.close()
    # Pin the template semantics. Do not silently apply this profile to another layout.
    label = lambda value: re.sub(r'\s+', '', str(value))
    if h.get('A9') != 'JD1' or h.get('A23') != 'JD8' or '半径' not in label(h.get('F4')) or '(m)' not in label(h.get('F3')):
        raise ValueError('直曲表布局与当前映射不一致。')
    if '半径' not in label(v.get('D4')) or '切线' not in label(v.get('F4')) or '标高' not in label(v.get('C4')) or '％' not in label(v.get('J3')):
        raise ValueError('纵坡表布局与当前映射不一致。')
    return h, v


def convert(root, cad):
    inventory = json.loads((root / '文件清单.json').read_text(encoding='utf-8'))
    entries = inventory['files']
    def pick(predicate):
        choices = [f for f in entries if f.get('copy') and predicate(Path(f['copy']).name)]
        if len(choices) != 1:
            raise ValueError('资料选取不唯一，请核对文件清单。')
        f = choices[0]; p = Path(f['copy'])
        if sha256(p.read_bytes()).hexdigest() != f['sha256']:
            raise ValueError('原始资料摘要已变化：' + p.name)
        return f, p
    hf, hp = pick(lambda n: n.endswith('.et') and '直线' in n)
    vf, vp = pick(lambda n: n.endswith('.xlsx') and '纵坡竖曲线表' in n)
    pf, pp = pick(lambda n: n.endswith('.PRJ'))
    zf, zp = pick(lambda n: n.endswith('.ZDM'))
    df, dp = pick(lambda n: n.endswith('.dwg') and '平面设计图' in n)
    h, v = read_workbooks(hp, vp)
    prj = pp.read_text(encoding='gb18030')
    def field(key):
        m = re.search(re.escape(key) + r'\s*=\s*([^\r\n]+)', prj)
        if not m:
            raise ValueError('工程参数缺失：' + key)
        return m[1].strip()
    speed = float(field('304计算车速')); end = float(field('302终点桩号'))
    if not speed.is_integer():
        raise ValueError('设计速度应为整数。')
    items, rows, horizontal, vertical, grades = [], [], [], [], []
    def add(identity, metric, value, file, sheet, row, cell, unit, derivation='', **extra):
        ref = f'{sheet}!{cell}' + (f'；计算：{derivation}' if derivation else '；原始数值')
        source = {'kind': 'SPREADSHEET', 'file_name': Path(file['copy']).name, 'sha256': file['sha256'],
                  'row': row, 'role_basis': basis('FILE_DECLARED', ref)}
        unit_ref = sheet + ('!J3:K4（纵坡 %）' if unit == '%' else '!F3:L3（长度 m）' if file is hf else '!C4:G4/L4（m）')
        items.append(dict(id=identity, metric=metric, value=float(value), unit=unit, source=source,
                          unit_basis=basis('FILE_DECLARED', unit_ref), **extra))
    for r in range(9, 24, 2):
        identity = str(h[f'A{r}']); zh, hy, yh, hz = [station(h[f'{c}{r}']) for c in 'MNPQ']
        if not zh < hy < yh < hz or float(h[f'G{r}']) <= 0:
            raise ValueError('平曲线桩号顺序或缓和段无效：' + identity)
        add(identity + '.radius', 'horizontal_radius', h[f'F{r}'], hf, '直曲表001', r, f'F{r}', 'm')
        add(identity + '.length', 'horizontal_curve_length', h[f'J{r}'], hf, '直曲表001', r, f'J{r}', 'm',
            deflection_angle_deg=angle(h[f'E{r}']), includes_transitions=True)
        horizontal.append(dict(id=identity, row=r, radius=float(h[f'F{r}']), length=float(h[f'J{r}']),
                               zh=zh, hy=hy, yh=yh, hz=hz, transition_in=hy-zh,
                               circular=yh-hy, transition_out=hz-yh))
    points = []
    for r in range(5, 28, 2):
        s, elev = station(v[f'B{r}']), float(v[f'C{r}'])
        points.append([s, elev, float(v.get(f'D{r}', v.get(f'E{r}', 0)))])
        if r in (5, 27):
            continue  # endpoints with R=0 are not vertical curves
        crest = float(v.get(f'D{r}', 0)) > 0
        col, metric = ('D', 'crest_radius') if crest else ('E', 'sag_radius')
        identity = 'VC' + str(len(vertical) + 1)
        length = 2 * float(v[f'F{r}']); start, finish = station(v[f'H{r}']), station(v[f'I{r}'])
        if not start < s < finish or length <= 0:
            raise ValueError('竖曲线桩号/切线长无效：' + identity)
        add(identity + '.radius', metric, v[f'{col}{r}'], vf, '纵坡竖曲线表001', r, f'{col}{r}', 'm')
        add(identity + '.length', 'vertical_curve_length', length, vf, '纵坡竖曲线表001', r,
            f'F{r},H{r},I{r}', 'm', derivation=f'2 × F{r}；I{r} − H{r} 为三位小数桩号复核')
        vertical.append(dict(id=identity, row=r, length=length, station_length=finish-start))
    for i in range(len(points)-1):
        r = 6 + i * 2; a, b = points[i:i+2]; col = 'J' if f'J{r}' in v else 'K'
        grade, length = float(v[f'{col}{r}']), float(v[f'L{r}'])
        identity = 'G' + str(i+1)
        add(identity + '.grade', 'max_grade', grade, vf, '纵坡竖曲线表001', r, f'{col}{r}', '%')
        add(identity + '.spacing', 'min_grade_length', length, vf, '纵坡竖曲线表001', r, f'L{r}', 'm')
        grades.append(dict(id=identity, grade=grade, derived_grade=(b[1]-a[1])/(b[0]-a[0])*100,
                           spacing=length, station_spacing=b[0]-a[0]))
    if abs(points[-1][0] - end) > 1e-6 or field('211纵坡表示形式') != '0|%':
        raise ValueError('工程终点或纵坡单位与设计表不一致。')
    # Do not assert global normal/ice/bridge/exception conditions or infer site altitude from design elevations.
    design = {'schema_version': 2, 'case_id': 'liu-qili-real-tables-v1',
        'title': '道路设计表', 'mode': 'ACTUAL',
        'description': '直曲表与纵坡竖曲线表的真实设计参数。60 km/h来自纬地PRJ；表格长度单位m、纵坡%。平曲线长度含两端缓和段。未确认的适用条件保持未知；来源说明书存在模板矛盾，详见资料核对记录。',
        'conditions': {'design_speed_kmh': int(speed), 'length_unit': 'm'},
        'provenance': {'conditions.design_speed_kmh': basis('FILE_DECLARED', pp.name + '：304计算车速=60；SHA256=' + pf['sha256']),
                       'conditions.length_unit': basis('FILE_DECLARED', hp.name + '：直曲表001!F3:L3；' + vp.name + '：纵坡竖曲线表001!C4:G4/L4')},
        'measurements': items}
    from detail_checks import catalog
    design['detail_settings'] = {'enabled':[m['id'] for m in catalog()['modules']], 'facts':{
        c['id']+'.length':{'spiral_in_m':round(c['transition_in'],6), 'circular_length_m':round(c['circular'],6),
            'spiral_out_m':round(c['transition_out'],6), 'circular_radius_m':c['radius'], 'basic_spiral_pair':True,
            'evidence_note':f'直曲表001!M{c["row"]}:Q{c["row"]}；ZH/HY/YH/HZ桩号差'} for c in horizontal}}
    design['detail_settings']['facts'].update({g['id']+'.spacing':{'grade_percent':g['grade'],'evidence_note':'纵坡竖曲线表001中同一坡段的纵坡与坡长'} for g in grades})
    normalized = normalize_design(design)
    def check(label, actual, reference, tolerance, detail=''):
        difference = abs(actual-reference)
        rows.append(dict(label=label, actual=actual, reference=reference, difference=difference,
                         tolerance=tolerance, outcome='MATCH' if difference <= tolerance else 'MISMATCH', detail=detail))
    cad_curves = {c['curve_id']: c for c in cad['curves']}
    if len(cad_curves) != 8:
        raise ValueError('当前CAD案例曲线数量变化，停止旧映射。')
    for a in horizontal:
        c = cad_curves[a['id']]
        check(a['id'] + ' 半径：表格 / CAD', a['radius'], c['radius_raw'], 1e-6, 'CAD对象 ' + c['handle'])
        check(a['id'] + ' 圆弧长度：YH−HY / CAD', a['circular'], c['arc_length_raw'], 0.001,
              '按路线连通顺序与桩号对应；桩号精度0.001m。CAD原文件未声明单位，仅比较数值一致性。')
        check(a['id'] + ' 平曲线长度：表格J列 / HZ−ZH', a['length'], a['hz']-a['zh'], 0.001)
        check(a['id'] + ' 圆弧起点：HY / CAD累计距离', a['hy'], c['route_distance_start_raw'], 0.001)
    for a in vertical:
        check(a['id'] + ' 竖曲线长度：2T / 终起桩号差', a['length'], a['station_length'], 0.001)
    for a in grades:
        check(a['id'] + ' 纵坡：表格 / 高差÷桩距', a['grade'], a['derived_grade'], 1e-8)
        check(a['id'] + ' 坡长：L列 / 变坡点桩号差', a['spacing'], a['station_spacing'], 1e-6)
    zdm = [[float(n) for n in line.split()[:3]] for line in zp.read_text(encoding='gb18030').splitlines()[2:] if line.strip()]
    if len(zdm) != len(points):
        raise ValueError('ZDM与表格的控制点数量不一致。')
    for i, (a, b) in enumerate(zip(zdm, points), 1):
        for j, name in enumerate(('桩号', '高程', '半径')):
            check(f'控制点{i} {name}：ZDM / 表格', a[j], b[j], 1e-7)
    check('路线终点：PRJ / 纵坡表', end, points[-1][0], 1e-6)
    audit = {'schema_version': 1, 'profile': PROFILE, 'design_sha256': normalized['content_sha256'],
             'archive_sha256': inventory['archive_sha256'], 'cad_source': cad['source'], 'cloud_calls': 0,
             'sources': [dict(file_name=p.name, path=str(p), sha256=f['sha256'], archive_member=f['archive_member'])
                         for f,p in ((hf,hp),(vf,vp),(pf,pp),(zf,zp),(df,dp))],
             'summary': dict(measurements=len(items), metrics=dict(Counter(m['metric'] for m in items)),
                             horizontal_curves=8, vertical_curves=10, grade_segments=11, route_length_m=end),
             'checks': rows,
             'conflicts': [
                 '施工图说明（毕业设计（三）PDF第3页/印刷1页）同页出现5805.421m与3374.248m、不同起终点地名；本次采用相互一致的PRJ及设计表桩号。',
                 '同页说明写竖曲线4处、最大半径7000m；纵坡设计表与ZDM为10处、最大6000m。保留矛盾，不据此改写设计表。'],
             'limits': ['同源设计数据相互一致不等于规范标准答案已独立复核。',
                        'CAD只对本案例已解析平面图的8个普通圆弧作数值对照；未读取新纵断面DWG。',
                        '60km/h是工程文件声明；正常条件、冰雪、路段类型、例外和适用海拔仍未确认。',
                        '本记录没有判定道路合规，也没有将未确认条件自动填为是/否。'],
             'horizontal_geometry': horizontal}
    return normalized, audit


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source-root', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--cad-snapshot', type=Path, required=True, help='该固定模板对应的早期 CAD JSON 快照')
    parser.add_argument('--cad-file', type=Path, required=True, help='快照所记录的原 DXF 文件')
    parser.add_argument('--reader-packages', type=Path)
    args = parser.parse_args()
    if args.reader_packages:
        sys.path.insert(0, str(args.reader_packages.resolve()))
    raw = json.loads(args.cad_snapshot.read_text(encoding='utf-8'))
    cad = raw.get('case', raw)
    if sha256(args.cad_file.read_bytes()).hexdigest() != cad['source']['sha256']:
        raise ValueError('所选 DXF 与 CAD 快照的文件摘要不一致。')
    normalized, audit = convert(args.source_root, cad)
    audit['cad_file'] = str(args.cad_file.resolve())
    args.output.mkdir(parents=True, exist_ok=True)
    for name, data in (('真实设计参数-v2.json', normalized['design']), ('资料一致性核对.json', audit)):
        (args.output/name).write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False), encoding='utf-8')
    (args.output/'真实设计参数.csv').write_text(export_csv(normalized['design']), encoding='utf-8-sig', newline='')
    print(json.dumps({'measurements': len(normalized['design']['measurements']),
                      'source_checks': len(audit['checks']),
                      'mismatches': sum(c['outcome'] != 'MATCH' for c in audit['checks']),
                      'design_sha256': normalized['content_sha256']}, ensure_ascii=False))


if __name__ == '__main__':
    main()
