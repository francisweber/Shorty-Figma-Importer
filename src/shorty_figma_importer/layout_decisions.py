"""Execute a bounded, explicitly approved column rule through existing preflight evidence."""
from copy import deepcopy
from .output_contract import parse_json,read_file,digest
from .preflight import load_preflight,bind_preflight


def bind_reflow(rules,model,source_model,nodes,project,page):
    if not isinstance(rules,list) or not rules:raise ValueError('Reflow requires explicit decision references')
    from .config import load_project
    data=load_project(project).data;resolved=[];seen=set()
    for rule in rules:
        if set(rule)!={'preflight','decision'} or data.get('preflight')!=rule['preflight']:
            raise ValueError('Reflow must reference configured preflight decisions')
        reviewed=load_preflight(project,rule['preflight'],data)
        item=next((d for d in reviewed['spec']['decisions'] if d['id']==rule['decision']),None)
        if item is None or item['status']!='approved' or item['origin']!='project':raise ValueError('Unapproved reflow decision')
        if item['rule']['property']!='responsive.columns':raise ValueError('Unsupported executable reflow rule')
        value=item['rule']['value']
        if (not isinstance(value,dict) or set(value)!={'breakpoint','narrowColumns','wideColumns','order'}
                or type(value['breakpoint']) is not int or not 320<=value['breakpoint']<=7680
                or type(value['narrowColumns']) is not int or type(value['wideColumns']) is not int
                or value['narrowColumns']!=1 or value['wideColumns']!=2 or value['order']!='source'):
            raise ValueError('Only explicit one/two-column source-order reflow is supported')
        comp=item['scope']['composition'];selected=data['compositions'][comp]
        if parse_json(read_file(project,selected['model']))!=source_model:
            raise ValueError('Reflow source model differs from reviewed input')
        if len(item['scope']['nodes'])!=1:raise ValueError('Reflow needs one exact source stack')
        origin={'snapshot':item['scope']['snapshot'],'nodes':item['scope']['nodes']}
        targets=[n for n in nodes.values() if origin in n.get('origins',[])]
        if len(targets)!=1:raise ValueError('Ambiguous reflow target')
        node=targets[0];children=node['children'];width=value['breakpoint']
        if node['key'] in seen or node['kind']!='stack' or node['layout']['axis']!='HORIZONTAL' or len(children)!=2:
            raise ValueError('Reflow requires one unique horizontal two-child stack')
        seen.add(node['key'])
        if any(c.get('sizingTree',{}).get('width')!='FILL' for c in children):raise ValueError('Reflow children need verified FILL sizing')
        if width not in reviewed['spec']['policy']['breakpoints'] and width not in [x['width'] for x in reviewed['spec']['policy']['additionalBreakpoints']]:
            raise ValueError('Reflow breakpoint is outside reviewed policy')
        if width>page['referenceViewport']:raise ValueError('Reflow would change reference viewport')
        node['responsiveColumns']=True
        for child in children:child['responsiveColumnItem']=True
        proof_model=bind_preflight(model,project,rule['preflight'],data,comp)
        model['evidence']=proof_model['evidence'];model['mappings']=proof_model['mappings'];model['preflight']=proof_model['preflight']
        resolved.append({**deepcopy(rule),**value,'node':node['key'],'children':[c['key'] for c in children],
                         'wideAlign':'center' if node['layout']['align']=='CENTER' else 'flex-start',
                         'selector':node['selector'],'childSelectors':[c['selector'] for c in children],
                         'basisSha256':reviewed['decisionBases'][item['id']],
                         'preflightSha256':reviewed['sha256'],'origin':'project'})
    return resolved


def declarations(node):
    if node.get('responsiveColumns'):return {'flex-direction':'column'}
    if node.get('responsiveColumnItem'):return {'flex':'0 0 auto','width':'100%','align-self':'stretch','min-width':'0'}
    return {}


def conditional_declarations(rule):
    """Single definition of the already approved wide state, shared with audit."""
    result = [(rule.get('node'), rule['selector']+'[data-frontend-container]',
               {'flex-direction':'row','align-items':rule['wideAlign']})]
    children = rule.get('children', [None, None])
    for key,selector in zip(children, rule['childSelectors']):
        result.append((key, selector+'[data-frontend-container]',
                       {'flex':'1 1 0px','width':'auto','align-self':'auto'}))
    return result


def media_css(rules):
    lines=[]
    for rule in rules:
        if (type(rule['breakpoint']) is not int or not 320<=rule['breakpoint']<=7680
                or rule['wideAlign'] not in ('center','flex-start')
                or not isinstance(rule['childSelectors'],list) or len(rule['childSelectors'])!=2
                or any(not isinstance(s,str) or not s or any(c in s for c in '{};\n\r')
                       for s in [rule['selector'],*rule['childSelectors']])):
            raise ValueError('Invalid resolved reflow CSS')
        # Selectors have already passed the normal renderer safety check.
        lines.append('@media (min-width: '+str(rule['breakpoint'])+'px) {')
        for _,selector,css in conditional_declarations(rule):
            lines.append('    '+selector+' { '+' '.join(p+': '+v+';' for p,v in css.items())+' }')
        lines.extend(['}',''])
    return lines
