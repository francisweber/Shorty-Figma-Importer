"""Bridge existing content/asset contracts into raw-hierarchy leaf bindings.

No section geometry, page tree or output emitter is consumed here.
"""
from copy import deepcopy
from pathlib import Path
from ..output_contract import read_file,parse_json,digest
from ..normalize import compact_runs
from .data_providers import extract_o_data,extract_p_data
from .captured_content import svg_content,text_content,apply_style_bindings
from .hierarchy import atomic_component,atomic_slots,captured_subtree,key_for


def enrich_compact_peers(nodes,compact,mapping):
    """Use only an existing explicit peer contract, after exact style/ref equality."""
    refs={n['id']:n for n in compact['nodes']};decisions=[]
    for entry in mapping['instances'].values():
        for binding in entry.get('texts',{}).values():
            if 'peerNodeId'not in binding:continue
            id,peer=binding['nodeId'],binding['peerNodeId'];old,other=refs[id],refs[peer]
            if nodes[id].get('segments'):continue
            if [r[2:] for r in old['runs']]!=[r[2:] for r in other['runs']] or old.get('vars')!=other.get('vars'):
                raise ValueError('Explicit compact peer style differs')
            runs=compact_runs(old);rich=nodes[peer].get('segments')
            if len(runs)!=1 or not rich or len(rich)!=1 or nodes[id]['characters']!=old['text']:
                raise ValueError('Unverified compact/rich peer binding')
            segment={**deepcopy(rich[0]),**runs[0]}
            nodes[id]['segments']=[segment]
            nodes[id]['resolvedVariableModes']=deepcopy(nodes[peer].get('resolvedVariableModes',{}))
            nodes[id]['compactPeerOrigin']={'nodeId':peer,'origin':'explicit-project-style-reuse; not a newly captured override'}
            decisions.append({'nodeId':id,'peerNodeId':peer,'rule':'existing-explicit-compact-peer-style'})
    return decisions


def existing_bindings(project,source,snapshot_path,spec,image_ids):
    read=lambda p:parse_json(read_file(project,p))
    result={'svg':{},'leaves':{},'instances':{},'values':{},'roles':{},'assets':{},'resources':{},'evidence':[], 'headings':[]}
    def evidence(path):
        if path not in result['evidence']:result['evidence'].append(path)
    # Existing O/P providers already validate field roles, masters and asset references.
    content=extract_p_data(project,Path('figma/importer'))
    for asset in content.assets:
        result['svg'][asset.node_id]={'component':'composition-svg','data':{'alt':''},'svg':{
            'snapshot':asset.snapshot,'nodeId':asset.node_id,'masterId':asset.master_id,'file':asset.source_file,'sha256':asset.sha256,'field':'src','dimensionFields':['width','height']}}
    form=read(spec['formContract']);controls=read(spec['controlContract']);donor=read(spec['donorModel'])
    for path in (spec['formContract'],spec['controlContract'],spec['donorModel'],'figma/comparison/phase-k/import-manifest.json','figma/comparison/phase-o/import-manifest.json','figma/comparison/phase-p/import-manifest.json','figma/contacts-composition-contract.json'):
        evidence(path)
    provided={i.instance:i for i in content.instances}
    field_entries=[(id,b)for id,b in form['children'].items() if b.get('data')=='accepted-inputs']
    if len(field_entries)!=1:raise ValueError('Ambiguous existing field collection')
    id,binding=field_entries[0];component,instance=binding['component'],binding['instance']
    expected=list(controls['design']['agencyControlByNode'])
    if set(source.metadata(id,'children')['value'])!=set(expected):raise ValueError('Field collection coverage changed')
    data=deepcopy(donor['instances'][instance]['data'])
    for field in provided[instance].fields:data[field.path[0]]=deepcopy(field.value)
    original=read('figma/input-source.json');old_fields=[n for n in original['nodes'] if n['parent']==id]
    current_order=source.metadata(id,'children')['value'];field_refs=read('figma/comparison/phase-k/import-manifest.json')['fields']
    if len(data['fields'])!=len(old_fields) or {n['id']for n in old_fields}!=set(current_order):raise ValueError('Ambiguous field order')
    per_node=dict(zip([n['id']for n in old_fields],data['fields']))
    for node in old_fields:
        if source.nodes[node['id']].get('main')!=node.get('main'):raise ValueError('Field master changed')
        text_id=field_refs[node['id']]['textNodeId'];text=source.nodes[text_id]['characters']
        if not isinstance(text,str):raise ValueError('Missing current field label')
        per_node[node['id']]['placeholder']=text
    data['fields']=[per_node[node]for node in current_order]
    result['leaves'][id]={'component':component,'instance':instance,'style':{},'atomic':atomic_slots(source,id,{'fields':expected})}
    result['instances'][instance]={'component':component,'data':data,'assets':[]}
    for key,value in donor['values'].items():
        if key.startswith(('--agency-input-','--phase-m-','--phase-o-action-')):result['values'][key]=value
    for r in donor['resources']:
        if r['path'].startswith('components/'+component+'/'):result['resources'][r['path']]=r['source']
    result['form']=form['source']['nodeId']
    result['submit']=form['action']['instanceId']
    # Reuse existing static action contracts; only content, style bindings and assets.
    for path in spec['actionMappings']:
        mapping=read(path);evidence(path)
        for instance,entry in mapping['instances'].items():
            if entry['component']!='composition-static-action':continue
            data=deepcopy(entry['data']);label_binding=entry['texts']['label'];_,data['label']=text_content(project,label_binding)
            text_id=label_binding['nodeId'];owner=text_id
            while owner in source.nodes and (source.nodes[owner].get('main') or {}).get('id')!=form['action']['mainId']:owner=source.nodes[owner]['parent']
            if owner not in source.nodes:raise ValueError('Action has no existing master boundary')
            _,target,size=svg_content(project,entry['svg']);data.update(iconSrc=target,iconWidth=size[0],iconHeight=size[1])
            style={};box={'style':style,'origins':[]}
            bindings=[{**b,'target':'action'} for b in mapping.get('styleBindings',[]) if b['property'].startswith('--composition-action-')]
            apply_style_bindings({'action':box},project,bindings)
            result['leaves'][owner]={'component':entry['component'],'instance':instance,'style':style,
                'atomic':atomic_component(source,owner,{k:source.nodes[owner]['main'][k]for k in ('id','key')})}
            result['instances'][instance]={'component':entry['component'],'data':data,'assets':[target]}
            result['assets'][target]=(entry['svg']['file'],entry['svg']['nodeId'])
            for r in mapping['resources']:
                if r['path'].startswith('components/'+entry['component']+'/'):result['resources'][r['path']]=r['source']
    # Existing submit appearance, exported as a disabled native submit button in the isolated copy.
    action=form['action'];instance=next(b['instance']for b in form['children'].values()if b.get('data')=='static-action')
    item=deepcopy(donor['instances'][instance]);component=item['component']
    for field in provided[instance].fields:item['data'][field.path[0]]=deepcopy(field.value)
    result['leaves'][action['instanceId']]={'component':component,'instance':instance,'style':{},'atomic':atomic_component(source,action['instanceId'],{k:source.nodes[action['instanceId']]['main'][k]for k in ('id','key')})}
    result['instances'][instance]=item
    for asset in content.assets:
        if asset.target in item['assets']:result['assets'][asset.target]=(asset.source_file,asset.node_id)
    for r in donor['resources']:
        if r['path'].startswith('components/'+component+'/'):result['resources'][r['path']]=r['source']
    # Explicit fixed marker roles are data selections from the existing mapping, not layout trees.
    mapping=read(spec['markerMapping']);evidence(spec['markerMapping'])
    for name in spec['markerInstances']:
        text=mapping['instances'][name]['texts']['text']['nodeId'];parent=source.nodes[text]['parent']
        if any(source.metadata(parent,k).get('value')!='FIXED'for k in ('layoutSizingHorizontal','layoutSizingVertical')):raise ValueError('Marker is not an explicitly fixed box')
        result['roles'][parent]={'kind':'fixed-box'}
    # Only a free-layout group of the declared, known media master is eligible.
    for id,n in source.nodes.items():
        children=source.metadata(id,'children').get('value',[])
        if n['type']!='FRAME' or source.metadata(id,'layoutMode').get('value')!='NONE' or not children:continue
        if not all(source.nodes[c].get('main') and all(source.nodes[c]['main'].get(k)==v for k,v in spec['mediaMaster'].items()) for c in children):continue
        covered=captured_subtree(source,id)
        for c in covered:
            node=source.nodes[c]
            if node['type'] not in ('FRAME','INSTANCE','RECTANGLE') or source.metadata(c,'reactions').get('value') or (node['type']=='RECTANGLE' and c not in image_ids):raise ValueError('Media scope contains unmapped content or behavior')
            result['roles'][c]={'kind':'local-media','root':c==id}
    contacts=read('figma/contacts-composition-contract.json')
    def headings(n):
        if n.get('kind')=='heading':result['headings'].append(n['titleNodeId'])
        for c in n.get('children',{}).values():headings(c)
    headings(contacts['tree'])
    peer=read(spec['peerMapping']);evidence(spec['peerMapping'])
    for entry in peer['instances'].values():
        if 'title'in entry.get('texts',{}):result['headings'].append(entry['texts']['title']['nodeId'])
    return result
