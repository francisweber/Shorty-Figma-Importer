"""Source-backed presentation runs; content survives unsupported formatting.

Opt-in companion of the existing composition-rich-text component, not a page
renderer. Literal strings are never converted into inferred links or actions.
"""
from math import isfinite
import re
from .output_contract import json_bytes
from .adapters.captured_content import paint_color


def extract_rich_text(source, node_id):
    node = source.nodes[node_id]
    runs = node['runs']
    if node['type'] != 'TEXT' or not runs:
        raise ValueError('Missing formatted text capture')
    result, losses, offset = [], [], 0
    def loss(index, prop, value):
        losses.append({'run': index, 'property': prop, 'value': value,
                       'reason': 'Formatting not projected; literal content retained'})
    def num(value, positive=False):
        if type(value) not in (int, float) or not isfinite(value) or positive and value <= 0:
            raise ValueError('Invalid captured typography number')
        return format(value, '.12f').rstrip('0').rstrip('.') if value else '0'
    for i, run in enumerate(runs):
        text = run['characters']
        if (not isinstance(text, str) or type(run['start']) is not int or type(run['end']) is not int
                or run['start'] != offset or run['end'] - offset != len(text.encode('utf-16-le')) // 2):
            raise ValueError('Non-contiguous captured text ranges')
        offset = run['end']
        style = {}
        font = run.get('fontName')
        family = font.get('family') if isinstance(font, dict) else None
        if isinstance(family, str) and re.fullmatch(r'[\w -]+', family):
            style['font-family'] = '"' + family + '", sans-serif'
        else: loss(i, 'fontName', font)
        for field, prop in [('fontSize', 'font-size'), ('fontWeight', 'font-weight')]:
            if field in run:
                style[prop] = num(run[field], True) + ('px' if field == 'fontSize' else '')
        for field, prop in [('lineHeight','line-height'), ('letterSpacing','letter-spacing')]:
            v = run.get(field)
            if isinstance(v, dict) and v.get('unit') in ('PIXELS','PERCENT'):
                value = float(num(v['value']))
                if field == 'lineHeight' and value < 0: raise ValueError('Negative line height')
                style[prop] = (num(value) + 'px' if v['unit'] == 'PIXELS' else
                               num(value / 100) + 'em' if field == 'letterSpacing' else num(value) + '%')
            elif field == 'lineHeight' and v == {'unit':'AUTO'}: style[prop] = 'normal'
            else: loss(i, field, v)
        paints = run.get('fills')
        try:
            if not isinstance(paints,list) or len(paints) != 1: raise ValueError('Non-scalar paint')
            style['color'] = paint_color(paints[0], source, node_id)
        except (ValueError, KeyError, TypeError): loss(i, 'fills', paints)
        for field, prop, choices in [
            ('textCase','text-transform', {'ORIGINAL':'none','UPPER':'uppercase','LOWER':'lowercase','TITLE':'capitalize'}),
            ('textDecoration','text-decoration', {'NONE':'none','UNDERLINE':'underline','STRIKETHROUGH':'line-through'})]:
            v = run.get(field, 'ORIGINAL' if field == 'textCase' else 'NONE')
            if v in choices: style[prop] = choices[v]
            else: loss(i, field, v)
        if run.get('hyperlink'): loss(i, 'hyperlink', run['hyperlink'])
        # Font availability and language-dependent casing still require review.
        # Captured finite four-character variation axes can be emitted directly. Never invent a matching font file.
        if isinstance(font,dict) and font.get('variationSettings'):
            axes=font['variationSettings']
            if isinstance(axes,dict) and all(isinstance(k,str) and re.fullmatch(r'[A-Za-z0-9]{4}',k) for k in axes):
                style['font-variation-settings']=', '.join('"'+k+'" '+num(axes[k]) for k in sorted(axes))
            else:loss(i, 'fontName.variationSettings', axes)
        result.append({'text':text, 'tone':'primary', 'presentation':style})
    if ''.join(r['text'] for r in result) != node['characters']:
        raise ValueError('Text runs differ from complete captured content')
    return result, losses


def rich_text_resources(*, responsive=False, source_metrics=False):
    """Optional extension of the existing component contract; old files untouched."""
    patterns = {
        'font-family':r'^"[\w -]+", sans-serif$', 'font-size':r'^[0-9]+(?:\.[0-9]+)?px$',
        'font-weight':r'^[0-9]+(?:\.[0-9]+)?$', 'color':r'^#[0-9a-f]{6}$',
        'font-variation-settings':r'^"[A-Za-z0-9]{4}" -?[0-9]+(?:\.[0-9]+)?(?:, "[A-Za-z0-9]{4}" -?[0-9]+(?:\.[0-9]+)?)*$',
        'line-height':r'^(?:normal|[0-9]+(?:\.[0-9]+)?(?:px|%))$',
        'letter-spacing':r'^-?[0-9]+(?:\.[0-9]+)?(?:px|em)$',
    }
    props = {k:{'type':'string','pattern':v} for k,v in patterns.items()}
    props.update({'text-transform':{'enum':['none','uppercase','lowercase','capitalize']},
                  'text-decoration':{'enum':['none','underline','line-through']}})
    style = {'type':'object','additionalProperties':False,'properties':props}
    run = {'type':'object','additionalProperties':False,'required':['text','tone'],
           'properties':{'text':{'type':'string'},'tone':{'enum':['primary','muted']},'presentation':style}}
    schema = {'metadataVersion':1,'name':'Composition Rich Text','category':'content',
              'description':'Escaped source text with optional explicitly projected run typography.',
              'dataSchema':{'$schema':'https://json-schema.org/draft/2020-12/schema','type':'object',
               'additionalProperties':False,'required':['runs'],'properties':{
                 'headingTag':{'enum':['h1','h2','h3','h4','h5','h6','p','span']},
                 'runs':{'type':'array','minItems':1,'items':run}}}}
    attrs = ''.join("{% if run.presentation['"+p+"'] is defined %}"+p+":{{ run.presentation['"+p+"']|e('html_attr') }};{% endif %}" for p in props)
    template = '<{{ data.headingTag|default(\'p\') }} class="component-composition-rich-text">{% for run in data.runs %}<span class="component-composition-rich-text__{{ run.tone }}"{% if run.presentation is defined %} style="'+attrs+'"{% endif %}>{{ run.text }}</span>{% endfor %}</{{ data.headingTag|default(\'p\') }}>\n'
    if responsive:
        for prop in props:
            old=prop+":{{ run.presentation['"+prop+"']|e('html_attr') }};"
            new=prop+":var(--text-run-{{ loop.index0 }}-"+prop+", {{ run.presentation['"+prop+"']|e('html_attr') }});"
            template=template.replace(old,new)
    if source_metrics:
        # The block's line strut must use its source typography, rather than a
        # larger unrelated global paragraph default. Per-run spans still retain
        # their own formatting and missing presentation keeps the old fallback.
        root_props=('font-family','font-size','font-weight','line-height','letter-spacing','font-variation-settings')
        root_attrs=''
        for prop in root_props:
            value="{{ data.runs[0].presentation['"+prop+"']|e('html_attr') }}"
            if responsive:value='var(--text-run-0-'+prop+', '+value+')'
            root_attrs+="{% if data.runs[0].presentation['"+prop+"'] is defined %}"+prop+':'+value+';{% endif %}'
        template=template.replace('class="component-composition-rich-text">','class="component-composition-rich-text" style="'+root_attrs+'">',1)
    scss = '''.component-composition-rich-text {
    margin: 0;
    font: var(--composition-text-weight) var(--composition-text-size)/var(--composition-text-line) var(--composition-text-family), sans-serif;
    font-optical-sizing: none;
    letter-spacing: var(--composition-text-tracking);
    &__primary { color: var(--composition-rich-primary); }
    &__muted { color: var(--composition-rich-muted); }
    > span { font-optical-sizing: none; }
}
'''
    if responsive:scss=scss.replace('    margin: 0;', '    margin: 0;\n    white-space: pre-line;',1)
    return {'json':json_bytes(schema),'tpl':template.encode(),'scss':scss.encode()}
