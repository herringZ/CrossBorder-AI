import json, sys, io

def load(pid):
    with open(f'api_id_{pid}.json','r',encoding='utf-8-sig') as f:
        return json.load(f)

def get_sample(j):
    rs = j.get('response_sample')
    if isinstance(rs, str):
        try: rs = json.loads(rs)
        except Exception: rs = []
    for s in (rs or []):
        if s.get('type') in ('JSON','Payload'):
            return s.get('value','')
    return ''

out = io.StringIO()
def w(*a): out.write(' '.join(str(x) for x in a)+'\n')

for pid in sys.argv[1:]:
    j = load(pid)
    w('='*70)
    w('API', j.get('api_name'), 'api_id=', pid, 'path=', j.get('path'))
    raw = get_sample(j)
    try:
        data = json.loads(raw)
    except Exception as e:
        w('sample parse fail:', e); w(raw[:800]); continue
    w('top-level keys:', list(data.keys()))
    resp = data.get('response')
    if isinstance(resp, dict):
        w('response keys:', list(resp.keys()))
        for arrkey in ('item_list','order_list','item'):
            arr = resp.get(arrkey)
            if isinstance(arr, list) and arr:
                w(f'  {arrkey}[0] keys:', list(arr[0].keys()))
                # nested item_list inside order
                for k,v in arr[0].items():
                    if isinstance(v, list) and v and isinstance(v[0], dict):
                        w(f'    {arrkey}[0].{k}[0] keys:', list(v[0].keys()))
    w('--- raw sample head ---')
    w(raw[:1200])
    w('')

with open('detail_dump.txt','w',encoding='utf-8') as f:
    f.write(out.getvalue())
print('written detail_dump.txt', len(out.getvalue()))
