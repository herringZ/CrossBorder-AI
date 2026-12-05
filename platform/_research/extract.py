import json, re, sys, html

def html_to_text(h):
    # normalize breaks
    h = h or ''
    h = re.sub(r'(?i)<br\s*/?>', '\n', h)
    h = re.sub(r'(?i)</(p|div|li|tr|h[1-6]|table|figure|ul|ol|blockquote)>', '\n', h)
    h = re.sub(r'(?i)</t[dh]>', ' | ', h)
    h = re.sub(r'(?i)<li[^>]*>', '- ', h)
    h = re.sub(r'(?i)<h([1-6])[^>]*>', lambda m: '\n' + '#'*int(m.group(1)) + ' ', h)
    h = re.sub(r'<[^>]+>', '', h)
    h = html.unescape(h)
    h = re.sub(r'[ \t]+', ' ', h)
    h = re.sub(r' *\n *', '\n', h)
    h = re.sub(r'\n{3,}', '\n\n', h)
    return h.strip()

for fid in sys.argv[1:]:
    path = f'guide_zh_{fid}.json'
    with open(path, 'r', encoding='utf-8-sig') as f:
        j = json.load(f)
    title = j.get('title', '')
    text = html_to_text(j.get('content',''))
    out = f'guide_zh_{fid}.txt'
    with open(out, 'w', encoding='utf-8') as f:
        f.write('TITLE: ' + title + '\n')
        f.write('DOCUMENT_ID: ' + str(j.get('document_id')) + '\n')
        f.write('='*70 + '\n')
        f.write(text + '\n')
    print(f'{fid} -> {out} ({len(text)} chars) title={title}')
