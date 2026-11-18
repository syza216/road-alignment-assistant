"""Pair longitudinal CAD annotations in table coordinates, retaining WCS evidence."""
import math
import re

NUMBER = r'[+-]?\d+(?:\.\d+)?'
GRADE_HEADER = re.compile(r'(?:坡度|纵坡|grade)(?:\(%\)|%)?', re.I)
LENGTH_HEADER = re.compile(r'(?:坡长|length)(?:\(m\)|m)?', re.I)
COMBINED = re.compile(r'(?:坡度|纵坡|grade)(?:\(%\)|%)?[/,、与和]*(?:坡长|length)(?:\(m\)|m)?', re.I)
GRADE_VALUE = re.compile(r'(?:纵坡|坡度|grade|i)[=:]('+NUMBER+r')%', re.I)
LENGTH_VALUE = re.compile(r'(?:坡长|length|L)[=:]('+NUMBER+r')(?:m)?', re.I)


def localize(texts, clean):
    markers = [t for t in texts if COMBINED.fullmatch(clean(t['text'])) or
               GRADE_HEADER.fullmatch(clean(t['text'])) or GRADE_VALUE.match(clean(t['text']))]
    angles = {round(t.get('text_angle_deg', 0), 3) % 360 for t in markers}
    if len(angles) > 1:
        return None
    if not angles:
        return texts
    angle = math.radians(angles.pop())
    if not angle:
        return texts
    c, s = math.cos(angle), math.sin(angle)
    return [t | {'table_xy': (round(x*c+y*s, 7), round(-x*s+y*c, 7))}
            for t in texts for x,y in [t['insert_wcs'][:2]]]


def headings(texts, clean, pos, height):
    rows = [t for t in texts if COMBINED.fullmatch(clean(t['text']))]
    grades = [t for t in texts if GRADE_HEADER.fullmatch(clean(t['text']))]
    lengths = [t for t in texts if LENGTH_HEADER.fullmatch(clean(t['text']))]
    def aligned(g, l):
        x,y = pos(g)
        lx,ly = pos(l)
        h = max(height(g),height(l))
        return abs(x-lx) <= 2*h and .4*h < abs(y-ly) <= 10*h
    for g in grades:
        candidates = [l for l in lengths if aligned(g,l)]
        if len(candidates) != 1:
            continue
        l = candidates[0]
        if sum(aligned(other,l) for other in grades) != 1:
            continue
        x,y = pos(g)
        lx,ly = pos(l)
        rows.append(g | {'table_xy': (max(x,lx),(y+ly)/2), 'row_levels':(y,ly), 'length_heading':l})
    return rows


def table_values(header, texts, next_x, clean, pos, height):
    x,y = pos(header)
    h = height(header)
    band = [t for t in texts if x+2*h < pos(t)[0] < next_x and abs(pos(t)[1]-y) <= 6*h]
    numbers = [(t,clean(t['text'])) for t in band]
    grade = [(t,pos(t)[1]) for t,v in numbers if re.fullmatch(NUMBER+r'%?',v) and abs(float(v.rstrip('%')))<=100]
    length = [(t,pos(t)[1]) for t,v in numbers if re.fullmatch(NUMBER+r'(?:\('+NUMBER+r'\))?m?',v,re.I) and float(re.match(NUMBER,v)[0])>0]
    if 'row_levels' in header:
        a,b = header['row_levels']
        tol=min(.6*h,abs(a-b)/3)
        return [t for t,v in grade if abs(v-a)<=tol], [t for t,v in length if abs(v-b)<=tol]
    near_g=[t for t,v in grade if .45*h<v-y<2*h]
    near_l=[t for t,v in length if .45*h<y-v<2*h]
    if near_g or near_l:
        return near_g,near_l
    # Infer wider spacing only with two aligned columns on a single pair of rows.
    gs=[(t,v) for t,v in grade if 2*h<=v-y<=5*h]
    ls=[(t,v) for t,v in length if 2*h<=y-v<=5*h]
    if min(len(gs),len(ls))<2:
        return [],[]
    for values in (gs,ls):
        ys=[v for _,v in values]
        if max(ys)-min(ys)>.5*h:
            return [],[]
    if abs(gs[0][1]+ls[0][1]-2*y)>h:
        return [],[]
    columns=[pos(t)[0] for t,_ in gs if sum(abs(pos(t)[0]-pos(l)[0])<2*h for l,_ in ls)==1]
    if not columns or max(columns)-min(columns)<2*h:
        return [],[]
    return [t for t,_ in gs],[t for t,_ in ls]


def declared_pairs(texts, clean, pos, height):
    pairs, singles, lengths = [], [], []
    invalid=0
    for t in texts:
        value=clean(t['text'])
        # Exporters may prefix a station or put the length before the grade.
        # Both numbers must be named and occur exactly once in that record.
        grade_tokens=list(GRADE_VALUE.finditer(value))
        length_tokens=list(LENGTH_VALUE.finditer(value))
        if grade_tokens and length_tokens:
            if len(grade_tokens)==len(length_tokens)==1:
                percent=float(grade_tokens[0][1])
                length=float(length_tokens[0][1])
                if abs(percent)<=100 and length>0:
                    pairs.append((t,percent,t,length))
                    continue
            invalid+=1
            continue
        g=GRADE_VALUE.match(value)
        length_pattern=r'(?:坡长|length)[=:]('+NUMBER+r')m?'
        if g:
            if abs(float(g[1]))>100:
                continue
            tail=value[g.end():].lstrip(',;，、')
            if not tail:
                singles.append((t,float(g[1])))
            else:
                invalid+=1
        else:
            l=re.fullmatch(length_pattern,value,re.I)
            if l and float(l[1])>0:
                lengths.append((t,float(l[1])))
    def close(g,l):
        gx,gy=pos(g)
        lx,ly=pos(l)
        h=max(height(g),height(l))
        return abs(gx-lx)<=2*h and abs(gy-ly)<=6*h
    missing=invalid
    for g,percent in singles:
        choices=[(l,value) for l,value in lengths if close(g,l)]
        if len(choices)==1 and sum(close(other,choices[0][0]) for other,_ in singles)==1:
            pairs.append((g,percent,*choices[0]))
        else:
            missing+=1
    pairs.sort(key=lambda pair:(-pos(pair[0])[1],pos(pair[0])[0]))
    return pairs,missing
