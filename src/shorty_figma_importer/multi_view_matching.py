from collections import Counter
from functools import lru_cache
import re

def propose(a,b,roots):
    @lru_cache(None)
    def descendants(view,id):
        ns=a if view==0 else b;n=ns[id]
        return [id]+[i for c in n.get('children',[])for i in descendants(view,c)]
    def visible(view,id):
        ns=a if view==0 else b
        while id in ns:
            if ns[id].get('visible')is False:return False
            id=ns[id].get('parent')
        return True
    @lru_cache(None)
    def fingerprint(view,id):
        ns=a if view==0 else b;n=ns[id];tokens=[]
        if n['type']=='TEXT':return ('TEXT',re.sub(r'\s+',' ',n['characters']).strip())
        for i in descendants(view,id):
            c=ns[i]
            if not visible(view,i):continue
            if c['type']=='TEXT':tokens.append('T:'+re.sub(r'\s+',' ',c['characters']).strip())
            for p in c.get('fills',[]):
                if p.get('type')=='IMAGE':tokens.append('I:'+p['imageHash'])
        if not tokens:
            tokens=['M:'+ns[i]['main']['id']for i in descendants(view,id)if ns[i].get('main')]
        if not tokens:return None
        return (n['type'],*sorted(tokens))
    pairs=dict(roots);used=set(pairs.values());basis={i:'explicit-section/root-reference'for i in pairs}
    def ancestor(id):
        seen=set()
        while id in a and id not in seen:
            seen.add(id)
            if id in pairs:return id
            id=a[id].get('parent')
        return None
    for _ in range(20):
        progress=False
        for id,n in a.items():
            if id in pairs or not visible(0,id):continue
            parent=ancestor(n.get('parent'));fp=fingerprint(0,id)
            if not parent or not fp:continue
            candidates=[j for j in descendants(1,pairs[parent])if j not in used and visible(1,j)and fingerprint(1,j)==fp]
            direct=[j for j in candidates if b[j].get('parent')==pairs.get(n.get('parent'))]
            if len(direct)==1:candidates=direct
            if len(candidates)==1:
                pairs[id]=candidates[0];used.add(candidates[0]);basis[id]='unique-content/media-in-matched-parent-context';progress=True
        if not progress:break
    return pairs,basis
