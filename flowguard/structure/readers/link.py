"""Link file facts once into the existing graph; uncertain dispatch is an explicit edge."""
from pathlib import PurePosixPath
import posixpath
from .context import typescript_paths


def resolve_module(root, files, spelling, importer, kind, *, typescript_configs=None):
    """Read a local module spelling using the source path and configured TypeScript aliases."""
    return _module_resolution(root, files, spelling, importer, kind, typescript_configs=typescript_configs)[0]


def _module_resolution(root, files, spelling, importer, kind, *, typescript_configs=None):
    bases, reason = [], ''
    if spelling.startswith('.') or kind == 'include':
        bases.append(posixpath.normpath(posixpath.join(posixpath.dirname(importer), spelling)))
        if kind == 'include':
            bases.append(posixpath.normpath(spelling))
    else:
        aliases, reason = (typescript_paths(root, importer) if typescript_configs is None
                           else typescript_configs.paths(importer))
        for pattern, base, target in aliases:
            before, star, after = pattern.partition('*')
            if spelling == pattern or star and spelling.startswith(before) and spelling.endswith(after):
                middle = spelling[len(before):len(spelling)-len(after) if after else None] if star else ''
                bases.append(posixpath.normpath(posixpath.join(base, target.replace('*', middle))))
    hits = set()
    for base in bases:
        if base.startswith('../') or base == '..':
            continue
        options = [base, *(base + ext for ext in ('.ts','.tsx','.js','.jsx','.mts','.cts','.mjs','.cjs')),
                   *(posixpath.join(base,'index'+ext) for ext in ('.ts','.tsx','.js','.jsx'))]
        if base.endswith(('.js','.jsx')):
            stem = base.rsplit('.',1)[0]
            options += [stem+'.ts', stem+'.tsx']
        hits.update(path for path in options if path in files)
    return (next(iter(hits)) if len(hits) == 1 else None), reason


def link(con, lk, file, data):
    from ..store import _tid
    from ..query import tokens
    module = lk.primary[file]
    files = set(lk.primary)
    configs = getattr(lk, 'typescript_configs', None)
    rows = con.execute('SELECT id,qual,kind,raw FROM node WHERE file=?', (file,)).fetchall()
    from ..store import unpack
    declarations = [(ident, qual, kind, unpack(raw)) for ident, qual, kind, raw in rows]
    callable_names = {}
    for ident, qual, kind, raw in declarations:
        if kind in ('function', 'method') and (data['language'] not in ('javascript', 'typescript', 'tsx') or kind != 'method'):
            callable_names.setdefault(raw.get('declared_qual', qual), []).append(ident)
    edges = []

    def resolve(spelling, importer, kind):
        return resolve_module(lk.root, files, spelling, importer, kind, typescript_configs=configs)

    def exported(path, name, seen=frozenset()):
        if (path,name) in seen:
            return None
        facts = lk.data(path)
        value = facts.get('exports', {}).get(name)
        if isinstance(value, dict):
            target = resolve(value['module'],path,'reexport')
            return exported(target,value['name'],seen | {(path,name)}) if target else None
        if isinstance(value, str):
            target = lk.primary[path]+':'+value
            if any(row.get('binding_mutation') and not row.get('local_binding_mutation') and row['target'] == value
                   for row in facts.get('assignments', ())):
                return None
            declaration = con.execute('SELECT kind,raw FROM node WHERE id=?',(target,)).fetchone()
            if declaration:
                declared = unpack(declaration[1]).get('declared_qual',value)
                candidates = [qual for qual,raw in con.execute(
                    "SELECT qual,raw FROM node WHERE file=? AND kind IN ('function','method')",(path,))
                    if unpack(raw).get('declared_qual',qual) == declared]
                if declaration[0] in ('function','method') and len(candidates) != 1:
                    return None
                return target
            for binding in facts.get('bindings',[]):
                if binding.get('alias') == value:
                    source = resolve(binding['module'],path,'import')
                    return exported(source,binding['name'],seen | {(path,name)}) if source else None
        matches = []
        for item in facts.get('dependencies',[]):
            if item['kind'] == 'reexport' and item.get('name') == '*':
                source = resolve(item['module'],path,'reexport')
                if source and (result := exported(source,name,seen | {(path,name)})):
                    matches.append(result)
        return matches[0] if len(set(matches)) == 1 else None

    imports = {}
    rebound = {row['target'] for row in data.get('assignments', ())
               if row.get('binding_mutation') and not row.get('local_binding_mutation')}
    for item in data.get('dependencies', []):
        if 'source_reason' not in item:
            item['source_reason'] = item.get('reason', '')
        item['reason'] = item['source_reason']
        item['resolved'] = None
        item.pop('resolved_name', None)
        target, detail = (None, '')
        if item['module'] and not item.get('reason'):
            target, detail = _module_resolution(lk.root, files, item['module'], file, item['kind'],
                                                typescript_configs=configs)
        if target:
            item['resolved'] = lk.primary[target]
            if item['kind'] in ('import', 'reexport') and item.get('name') not in ('', '*'):
                if (definition := exported(target, item['name'])) is not None:
                    item['resolved_name'] = definition
            dst, prov = lk.primary[target], 'resolved'
            if item.get('alias') and item['kind'] == 'import':
                imports[item['alias']] = (target,item.get('name',''))
        else:
            dst, prov = f'unknown-import:{file}:{item["line"]}:{item.get("column",1)}', 'unknown'
            if not item.get('reason'):
                item['reason'] = detail or 'literal dependency is external, ambiguous or outside mapped roots'
        edges.append((module,dst,'imports-'+item['kind'],prov,file,item['line']))
    for holder in data.get('module_objects', ()):
        holder['imported_members'] = {member: exported(*imports[name]) for member, name in holder.get('members', {}).items()
                                      if name in imports and name not in rebound}
    def lexical_binding(site, kind):
        target = None
        name, scope = site.get('candidate', site['text']), site.get('scope', '')
        if data.get('parse_error'):
            return None, 'file has syntax errors; binding is only a partial syntax candidate'
        namespace = site.get('namespace_candidate', [])
        if len(namespace) == 2 and namespace[0] in imports and imports[namespace[0]][1] == '*' \
                and namespace[0] not in site.get('parameters', []) and namespace[0] not in site.get('shadows', []):
            target = exported(imports[namespace[0]][0], namespace[1])
        reason = site.get('reason', '')
        if not reason:
            matches = []
            if name not in imports or kind == 'renders':
                levels = scope.split('.') if scope else []
                while True:
                    expected = '.'.join([*levels, name])
                    matches = callable_names.get(expected, ())
                    if len(matches) == 1:
                        target = matches[0]
                        break
                    if matches or not levels:
                        break
                    levels.pop()
            if not matches and name in imports:
                target = exported(*imports[name])
        if target and not con.execute("SELECT 1 FROM node WHERE id=? AND kind IN ('function','method')", (target,)).fetchone():
            target = None
        if target and name in rebound:
            return None, 'callee binding may be reassigned by source code'
        return target, reason

    for call in data.get('syntax_calls', []):
        if 'source_reason' not in call:
            call['source_reason'] = call.get('reason', '')
        call['reason'] = call['source_reason']
        kind = 'renders' if call.get('kind') == 'jsx-element' else 'calls'
        target, call['reason'] = lexical_binding(call, kind)
        call['resolved'] = target
        if target:
            call['reason']=''
            prov, dst = 'resolved', target
        else:
            prov, dst = 'unknown', f'unknown-call:{file}:{call["line"]}:{call.get("column",1)}'
            if not call.get('reason'):
                call['reason'] = 'callee has no unique lexical/source binding in the mapped project'
        edges.append((call['node'],dst,kind,prov,file,call['line']))
    references = set()
    for site in data.get('value_refs', ()):
        site.pop('owner', None)
        target, _ = lexical_binding(site, 'refers')
        site['resolved'] = target
        if target:
            src = site['node']
            if site.get('holder') and module + ':' + site['holder'] in lk.consts:
                src = module + ':' + site['holder']
            site['owner'] = src
            references.add((src, target, 'refers', 'resolved', file, site['line']))
    edges.extend(sorted(references))
    con.executemany('INSERT INTO edge VALUES(?,?,?,?,?,?)',edges)
    con.executemany('INSERT INTO key VALUES(?,?,?,?,?)',
                    [(module+(':'+qual if qual else ''),kind,value,line,file)
                     for kind,value,line,qual in data.get('keys',[])])
    for ident,qual,kind,raw in declarations:
        for token in tokens(qual):
            con.execute('INSERT OR IGNORE INTO post VALUES(?,(SELECT nid FROM node WHERE id=?))',(_tid(con,lk.tids,token),ident))
    from ..store import save_facts, save_imports
    save_facts(con, file, data)
    save_imports(con, file, module, data)
