"""Standalone public-tag syntax inventory. Reads source via git show. Runs no project code."""
import ast, collections, hashlib, json, pathlib, re, subprocess

OUT = pathlib.Path(__file__).resolve().parent
ROOT = OUT.parents[1]
DRAFT = ROOT / 'proof/weight'
PIN = '1978ef770b86001ab427941ea8888c304fefbe3d'
def git(*args):
    return subprocess.check_output(['git','-C',str(ROOT/'FlowGuard'), *args]).decode('utf8').strip()
assert git('rev-parse', 'v7.0.0^{commit}') == PIN
def read(path):
    return git('show', PIN+':'+path)
def tree(part):
    return ast.parse(read('flowguard/'+part+'.py'))
def constants(module):
    return {s.targets[0].id:ast.literal_eval(s.value) for s in module.body if isinstance(s,ast.Assign)
            and isinstance(s.targets[0],ast.Name) and s.targets[0].id in
            ['COMMANDS','EARLIER_COMMANDS','REMOVED_COMMANDS','FLOWGUARD_KEYS','ACTS','KINDS','LITERAL_CALLS','REPLIES']}
def definition(module,name):
    return next(s for s in module.body if isinstance(s,ast.FunctionDef) and s.name==name)
def save(name, value):
    raw=(json.dumps(value,indent=2,ensure_ascii=False)+'\n').encode()
    (OUT/name).write_bytes(raw)
    return hashlib.sha256(raw).hexdigest()
def draft(part):
    return json.loads((DRAFT/(part+'_70.draft.json')).read_bytes())
cli=draft('cli')
forms=draft('forms')
assert cli['source']==forms['source']==PIN
module=tree('intent/cli')
cmd_const=constants(module)
commands=[]; operations=[]; parser_scopes={'parser':''}
groups={'visible_options':[], 'compatibility_only_options':[], 'refusal_only_options':[], 'positionals':[]}
main=definition(module,'main')
for statement in main.body:
    if isinstance(statement,ast.Expr):
        target,call=None,statement.value
    elif isinstance(statement,ast.Assign) and isinstance(statement.targets[0],ast.Name):
        target,call=statement.targets[0].id,statement.value
    else:
        continue
    if not isinstance(call,ast.Call): continue
    func=ast.unparse(call.func)
    if func=='add_parser':
        name=ast.literal_eval(call.args[0])
        commands.append(name)
        if target: parser_scopes[target]=name
    elif func.endswith('.add_subparsers'):
        parser_scopes[target]=parser_scopes[func.split('.')[0]]
    elif func.endswith('.add_parser'):
        scope=parser_scopes[func.split('.')[0]]
        name=ast.literal_eval(call.args[0])
        operations.append(dict(scope=scope,name=name,line=statement.lineno))
        if target: parser_scopes[target]=scope+' '+name
    elif func.endswith('.add_argument'):
        scope=parser_scopes[func.split('.')[0]]
        action=next((ast.unparse(k.value) for k in call.keywords if k.arg=='action'),'')
        for arg in call.args:
            spelling=ast.literal_eval(arg)
            group=({'_RemovedOption':'refusal_only_options','_KindOption':'compatibility_only_options'}
                   .get(action,'visible_options' if spelling.startswith('-') else 'positionals'))
            groups[group].append((scope,spelling,statement.lineno))
for group,records in groups.items():
    assert sorted(records)==sorted((r['scope'],r['spelling'],r['line']) for r in cli[group]),group
assert set(commands)==set(cmd_const['COMMANDS'])==set(cli['command_names'])
assert set(cmd_const['EARLIER_COMMANDS'])|set(cmd_const['REMOVED_COMMANDS'])==set(cli['refusal_only_commands'])
assert operations==cli['operations']
manual={(s.test.left.value,s.lineno) for s in main.body if isinstance(s,ast.If) and isinstance(s.test,ast.Compare)
        and isinstance(s.test.left,ast.Constant) and s.test.left.value.startswith('--')}
assert manual=={(r['spelling'],r['line']) for r in cli['manually_parsed_public_options']}=={('--root',4612)}
assert '--root' in read('.agents/skills/flowguard/reference.md')
def flags(part, function, action):
    return sorted(ast.literal_eval(c.args[0]) for c in ast.walk(definition(tree(part),function))
                  if isinstance(c,ast.Call) and isinstance(c.func,ast.Attribute) and c.func.attr==action
                  and ast.literal_eval(c.args[0]).startswith('-'))
assert flags('intent/plugin','pytest_addoption','addoption')==sorted(cli['separate_tool_surfaces']['pytest_plugin'])
assert flags('intent/vitest','main','add_argument')==sorted(cli['separate_tool_surfaces']['vitest_adapter_options'])
cli_counts={'commands':len(commands),'operations':len(operations)}
spells=[]
for label,group in [('visible','visible_options'),('public','manually_parsed_public_options'),('accepted','compatibility_only_options')]:
    spells.extend(row['spelling'] for row in cli[group])
    cli_counts[label+'-distinct']=len(set(spells))
    cli_counts[label+'-scoped']=len(spells)
assert list(cli_counts.values())==[8,6,19,20,20,21,21,22]

# Source check the draft's most easily missed enumerable grammar lists.
config=constants(tree('structure/store'))['FLOWGUARD_KEYS']
acts=constants(tree('intent/sources'))['ACTS']
kinds=constants(tree('intent/docs'))['KINDS']
opts=definition(tree('intent/api'),'rule').args
old={row['id']:row for row in forms['forms']}
controls={row['id']:row for row in forms['within_form_controls']}
excluded={row['id']:row for row in forms['read_only_or_out_of_scope']}
assert len(old)==51 and len(controls)==24 and len(excluded)==11
assert {k[7:] for k in old if k.startswith('config.')} == (set(config)-{'ledger'})|{'ledger.paths','ledger.exclude'}
assert {k[14:] for k in old if k.startswith('catalog.known.')}==set(acts)
assert {k[18:] for k in old if k.startswith('markdown.generate.')}==set(kinds)
assert {k[9:] for k in controls if k.startswith('sdk.rule.')}=={a.arg for a in opts.args[-len(opts.defaults):]}
assert set(constants(tree('map/requests'))['REPLIES'])=={'typed','selected'}
assert constants(tree('intent/loader'))['LITERAL_CALLS']=={'D','Decimal','date','datetime','timedelta','Refused'}

# Conservative semantic split, based solely on v7's parser and independent validation paths.
def expand(key, syntax, purpose, owner=None):
    old[key].update(syntax=syntax, purpose=purpose)
    if owner: old[key].update(owner=owner)
def add(base, key, syntax, purpose, owner=None):
    assert key not in old
    old[key]=dict(old[base], id=key)
    expand(key,syntax,purpose,owner)
expand('markdown.about','<!-- flowguard: about PATH -->','An individual file, including an unmapped one.')
add('markdown.about','markdown.about.folder','<!-- flowguard: about DIR/ -->','Mapped files below a directory.','flowguard/intent/docs.py:module_files')
add('markdown.about','markdown.about.symbol','<!-- flowguard: about PATH:SYMBOL -->','Actual declaration, with lookup and ambiguity checking.','flowguard/intent/docs.py:findings')
expand('source.document','doc PATH "words" (catalog)','Exact citation of authority text.','flowguard/intent/sources.py:_canonical,catalog_authority')
add('source.document','source.document.intent','doc PATH[:LINE] "words" (intent)','Shell quoting, optional line suffix, whitespace-folding match.','flowguard/intent/sources.py:parse,authority')
expand('comment.writers','flowguard: writers Model.field function','Resolve the function in this module.')
add('comment.writers','comment.writers.external','flowguard: writers Model.field PATH:function','Resolve a repository-relative source file and function.','flowguard/intent/anchor_syntax.py:_position')
add('sdk.flow','sdk.flow.edge','edges=[(FROM, TO)]','An explicit directed edge, arity and endpoints validated separately.','flowguard/intent/flow.py:Flow,validate')
seed=excluded.pop('ledger.legacy-seed')
seed.pop('state')
old[seed['id']]=dict(seed,category='ledger',evidence=old['ledger.listed']['evidence'],
                     syntax='existing ["FILE:FUNCTION:CAUGHT"] count, reason, rule="legacy" (prior "旧账")',
                     purpose='Generated only by ledger init. Existing counts may decrease. Never authorize additional legacy handlers.')
for suffix,syntax in [('symbol','sites=["PATH:SYMBOL"]'),('document','sites=["PATH.md"]')]:
    key='catalog.known-site-'+suffix
    old[key]=dict(controls.pop(key),syntax=syntax,owner='flowguard/intent/sources.py:_site_problem,known_sites')
for suffix,syntax in [('finding','finding="same:GROUP"'),('fix-text','fix="correction"'),('asked','asked="YYYY-MM-DD"'),('source','source=SOURCE')]:
    controls['catalog.known-'+suffix]['syntax']=syntax
for act in acts:
    required=['sites','why','act']+{'ask':['ask'],'ignore':['finding'],'reviewed':['finding','evidence']}.get(act,[])
    old['catalog.known.'+act].update(fields=required, other_addressable_fields=[
        key for key in ('ask','asked','fix','source','finding') if key not in required])
# Test paths are lexical witnesses, not a claim that any test ran.
for witness,keys in {
    'structure/test_reader_context':'config.propagate',
    'intent_engine/test_ledger':'config.archives',
    'intent_engine/test_agreement_spellings':'comment.same.reference comment.writers comment.writers.external comment.together comment.same.fields comment.same.projection comment.together.operation comment.together.partner-literal comment.together.exception',
    'intent_engine/test_anchor_inputs':'comment.same.inputs-context',
    'intent_engine/test_literal_copies':'comment.same.literal',
    'intent_engine/test_owner_copies':'comment.same.parameter-alias',
    'intent_engine/test_flow_lower_projection':'sdk.rule.supersedes',
    'intent_engine/test_composition':'sdk.rule.uses',
    'intent_engine/test_catalog':'sdk.rule.confirmed',
    'intent_engine/test_retired_bindings':'sdk.rule.equivalent',
    'intent_engine/test_session_brief':'sdk.rule.quote',
    'intent_engine/test_flow_model':'sdk.row.retired',
    'test_requests':'archive.typed-choice archive.selected-choice',
}.items():
    for key in keys.split(): (old|controls)[key]['evidence']='tests/'+witness+'.py'
paths=set(git('ls-tree','-r','--name-only',PIN,'flowguard','tests').splitlines())
for k,row in (old|controls).items():
    assert row['evidence'] in paths and row['owner'].split(':')[0] in paths, k
assert len(old|controls|excluded)==len(old)+len(controls)+len(excluded)
category=collections.Counter(r['category'] for r in old.values())
counts={'baseline_forms':len(old),'baseline_forms_by_category':dict(sorted(category.items())),
        'recorded_within_form_controls':len(controls),'baseline_forms_plus_recorded_controls':len(old)+len(controls)}
forms.update(status='Independent conservative reconstruction only. No gate verdict.',
             counting_convention='See audit-note.md. Distinguish independently validated persisted forms and binding scopes.',
             counts=counts,forms=list(old.values()),within_form_controls=list(controls.values()),read_only_or_out_of_scope=list(excluded.values()))
print(json.dumps(dict(pin=PIN,cli=cli_counts,forms=counts,excluded=len(excluded),
    reviewed_inventory_sha256=save('forms_70.review.json',forms)),indent=2))
