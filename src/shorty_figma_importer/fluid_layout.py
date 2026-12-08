"""Opt-in layout intent over existing composition nodes; no geometry projection."""
from copy import deepcopy
import re
from math import isfinite
from .layout_resolution import OWNED, index_nodes

FIELDS={'version','origin','reason','nodes','components'}
ROLES={'container','content','media','decoration'}
MODES={'available','intrinsic','bounded','fixed','stretch','remaining'}
LAYOUT=OWNED|{'justify-content','justify-items','justify-self','align-content','place-content','place-items','place-self',
    'margin','margin-top','margin-right','margin-bottom','margin-left','margin-inline','margin-block',
    'margin-inline-start','margin-inline-end','margin-block-start','margin-block-end','row-gap','column-gap',
    'grid-template-rows','grid-auto-rows','grid-auto-columns','grid-auto-flow','grid-column','grid-row','order','transform-origin'}
TOKEN=re.compile(r'--[a-z][a-z0-9-]*')
LENGTH=re.compile(r'(?:0|(?:\d+(?:\.\d+)?)(?:px|rem|em|ch))')


def contract_check(spec):
    if (not isinstance(spec,dict) or set(spec)!=FIELDS or type(spec['version']) is not int
            or spec['version']!=1 or spec['origin']!='project'
            or not isinstance(spec['reason'],str) or not spec['reason'].strip()
            or not isinstance(spec['nodes'],dict) or not spec['nodes']
            or not isinstance(spec['components'],dict)):
        raise ValueError('Invalid fluid layout contract')


def resolve(model):
    """The common resolver calls this before rendering; leaves topology unchanged."""
    profile=model['frontend']['fluidLayout'];spec={k:v for k,v in profile.items() if k!='resolution'}
    contract_check(spec)
    nodes=index_nodes(model['root']);wrappers={k:n for k,n in nodes.items() if n['kind'] not in ('component','message','excluded')}
    if set(wrappers)!=set(spec['nodes']):raise ValueError('Fluid layout requires complete wrapper intent')
    if any(n['kind'] not in ('container','stack','section') for n in wrappers.values()):
        raise ValueError('Unsupported fluid layout primitive')
    for _,css in model.get('rules',[]):
        if set(css)&LAYOUT:raise ValueError('Fluid layout cannot mix external layout rules')
    parents={c['key']:n['key'] for n in nodes.values() for c in n.get('children',[])}
    values=model.get('values',{});parameters={};records={};used_components=set()
    def token(name,positive=False):
        value=values.get(name) if isinstance(name,str) else None
        if (not isinstance(name,str) or not TOKEN.fullmatch(name) or not isinstance(value,str)
                or not LENGTH.fullmatch(value) or positive and float(re.match(r'[0-9.]+',value)[0])<=0):
            raise ValueError('Missing or invalid shared fluid length: '+str(name))
        parameters[name]=value;return 'var('+name+')'
    def axis(specification):
        if not isinstance(specification,dict) or not isinstance(specification.get('mode'),str) or specification.get('mode') not in MODES:
            raise ValueError('Invalid fluid axis mode')
        mode=specification['mode'];expected={'mode'}|({'token'} if mode in ('fixed','bounded') else set())|({'reason'} if mode=='fixed' else set())
        if set(specification)!=expected or mode=='fixed' and (not isinstance(specification['reason'],str) or not specification['reason'].strip()):
            raise ValueError('Fixed fluid sizes need an explicit reason and shared token')
        return mode,token(specification['token'],True) if 'token' in specification else None
    if any(v.get('block',{}).get('mode') in ('stretch','remaining') for v in spec['nodes'].values()):
        from .sizing_tree import dependencies
        entries={}
        for key,n in wrappers.items():
            i=spec['nodes'][key];mode=i['block']['mode']
            entries[key]={'width':'FIXED','height':'FILL' if mode in ('stretch','remaining','available') else 'FIXED' if mode=='fixed' else 'HUG',
                          'heightFill':mode,'parent':parents.get(key),'children':[c['key'] for c in n['children'] if c['key']in wrappers]}
        dependencies(entries,next(iter(wrappers)))
    for key,n in wrappers.items():
        intent=spec['nodes'][key]
        if (not isinstance(intent,dict) or set(intent)-{'role','arrangement','inline','block','axis','wrap','columns','gap','padding','overlap','align','justify','center','stretch','overlay','aspect','intrinsicItems','transform','mediaScope','localMedia','mediaClip','reserveTransform','wrapBasis','order','hidden','span','rowGap','scrollInline'}
                or not {'role','arrangement','inline','block'}<=set(intent) or not isinstance(intent['role'],str) or intent['role'] not in ROLES
                or not isinstance(intent['arrangement'],str) or intent['arrangement'] not in ('flow','stack','grid')):
            raise ValueError('Invalid fluid node intent: '+key)
        if n.get('selector')!='[data-layout-key="'+key+'"]' or n.get('attrs',{}).get('data-layout-key')!=key:
            raise ValueError('Fluid nodes require unique layout-key selectors')
        if any(k in n for k in ('sizingTree','sourceSizing','containerProjection','containerConstraint','containerShrink','containerAspect','responsiveColumns','responsiveColumnItem')):
            raise ValueError('Fluid layout cannot mix reference projection annotations')
        if n.get('style',{}).get('position') in ('absolute','fixed'):
            raise ValueError('Positioned fluid content is not supported in phase 1')
        role=intent['role'];inline,iv=axis(intent['inline']);block,bv=axis(intent['block'])
        if role=='content':
            if inline not in ('available','intrinsic') or block!='intrinsic' or intent['arrangement']!='flow':
                raise ValueError('Content components must use parent width and intrinsic height')
            children=n['children']
            if len(children)!=1 or children[0]['kind']!='component':raise ValueError('Content role needs one component boundary')
            used_components.add(children[0]['component'])
        elif role in ('media','decoration') and len(n['children'])==1 and n['children'][0]['kind']=='component':
            used_components.add(n['children'][0]['component'])
        elif any(c['kind']=='component' for c in n['children']):
            raise ValueError('Component boundaries require an explicit content contract in phase 1: '+key)
        if block=='bounded' and role not in ('media','decoration'):
            raise ValueError('Bounded content heights are not supported')
        parent_intent=spec['nodes'].get(parents.get(key),{})
        if block=='available' and parent_intent.get('block',{}).get('mode') not in ('fixed','available'):
            raise ValueError('Available block size requires a definite parent chain')
        if inline in ('stretch','remaining'):raise ValueError('Stretch/remainder apply only to block sizing')
        if block=='stretch':
            siblings=nodes.get(parents.get(key),{}).get('children',[])
            drivers=[c for c in siblings if c['key']!=key and spec['nodes'].get(c['key'],{}).get('block',{}).get('mode') not in ('stretch','remaining','available')]
            if parent_intent.get('axis')!='row' or not drivers:raise ValueError('Stretch requires a horizontal row with an independent height driver')
        if block=='remaining' and (parent_intent.get('axis')!='column' or parent_intent.get('block',{}).get('mode') not in ('fixed','stretch','remaining','available')):
            raise ValueError('Remaining height needs a bounded/stretched column')
        css={k:v for k,v in n.get('style',{}).items() if k not in LAYOUT}
        css.update({'box-sizing':'border-box','min-width':'0','height':'auto'})
        css['width']={'available':'100%','intrinsic':'fit-content','bounded':'100%','fixed':iv}[inline]
        if inline=='intrinsic':css['max-width']='100%'
        if inline=='bounded':css['max-width']=iv
        if inline=='fixed':css['min-width']=iv
        if block=='fixed':css['height']=bv
        if block=='bounded':css['max-height']=bv
        if block=='available':css['height']='100%'
        if block=='stretch':css.update(height='auto',**{'align-self':'stretch'})
        if block=='remaining':css.update(height='auto',flex='1 1 0px',**{'min-height':'0'})
        if parent_intent.get('arrangement')=='stack' and parent_intent.get('axis')=='row':
            css['flex']='0 0 auto' if inline=='fixed' else '0 1 auto' if inline=='intrinsic' else '1 1 0px'
        if parent_intent.get('intrinsicItems') and inline=='bounded':
            css['flex']='0 1 '+iv
        if 'wrapBasis'in intent:
            basis=intent['wrapBasis']
            if parent_intent.get('axis')!='row' or not parent_intent.get('wrap') or set(basis)!={'minimum','reference','ornament','spacing'}:raise ValueError('Grouped basis requires an explicit wrapped row')
            css['flex']='1 1 calc(min('+token(basis['minimum'],True)+', '+token(basis['reference'],True)+') + '+token(basis['ornament'])+' + '+token(basis['spacing'])+')'
        if 'intrinsicItems' in intent and (intent['intrinsicItems'] is not True or not intent.get('wrap') or intent.get('axis')!='row'):
            raise ValueError('Intrinsic items require an explicitly wrapped row')
        arrangement=intent['arrangement']
        if arrangement=='flow':
            if any(k in intent for k in ('axis','wrap','columns','gap')):raise ValueError('Flow cannot carry stack/grid options')
            css['display']='block'
        elif arrangement=='stack':
            if intent.get('axis') not in ('row','column') or 'columns' in intent or type(intent.get('wrap',False)) is not bool:
                raise ValueError('Invalid fluid stack')
            css.update(display='flex',**{'flex-direction':intent['axis'],'flex-wrap':'wrap' if intent.get('wrap') else 'nowrap'})
        else:
            if any(k in intent for k in ('axis','wrap')):raise ValueError('Grid cannot carry stack options')
            col=intent.get('columns')
            if not isinstance(col,dict):raise ValueError('Grid needs explicit columns')
            if set(col)=={'count'} and type(col['count']) is int and 1<=col['count']<=64:
                tracks='repeat('+str(col['count'])+', minmax(0, 1fr))'
            elif set(col)=={'tracks'}:
                tracks_spec=col['tracks']
                if not isinstance(tracks_spec,list) or not 1<=len(tracks_spec)<=64:raise ValueError('Invalid explicit grid tracks')
                parts=[]
                for track in tracks_spec:
                    mode,_=axis(track)
                    if mode=='available':parts.append('minmax(0, 1fr)')
                    elif mode=='intrinsic':parts.append('max-content')
                    elif mode=='fixed':parts.append(token(track['token'],True))
                    elif mode=='bounded':parts.append('minmax(0, '+token(track['token'],True)+')')
                    else:raise ValueError('Grid tracks require available, intrinsic, bounded or justified fixed sizing')
                tracks=' '.join(parts)
            elif set(col)=={'weights'}:
                weights=col['weights']
                if not isinstance(weights,list) or not weights or any(type(w)not in (int,float)or not isfinite(w)or w<=0 for w in weights):raise ValueError('Invalid weighted grid')
                tracks=' '.join('minmax(0, '+format(w,'.12g')+'fr)' for w in weights)
            elif set(col) in ({'minimum'},{'minimum','referenceMinimum'}):
                limit=token(col['minimum'],True)+(', '+token(col['referenceMinimum'],True) if 'referenceMinimum'in col else '')
                tracks='repeat(auto-fit, minmax(min(100%, '+limit+'), 1fr))'
            else:raise ValueError('Invalid grid columns')
            css.update(display='grid',**{'grid-template-columns':tracks})
        if 'gap' in intent:css['gap']=token(intent['gap'])
        if 'padding' in intent:
            padding=intent['padding']
            if not isinstance(padding,list) or len(padding)!=4:raise ValueError('Padding needs four shared tokens')
            css['padding']=' '.join(token(v) for v in padding)
        if 'aspect'in intent:
            aspect=intent['aspect']
            if (role!='media' or not isinstance(aspect,dict) or set(aspect)!={'width','height','reason'}
                    or any(type(aspect[k]) not in (int,float) or aspect[k]<=0 for k in ('width','height')) or not aspect['reason']):
                raise ValueError('Invalid explicit media aspect ratio')
            css['aspect-ratio']=f"{aspect['width']:g} / {aspect['height']:g}"
        if intent.get('mediaScope'):
            if role!='media':raise ValueError('Only media roles may bound local placement')
            css['position']='relative'
        if 'localMedia'in intent:
            placement=intent['localMedia']
            if (role!='media' or placement.get('parent')!=parents.get(key) or parent_intent.get('role')!='media'
                    or not (parent_intent.get('mediaScope') or 'localMedia'in parent_intent)
                    or any(type(placement.get(a)) not in (int,float) or not isfinite(placement[a]) for a in ('x','y'))):
                raise ValueError('Local placement must remain inside a verified media scope')
            css.update(position='absolute',left=f"{placement['x']:g}px",top=f"{placement['y']:g}px")
            if set(placement)!={'parent','x','y'}:
                if set(placement)!={'parent','x','y','referenceWidth','referenceHeight','width','height'}:raise ValueError('Invalid media placement fields')
                for prop in ('referenceWidth','referenceHeight','width','height'):
                    if type(placement[prop])not in (int,float) or not isfinite(placement[prop])or placement[prop]<=0:raise ValueError('Invalid relative media dimensions')
                pw,ph=placement['referenceWidth'],placement['referenceHeight']
                if placement['x']<0 or placement['y']<0 or placement['x']+placement['width']>pw+1e-6 or placement['y']+placement['height']>ph+1e-6:raise ValueError('Relative media exceeds reference')
                for prop,value,divisor in [('left',placement['x'],pw),('top',placement['y'],ph),('width',placement['width'],pw),('height',placement['height'],ph)]:css[prop]=format(100*value/divisor,'.12g')+'%'

        if intent.get('mediaClip'):
            if role!='media':raise ValueError('Only media content may use captured clipping')
            css['overflow']='hidden'
        if 'transform'in intent:
            m=intent['transform']
            if role!='decoration' or not isinstance(m,list) or len(m)!=4 or any(type(v) not in (int,float) or not isfinite(v) for v in m):raise ValueError('Only explicit finite decorative transforms are allowed')
            a,b,c,d=m
            if abs(a*a+b*b-1)>1e-6 or abs(c*c+d*d-1)>1e-6 or abs(a*c+b*d)>1e-6 or abs(a*d-b*c-1)>1e-6:raise ValueError('Decorative transform must be a pure rotation')
            css.update(transform='matrix('+', '.join(format(v,'.12g') for v in m)+', 0, 0)',**{'transform-origin':'center'})
            if intent.get('reserveTransform'):
                if inline!='fixed' or block!='fixed':raise ValueError('Transform footprint needs a fixed decorative rectangle')
                w,h=n['geometry']['width'],n['geometry']['height']
                css['margin-inline']=format((abs(a)*w+abs(c)*h-w)/2,'.12g')+'px'
        overlay_children=[c for c in n['children'] if spec['nodes'].get(c['key'],{}).get('overlay')]
        if overlay_children:css.update(position='relative',isolation='isolate')
        if intent.get('overlay'):
            if role!='decoration' or arrangement!='flow':raise ValueError('Overlay requires a decoration boundary')
            css.update(position='absolute',inset='0',height='100%',overflow='hidden',display='flex',**{'z-index':'0'})
        elif any(spec['nodes'].get(c['key'],{}).get('overlay') for c in nodes.get(parents.get(key),{}).get('children',[])):
            css.update(position='relative',**{'z-index':'1'})
        if 'align'in intent:
            if intent['align'] not in ('start','center','end','stretch'):raise ValueError('Invalid fluid alignment')
            css['align-items']=intent['align']
        if 'justify'in intent:
            if intent['justify'] not in ('start','center','end','space-between'):raise ValueError('Invalid fluid distribution')
            css['justify-content']=intent['justify']
        if any(k in intent and type(intent[k]) is not bool for k in ('center','stretch')):raise ValueError('Invalid fluid boolean option')
        if intent.get('center'):
            if inline!='bounded':raise ValueError('Only bounded containers may be centered')
            css['margin-inline']='auto'
        if intent.get('stretch'):
            if role!='content' or arrangement!='flow':raise ValueError('Stretch requires an ordinary component boundary')
            css['display']='flex'
        if 'overlap'in intent:
            overlap=intent['overlap']
            if (not isinstance(overlap,dict) or not {'token','reason'}<=set(overlap)
                    or set(overlap)-{'token','reason','rowGap'} or not isinstance(overlap['reason'],str) or not overlap['reason'].strip()
                    or arrangement not in ('grid','stack') or arrangement=='stack' and intent['axis']!='row'):
                raise ValueError('Invalid explicit inline overlap')
            amount=token(overlap['token'],True)
            css['--layout-inline-overlap']=amount
            css['column-gap']='0'
            n['attrs']['data-layout-overlap']='inline'
            if arrangement=='grid':
                pad=intent.get('padding',[])
                css['padding-left']='calc('+ (token(pad[3]) if pad else '0px')+' + '+amount+' / 2)'
                css['padding-right']='calc('+ (token(pad[1]) if pad else '0px')+' + '+amount+' / 2)'
                if 'rowGap'in overlap:css['row-gap']=token(overlap['rowGap'])
            elif intent.get('wrap'):raise ValueError('Wrapped overlap stacks require a row policy')
        if 'overlap'in parent_intent:
            amount=token(parent_intent['overlap']['token'],True)
            if parent_intent['arrangement']=='grid':
                if inline!='available':raise ValueError('Overlap Grid children must fill their tracks')
                css['width']='calc(100% + '+amount+')'
                css['margin-inline']='calc('+amount+' / -2)'
            elif nodes[parents[key]]['children'][0]['key']!=key:
                css['margin-inline-start']='calc(-1 * '+amount+')'
        if 'order'in intent:
            if type(intent['order'])is not int or not 0<=intent['order']<=1024:raise ValueError('Invalid explicit layout order')
            css['order']=str(intent['order'])
        if 'hidden'in intent:
            if type(intent['hidden'])is not bool:raise ValueError('Invalid explicit visibility')
            if intent['hidden']:css['display']='none'
        if 'span'in intent:
            if parent_intent.get('arrangement')!='grid' or intent['span']!='all':raise ValueError('Full span needs a grid parent')
            css['grid-column']='1 / -1'
        if 'rowGap'in intent:css['row-gap']=token(intent['rowGap'])
        if 'scrollInline'in intent:
            if intent['scrollInline']is not True or role!='container' or arrangement!='stack' or intent.get('axis')!='row':raise ValueError('Inline scrolling requires an explicit horizontal container')
            css.update(**{'overflow-x':'auto','overflow-y':'hidden','flex-wrap':'nowrap'})
            n['attrs']['data-fluid-scroll']='inline'
        if parent_intent.get('scrollInline'):
            css.update(width='max-content',**{'max-width':'none','flex':'0 0 auto'})

        records[key]={'role':role,'intent':deepcopy(intent),'origins':deepcopy(n['origins']),
            'effective':css,'suppressedReferenceStyles':{k:v for k,v in n.get('style',{}).items() if k in LAYOUT},
            'componentBoundary':{},'origin':'project-contract'}
        n['resolvedLayout']=records[key];n.setdefault('attrs',{})['data-frontend-container']='1'
        n['attrs']['data-fluid-role']=role
    if used_components!=set(spec['components']):raise ValueError('Missing or unused fluid component interface')
    for component,interface in spec['components'].items():
        if (not isinstance(interface,dict) or not {'rootSelector'}<=set(interface) or set(interface)-{'rootSelector','mediaFill','libraryRootOnly'}
                or not isinstance(interface['rootSelector'],str)
                or not re.fullmatch(r'\.[a-z][a-z0-9_-]*',interface['rootSelector'])):
            raise ValueError('Invalid fluid component interface')
        if 'components/'+component+'/'+component+'.scss' not in {r['path'] for r in model['resources']}:
            raise ValueError('Missing fluid component stylesheet')
    proof={'version':1,'parameters':parameters,'nodes':records,'components':deepcopy(spec['components'])}
    profile['resolution']=proof
    return proof


def verify(model):
    clone=deepcopy(model);expected=resolve(clone);actual=model['frontend']['fluidLayout'].get('resolution')
    actual_nodes={k:n['resolvedLayout'] for k,n in index_nodes(model['root']).items() if 'resolvedLayout' in n}
    if actual!=expected or actual_nodes!=expected['nodes']:raise ValueError('Stale fluid layout resolution')


def component_stylesheet(content, selector, library_root=False):
    """Manage only the declared root's outer box, before Sass compilation.

    Deliberately not a general SCSS rewriter: one leading root rule with simple
    one-line declarations. Nested styles and all visual declarations stay exact.
    """
    text=content.decode('utf-8')
    if library_root:
        header=re.search(r'(?m)^'+re.escape(selector)+r'\s*\{',text)
        if not header:raise ValueError('Missing declared library root')
        depth=0;end=None
        for i,ch in enumerate(text[header.end()-1:],header.end()-1):
            depth+=int(ch=='{')-int(ch=='}')
            if depth==0:end=i+1;break
        if end is None:raise ValueError('Unclosed library root')
        text=text[header.start():end]+'\n'
    one=re.fullmatch(r'\s*'+re.escape(selector)+r'\s*\{([^{}]+)\}\s*',text)
    if one:
        text=selector+' {\n'+''.join('    '+d.strip()+';\n' for d in one[1].split(';') if d.strip())+'}\n'
    header=re.match(r'\s*'+re.escape(selector)+r'\s*\{[^\S\n]*\n',text)
    if not header or len(re.findall(r'^\s*'+re.escape(selector)+r'\s*\{',text,re.M))!=1:
        raise ValueError('Fluid component needs one leading declared root rule')
    if '@' in text or '#{' in text:
        raise ValueError('Component root at-rules/interpolation require an explicit future adapter')
    body=text[header.end():];depth=1
    for line in body.splitlines(keepends=True):
        if depth==0 and line.strip():raise ValueError('Additional stylesheet root rules are unsupported')
        if depth==1 and '{' in line:
            selector_line=line.split('{',1)[0].strip()
            if '&' in selector_line and not (selector_line.startswith('&__') or library_root and selector_line.startswith('&--')):
                raise ValueError('Root state selectors require a future explicit adapter')
        depth+=line.count('{')-line.count('}')
        if depth<0:raise ValueError('Invalid component stylesheet braces')
    if depth!=0:raise ValueError('Unclosed component stylesheet')
    lines=body.splitlines(keepends=True);head=[];tail=None;seen=set();indent='    '
    dimensions={'box-sizing','margin','margin-top','margin-right','margin-bottom','margin-left','margin-inline','margin-block','margin-inline-start','margin-inline-end','margin-block-start','margin-block-end','width','height','min-width','max-width','min-height','max-height','inline-size','block-size',
                'min-inline-size','max-inline-size','min-block-size','max-block-size','flex','flex-grow','flex-shrink','flex-basis'}
    for i,line in enumerate(lines):
        stripped=line.strip()
        if not stripped:head.append(line);continue
        if stripped.startswith('}') or '{' in stripped:
            if not stripped.startswith('}') and ':' in stripped and stripped.endswith(';'):
                raise ValueError('Unsupported SCSS root expression')
            tail=''.join(lines[i:]);break
        match=re.fullmatch(r'(\s*)((?:--)?[a-z][a-z-]*)\s*:\s*([^;{}]+);\s*\n?',line)
        if not match or match[2] in seen:raise ValueError('Unsupported or duplicate root declaration')
        prop,value=match[2],match[3].strip();seen.add(prop);indent=match[1]
        if prop=='position' and value in ('absolute','fixed') or prop in ('transform','zoom','aspect-ratio','float','left','right','top','bottom','inset'):
            raise ValueError('Content root has an unsupported external layout dependency')
        if prop not in dimensions:head.append(line)
    if tail is None:raise ValueError('Unclosed component root')
    root_box=[('box-sizing','border-box'),('width','100%'),('min-width','0'),('height','auto')]
    # Removing an explicit paragraph/heading margin would resurrect UA defaults.
    # Parent primitives own spacing; reset declared root margins, without changing
    # existing exports of components that never declared a margin (Phase 1 Card).
    if any(prop.startswith('margin') for prop in seen):root_box.append(('margin','0'))
    sizing=''.join(indent+p+': '+v+';\n' for p,v in root_box if p not in seen or p in dimensions)
    return (text[:header.end()]+sizing+''.join(head)+tail).encode()


def export_styles(model,resource,content):
    """Use normal resource hashing/dependency handling for the managed CSS export."""
    profile=model['frontend']['fluidLayout'];interfaces=profile['components']
    for component,interface in interfaces.items():
        if resource['path']=='components/'+component+'/'+component+'.scss':
            result=component_stylesheet(content,interface['rootSelector'],interface.get('libraryRootOnly',False))
            if interface.get('mediaFill'):
                result=result.replace(b'height: auto;',b'height: var(--media-block-size, auto);',1)
                if b'object-fit:'not in result:
                    result=result.replace(b'height: var(--media-block-size, auto);',b'height: var(--media-block-size, auto);\n    object-fit: var(--media-fit, contain);\n    object-position: var(--media-position, 50% 50%);',1)
            return result
    return content
