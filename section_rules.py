"""Source-bound checks for labelled, normal two-lane standard sections."""
from decimal import Decimal
from html import escape
import re

STANDARD_SHA = '51eda3788aa1939df57196a1b426ddea480ea35bbc659ffddc5a099f4c74c709'
STANDARD_DOCUMENT = 'doc-' + STANDARD_SHA[:24]
WIDTHS = {60: (3.50, .75, .75), 80: (3.75, 1.50, .75)}
MINIMUMS = {60: (.25, .50), 80: (.75, .50)}
RULES = (
    ('车道宽度', '表 6.2.1', 33, '正常双车道，60 km/h：3.50 m；80 km/h：3.75 m。'),
    ('硬路肩、土路肩宽度', '表 6.4.1', 35, '二级公路正常断面，60 km/h：硬、土路肩均 0.75 m；80 km/h：分别 1.50 m、0.75 m。另列受限最小值。'),
    ('正常路拱坡度', '6.5.4', 36, '二级公路的正常双向路拱，每侧横坡不小于 1.5%。表中核对图上的百分比。'),
    ('直线路段硬路肩横坡', '6.5.5 第1款', 36, '通常与同侧车道横坡相同。设拦水带且纵坡平缓时另按条文。'),
    ('直线路段土路肩横坡', '6.5.5 第4款', 37, '同侧硬路肩横坡小于 3% 时增加 1 或 2 个百分点，否则取相同值。'),
    ('路基总宽组成', '6.1.3 第1款', 32, '普通双车道断面，图示路基总宽应等于两条车道及两侧路肩宽度之和。'),
)
# Verified page regions, expressed as fractions of the exact registered PDF page.
SOURCE_ANCHORS = {
    '6.1.3 第1款': ('section-6.1.3-1', (.095, .656, .890, .776)),
    '表 6.2.1': ('section-6.2.1', (.093, .136, .874, .264)),
    '表 6.4.1': ('section-6.4.1', (.091, .300, .873, .707)),
    '6.5.4': ('section-6.5.4', (.090, .737, .891, .785)),
    '6.5.5 第1款': ('section-6.5.5-1', (.090, .801, .891, .870)),
    '6.5.5 第4款': ('section-6.5.5-4', (.091, .186, .891, .267)),
}
NORMAL_TITLE = re.compile(r'一般[填挖]方路基|斜坡地段路基')
COMPONENTS = ('土路肩', '硬路肩', '行车道', '行车道', '硬路肩', '土路肩')
NUMBER = re.compile(r'\d+(?:\.\d+)?')


def section_url(page, reference):
    entry_id, _ = SOURCE_ANCHORS[reference]
    return f'/documents?document={STANDARD_DOCUMENT}&page={page}&entry={entry_id}'


def rule_html():
    rows = ''.join(
        f'<tr><th>{escape(title)}</th><td>{escape(scope)}</td><td><a target="_blank" rel="noopener" href="{section_url(page, clause)}">'
        f'{escape(clause)} · PDF {page} / 印刷 {page - 10}</a></td></tr>'
        for title, clause, page, scope in RULES
    )
    return '<div class="scroll"><table><tr><th>检查项</th><th>取值</th><th>规范原页</th></tr>' + rows + '</table></div>'


def normal_sections(texts, dimensions, clean, evidence, unit):
    """Match one centreline and one ordered row of labelled component pairs."""
    def xy(text):
        return text['insert_wcs'][:2]

    roles = [t for t in texts if clean(t['text']) in COMPONENTS]
    titles = [t for t in texts if NORMAL_TITLE.fullmatch(clean(t['text']))]
    numbers = [t for t in texts if NUMBER.fullmatch(clean(t['text']))]
    percentages = [t for t in texts if clean(t['text']).endswith('%')
                   and NUMBER.fullmatch(clean(t['text'])[:-1])]
    centres = [t for t in texts if clean(t['text']) in ('道路中心线', '路线中心线')]
    sections = []
    for title in titles:
        tx, ty = xy(title)
        h = title['height_raw']
        nearby = [t for t in centres if abs(xy(t)[0]-tx) <= 8*h and 0 < xy(t)[1]-ty <= 25*h]
        if not nearby:
            continue
        axis = min(nearby, key=lambda t: xy(t)[1])
        x0, y0 = xy(axis)
        cx = x0 + len(clean(axis['text']))*axis['height_raw']/2
        band = sorted((t for t in roles if abs(xy(t)[0]-cx) <= 16*h
                       and h <= y0-xy(t)[1] <= 7*h), key=xy)
        if tuple(clean(t['text']) for t in band) != COMPONENTS or not xy(band[2])[0] < cx < xy(band[3])[0]:
            continue
        result = {'label': title['text'], 'evidence': [evidence(title), evidence(axis)], 'sides': []}
        for side, indices in (('左侧', (2, 1, 0)), ('右侧', (3, 4, 5))):
            labels = [band[i] for i in indices]
            picked = []
            for label in labels:
                x, y = xy(label)
                matches = [p for p in percentages if abs(xy(p)[0]-x) <= h
                           and .5*h < y-xy(p)[1] <= 3*h]
                picked.append(matches[0] if len(matches) == 1 else None)
            slopes = [{'value': float(clean(p['text'])[:-1]), 'evidence': [evidence(p), evidence(label)]}
                      if p else None for p, label in zip(picked, labels)]
            widths, edge = side_widths(dimensions, numbers, labels, cx, y0, h, side, unit, clean, evidence)
            result['sides'].append({'side': side, 'widths': widths, 'slopes': slopes, 'edge': edge})
        left, right = [side['edge'] for side in result['sides']]
        if left is not None and right is not None:
            totals = [d for d in dimensions if abs(d['span'][0]-left) <= .3*h
                      and abs(d['span'][1]-right) <= .3*h and y0 < d['row_y'] <= y0+14*h]
            if len(totals) == 1:
                result['total_width'] = {'value': round(totals[0]['value'], 6), 'evidence': totals[0]['evidence']}
        if any(any(s['widths']) or any(s['slopes']) for s in result['sides']):
            sections.append(result)
    return sections


def side_widths(dimensions, numbers, labels, centre, y0, height, side, unit, clean, evidence):
    direction = -1 if side == '左侧' else 1
    lane = []
    for d in dimensions:
        low, high = d['span']
        inner, outer = (high, low) if direction < 0 else (low, high)
        mid = (low+high)/2
        if (abs(inner-centre) <= 1.5*height and abs(mid-labels[0]['insert_wcs'][0]) <= .38*(high-low)
                and .4*height <= d['row_y']-y0 <= 9*height):
            lane.append((d, inner, outer))
    if len(lane) != 1:
        return [None, None, None], None
    dim, inner, outer = lane[0]
    widths = [{'value': round(dim['value'], 6), 'evidence': [*dim['evidence'], evidence(labels[0])]}]
    unit_factor = {'m': 1., 'cm': .01, 'mm': .001}[unit]
    scale = abs(outer-inner)*unit_factor/dim['value']
    # Exploded dimensions must extend the same dimension chain at its known scale.
    shoulders = []
    for label in labels[1:]:
        nearby = []
        for number in numbers:
            x, y, *_ = number['insert_wcs']
            if number['type'] == 'TEXT':
                x += len(clean(number['text']))*number['height_raw']/4
            raw = float(clean(number['text']))
            if raw <= 0 or abs(y-dim['row_y']) > .45*height:
                continue
            expected = outer+direction*raw*scale/2
            if abs(x-expected) <= .55*height and abs(x-label['insert_wcs'][0]) <= 5*height:
                nearby.append((number, raw))
        if len(nearby) != 1:
            return widths+[None, None], None
        number, raw = nearby[0]
        shoulders.append({'value': round(raw*unit_factor, 6), 'evidence': [evidence(number), evidence(label)]})
        outer += direction*raw*scale
    return widths+shoulders, outer


def compare(sections, speed):
    rows = []

    def add(section, side, observed, rule_index, expected, operator, unit, minimum=None, peers=()):
        if observed is None:
            return
        value = Decimal(str(observed['value']))
        targets = tuple(Decimal(str(x)) for x in expected)
        meets = value >= targets[0] if operator == '≥' else value in targets
        if meets:
            status = '达到要求'
        elif minimum is not None and value >= Decimal(str(minimum)):
            status = '低于一般值，达到受限最小值'
        else:
            status = '低于最小值' if minimum is not None else '与本项要求有差异'
        _, clause, page, _ = RULES[rule_index]
        rows.append({'section': section['label'], 'side': side, 'rule': RULES[rule_index][0], 'value': float(value),
                     'unit': unit, 'operator': operator, 'targets': list(expected), 'minimum': minimum,
                     'status': status, 'meets': meets, 'clause': clause, 'pdf_page': page, 'printed_page': page-10,
                     'source_url': section_url(page, clause), 'evidence': observed['evidence']+list(peers)+section['evidence']})

    for section in sections:
        if section.get('total_width'):
            parts = [part for side in section['sides'] for part in side['widths']]
            total = sum(Decimal(str(part['value'])) for part in parts)
            add(section, '全幅', section['total_width'], 5, (float(total),), '=', 'm',
                peers=[ref for part in parts for ref in part['evidence']])
        for side in section['sides']:
            mark = side['side']
            lane, hard, soil = side['widths']
            name = mark+'车道'
            add(section, name, lane, 0, (WIDTHS[speed][0],), '=', 'm')
            add(section, mark+'硬路肩', hard, 1, (WIDTHS[speed][1],), '≥', 'm', MINIMUMS[speed][0])
            add(section, mark+'土路肩', soil, 1, (WIDTHS[speed][2],), '≥', 'm', MINIMUMS[speed][1])
            lane, hard, soil = side['slopes']
            add(section, name, lane, 2, (1.5,), '≥', '%')
            if lane:
                add(section, mark+'硬路肩', hard, 3, (lane['value'],), '=', '%', peers=lane['evidence'])
            if hard:
                slope = Decimal(str(hard['value']))
                acceptable = (slope+1,slope+2) if slope < 3 else (slope,)
                add(section, mark+'土路肩', soil, 4, tuple(map(float,acceptable)), '=', '%', peers=hard['evidence'])
    return rows
