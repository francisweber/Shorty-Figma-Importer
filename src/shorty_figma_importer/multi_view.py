"""Confirmed multi-capture states over the existing Composition/Fluid model.

No template/layout emitter: every state is resolved by the existing Fluid
resolver. Snapshot pins and correspondence pins are rechecked before output.
"""
from copy import deepcopy
import re
from .output_contract import parse_json,read_file,digest,json_bytes
from .normalize import load_snapshot
from .layout_resolution import index_nodes


def correspondence_pin(target, base_source, base_node, source, node, reason):
    return digest(json_bytes([target,base_source,base_node,source,node,reason]))


def bind_views(model, project, path):
    raw=read_file(project,path);spec=parse_json(raw)
    if (spec.get('format')!='shorty-responsive-views' or spec.get('version')!=1
            or set(spec)!={'format','version','sources','views','unresolved'}):raise ValueError('Invalid responsive views contract')
    nodes=index_nodes(model['root']);sources={};evidence=[]
    for proof in spec['sources']:
        if proof['id']in sources or proof['kind']!='snapshot':raise ValueError('Ambiguous responsive source')
        content=read_file(project,proof['path'])
        if digest(content)!=proof['sha256']:raise ValueError('Responsive source checksum changed')
        snapshot=load_snapshot(project/proof['path'],payload=content)
        if snapshot.source['fileKey']!=proof['figma']['fileKey']or snapshot.source['pageId']!=proof['figma']['pageId']:raise ValueError('Responsive Figma identity changed')
        from .adapters.hierarchy import captured_subtree
        captured_subtree(snapshot,snapshot.source['nodeId'])
        if proof['figma']['revision']['id']!=snapshot.source.get('versionId'):raise ValueError('Unverified responsive revision claim')
        sources[proof['id']]=snapshot;evidence.append(proof)
    seen=set();previous=-1;states=[]
    for view in spec['views']:
        if set(view)!={'id','minWidth','reason','origin','values','overrides'}:raise ValueError('Invalid responsive state')
        if (not re.fullmatch(r'[a-z][a-z0-9-]*',view['id']) or view['id']in seen or type(view['minWidth'])is not int
                or not 0<=view['minWidth']<=7680 or view['minWidth']<=previous or not view['reason'] or view['origin']not in ('figma-range','project')):raise ValueError('Invalid responsive transition')
        if previous==-1 and view['minWidth']!=0:raise ValueError('Responsive states need a zero-width base')
        seen.add(view['id']);previous=view['minWidth']
        from .fluid_layout import TOKEN,LENGTH
        if not isinstance(view['values'],dict)or any(not TOKEN.fullmatch(k)or not isinstance(v,str)or not LENGTH.fullmatch(v)for k,v in view['values'].items()):raise ValueError('Invalid responsive shared lengths')
        state=deepcopy(view)
        for target,entry in view['overrides'].items():
            if (target not in nodes or nodes[target]['kind']in ('component','message','excluded')
                or set(entry)!={'baseSnapshot','baseNode','snapshot','nodeId','reason','pin','intent','style'}):raise ValueError('Invalid responsive target')
            base=sources[entry['baseSnapshot']];source=sources[entry['snapshot']]
            if entry['baseNode']not in base.nodes or entry['nodeId']not in source.nodes:raise ValueError('Missing responsive correspondence')
            if not any(o['snapshot']==entry['baseSnapshot'] and entry['baseNode']in o['nodes'] for o in nodes[target]['origins']):raise ValueError('Responsive target differs from base origin')
            expected=correspondence_pin(target,base.sha256,entry['baseNode'],source.sha256,entry['nodeId'],entry['reason'])
            if expected!=entry['pin'] or not entry['reason']:raise ValueError('Stale/unconfirmed responsive correspondence')
            if not isinstance(entry['intent'],dict)or not isinstance(entry['style'],dict):raise ValueError('Invalid responsive declarations')
            if entry['intent'].get('scrollInline'):nodes[target].setdefault('attrs',{})['data-fluid-scroll']='inline'
            for prop,value in entry['style'].items():
                if not (re.fullmatch(r'--[a-z][a-z0-9-]*',prop)or prop=='text-align')or not isinstance(value,str)or any(c in value for c in ';{}<>\n\r')or 'url('in value:raise ValueError('Unsafe responsive style')
        states.append(state)
    if len(states)<2:raise ValueError('Multi-view requires at least two responsive states')
    proof={'id':'mapping:'+path,'kind':'mapping','path':path,'sha256':digest(raw),'version':'responsive-views-v1'}
    current={p['id']:p for p in model['evidence']}
    for p in [*evidence,proof]:
        if p['id']in current and current[p['id']]!=p:raise ValueError('Responsive evidence collision')
        current[p['id']]=p
    model['evidence']=list(current.values());model['mappings'].append(proof['id'])
    model['frontend']['responsiveViews']={'contract':proof,'sources':[p['id']for p in evidence],
        'states':states,'unresolved':deepcopy(spec['unresolved']),'designApproval':False}


def resolve_views(model):
    """Resolve every state against one tree with the shared Fluid implementation."""
    from .fluid_layout import resolve
    profile=model['frontend']['responsiveViews'];result=[]
    for state in profile['states']:
        clone=deepcopy(model);nodes=index_nodes(clone['root']);clone['values'].update(state['values'])
        for target,entry in state['overrides'].items():
            clone['frontend']['fluidLayout']['nodes'][target]=deepcopy(entry['intent'])
            nodes[target]['style'].update(entry['style'])
        records=resolve(clone)['nodes'];rules={}
        for key,record in records.items():
            selector=nodes[key]['selector']+'[data-frontend-container]'
            css={}
            for prop,value in record['effective'].items():
                # State parameters cannot leak through a single global :root.
                css[prop]=re.sub(r'var\((--[a-z][a-z0-9-]*)\)',lambda m:clone['values'].get(m[1],m[0]),value)
            rules[selector]=css
        result.append({'id':state['id'],'minWidth':state['minWidth'],'rules':rules})
    # Reset properties removed by a later state, rather than inheriting stale
    # media placement / order / fixed dimensions from the previous CSS cascade.
    universe={}
    for state in result:
        for selector,css in state['rules'].items():universe.setdefault(selector,set()).update(css)
    for state in result:
        for selector,css in state['rules'].items():
            for prop in sorted(universe[selector]-set(css)):
                # A longhand reset must not erase the current state's gap
                # shorthand (vertical stacks would otherwise lose all spacing).
                css[prop]=css.get('gap','initial') if prop in ('row-gap','column-gap') else 'initial'
    return result


def collapse_neutral(model, policy):
    """Project preparation only: collapse provably neutral unary flow wrappers."""
    intents=policy['fluidLayout']['nodes'];protected=set(policy.get('semantics',{}))|{entry['node'] for entry in policy.get('interactions',[])};removed=[]
    def walk(n):
        n['children']=[walk(c)for c in n.get('children',[])]
        intent=intents.get(n['key'],{})
        if (n['key']not in protected and len(n['children'])==1 and not n.get('style') and intent.get('role')=='container'
            and all(model['values'].get(p)=='0px' for p in intent.get('padding',[]))
            and intent.get('block',{}).get('mode')=='intrinsic'
            and intent.get('arrangement')=='stack' and intent.get('align','start') in ('start','stretch')
            and intent.get('justify','start') in ('start','space-between')
            and not any(k in intent for k in ('localMedia','aspect','order','span','hidden','scrollInline'))):
            child=n['children'][0];other=intents.get(child['key'],{})
            if other.get('role')=='container'and other.get('inline')==intent.get('inline')and other.get('block')==intent.get('block'):
                for proof in n['origins']:
                    if proof not in child['origins']:child['origins'].append(deepcopy(proof))
                removed.append({'removed':n['key'],'retained':child['key'],'origins':n['origins'],'reason':'Neutral unary natural-height wrapper, no visual style or semantic role'})
                intents.pop(n['key']);return child
        return n
    model['root']['children']=[walk(c)for c in model['root']['children']]
    return removed
