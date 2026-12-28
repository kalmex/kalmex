"""Deterministic deck fixtures shared by API and direct database checks."""
from copy import deepcopy
import json
import os
from pathlib import Path

KINDS = ['number', 'chart', 'list', 'table', 'action']


def layout(n=20):
    return {'schema': 1, 'widgets': [dict(id=f'widget_{i}', kind=KINDS[i % 5], metric='sample.' + KINDS[i % 5],
            x=(i % 2) * 6, y=(i // 2) * 3, w=6, h=3, tone='default') for i in range(n)]}


def broken():
    cases = []
    for key, value in [('kind','unknown'), ('metric','missing'), ('id','<script>window.deckScript=1</script>'),
                       ('tone','red'), ('x',-1), ('y',120), ('w',0), ('h',0), ('w',13), ('h',13),
                       ('x',12), ('x',True), ('y',1.5), ('w','6'), ('id',''), ('metric',None),
                       ('kind',{}), ('tone',[]), ('x',None), ('h',False)]:
        d=layout(1); d['widgets'][0][key]=value; cases.append((key+str(len(cases)),d))
    for key in ['metric','kind','x']:
        d=layout(1);del d['widgets'][0][key];cases.append(('missing_'+key,d))
    d=layout(2);d['widgets'][1]['x']=0;cases.append(('overlap',d))
    d=layout(2);d['widgets'][1]['id']=d['widgets'][0]['id'];cases.append(('duplicate',d))
    d=layout(1);d['widgets'][0]['html']='<script>window.deckScript=1</script>';cases.append(('html',d))
    cases += [('schema', {'schema':2,'widgets':[]}), ('too_many',layout(31)), ('shape',{'schema':1,'widgets':{}}),
              ('five_mb',{'schema':1,'widgets':[], 'text':'x' * (5 * 1024 * 1024)})]
    assert len(cases)==30
    return cases


DECK_HOME_REVIEW = Path(__file__).resolve().parents[2] / "supabase/migrations/20261212115000_deck_home_always_on.sql"


def needs_home_review():
    from db.migrate import with_review
    return DECK_HOME_REVIEW.is_file() and not with_review()


def evidence(name, result):
    if os.getenv('KALMEX_WRITE_EVIDENCE') == '1':
        path=Path(__file__).resolve().parents[2] / 'docs' / 'evidence' / 's26' / name
        path.write_text(json.dumps(result,indent=2)+'\n',encoding='utf-8')
