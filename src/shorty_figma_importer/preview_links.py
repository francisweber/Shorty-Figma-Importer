"""Hash-bound preview anchors over explicit existing item/section identities."""
import re
from .output_contract import read_file,parse_json,digest


def bind_preview_links(project,path,navigation,available):
    raw=read_file(project,path);config=parse_json(raw)
    if config.get('version')!=1 or config.get('scope')!='preview' or not isinstance(config.get('bindings'),list):raise ValueError('Invalid preview link contract')
    items=navigation['data']['items']+navigation['data']['actions']
    records=navigation['interactions']
    if len(records)!=len(items) or len({r['nodeId'] for r in records})!=len(records):raise ValueError('Ambiguous navigation item references')
    by_node={r['nodeId']:(r,item) for r,item in zip(records,items)}
    ids=set();bound=set();semantics={}
    for index,b in enumerate(config['bindings']):
        if set(b)!={'item','section','id','target'} or not re.fullmatch(r'[a-z][a-z0-9-]*',b['id']) or b['target']!='#'+b['id'] or b['id'] in ids or b['item'] in bound or b['section'] in semantics:
            raise ValueError('Invalid or duplicate preview anchor')
        if b['item'] not in by_node:raise ValueError('Preview link item is not in the mapped navigation')
        if b['section'] not in available:raise ValueError('Preview anchor section is not imported')
        record,item=by_node[b['item']]
        if record['status']=='confirmed' or 'url'in item:raise ValueError('Preview binding must not replace a confirmed project target')
        ids.add(b['id']);bound.add(b['item'])
        item.update(status='confirmed',url=b['target'],targetScope='preview')
        proof={'path':path,'sha256':digest(raw),'keys':['bindings',index,'target']}
        record.update(status='confirmed',target=b['target'],evidence=proof,targetScope='preview',reason='Explicit preview-only binding to an imported section; not a Figma/product URL')
        semantics[b['section']]=b['id']
    return semantics
