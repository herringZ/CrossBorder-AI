import json, re, sys, io

def strip(s):
    return re.sub(r'<[^>]+>', '', s or '').replace('&nbsp;', ' ').replace('\u00a0',' ').strip()

def load(pid):
    with open(f'api_id_{pid}.json','r',encoding='utf-8-sig') as f:
        return json.load(f)

def get_sample(j):
    rs = j.get('response_sample')
    if isinstance(rs,str):
        try: rs=json.loads(rs)
        except Exception: rs=[]
    for s in (rs or []):
        if s.get('type') in ('JSON','Payload'):
            return s.get('value','')
    return ''

ids = [int(x) for x in sys.argv[1:]]
out = io.StringIO()
def w(*a): out.write(' '.join(str(x) for x in a)+'\n')

for pid in ids:
    j = load(pid)
    w('='*80)
    w(f"API {j.get('api_name')} (api_id={pid})")
    w(f"path={j.get('path')} url={j.get('url')} method={j.get('method')} (2=GET,1=POST) rate_limit={j.get('rate_limit')}")
    p = j.get('params')
    if isinstance(p,str):
        try: p=json.loads(p)
        except Exception: p={}
    if isinstance(p,dict):
        req = [f"{x.get('name')}({x.get('type')},{x.get('required')})" for x in (p.get('request_params') or [])]
        w('REQ:', ', '.join(req) if req else '(none / common only)')
        resp = [x.get('name') for x in (p.get('response_params') or [])]
        w('RESP params:', ', '.join(resp) if resp else '(object)')
    # response sample top structure
    raw = get_sample(j)
    try:
        data=json.loads(raw.lstrip().lstrip('{').lstrip() if raw.strip().startswith('{\n{') else raw)
    except Exception:
        data=None
    if isinstance(data,dict):
        resp=data.get('response')
        if isinstance(resp,dict):
            w('RESP sample keys:', list(resp.keys()))
            for k in ('item_list','model_list','variation_list','item','order_list','shipment_list','tracking_info','channel_list'):
                if isinstance(resp.get(k),list) and resp[k] and isinstance(resp[k][0],dict):
                    w(f'  {k}[0] keys:', list(resp[k][0].keys()))
    w('api_permission:', j.get('api_permission'))
    w('')

with open('api_summary_tw.txt','w',encoding='utf-8') as f:
    f.write(out.getvalue())
print('written api_summary_tw.txt', len(out.getvalue()), 'chars for', len(ids), 'APIs')
