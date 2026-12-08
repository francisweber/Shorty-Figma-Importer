"""Create explicitly synthetic inputs using the existing composition contract."""
from pathlib import Path
import json, hashlib
ROOT=Path(__file__).resolve().parents[1]/'examples'/'synthetic'
def write(name,value):
 p=ROOT/name;p.parent.mkdir(parents=True,exist_ok=True)
 data=(json.dumps(value,indent=2)+'\n').encode() if not isinstance(value,str) else value.encode()
 p.write_bytes(data);return hashlib.sha256(data).hexdigest()
def main():
 ROOT.mkdir(parents=True,exist_ok=True)
 origin=[{'snapshot':'snapshot:source','nodes':['1:1']}]
 snap=write('figma/source.json',{'source':{'fileKey':'SyntheticDemo','pageId':'0:1','nodeId':'1:1','versionId':None},'synthetic':True,'nodes':[{'id':'1:1','type':'FRAME'}]})
 mapping=write('figma/mapping.json',{'synthetic':True,'description':'Original MIT example; no real Figma document or responsive design is claimed.'})
 evidence=[{'id':'snapshot:source','kind':'snapshot','path':'figma/source.json','sha256':snap,'figma':{'fileKey':'SyntheticDemo','pageId':'0:1','revision':{'status':'unavailable','id':None}}},{'id':'mapping:demo','kind':'mapping','path':'figma/mapping.json','sha256':mapping,'version':'1'}]
 resources=[]
 contents={'layouts/base.tpl':"<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\"><title>{{ page.title }}</title></head><body><main>{% block content %}{% endblock %}</main></body></html>\n",'components/demo-text/demo-text.tpl':'<p class="demo-text">{{ data.text }}</p>\n','components/demo-text/demo-text.scss':'.demo-text { font-family: system-ui; overflow-wrap: anywhere; }\n'}
 contents['components/demo-text/demo-text.json']=json.dumps({'metadataVersion':1,'name':'Demo text','category':'UI Components','description':'Synthetic public example','dataSchema':{'$schema':'https://json-schema.org/draft/2020-12/schema','type':'object','properties':{'text':{'type':'string'}},'required':['text'],'additionalProperties':False}})
 for name,content in contents.items():
  sha=write(name,content);resources.append({'path':name,'source':name,'sha256':sha,'state':'generated','origins':origin,'requires':[]})
 geometry={'x':0,'y':0,'width':320,'height':40}
 model={'format':'shorty-composition','version':1,'adapter':'synthetic-demo','page':{'id':'demo','layout':'layouts/base.tpl'},'pageData':{'title':'Synthetic demo'},'responsive':{'status':'unavailable'},'evidence':evidence,'mappings':['mapping:demo'],'resources':resources,'styles':{'values':'assets/styles/demo-values.scss','layout':'assets/styles/demo-layout.scss'},'instances':{'greeting':{'component':'demo-text','assets':[],'data':{'text':'Hello from an original synthetic example.'}}},'root':{'key':'greeting','kind':'component','component':'demo-text','instance':'greeting','geometry':geometry,'origins':origin}}
 write('figma/model.json',model)
 write('shorty.config.json',{'configVersion':1,'project':{'name':'Synthetic demo'},'site':{'url':'https://example.test'}})
 write('shorty.figma.json',{'format':'shorty-figma-project','version':1,'importer':{'version':'0.1.1','gitRevision':None},'contracts':{'output':1,'composition':1,'providerBindings':1},'figma':{'fileKey':'SyntheticDemo'},'mapping':{'adapter':'model-v1','directory':'figma'},'compositions':{'demo':{'model':'figma/model.json','nodeId':'1:1'}}})
if __name__=='__main__':main()
