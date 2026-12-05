import json, re, sys

def strip(s):
    return re.sub(r'<[^>]+>', '', s or '').replace('&nbsp;', ' ').replace('\u00a0',' ').strip()

def load(pid):
    with open(f'api_id_{pid}.json','r',encoding='utf-8-sig') as f:
        return json.load(f)

for pid in sys.argv[1:]:
    j = load(pid)
    print('='*80)
    print(f"API {j.get('api_name')} (api_id={pid})")
    print(f"path={j.get('path')}  url={j.get('url')}  method={j.get('method')} (2=GET,1=POST) is_get={j.get('is_get_method')}")
    print(f"module={j.get('module_name')}  rate_limit={j.get('rate_limit')}")
    d = j.get('define')
    if isinstance(d, dict):
        print('define:', strip(d.get('content','')))
    elif isinstance(d, str):
        print('define:', strip(d))
    # params may be str or dict
    p = j.get('params')
    if isinstance(p, str):
        try: p = json.loads(p)
        except Exception: p = {}
    if isinstance(p, dict):
        print('--- request_params ---')
        for it in p.get('request_params',[]) or []:
            print(f"  {it.get('name')} | type={it.get('type')} | required={it.get('required')} | {strip(it.get('description'))}")
        print('--- response_params ---')
        for it in p.get('response_params',[]) or []:
            print(f"  {it.get('name')} | type={it.get('type')} | {strip(it.get('description'))}")
    # request sample: grab Payload type
    rs = j.get('request_sample')
    if isinstance(rs, str):
        try: rs = json.loads(rs)
        except Exception: rs = []
    for s in (rs or []):
        if s.get('type') in ('Payload','cURL'):
            print(f"--- request_sample[{s.get('type')}] ---")
            print(s.get('value'))
            break
    resp = j.get('response_sample')
    if isinstance(resp, str):
        try: resp = json.loads(resp)
        except Exception: resp = []
    for s in (resp or []):
        if s.get('type') in ('JSON','Payload'):
            v = s.get('value','')
            print('--- response_sample ---')
            print(v[:1500])
            break
    print('--- api_permission ---')
    print(j.get('api_permission'))
    print()
