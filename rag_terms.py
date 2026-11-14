"""Versioned Chinese engineering lexicon and deterministic query metadata."""
import re

VERSION='road-terms-v1'
METRICS={'horizontal_radius':'圆曲线半径','horizontal_curve_length':'平曲线长度','max_grade':'最大纵坡',
         'min_grade_length':'最小坡长','crest_radius':'凸形竖曲线半径','sag_radius':'凹形竖曲线半径','vertical_curve_length':'竖曲线长度'}
LEXICON=sorted(set(METRICS.values())|{'圆曲线','平曲线','竖曲线','凹形','凸形','坡长','纵坡','坡度','变坡点','缓和曲线','回旋线',
 '一般值','极限值','设计速度','超高','小转角','转角','高原','海拔','积雪','冰冻','桥梁','桥头','隧道','路段','上坡','下坡','正常条件',
 '曲线半径','基础表值','适用条件','公路','道路','弯道','排水','直线','长度','附注','表格'},key=len,reverse=True)

def tokens(text):
    text=text.lower();result=[];pos=0
    while pos<len(text):
        match=next((term for term in LEXICON if text.startswith(term,pos)),None)
        if match:result.append(match);pos+=len(match);continue
        m=re.match(r'\d+(?:\.\d+)+|\d+(?:\.\d+)?|[a-z]+(?:/[a-z]+)?',text[pos:])
        if m:result.append(m[0]);pos+=len(m[0]);continue
        if '\u3400'<=text[pos]<='\u9fff':
            if pos+1<len(text) and '\u3400'<=text[pos+1]<='\u9fff':result.append(text[pos:pos+2])
        pos+=1
    return result

def parse_query(question):
    q=question.strip();metrics=[]
    if re.search('凹形|凹曲线',q):metrics.append('sag_radius')
    if re.search('凸形|凸曲线',q):metrics.append('crest_radius')
    if re.search('竖曲线',q):
        if '长度' in q:metrics.append('vertical_curve_length')
        elif not metrics and '半径' in q:metrics.extend(['crest_radius','sag_radius'])
    if re.search('平曲线.*长|平面.*弯道.*长|两端.*缓和|中间圆曲线|回旋线|缓和曲线',q):metrics.append('horizontal_curve_length')
    if re.search('坡长|变坡点',q):metrics.append('min_grade_length')
    if re.search('纵坡|坡度|积雪|高原',q):metrics.append('max_grade')
    if not metrics and re.search('半径|圆曲线|弯道|转弯',q):metrics.append('horizontal_radius')
    clauses=re.findall(r'(?<!\d)\d+\.\d+\.\d+(?:\.\d+)?(?!\d)',q)
    speeds=[]
    for pattern in [r'(\d{2,3})\s*(?:km\s*/\s*h|公里\s*/\s*小时|公里每小时|千米每小时)',
                    r'设计速度\s*(?:为|是|=|：|:)?\s*(\d{2,3})',r'每小时\s*(\d{2,3})\s*公里']:
        speeds.extend(int(v) for v in re.findall(pattern,q,re.I))
    return {'metrics':list(dict.fromkeys(metrics)),'clause_ids':list(dict.fromkeys(clauses)),
            'design_speeds_kmh':sorted(set(speeds)),
            'in_scope':bool(metrics or clauses or re.search('规范适用|资料来源|设计速度|一般值|极限值|超高',q)),
            'lexicon_version':VERSION}
