"""Bounded proposals from raw capture alone; no saved Composition lookup."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from shorty_figma_importer.mapping_preparation import analyze, protect_confirmed, run_mapping_preparation
from shorty_figma_importer.output_contract import json_bytes, digest


class MappingPreparationTests(unittest.TestCase):
    def setUp(self):
        self.temp=TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name)/'project';self.root.mkdir()
        self.source={'source':{'fileKey':'File','pageId':'0:0','nodeId':'0:1','versionId':None},'nodes':[]}
        def node(id,parent,type,children=(),width=100):
            return {'id':id,'parent':parent,'type':type,'name':'not semantic','children':list(children),'visible':True,
                    'x':0,'y':0,'width':width,'height':20,'layoutMode':'HORIZONTAL' if id=='0:1' else 'VERTICAL',
                    'layoutSizingHorizontal':'HUG','layoutSizingVertical':'HUG','layoutPositioning':'AUTO'}
        self.source['nodes']=[node('0:1','0:0','FRAME',['0:2','0:3']),node('0:2','0:1','FRAME',['0:4'],30),node('0:3','0:1','FRAME',['0:5'],80)]
        for id,parent,text in [('0:4','0:2','One'),('0:5','0:3','Different width')]:
            n=node(id,parent,'TEXT');n.update(characters=text,segments=[{'characters':text,'start':0,'end':len(text),
                'fontName':{'family':'Inter','style':'Regular'},'fontSize':16,'fontWeight':400,'lineHeight':{'unit':'AUTO'},
                'letterSpacing':{'unit':'PERCENT','value':0},'fills':[{'type':'SOLID','color':{'r':0,'g':0,'b':0}}]}]);self.source['nodes'].append(n)
        metadata={'dataSchema':{'type':'object','properties':{'text':{'type':'string'}},'required':['text'],'additionalProperties':False}}
        content=json_bytes(metadata);(self.root/'text.json').write_bytes(content)
        self.library={'format':'shorty-mapping-library','version':1,'text':{'component':'text','fontFamily':'Inter','field':'text','defaults':{},
            'styles':[{'property':'--text-size','path':['fontSize'],'convert':'px'}],
            'resources':[{'path':'components/text/text.json','source':'text.json','sha256':digest(content)}]},'masters':[]}
        self.save()

    def save(self):
        (self.root/'source.json').write_bytes(json_bytes(self.source));(self.root/'library.json').write_bytes(json_bytes(self.library))

    def result(self):self.save();return analyze(self.root,'source.json','library.json')
    def proposals(self,r,kind):return [p for p in r['proposals'] if p['kind']==kind]

    def test_clear_text_binding_and_fragment_use_existing_contract(self):
        r=self.result();texts=self.proposals(r,'text');self.assertEqual(len(texts),2)
        self.assertTrue(all(p['state']=='derivable' for p in texts));self.assertEqual(len(r['bindingDraft']['bindings']),4)
        self.assertTrue(all(b['confirmed'] is False for b in r['bindingDraft']['bindings']))
        self.assertEqual(len(r['compositionFragments']),2);self.assertEqual(texts[0]['sourceValues']['text'],'One')

    def test_horizontal_hug_repeat_allows_variable_widths(self):
        p=self.proposals(self.result(),'repeat')[0];self.assertEqual(p['structure']['layout'],'horizontal')
        self.assertEqual([v['value'] for v in p['structure']['variableReferenceWidths']],[30,80])
        self.assertEqual(p['state'],'confirmation-required');self.assertEqual(p['structure']['repeat']['fields'],{'field0':[0,0]})

    def test_vertical_repeat(self):
        self.source['nodes'][0]['layoutMode']='VERTICAL'
        self.assertEqual(self.proposals(self.result(),'repeat')[0]['structure']['layout'],'list')

    def test_missing_axis_does_not_invent_grid_or_breakpoint(self):
        self.source['nodes'][0]['layoutMode']='NONE'
        p=self.proposals(self.result(),'repeat')[0];self.assertIsNone(p['structure']['layout']);self.assertNotIn('breakpoint',str(p))

    def test_similar_but_structurally_different_items_are_not_merged(self):
        self.source['nodes'][4]['type']='RECTANGLE';self.source['nodes'][4].pop('segments');self.source['nodes'][4].pop('characters')
        self.assertEqual(self.proposals(self.result(),'repeat'),[])

    def test_names_and_flat_json_order_do_not_classify(self):
        before=self.result()['proposals']
        self.source['nodes'].reverse()
        for n in self.source['nodes']:n['name']='Footer Button H1 Card'
        after=self.result()['proposals']
        def structural(v):
            if isinstance(v,dict):return {k:structural(x) for k,x in v.items() if k!='snapshotSha256'}
            if isinstance(v,list):return [structural(x) for x in v]
            return v
        self.assertEqual(structural(before),structural(after))

    def test_missing_order_is_reported_not_reconstructed_from_flat_order(self):
        self.source['nodes'][0].pop('children')
        r=self.result();self.assertEqual(self.proposals(r,'repeat'),[])
        self.assertIn('mapping.order-unavailable',{d['code'] for d in r['diagnostics']})

    def test_ambiguous_master_registration_does_not_select_first(self):
        n=self.source['nodes'][1];n['type']='INSTANCE';n['main']={'id':'9:9','key':'master'}
        entry={'master':n['main'],'component':'text','resources':[]};self.library['masters']=[entry,deepcopy(entry)]
        p=self.proposals(self.result(),'component')[0];self.assertEqual(p['state'],'not-derivable')

    def test_unknown_master_remains_project_decision(self):
        n=self.source['nodes'][1];n['type']='INSTANCE';n['main']={'id':'9:9','key':'master'}
        p=self.proposals(self.result(),'component')[0];self.assertEqual(p['state'],'confirmation-required')
        self.assertEqual(p['structure']['master'],n['main'])

    def test_missing_text_formatting_is_not_flattened(self):
        self.source['nodes'][3].pop('segments')
        p=self.proposals(self.result(),'text')[0];self.assertNotEqual(p['state'],'derivable');self.assertFalse(p['bindings'])

    def test_missing_media_never_gets_placeholder_asset(self):
        n={'id':'0:6','type':'RECTANGLE','parent':'0:1','fills':[{'type':'IMAGE','imageHash':'unavailable'}]}
        self.source['nodes'].append(n);self.source['nodes'][0]['children'].append('0:6')
        p=self.proposals(self.result(),'media')[0];self.assertEqual(p['state'],'not-derivable');self.assertFalse(p['bindings'])

    def test_project_component_conflict_is_preserved(self):
        r=self.result();model={'root':{'key':'root','kind':'container','children':[{'kind':'component','component':'custom','instance':'existing','origins':[{'snapshot':'s','nodes':['0:4']}]}]}}
        before=deepcopy(model);protect_confirmed(r,model)
        self.assertEqual(model,before);p=self.proposals(r,'text')[0];self.assertIn('conflict',p);self.assertEqual(p['existingDecision']['status'],'preserved')

    def test_confirmed_bindings_and_exceptions_are_not_replaced_or_lost(self):
        r=self.result();model={'root':{'key':'root','kind':'container','children':[]}}
        contract={'bindings':[{'id':'kept','nodeId':'0:4','kind':'text','confirmed':True}],
                  'preserve':[{'binding':'price','value':'normal','expectedSource':'30px','reason':'Reviewed'}]}
        protect_confirmed(r,model,contract);protect_confirmed(r,model,{'bindings':[],'preserve':[]})
        self.assertEqual(len(r['protectedExceptions']),1)
        self.assertFalse(any(b['nodeId']=='0:4' and b['kind']=='text' for b in r['bindingDraft']['bindings']))

    def test_capture_only_does_not_read_models_or_project_configuration(self):
        (self.root/'shorty.figma.json').write_bytes(b'invalid');(self.root/'hidden-model.json').write_bytes(b'invalid')
        r=self.result();self.assertEqual({e['path'] for e in r['inputs']},{'source.json','library.json','text.json'})

    def test_two_runs_are_deterministic_and_read_only(self):
        self.save();before={p.name:p.read_bytes() for p in self.root.iterdir()}
        paths=[]
        for n in ('one','two'):
            path,r=run_mapping_preparation(self.root,'source.json','library.json',Path(self.temp.name)/n);paths.append(path)
        for name in ('mapping-proposals.json','mapping-summary.txt','binding-draft.json','composition-preparation.json'):
            self.assertEqual((paths[0]/name).read_bytes(),(paths[1]/name).read_bytes())
        self.assertEqual(before,{p.name:p.read_bytes() for p in self.root.iterdir()})

    def test_source_cycles_are_global_errors(self):
        self.source['nodes'][0]['parent']='0:2'
        with self.assertRaisesRegex(ValueError,'Cyclic'):self.result()

    def test_exact_node_supplement_works_without_any_mapping(self):
        detail=deepcopy(self.source);self.source['nodes'][3].pop('segments');self.save()
        (self.root/'detail.json').write_bytes(json_bytes(detail))
        r=analyze(self.root,'source.json','library.json',supplements=['detail.json'])
        p=self.proposals(r,'text')[0];self.assertEqual(p['state'],'derivable');self.assertEqual(p['bindings'][0]['snapshot'],'snapshot:detail.json')

    def test_conflicting_captures_are_not_silently_preferred(self):
        detail=deepcopy(self.source);detail['nodes'][3]['segments'][0]['fontSize']=50
        (self.root/'detail.json').write_bytes(json_bytes(detail));self.save()
        r=analyze(self.root,'source.json','library.json',supplements=['detail.json'])
        self.assertEqual(self.proposals(r,'text')[0]['state'],'confirmation-required')
        self.assertIn('differs',self.proposals(r,'text')[0]['uncertainties'][0])
