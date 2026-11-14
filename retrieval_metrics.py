"""Question-level metrics with explicit in-scope and refusal denominators."""
from statistics import mean

def metrics(rows):
    inside=[r for r in rows if r['required_ids']]
    outside=[r for r in rows if not r['required_ids']]
    full=sum(r['complete'] for r in inside)
    refused=sum(r['status']=='OUT_OF_SCOPE' and r['status_ok'] for r in outside)
    return {'total_questions':len(rows),'in_scope_questions':len(inside),'out_of_scope_questions':len(outside),
        'direct_recall_macro':mean(r['recall_at_5'] for r in inside) if inside else None,
        'evidence_recall_macro':mean(r['evidence_recall'] for r in inside) if inside else None,
        'complete_evidence_numerator':full,'complete_evidence_denominator':len(inside),
        'complete_evidence_rate':full/len(inside) if inside else None,
        'refusal_numerator':refused,'refusal_denominator':len(outside),
        'out_of_scope_refusal_rate':refused/len(outside) if outside else None}
