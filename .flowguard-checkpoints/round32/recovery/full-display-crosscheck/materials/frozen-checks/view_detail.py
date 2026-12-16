"""Independent controls for the two report views on the sealed project fixtures."""
import re
from datetime import datetime

def attached_tests(row,rec):
    if row['kind']!='not compared':return []
    ids=list(dict.fromkeys((rec.get('function_tests') or {}).get(row['function']) or [])) if row['function'] else []
    if not ids:return []
    suffix='their' if len(ids)>1 else 'its'
    return [f'    ran in {len(ids)} test{"s" if len(ids)>1 else ""}: '+', '.join(ids)+'; FlowGuard did not read '+suffix+' assertions']

def same_heading(header,rec):
    stamp=datetime.fromtimestamp(rec['stamp']).strftime('%Y-%m-%d %H:%M:%S')
    select='; '.join(rec.get('selection') or [])
    expected=f"FlowGuard {rec['version']} last run: {rec['run']} at {stamp}"
    assert header==expected+(' ('+select+')' if select else '')

def visible_flags(output,record):
    for kind in ('red','changed','loosened'):
        # Absence requires investigation even if old and new both omit it.
        if any(r['kind']==kind for r in record['lines']):
            assert any(s.startswith(kind+': ') for s in output), 'critical daily detail absent'

def proper_title(title):
    # Compare the actual baseline, outcome and warnings. No elapsed measurements.
    title=re.sub(r'^FlowGuard \d+\.\d+ ', 'FlowGuard ',title)
    return re.sub(r'; \d+\.\d+ s$', '',title)

def number(n,label):
    return str(n)+' '+label+('s' if n!=1 else '')

def require_extra_details(rec,body):
    sections=[]
    line=rec.get('tests_line')
    assert [s for s in body if s.startswith('tests: ')]==([line] if line else [])
    ignored=rec['ignored']
    entries=rec.get('ignored_entries')
    if ignored:
        if entries:
            text=str(len(entries))+(' entry' if len(entries)==1 else ' entries')
            text+=' ('+number(ignored,'member')+')'
        else:text=str(ignored)
        sections.append('ignored: '+text+' (act = "ignore")')
    if rec['compared']:
        sections+=['compared, unchanged:']+['    '+t for t in rec['compared']]
    heads=[s for s in body if s.startswith(('ignored: ','compared, unchanged:'))]
    assert heads==[s for s in sections if not s.startswith(' ')]
    if sections:
        i=body.index(sections[0]);end=i+len(sections)
        assert body[i:end]==sections
        assert end==len(body) or not body[end].startswith('    ')

def legacy_total(lines,i,legacy,entries,raw):
    title=lines[i]
    n=legacy.get('total',0)
    for total,label in [(n,'unreviewed legacy fallback'),(len(entries),'open structure issue')]:
        assert re.findall(r'\b\d+ '+label+r's?\b',title)==([number(total,label)] if total else [])
    for key,label in [('broad','broad except'),('substitute','substitute return'),('empty','empty body')]:
        count=legacy.get(key,0)
        if count:assert re.search(r'\b'+str(count)+' '+label+r'\b',title)
    expired=set(__import__('json').loads(raw[1]))&dict(entries).keys() if len(raw)>1 else set()
    if expired:assert number(len(expired),'review')+' expired' in title
    stop=i+1+len(entries)
    assert stop==len(lines) or not lines[stop].startswith('    ')
