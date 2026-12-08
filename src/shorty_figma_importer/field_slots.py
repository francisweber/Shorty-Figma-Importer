"""Explicit master/slot extraction, independently of internal Auto Layout.

The project chooses the preview semantics. No HTML field type, validation,
submission or required rule is guessed from text, master names or appearance.
"""
from .adapters.hierarchy import atomic_component, captured_subtree


def extract_field(source, node_id, contract):
    if contract.get('version') != 1 or set(contract) != {'version','master','slots','semantics'}:
        raise ValueError('Unsupported field contract')
    if contract['semantics'] != 'readonly-text-preview':
        raise ValueError('Field semantics need an explicit supported project decision')
    proof = atomic_component(source, node_id, contract['master'])
    slots = contract['slots']
    if set(slots) != {'label','content','control'}: raise ValueError('Missing field slots')
    ids = {}; claimed = {node_id}
    for role, path in slots.items():
        current = node_id
        if not isinstance(path,list): raise ValueError('Invalid field slot path')
        for step in path:
            if type(step) is not int or step < 0: raise ValueError('Invalid field slot step')
            children = source.metadata(current,'children')
            if children['availability'] != 'captured' or step >= len(children['value']):
                raise ValueError('Missing field slot')
            current = children['value'][step]; claimed.add(current)
        ids[role] = current
    if any(i not in claimed and source.metadata(i,'visible').get('value') is not False for i in proof['nodes']):
        raise ValueError('Unmapped visible field structure')
    if len(set(ids.values())) != 3: raise ValueError('Ambiguous field slots')
    texts = [i for i in proof['nodes'] if source.nodes[i]['type']=='TEXT' and source.metadata(i,'visible').get('value') is not False]
    if set(texts) != {ids['label'],ids['content']}: raise ValueError('Unmapped visible field text')
    if source.nodes[ids['control']]['type'] not in ('INSTANCE','FRAME','COMPONENT'):
        raise ValueError('Invalid field control')
    def text(id):
        n = source.nodes[id]
        if n['type'] != 'TEXT' or not isinstance(n['characters'],str): raise ValueError('Missing field text')
        return n['characters']
    for id in proof['nodes']:
        if source.metadata(id,'reactions').get('value'):
            raise ValueError('Field interaction requires an explicit behavior contract')
    return {'label':text(ids['label']),'placeholder':text(ids['content']),
            'id':'field-'+node_id.replace(':','-'), 'readonly':True}, ids, proof


def field_resources():
    from .output_contract import json_bytes
    # Explicit static preview defaults, not inferred domain field semantics.
    template='''<div class="component-composition-field">
    <label class="component-composition-field__label" for="{{ data.id }}">{{ data.label }}</label>
    <input class="component-composition-field__control" id="{{ data.id }}" type="text" placeholder="{{ data.placeholder }}" readonly aria-readonly="true" data-function-status="static-preview">
</div>
'''
    schema={'metadataVersion':1,'name':'Composition Field','category':'content',
      'description':'Explicit read-only text preview, no domain field type or submission.',
      'dataSchema':{'$schema':'https://json-schema.org/draft/2020-12/schema','type':'object','additionalProperties':False,
        'required':['label','placeholder','id','readonly'],'properties':{
          'label':{'type':'string'},'placeholder':{'type':'string'},'id':{'type':'string','pattern':'^field-[a-zA-Z0-9_-]+$'},'readonly':{'const':True}}}}
    scss='''.component-composition-field {
    display: flex;
    flex-direction: column;
    gap: var(--field-gap);
    padding: var(--field-outer-padding, 0);
    min-width: 0;
    &__label { color: var(--field-label-color); font-family: var(--field-label-family), sans-serif; font-size: var(--field-label-size); font-weight: var(--field-label-weight); line-height: var(--field-label-line); }
    &__control { box-sizing: border-box; width: 100%; min-width: 0; height: var(--field-height); padding: var(--field-padding); border: var(--field-border); border-radius: var(--field-radius); background: var(--field-background); font-family: var(--field-family), sans-serif; font-size: var(--field-size); font-weight: var(--field-weight); line-height: var(--field-line); color: var(--field-color); }
    &__control::placeholder { color: var(--field-color); opacity: 1; }
}
'''
    return {'tpl':template.encode(),'json':json_bytes(schema),'scss':scss.encode()}
