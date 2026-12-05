import json

with open('api_id_557.json','r',encoding='utf-8-sig') as f:
    j=json.load(f)
rs=j.get('response_sample')
if isinstance(rs,str): rs=json.loads(rs)
raw=[s for s in rs if s.get('type') in ('JSON','Payload')][0]['value']
# official sample has a stray leading duplicate '{'
raw2=raw.lstrip()
while raw2.startswith('{\n{'):
    raw2=raw2[2:].lstrip()
try:
    data=json.loads(raw2)
except Exception as e:
    print('parse fail',e); 
    # fallback: find first '{' then last '}'
    s=raw[raw.find('{'): raw.rfind('}')+1]
    data=json.loads(s)
resp=data.get('response',{})
ol=resp.get('order_list',[])
print('response keys:', list(resp.keys()))
print('order_count:', len(ol))
if ol:
    print('ORDER fields ('+str(len(ol[0]))+'):')
    for k in ol[0].keys():
        print('  -',k)
    for k,v in ol[0].items():
        if isinstance(v,list) and v and isinstance(v[0],dict):
            print('  NESTED',k,'[0] keys:', list(v[0].keys()))
