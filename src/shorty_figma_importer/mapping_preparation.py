"""Conservative raw-capture proposals; never treat a proposal as project approval."""
from copy import deepcopy
from pathlib import Path

from .adapters.hierarchy import key_for, captured_subtree, atomic_component
from .adapters.captured_content import text_content, apply_style_bindings
from .asset_resolver import AssetStore
from .materialize import schema_value
from .composition import PROPERTY
from .normalize import load_snapshot
from .output_contract import digest, json_bytes, parse_json, read_file
from .section_preflight import Review, run_section_preflight
from .project_import import write_new

ERRORS = (ValueError, KeyError, TypeError, IndexError, AttributeError, OSError, StopIteration, RecursionError)
STATES = ('derivable', 'confirmation-required', 'not-derivable')


def analyze(project, capture_path, library_path, *, supplements=()):
    """No config/model/mapping reads. The input ledger is the A/B isolation proof."""
    project = Path(project)
    review = Review(project)
    raw_bytes = review.read(capture_path); raw = parse_json(raw_bytes)
    source = load_snapshot(project/capture_path, payload=raw_bytes)
    library = parse_json(review.read(library_path))
    if (not isinstance(library,dict) or set(library)-{'format','version','text','media','masters'} or
            library.get('format')!='shorty-mapping-library' or type(library.get('version')) is not int or library['version']!=1):
        raise ValueError('Unsupported generic mapping library')
    records = {n['id']:n for n in raw['nodes']}
    if source.source['nodeId'] not in records:
        raise ValueError('Capture root is missing')
    sid = 'snapshot:'+capture_path
    proof = {'id':sid,'kind':'snapshot','path':capture_path,'sha256':digest(raw_bytes),
             'figma':{'fileKey':source.source['fileKey'],'pageId':source.source['pageId'],
                      'revision':{'status':'unavailable','id':None}}}
    captures=[(capture_path,source)]
    proofs=[proof]
    for path in sorted(set(supplements)):
        if path==capture_path:continue
        content=review.read(path);other=load_snapshot(project/path,payload=content)
        if any(other.source.get(k)!=source.source.get(k) for k in ('fileKey','pageId')):
            raise ValueError('Supplementary capture identity differs from selected page')
        captures.append((path,other))
        proofs.append({'id':'snapshot:'+path,'kind':'snapshot','path':path,'sha256':digest(content),
                       'figma':deepcopy(proof['figma'])})
    # No inference of a verified server revision from a timestamp or content hash.
    proposals, bindings, fragments = [], [], []
    resources=[]
    for definition in [library.get('text'),library.get('media'),*library.get('masters',[])]:
        if definition is None:continue
        for resource in definition.get('resources',[]):
            content=review.read(resource['source'])
            if digest(content)!=resource['sha256']:raise ValueError('Library resource checksum mismatch: '+resource['source'])
            if resource not in resources:resources.append(resource)
    components={r['path'] for r in resources}
    children={key:[] for key in records}
    for key,n in source.nodes.items():
        if n['parent'] in children:children[n['parent']].append(key)
    ordered={}; bad_order={}
    for key,n in source.nodes.items():
        listed=source.metadata(key,'children')
        if not children[key]:ordered[key]=[];continue
        value=listed.get('value')
        if listed['availability']=='captured' and isinstance(value,list) and len(value)==len(set(value)) and set(value)==set(children[key]):
            ordered[key]=value
        else:bad_order[key]='Captured child order is missing or differs from parent references'
    # Validate the parent graph independently of any proposed mappings.
    for key in records:
        seen=set();at=key
        while at in source.nodes:
            if at in seen:raise ValueError('Cyclic captured parent graph: '+key)
            seen.add(at);at=source.nodes[at]['parent']
    reachable=set()
    def cover(key):
        if key in reachable:return
        reachable.add(key)
        for c in children[key]:cover(c)
    cover(source.source['nodeId'])

    def refs(ids):return [{'fileKey':source.source['fileKey'],'nodeId':i} for i in ids]
    def finding(code, ids, category, cause, action):
        review.add(code, ids[0], 'mapping-preparation', category, 'warning', cause, action, subjects=ids, figma=refs(ids))
    def propose(kind,ids,state,structure=None,candidates=(),basis=(),uncertainty=(),decision=None):
        item={'id':kind+'-'+digest(json_bytes(ids))[:20], 'kind':kind,'nodes':ids,'state':state,
              'confirmed':False,'structure':structure,'bindings':list(candidates),'basis':list(basis),
              'uncertainties':list(uncertainty),'requiredDecision':decision}
        proposals.append(item);return item
    def base_binding(key, kind, node):
        return {'id':key+'-'+kind,'kind':kind,'confirmed':False,'snapshot':sid,'nodeId':node}
    def metadata_model(instance,component,data):
        if f'components/{component}/{component}.json' not in components:
            raise ValueError('Generic library has no component metadata')
        return {'instances':{instance:{'component':component,'data':data,'assets':[]}},'resources':resources}

    hidden=set()
    for key in reachable:
        at=key
        while at in source.nodes:
            if source.metadata(at,'visible').get('value') is False:
                hidden.add(key);break
            at=source.nodes[at]['parent']
    for key in sorted(reachable):
        node=source.nodes[key]; fact=records[key]; model_key=key_for(key); instance=model_key+'-content'
        if key in hidden:
            propose('visibility',[key],'not-derivable',basis=['captured hidden node/ancestor'],uncertainty=['Hidden content needs an explicit exclusion or variant rule.'])
            continue
        if key in bad_order:
            finding('mapping.order-unavailable',[key],'source',bad_order[key], 'Ordered children must be captured; never use flat JSON order as a substitute.')
        if node['type'] in ('FRAME','GROUP','SECTION','COMPONENT') and children[key]:
            mode=source.metadata(key,'layoutMode')
            known=mode.get('value') in ('HORIZONTAL','VERTICAL') and key in ordered
            propose('boundary',[key],'confirmation-required',
                    {'root':model_key,'kind':'container','orderedChildren':[key_for(c) for c in ordered.get(key,[])],
                     'layoutMode':mode.get('value')}, basis=['captured parent/child references', 'Auto Layout' if known else 'structural container only'],
                    uncertainty=['A canvas container is not proof of an HTML section or reusable business component.'],
                    decision='Confirm boundary and component role; retain ordinary layout containers where appropriate.')
        if node['type']=='INSTANCE':
            main=node.get('main')
            matches=[m for m in library.get('masters',[]) if main and m.get('master')=={k:main.get(k) for k in ('id','key')}]
            if len(matches)>1:
                propose('component',[key],'not-derivable',basis=['captured main reference'],uncertainty=['Ambiguous registered master'],decision='Resolve duplicate master registrations.')
            elif len(matches)==1:
                try:
                    atomic_component(source,key,matches[0]['master'])
                    propose('component',[key],'confirmation-required',{'component':matches[0]['component'],'instance':instance,'atomicMaster':main},
                            basis=['exact registered master identity','complete captured subtree'],uncertainty=['Slots and behavior still require their explicit component contract.'])
                except ERRORS as exc:
                    propose('component',[key],'not-derivable',basis=['captured main reference'],uncertainty=[str(exc)])
            else:
                propose('component',[key],'confirmation-required',{'master':main,'variantProperties':source.metadata(key,'variantProperties')},
                        basis=['captured instance type and main reference'],uncertainty=['No generic Shorty master/slot registration'],decision='Select or register the component and its slots.')
        if node['type']=='TEXT':
            definition=library.get('text')
            if definition is None:
                propose('text',[key],'not-derivable',uncertainty=['No registered text component contract']);continue
            try:
                candidates=[]
                for candidate_path,candidate_source in captures:
                    candidate=candidate_source.nodes.get(key)
                    if not candidate or candidate['type']!='TEXT' or not candidate['runs']:continue
                    if isinstance(node['characters'],str) and candidate['characters']!=node['characters']:
                        raise ValueError('Captured text differs across exact-node supplementary sources')
                    candidates.append((candidate_path,candidate_source,candidate))
                if not candidates:raise ValueError('Missing captured formatted text runs')
                # Different run facts across captures remain a source conflict; no newest/first guess.
                if len({json_bytes(n['runs']) for _,_,n in candidates})!=1:
                    raise ValueError('Captured text formatting differs across exact-node sources')
                text_path,text_source,text_node=candidates[0]
                text_sid='snapshot:'+text_path
                runs=text_node['runs']
                if not runs or len(runs)!=1:raise ValueError('Missing or mixed text runs need an explicit formatted-text contract')
                run=runs[0]
                if run['fontName']['family']!=definition['fontFamily']:
                    raise ValueError('Captured font differs from registered text contract')
                _,value=text_content(project,{'snapshot':text_path,'nodeId':key,'mode':'captured'})
                component=definition['component'];data=deepcopy(definition.get('defaults',{}))
                if definition['field'] in data:raise ValueError('Generic defaults may not replace captured text')
                mm=metadata_model(instance,component,data)
                schema_value(mm,project,mm['instances'][instance],[definition['field']],value)
                text=base_binding(model_key,'text',key);text.update(snapshot=text_sid,instance=instance,field=[definition['field']],expected={'present':False})
                specs=[];drafts=[]
                for style in definition['styles']:
                    if not PROPERTY.fullmatch(style['property']):raise ValueError('Invalid registered CSS property')
                    spec={'snapshot':text_path,'nodeId':key,'target':model_key,'property':style['property'],
                          'path':['segments',0,*style['path']],'convert':style['convert']};specs.append(spec)
                    b=base_binding(model_key+'-'+style['property'],'style',key)
                    b.update(snapshot=text_sid,target=model_key,property=style['property'],sourcePath=spec['path'],convert=style['convert'],expected={'present':False});drafts.append(b)
                temp={model_key:{'origins':[], 'style':{}}}
                apply_style_bindings(temp,project,specs)
                fragment={'key':model_key,'kind':'container','style':{},'origins':[{'snapshot':sid,'nodes':[key]}],
                          'geometry':{p:source.metadata(key,p)['value'] for p in ('x','y','width','height')},
                          'attrs':{'data-layout-key':model_key},'selector':'[data-layout-key="'+model_key+'"]',
                          'children':[{'key':instance,'kind':'component','component':component,'instance':instance,
                                       'geometry':{p:source.metadata(key,p)['value'] for p in ('x','y','width','height')},
                                       'origins':[{'snapshot':sid,'nodes':[key]}]}]}
                source_values={'text':value,'style':temp[model_key]['style']}
                proposed = propose('text',[key],'derivable',{'component':component,'instance':instance,'target':model_key},[text,*drafts],
                        ['captured uniform text run','registered neutral text contract','existing text/style/schema validators'],
                        ['No heading, business role or interaction inferred.'],decision=None)
                proposed['sourceValues']=source_values
                fragments.append({'root':fragment,'instances':{instance:mm['instances'][instance]}})
                bindings.extend([text,*drafts])
            except ERRORS as exc:
                state='not-derivable' if isinstance(exc,KeyError) or str(exc).startswith('Missing captured') or not isinstance(node.get('characters'),str) else 'confirmation-required'
                propose('text',[key],state,basis=['captured TEXT node'],uncertainty=[str(exc)],decision='Supply missing formatted text facts or select a compatible text-run contract.')
                finding('mapping.text-unavailable',[key],'source',str(exc),'Use captured formatting or a supported explicit text contract; do not flatten mixed formatting.')
        paints=source.metadata(key,'fills').get('value',[])
        image_hint=isinstance(paints,list) and any(isinstance(p,dict) and p.get('type')=='IMAGE' for p in paints)
        export=source.details.get('exports',{}).get(key)
        if image_hint or export:
            try:
                if not export:raise ValueError('Captured image fill has no pinned original export')
                definition=library.get('media')
                if definition is None:raise ValueError('No generic media component registered')
                base=export.get('pathBase','capture')
                if base not in ('capture','project'):raise ValueError('Unsupported export path base')
                path=export['file'] if base=='project' else (Path(capture_path).parent/export['file']).as_posix()
                content=review.read(path)
                fmt=export['file'].rsplit('.',1)[-1];size=export['sizePx'];sha=export['sha256']
                target=AssetStore(project).stage(content,file_format=fmt,expected_sha256=sha,size=size)
                component=definition['component'];data=deepcopy(definition.get('defaults',{}));mm=metadata_model(instance,component,data)
                for field,value in zip(('src','width','height'),(target,*size)):schema_value(mm,project,mm['instances'][instance],[field],value)
                b=base_binding(model_key,'media',key);b.update(nodeType=node['type'],instance=instance,
                    fields={f:[f] for f in ('src','width','height')},expected={f:{'present':False} for f in ('src','width','height')},expectedAssets=[],
                    asset={'source':path,'sha256':sha,'format':fmt,'size':size})
                propose('media',[key],'confirmation-required',{'component':component,'instance':instance},[b],
                        ['captured export identity','existing AssetStore/schema validation'],['Export placement, crop, alt text and atomic subtree coverage must be confirmed.'],
                        'Confirm use of this export and its placement; never substitute by filename similarity.')
                bindings.append(b)
            except ERRORS as exc:
                propose('media',[key],'not-derivable',basis=['captured image/export reference'],uncertainty=[str(exc)])
                finding('mapping.media-unavailable',[key],'assets',str(exc),'Capture an explicit original asset reference and export proof; no replacement images.')

    def shape(key,active=()):
        if key in active or key in bad_order:raise ValueError('Unverified recursive child structure')
        n=source.nodes[key];main=n.get('main') or {}
        return [n['type'],main.get('key') or main.get('id'),source.metadata(key,'layoutMode').get('value'),
                [shape(c,(*active,key)) for c in ordered.get(key,[])]]
    for parent,items in sorted(ordered.items()):
        groups=[];group=[];last=None
        for child in items:
            try:
                # Repetition of containers/instances, never a universal grouping of adjacent text labels.
                signature=shape(child) if child not in hidden and source.nodes[child]['type'] in ('FRAME','GROUP','INSTANCE') else None
            except ERRORS:signature=None
            if signature is not None and signature==last:group.append(child)
            else:
                if len(group)>1:groups.append(group)
                group=[child] if signature is not None else [];last=signature
        if len(group)>1:groups.append(group)
        for group in groups:
            mode=source.metadata(parent,'layoutMode').get('value')
            hug=all(source.metadata(k,'layoutSizingHorizontal').get('value')=='HUG' for k in group)
            layout='horizontal' if mode=='HORIZONTAL' and hug else 'list' if mode=='VERTICAL' else None
            same_master=all(source.nodes[k].get('main') and source.nodes[k]['main']==source.nodes[group[0]].get('main') for k in group)
            widths=[source.metadata(k,'width') for k in group]
            derived_text={p['nodes'][0] for p in proposals if p['kind']=='text' and p['state']=='derivable'}
            leaf_paths=[];unbound=[]
            def fields(node_id,path):
                if node_id in derived_text:leaf_paths.append(path+[0]);return
                if not ordered.get(node_id):unbound.append(node_id);return
                for offset,child in enumerate(ordered[node_id]):fields(child,[*path,offset])
            fields(group[0],[])
            repeated_fields={'field'+str(i):path for i,path in enumerate(leaf_paths)}
            proposed_repeat = propose('repeat',[parent,*group],'confirmation-required',
                    {'parent':key_for(parent),'items':[key_for(k) for k in group],'layout':layout,'variableReferenceWidths':widths,
                     'masterEqual':same_master,'contract':'shorty-section-components/v2',
                     'repeat':{'field':'items','parent':key_for(parent),'items':[key_for(k) for k in group],'fields':repeated_fields,**({'layout':layout} if layout else {})}},
                    basis=['contiguous captured child order','recursive structural equality without names/text/reference dimensions',
                           'explicit Auto Layout' if mode in ('HORIZONTAL','VERTICAL') else 'axis not captured'],
                    uncertainty=['Structural equality does not prove equal resolved styles or business semantics.',
                                 'Leaf roles, section boundary and responsive project profile are not inferred.'],
                    decision='Confirm repeat scope and leaf roles, then validate the complete explicit contract with the existing compiler.')
            proposed_repeat['unboundPrototypeLeaves']=unbound
    if len(reachable)!=len(records):
        finding('mapping.outside-root',sorted(set(records)-reachable),'source','Captured nodes outside selected root were not classified.','Select another explicit root if these nodes belong to the requested page.')
    for path,sha in review.inputs.items():
        if digest(read_file(project,path))!=sha:raise ValueError('Mapping analysis input changed: '+path)
    return {'format':'shorty-mapping-preparation','version':1,'approval':False,'mode':'capture-only',
            'source':proof,'supplementaryCaptures':proofs[1:],'library':{'path':library_path,'sha256':review.inputs[library_path]},
            'proposals':proposals,'bindingDraft':{'format':'shorty-confirmed-bindings','version':1,'sources':proofs,'bindings':bindings,'preserve':[]},
            'compositionFragments':fragments,'diagnostics':list(review.findings.values()),
            'inputs':[{'path':p,'sha256':sha} for p,sha in sorted(review.inputs.items())],
            'summary':{state:sum(p['state']==state for p in proposals) for state in STATES}}


def protect_confirmed(result, model, contract=None):
    """Known decisions take precedence; this only annotates proposals, never changes them."""
    existing={}; layouts={}
    def visit(n):
        if n['kind']=='component':
            for origin in n.get('origins',[]):
                for node in origin['nodes']:existing.setdefault(node,[]).append({'component':n['component'],'instance':n['instance']})
        if n['kind']!='component':
            for origin in n.get('origins',[]):
                for node in origin['nodes']:layouts.setdefault(node,[]).append({'key':n['key'],'kind':n['kind']})
        for child in n.get('children',[]):visit(child)
    visit(model['root'])
    by_node={}
    for b in (contract or {}).get('bindings',[]):
        if b.get('confirmed') is True:by_node.setdefault(b['nodeId'],[]).append(b['id'])
    exceptions=deepcopy((contract or {}).get('preserve',[]))
    for proposal in result['proposals']:
        if proposal['kind']=='boundary' and proposal['nodes'][0] in layouts:
            proposal['existingLayoutDecision']={'status':'preserved','nodes':layouts[proposal['nodes'][0]]}
        protected=[item for node in proposal['nodes'] for item in existing.get(node,[])]
        protected_bindings=sorted({bid for node in proposal['nodes'] for bid in by_node.get(node,[])})
        if protected or protected_bindings:
            previous=proposal.get('existingDecision',{'components':[],'bindings':[]})
            proposal['existingDecision']={'status':'preserved',
                'components':sorted({json_bytes(p):p for p in [*previous['components'],*protected]}.values(),key=json_bytes),
                'bindings':sorted(set(previous['bindings'])|set(protected_bindings))}
            proposed=(proposal.get('structure') or {}).get('component')
            if proposed and protected and any(p['component']!=proposed for p in protected):
                proposal['conflict']={'status':'review-required','reason':'Generic component proposal differs from existing project component; project mapping wins.'}
    existing_keys={(b['nodeId'],b['kind'],b.get('property')) for b in (contract or {}).get('bindings',[]) if b.get('confirmed') is True}
    result['bindingDraft']['bindings']=[b for b in result['bindingDraft']['bindings'] if (b['nodeId'],b['kind'],b.get('property')) not in existing_keys]
    result['protectedExceptions']=sorted({json_bytes(p):p for p in [*result.get('protectedExceptions',[]),*exceptions]}.values(),key=json_bytes)
    return result


def mapping_summary(result):
    lines=['Mapping preparation: '+result['mode'],str(result['summary']),
           'All proposals remain unconfirmed. No import or design approval.']
    groups={}
    for p in result['proposals']:
        if p['requiredDecision'] and not p.get('existingDecision') and not p.get('existingLayoutDecision'):
            groups.setdefault(p['requiredDecision'],[]).extend(p['nodes'])
    lines += ['Bundled decisions:'] + [question+' ('+str(len(set(nodes)))+' source nodes)' for question,nodes in sorted(groups.items())]
    if result.get('preview', {}).get('path'):
        lines.append('Preview file: ' + result['preview']['path'])
    if 'preflight' in result:lines.append('Existing input preflight: '+result['preflight']['status'])
    return '\n'.join(lines)+'\n'


def run_mapping_preparation(root,capture,library,output,*,with_confirmed=False,supplements=()):
    root=Path(root).resolve(strict=True);output=Path(output);parent=output.parent.resolve(strict=True);destination=parent/output.name
    if destination.is_relative_to(root) or root.is_relative_to(destination) or output.is_symlink():
        raise ValueError('Mapping preparation output must be new and outside the inspected project')
    destination.mkdir(mode=0o700)
    result=analyze(root,capture,library,supplements=supplements)
    if with_confirmed:
        from .config import load_project
        config=load_project(root,inspection=True)
        ledger={e['path']:e['sha256'] for e in result['inputs']}
        for path in ('shorty.figma.json','shorty.config.json'):
            ledger[path]=digest(read_file(root,path))
        for name,entry in config.data['compositions'].items():
            try:
                content=read_file(root,entry['model']);ledger[entry['model']]=digest(content);model=parse_json(content)
                if {e['figma']['fileKey'] for e in model['evidence'] if e['kind']=='snapshot'}!={result['source']['figma']['fileKey']}:
                    continue
                contract=None
                if 'materialization'in entry:
                    content=read_file(root,entry['materialization']);ledger[entry['materialization']]=digest(content);contract=parse_json(content)
                protect_confirmed(result,model,contract)
            except ERRORS as exc:
                result['diagnostics'].append({'id':digest(json_bytes(['mapping.existing-input-invalid',name,entry['model']]))[:20], 'code':'mapping.existing-input-invalid','area':name,'layer':'mapping-preparation',
                    'category':'configuration','severity':'warning','cause':str(exc),'nextStep':'Inspect this area; other areas continue.',
                    'requiredDecision':None,'figma':[],'subjects':[entry['model']]})
        result['inputs']=[{'path':p,'sha256':sha} for p,sha in sorted(ledger.items())]
        result['mode']='with-confirmed'
        # Reuse the area checker and its strict validation/diagnostics, not a new import path.
        _,preflight=run_section_preflight(root,destination/'preflight')
        result['preflight']=preflight
        result['diagnostics'].extend(preflight['diagnostics'])
        if preflight['status'] in ('passed','decision-required') and 'import' in config.data:
            from .project_import import import_project, preview_path
            preview=import_project(load_project(root),output=destination/'preview')
            result['preview']={'status':'validated' if preflight['status']=='passed' else 'validated-with-open-decisions','path':preview_path(preview,destination),'approval':False}
        else:
            result['preview']={'status':'not-checked','reason':'Confirmed inputs/preflight or configured import profile required'}
    for record in result['inputs']:
        if digest(read_file(root,record['path']))!=record['sha256']:
            raise ValueError('Mapping input changed during preparation: '+record['path'])
    for proposal in result['proposals']:
        if proposal.get('conflict'):
            result['diagnostics'].append({'id':digest(json_bytes(['mapping.conflict',proposal['id']]))[:20],
                'code':'mapping.conflict','area':proposal['nodes'][0],'layer':'mapping-preparation','category':'configuration','severity':'warning',
                'cause':proposal['conflict']['reason'],'nextStep':'Keep existing project mapping; do not apply the generic replacement.',
                'requiredDecision':None,'figma':[{'fileKey':result['source']['figma']['fileKey'],'nodeId':n} for n in proposal['nodes']],
                'subjects':[proposal['id']]})
    decisions={}
    for proposal in result['proposals']:
        if proposal['requiredDecision'] and not proposal.get('existingDecision') and not proposal.get('existingLayoutDecision'):
            decisions.setdefault(proposal['requiredDecision'],[]).append(proposal['id'])
    result['decisions']=[{'question':q,'proposals':sorted(ids)} for q,ids in sorted(decisions.items())]
    # No disabled/manual path is modified. Proposal drafts are never installed in a project.
    result['compositionPreparation']={'format':'shorty-composition/v1 fragments',
        'fragmentCount':len(result['compositionFragments']), 'newMappingsApplied':False,
        'fullPageFromProposals':'not-checked',
        'reason':'Unconfirmed hierarchy/component/semantic decisions and a project layout profile remain prerequisites.'}
    result.setdefault('preview',{'status':'not-checked','reason':'Capture-only proposals are not an approved page mapping.'})
    result['diagnostics'].sort(key=lambda d:(d.get('area',''),d['code'],d.get('id','')))
    write_new(destination,'mapping-proposals.json',json_bytes(result))
    write_new(destination,'mapping-summary.txt',mapping_summary(result).encode())
    write_new(destination,'binding-draft.json',json_bytes(result['bindingDraft']))
    write_new(destination,'composition-preparation.json',json_bytes(result['compositionFragments']))
    return destination,result
