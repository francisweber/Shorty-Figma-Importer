"""Compose existing analysis, decisions, materialization, preflight and import stages.

Only isolated candidates are writable. This module contains no layout/render engine.
"""
from copy import deepcopy
from pathlib import Path
import shutil

from .approve import validate_project
from .config import load_project
from .mapping_preparation import analyze, protect_confirmed, mapping_summary
from .materialize import index, materialize
from .output_contract import (digest, json_bytes, parse_json, read_file)
from .preflight import DEFAULT_POLICY, decision_basis, load_preflight, validate_decisions
from .build_result import project_ignore
from .project_import import import_project, preview_path, source_inventory, write_new
from .section_preflight import ERRORS, Review, run_section_preflight


def save(root, path, value):
    """New content-addressed files only; never overwrite a different artifact."""
    raw=json_bytes(value);target=root/path
    if target.exists():
        if target.is_symlink() or read_file(root,path)!=raw:raise ValueError('Workflow file collision: '+path)
    else:write_new(root,path,raw)
    return path


def identity(binding):
    if binding['kind']=='style':return ('style',binding['target'],binding['property'])
    if binding['kind']=='text':return ('text',binding['instance'],*binding['field'])
    return ('media',binding.get('instance'))


def missing_required_text(project, model, binding):
    """Only classify missing, direct text fields. None means explicit review."""
    if binding['kind'] != 'text':
        return False
    instance = model['instances'][binding['instance']]
    if len(binding['field']) != 1:
        return None
    field = binding['field'][0]
    if field in instance['data']:
        return False  # A refresh is not needed to supply this field.
    component = instance['component']
    meta = next(r for r in model['resources'] if r['path'] == f'components/{component}/{component}.json')
    raw = read_file(project, meta['source'])
    if digest(raw) != meta['sha256']:
        raise ValueError('Component metadata checksum differs')
    schema = parse_json(raw)['dataSchema']
    # The leaf check cannot evaluate conditions or references on its parent.
    if set(schema) - {'$schema', '$id', 'type', 'title', 'description', 'default',
                      'properties', 'additionalProperties', 'required'}:
        return None
    return field in schema.get('required', [])


def binding_plan(project, config, proposals):
    """Retarget facts only to an existing, unique, empty, compatible leaf/owner.

    No new component, parent, semantic tag, layout or media use is inferred here.
    """
    planned=[];skipped=[];models={}
    proofs={e['id']:e for e in proposals['bindingDraft']['sources']}
    for name,entry in config.data['compositions'].items():
        try:
            model=parse_json(read_file(project,entry['model']));nodes=index(model['root']);models[name]=model
            contract=parse_json(read_file(project,entry['materialization'])) if 'materialization' in entry else {'bindings':[],'preserve':[]}
            protected={identity(b) for b in contract['bindings']}
            for binding in contract['bindings']:
                if binding.get('confirmed') is False:
                    proof=next(p for p in contract['sources'] if p['id']==binding['snapshot'])
                    planned.append({'composition':name,'binding':deepcopy(binding),'snapshot':proof,
                                    'automaticEligible':False,'required':missing_required_text(project,model,binding),'proposal':None})
            parents={c['key']:n for n in nodes.values() for c in n.get('children',[])}
            for proposal in proposals['proposals']:
                if proposal['kind']!='text' or proposal['state']!='derivable':continue
                source_id=proposal['nodes'][0];component=proposal['structure']['component']
                for raw in proposal['bindings']:
                    proof=proofs[raw['snapshot']]
                    matches=[e for e in model['evidence'] if e['kind']=='snapshot' and e['sha256']==proof['sha256'] and e['figma']['fileKey']==proof['figma']['fileKey'] and e['figma']['pageId']==proof['figma']['pageId']]
                    if len(matches)!=1:continue
                    snapshot=matches[0]
                    leaves=[n for n in nodes.values() if n['kind']=='component' and n['component']==component and
                            any(o['snapshot']==snapshot['id'] and o['nodes']==[source_id] for o in n.get('origins',[]))]
                    if len(leaves)!=1:continue
                    leaf=leaves[0];binding=deepcopy(raw);binding['snapshot']=snapshot['id']
                    if raw['kind']=='text':
                        data=model['instances'][leaf['instance']]['data']
                        if len(raw['field'])!=1 or raw['field'][0] in data:continue
                        binding['instance']=leaf['instance']
                    elif raw['kind']=='style':
                        owner=parents.get(leaf['key'])
                        if (not raw['property'].startswith('--') or owner is None or len(owner.get('children',[]))!=1
                                or not any(o['snapshot']==snapshot['id'] and o['nodes']==[source_id] for o in owner.get('origins',[]))
                                or raw['property'] in owner.get('style',{})):continue
                        binding['target']=owner['key']
                    else:continue
                    if identity(binding) in protected:continue
                    binding['id']='workflow-'+digest(json_bytes([name,identity(binding),snapshot['sha256'],source_id]))[:20]
                    binding['expected']={'present':False};binding['confirmed']=False
                    required=missing_required_text(project,model,binding)
                    planned.append({'composition':name,'binding':binding,'snapshot':snapshot,'proposal':proposal['id'],
                                    'automaticEligible':required is True,'required':required})
                    protected.add(identity(binding))
            protect_confirmed(proposals,model,contract)
        except ERRORS as exc:
            skipped.append({'composition':name,'cause':str(exc)})
    return planned,models,skipped


def install_bindings(project, config, changes):
    """Create a new existing-format binding contract; guards and compiler stay strict."""
    applied=[];failures=[]
    grouped={}
    for item in changes:grouped.setdefault(item['composition'],[]).append(item)
    for name,items in sorted(grouped.items()):
        entry=config.data['compositions'][name]
        try:
            model=parse_json(read_file(project,entry['model']))
            old=parse_json(read_file(project,entry['materialization'])) if 'materialization'in entry else {
                'format':'shorty-confirmed-bindings','version':1,'sources':[],'bindings':[],'preserve':[]}
            combined=deepcopy(old);proofs={p['id']:p for p in combined['sources']};existing={identity(b):b for b in combined['bindings']}
            seen_ids={b['id'] for b in combined['bindings']}
            accepted=[]
            for item in items:
                b=deepcopy(item['binding']);b['confirmed']=True;target=identity(b)
                if target in existing:
                    previous=existing[target]
                    if previous.get('confirmed') is False and {**previous,'confirmed':True}==b and item['origin']=='approved':
                        previous['confirmed']=True;accepted.append(item);continue
                    raise ValueError('Existing mapping/exception is protected: '+str(target))
                if b['id'] in seen_ids:raise ValueError('Duplicate binding ID: '+b['id'])
                snapshot=item['snapshot']
                if snapshot['id'] in proofs and proofs[snapshot['id']]!=snapshot:raise ValueError('Conflicting source proof')
                if snapshot not in model['evidence']:raise ValueError('Binding snapshot is not part of the existing Composition evidence')
                proofs[snapshot['id']]=snapshot;combined['bindings'].append(b);existing[target]=b;seen_ids.add(b['id']);accepted.append(item)
            combined['sources']=list(proofs.values())
            path='figma/workflow/bindings-'+digest(json_bytes(combined))+'.json'
            save(project,path,combined)
            # All combined bindings, source pins, types, local guards and exceptions are checked.
            _,audit=materialize(model,project,path)
            entry['materialization']=path
            applied += [{**item,'binding':{**item['binding'],'confirmed':True},'contract':path} for item in accepted]
        except ERRORS as exc:
            failures.append({'composition':name,'cause':str(exc)})
    return applied,failures


def consume_decisions(project, config, path):
    """Use the existing decision lifecycle/basis verification; never create approval."""
    reviewed=load_preflight(project,path,config.data)
    evidence={p['id']:p for p in reviewed['spec']['evidence']}
    changes=[];pending=[]
    for item in reviewed['spec']['decisions']:
        if item['status']!='approved':pending.append(item);continue
        if item['rule']['property']!='mapping.binding':raise ValueError('Unsupported approved workflow rule: '+item['rule']['property'])
        binding=deepcopy(item['rule']['value']);scope=item['scope']
        if (binding.get('nodeId') not in scope['nodes'] or binding.get('snapshot')!=scope['snapshot']
                or scope['snapshot'] not in item['evidence']):raise ValueError('Approved binding differs from its reviewed scope')
        changes.append({'composition':scope['composition'],'binding':binding,'snapshot':evidence[scope['snapshot']],
                        'origin':'approved','decision':item['id'],'basisSha256':reviewed['decisionBases'][item['id']]})
    return changes,pending,reviewed


def pending_spec(project, config, proposals, planned, carried=(), carried_evidence=()):
    """Existing JSON decision contract + existing basis hashes, no second approval DB."""
    evidence={p['id']:p for p in carried_evidence}
    evidence.update({p['id']:p for p in proposals['bindingDraft']['sources']})
    for name,entry in config.data['compositions'].items():
        if 'materialization'in entry:
            path=entry['materialization']
            try:content=read_file(project,path)
            except ERRORS:continue  # Area preflight reports the missing mapping independently.
            proof={'id':'mapping:'+path,'kind':'mapping','path':path,'sha256':digest(content),'version':'confirmed-bindings-1'}
            evidence[proof['id']]=proof
    path=proposals['library']['path'];proof={'id':'mapping:'+path,'kind':'mapping','path':path,'sha256':proposals['library']['sha256'],'version':'mapping-library-1'}
    evidence[proof['id']]=proof
    decisions=[]
    for plan in planned:
        snapshot=plan['snapshot'];evidence[snapshot['id']]=snapshot
        decisions.append({'id':plan['binding']['id'],'status':'proposed','origin':'derived',
            'scope':{'composition':plan['composition'],'snapshot':snapshot['id'],'nodes':[plan['binding']['nodeId']]},
            'reason':'Unique existing empty target; raw text/style and component schema must pass the existing materializer.',
            'evidence':sorted(evidence),'rule':{'property':'mapping.binding','value':plan['binding']}})
    # Structural questions are bundled, not interpreted as executable layout instructions.
    groups={}
    for p in proposals['proposals']:
        if p['requiredDecision'] and not p.get('existingDecision') and not p.get('existingLayoutDecision'):
            groups.setdefault(p['requiredDecision'],set()).update(p['nodes'])
    selected=config.data.get('import',{}).get('compositions') or list(config.data['compositions'])
    for question,nodes in sorted(groups.items()):
        decisions.append({'id':'question-'+digest(json_bytes([question,sorted(nodes)]))[:20], 'status':'unresolved','origin':'derived',
            'scope':{'composition':selected[0],'snapshot':proposals['source']['id'],'nodes':sorted(nodes)},
            'reason':'Raw structure does not supply a confirmed component/layout/semantic decision.',
            'evidence':[proposals['source']['id']],'question':question})
    positions={d['id']:i for i,d in enumerate(decisions)}
    for item in carried:
        if item['id'] in positions:
            decisions[positions[item['id']]]=deepcopy(item)  # Preserve operator corrections, not a regenerated draft.
        else:
            positions[item['id']]=len(decisions);decisions.append(deepcopy(item))
    spec={'format':'shorty-preflight-decisions','version':1,'policy':deepcopy(DEFAULT_POLICY),
          'evidence':list(evidence.values()),'decisions':decisions}
    validate_decisions(spec)
    bases={d['id']:decision_basis(project,config.data,spec,d) for d in decisions}
    return spec,bases


def workflow_summary(report):
    """Compact operator view; full facts and approval IDs stay in the JSON report.

    Group only exact causes, never infer that a diagnostic needs a user decision.
    Rendering and decision/manifest contracts are deliberately unaffected.
    """
    lines = ['Figma-to-HTML workflow: ' + report['status'],
             'No production adoption or design approval.',
             'Bindings applied: ' + str(len(report.get('applied', []))),
             'Coverage: ' + report.get('coverage', {}).get('status', 'unavailable'),
             'Preview: ' + report.get('preview', {}).get('status', 'not-checked')]
    preview = report.get('preview', {})
    for entry in [preview, *preview.get('pages', [])]:
        if entry.get('path'):
            lines.append('Preview file: ' + entry['path'])
    diagnostics = report.get('diagnostics', [])
    groups = {}
    for item in diagnostics:
        key = (item.get('severity', 'unspecified'), item['code'], item['cause'])
        group = groups.setdefault(key, {'count': 0, 'areas': set()})
        group['count'] += 1
        group['areas'].add(item.get('area', '$global'))
    lines.append(f'Diagnostics: {len(diagnostics)} findings / {len(groups)} exact cause groups.')
    for (severity, code, cause), group in sorted(groups.items()):
        areas = sorted(group['areas'])
        scope = ', '.join(areas[:6])
        if len(areas) > 6:
            scope += f', +{len(areas) - 6} areas'
        lines.append(f'- [{severity}] {code}: {cause} ({group["count"]} findings; areas: {scope})')
    questions = report.get('questions', [])
    prompts = {}
    for item in questions:
        key = (item.get('priority', 'optional'), item['question'])
        prompts[key] = prompts.get(key, 0) + 1
    lines.append(f'Review prompts: {len(questions)} entries / {len(prompts)} exact wording groups.')
    lines.append('Review prompts are not automatic user requests: resolve technical facts first; '
                 'bundle only remaining design/content/function decisions. IDs and scopes: workflow-report.json.')
    for (priority, question), count in sorted(prompts.items(), key=lambda p: (p[0][0] != 'required', p[0])):
        lines.append(f'- [{priority}] {question} ({count} entries)')
    return '\n'.join(lines) + '\n'


def run_workflow(root,output,*,capture=None,contracts=None,supplements=None,auto_confirm=False,decisions=None,validate=validate_project):
    root=Path(root).resolve(strict=True);output=Path(output);destination=output.parent.resolve(strict=True)/output.name
    if destination.is_relative_to(root) or root.is_relative_to(destination) or output.is_symlink():raise ValueError('Workflow output must be new and outside the input project')
    destination.mkdir(mode=0o700)
    report={'format':'shorty-import-workflow','version':1,'status':'blocked','approval':False,'autoConfirm':auto_confirm,
            'applied':[],'diagnostics':[],'questions':[],'coverage':{'status':'unavailable'},'preview':{'status':'not-checked'},
            'build':{'status':'not-checked'},'visual':{'status':'not-checked'},'preflight':{'status':'not-checked'}}
    original=None;excluded=Path('.git');findings=Review(root)
    def diagnostic(code,cause,category='validation',severity='error',area='$global'):
        scope=report.get('sourceScope',{})
        refs=[{'fileKey':scope['fileKey'],'nodeId':scope['nodeId']}] if scope.get('fileKey') and scope.get('nodeId') else []
        key=findings.add(code,area,'workflow',category,severity,str(cause),
                         'Die genannte Eingabe oder Entscheidung prüfen; keine produktive Übernahme.',figma=refs)
        if not any(d.get('id')==key for d in report['diagnostics']):report['diagnostics'].append(findings.findings[key])
    try:
        raw_config=parse_json(read_file(root,'shorty.figma.json')) if (root/'shorty.figma.json').exists() else None
        settings=(raw_config or {}).get('importWorkflow',{})
        if not isinstance(settings,dict) or set(settings)-{'capture','contracts','supplements','decisions'}:raise ValueError('Invalid importWorkflow settings')
        capture=capture or settings.get('capture');contracts=contracts or settings.get('contracts')
        supplements=settings.get('supplements',[]) if supplements is None else supplements
        decisions=decisions or settings.get('decisions')
        if not capture or not contracts:raise ValueError('Workflow requires capture and generic contracts (CLI or importWorkflow configuration)')
        if raw_config and 'import'in raw_config:excluded=Path(raw_config['import']['outputDirectory'])
        original=source_inventory(root,excluded)
        report['inputTreeSha256']=digest(json_bytes(original))
        proposals=analyze(root,capture,contracts,supplements=supplements)
        write_new(destination,'mapping-proposals.json',json_bytes(proposals))
        write_new(destination,'binding-draft.json',json_bytes(proposals['bindingDraft']))
        write_new(destination,'composition-preparation.json',json_bytes(proposals['compositionFragments']))
        candidate=destination/'candidate'
        shutil.copytree(root,candidate,symlinks=True,ignore=project_ignore(root,excluded))
        if source_inventory(candidate,excluded)!=original:raise ValueError('Inputs changed while copying workflow candidate')
        if raw_config is None:
            report['sourceScope']={'capture':capture}
            report['status']='open-decisions'
            report['questions'].append({'priority':'required','question':'Configure Composition targets and an explicit project layout profile; disconnected content fragments are not a page.'})
            return destination,report
        config=load_project(candidate,inspection=True)
        if config.data['figma']['fileKey']!=proposals['source']['figma']['fileKey']:
            raise ValueError('Workflow capture belongs to a different configured Figma file')
        from .normalize import load_snapshot
        scope=load_snapshot(candidate/capture).source
        report['sourceScope']={k:scope.get(k) for k in ('fileKey','pageId','nodeId')}
        if 'sectionPreflight' not in config.data:
            selected=config.data.get('import',{}).get('compositions') or list(config.data['compositions'])
            plan={'format':'shorty-section-preflight','version':1,'page':selected[0],
                  'sources':proposals['bindingDraft']['sources'],
                  'areas':[{'id':name,'composition':name,'requiredBindings':[]} for name in selected]}
            plan_path='figma/workflow/preflight-'+digest(json_bytes(plan))+'.json'
            save(candidate,plan_path,plan);config.data['sectionPreflight']=plan_path
            (candidate/'shorty.figma.json').write_bytes(json_bytes(config.data))
        plans,models,skipped=binding_plan(candidate,config,proposals)
        for issue in skipped:diagnostic('mapping.area-unavailable',issue['cause'],'configuration',severity='warning',area=issue['composition'])
        changes=[];carried=[];carried_evidence=[]
        if decisions:
            approved,carried,reviewed=consume_decisions(root,load_project(root,inspection=True),decisions)
            changes.extend(approved);carried_evidence=reviewed['spec']['evidence']
            save(candidate,'figma/workflow/reviewed-'+reviewed['sha256']+'.json',reviewed['spec'])
            report['reviewedDecisions']={'path':decisions,'sha256':reviewed['sha256']}
        if auto_confirm:
            drafts={d['id']:d for d in carried}
            manual_targets={(p['composition'],identity(p['binding'])) for p in changes}
            changes += [{**p,'origin':'automatic'} for p in plans if p['automaticEligible'] and (p['composition'],identity(p['binding'])) not in manual_targets
                        and (p['binding']['id'] not in drafts or drafts[p['binding']['id']].get('rule',{}).get('value')==p['binding'])]
        applied,failures=install_bindings(candidate,config,changes)
        report['applied']=applied
        for issue in failures:diagnostic('mapping.application-rejected',issue['cause'],'validation',area=issue['composition'])
        if changes:
            # Original decisions were checked against original inputs. Their binding contracts
            # persist in this candidate; never carry approval across the changed context.
            config.data.setdefault('importWorkflow',{}).pop('decisions',None)
            (candidate/'shorty.figma.json').write_bytes(json_bytes(config.data))
        remaining,_,_=binding_plan(candidate,config,proposals)
        consumed={a['binding']['id'] for a in applied}|{a['decision'] for a in applied if 'decision'in a}
        carried=[d for d in carried if d['id'] not in consumed]
        spec,bases=pending_spec(candidate,config,proposals,remaining,carried,carried_evidence)
        pending_path='figma/workflow/pending-'+digest(json_bytes(spec))+'.json'
        save(candidate,pending_path,spec)
        config.data.setdefault('importWorkflow',{}).update({'capture':capture,'contracts':contracts,'supplements':list(supplements),'decisions':pending_path})
        (candidate/'shorty.figma.json').write_bytes(json_bytes(config.data))
        write_new(destination,'decisions.json',json_bytes(spec));write_new(destination,'decision-bases.json',json_bytes(bases))
        report['decisionFile']='candidate/'+pending_path
        _,preflight=run_section_preflight(candidate,destination/'preflight')
        report['preflight']=preflight;report['diagnostics'].extend(preflight['diagnostics'])
        # Area requirements affect review priority, never eligibility for auto-confirm.
        required_bindings = set()
        if not preflight['summary']['globalBlocked']:
            plan = parse_json(read_file(candidate, config.data['sectionPreflight']))
            required_bindings = {(a['composition'], bid) for a in plan['areas'] for bid in a['requiredBindings']}
        pending_compositions = set()
        required_ids = set()
        review_ids = set()
        for item in remaining:
            bid = item['binding']['id']
            if item['required'] is None:
                review_ids.add(bid)
            if item['required'] is not False or (item['composition'], bid) in required_bindings:
                required_ids.add(bid)
                pending_compositions.add(item['composition'])
        for decision in spec['decisions']:
            bid = decision['id']
            prompt = 'Review component schema before binding ' if bid in review_ids else 'Confirm explicit mapping binding '
            report['questions'].append({'priority':'required' if bid in required_ids else 'optional',
                                        'id':bid, 'question':decision.get('question', prompt + bid)})
        full_allowed=(not preflight['summary']['globalBlocked'] and preflight['status']!='failed' and not pending_compositions)
        if full_allowed and 'import'in config.data and not failures:
            try:
                preview=import_project(load_project(candidate),output=destination/'preview',validate=validate)
                manifest_report=parse_json((preview/'import-report.json').read_bytes())
                validation=parse_json((preview/'validation.json').read_bytes())
                report['preview']={'status':'validated','path':preview_path(preview,destination)}
                report['build']={'status':'passed','runtime':validation.get('runtime'),'evidence':'preview/validation.json'}
                frontend=validation.get('frontend',{})
                pages=frontend.get('pages',[])
                checked=pages and all(p.get('browser',{}).get('status')=='verified' for p in pages)
                visual='browser-checked' if checked else 'not-checked'
                if frontend.get('visualReviewRequired'):
                    visual='decision-required'
                report['visual']={'status':visual,'designApproval':False,'evidence':'preview/validation.json'}
                covers_root=False
                for name in manifest_report['compositions']:
                    model=parse_json(read_file(candidate,config.data['compositions'][name]['model']))
                    proofs={e['id']:e for e in model['evidence'] if e['kind']=='snapshot'}
                    covers_root |= any(scope['nodeId'] in origin['nodes'] and proofs.get(origin['snapshot'],{}).get('figma',{}).get('fileKey')==scope['fileKey']
                                       and proofs.get(origin['snapshot'],{}).get('figma',{}).get('pageId')==scope['pageId'] for origin in model['root']['origins'])
                partial=not covers_root or any(v['coverage']!='complete' or any(x['status']!='project-excluded' for x in v['unsupported']) for v in manifest_report['bundles'].values())
                report['coverage']={'status':'partial' if partial else 'complete','selectedCaptureRootCovered':covers_root}
                report['status']='partial' if partial else 'complete'
            except ERRORS as exc:
                diagnostic('build.failed',exc)
                report['build']={'status':'failed'}
                evidence = 'preview/validation.json'
                if (destination/evidence).is_file():
                    validation = parse_json(read_file(destination, evidence))
                    report['build']['evidence'] = evidence
                    if validation.get('frontend',{}).get('visualReviewRequired'):
                        report['visual']={'status':'decision-required','designApproval':False,'evidence':evidence}
                    if validation.get('routing') == 'not-verified':
                        report['build']['status'] = 'built-routing-unverified'
                    report['build']['diagnostics'] = validation.get('build', {}).get('diagnostics', [])
        elif not preflight['summary']['globalBlocked'] and 'import'in config.data and not failures:
            # Existing independent compositions only; never stitch guessed page fragments.
            successful=[];partial_root=destination/'partial';partial_root.mkdir()
            seen=set()
            for area in preflight['areas']:
                name=area['composition']
                if area['status']=='failed' or area['checks'].get('renderer',{}).get('status')!='passed' or name in seen or name in pending_compositions:continue
                seen.add(name)
                try:
                    partial_input=destination/('partial-input-'+name)
                    shutil.copytree(candidate,partial_input,symlinks=True)
                    data=deepcopy(config.data)
                    if 'preflight'in data:raise ValueError('Partial config selection would change a shared approval basis; explicit review required')
                    data['compositions']={name:data['compositions'][name]}
                    data['import']['compositions']=[name];data['import']['baselines']={}
                    (partial_input/'shorty.figma.json').write_bytes(json_bytes(data))
                    output=import_project(load_project(partial_input),composition=name,output=partial_root/name,validate=validate)
                    validation=parse_json(read_file(output,'validation.json'))
                    if validation.get('frontend',{}).get('visualReviewRequired'):
                        report['visual']={'status':'decision-required','designApproval':False}
                    successful.append({'composition':name,'path':preview_path(output,destination)})
                except ERRORS as exc:diagnostic('partial.area-failed',exc,area=name)
            if successful:
                report['status']='partial';report['coverage']={'status':'partial','blockedAreas':sorted(set(pending_compositions)|{a['id'] for a in preflight['areas'] if a['status']=='failed'})}
                report['preview']={'status':'partial-validated','pages':successful};report['build']={'status':'passed-for-listed-areas'}
        if report['status']=='blocked' and not preflight['summary']['globalBlocked']:
            if not failures and (pending_compositions or 'import' not in config.data):report['status']='open-decisions'
    except ERRORS as exc:
        diagnostic('workflow.blocked',exc)
        report['status']='blocked'
    finally:
        if original is not None:
            try:
                unchanged=source_inventory(root,excluded)==original
            except ERRORS as exc:
                unchanged=False;diagnostic('workflow.input-invalid',exc,'source')
            if not unchanged:
                diagnostic('workflow.input-changed','Source inputs changed during workflow','source')
                report['status']='blocked';report['preview']['status']='invalidated'
        if 'proposals' in locals():
            write_new(destination,'resolved-mapping-proposals.json',json_bytes(proposals))
        report['diagnostics'].sort(key=lambda d:(d.get('area',''),d.get('code',''),str(d.get('cause',''))))
        write_new(destination,'workflow-report.json',json_bytes(report))
        write_new(destination,'workflow-summary.txt',workflow_summary(report).encode())
    return destination,report
