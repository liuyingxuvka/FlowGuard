"""Independent source-only review of document citations and optional request IDs."""
import argparse
import ast
from collections import Counter
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from inventory import (BASE, HERE, OLD, NEXT, FORM_GROUPS, CLI, SRC, REQUEST, Sources,
                       definition, form_counts, keyword, method_calls, products, read_draft,
                       require, transitions)

DOC_ID = 'source.document'
REQ_ID = 'archive.request'
REQUEST_TEST = 'tests/test_requests.py'
CITATION_TEST = 'tests/intent_engine/test_sources_strict.py'


def anchor(node, code):
    """Pin a reviewed expression or statement to its own AST node, ignoring comments."""
    target = ast.parse(code).body[0]
    if isinstance(target, ast.Expr):
        target = target.value
    signature = ast.dump(target)
    matches = [n for n in ast.walk(node) if type(n) is type(target) and ast.dump(n) == signature]
    require(len(matches) == 1, 'missing or ambiguous evidence for ' + code)
    return matches[0].lineno


def optional_id(main):
    candidates = [call for call in method_calls(main, 'add_argument')
                  if ast.unparse(call.func) == 'add.add_argument' and
                  [ast.literal_eval(a) for a in call.args] == ['--id']]
    require(len(candidates) == 1, 'review req add parser')
    call = candidates[0]
    require([k.arg for k in call.keywords] == ['dest'] and ast.literal_eval(keyword(call, 'dest')) == 'identifier',
            'review identifier destination, defaults and required flags')
    return call.lineno


def inspect_version(src):
    source, req, cli = src.tree(SRC), src.tree(REQUEST), src.tree(CLI)
    parse = definition(source, 'parse')
    main = definition(cli, 'main')
    writer = definition(cli, 'requests')
    auto = definition(req, '_store_locked')
    dispatch = {}
    for fn in ('store_request', 'store_choice'):
        calls = [n for n in ast.walk(writer) if isinstance(n, ast.Call) and getattr(n.func, 'id', '') == fn]
        require(len(calls) == 1 and ast.unparse(keyword(calls[0], 'identifier')) == 'options.identifier',
                'review request identifier forwarding')
        dispatch[fn] = calls[0].lineno
    return {
        CLI: dict(operation=anchor(main, "add = operations.add_parser('add')"),
                  file=anchor(main, "add.add_argument('file')"), optional_id=optional_id(main), **dispatch),
        REQUEST: dict(automatic_id=anchor(auto, 'identifier is None'), id_digest=anchor(auto, 'identifier = prefix + digest[:width]'),
                      fold=anchor(definition(req, 'quote_matches'), "source = ' '.join(text.split())"),
                      elision=anchor(definition(req, 'quote_matches'), "quote.split('...')"),
                      exact=anchor(definition(req, 'exact_quote'),
                                   "return bool(words) and words in normalize_newlines(decode_text(raw)[0].encode('utf-8')).decode('utf-8')")),
        SRC: dict(document_pattern=anchor(source, r"""DOC_FORM = re.compile(r'doc (\S+) "(.*)"', re.S)"""),
                  strict=anchor(definition(source, '_canonical'),
                                "return Source('doc', text, path=document[1], quote=document[2], strict=True)"),
                  strict_parse=anchor(parse, 'source = _canonical(text)'),
                  split=anchor(parse, 'parts = shlex.split(text)'),
                  sdk=anchor(parse, """return Source('doc', text, path=path if colon and line.isdigit() else parts[1],
                                          quote=parts[2], line=int(line) if colon and line.isdigit() else 0)"""),
                  rule=anchor(definition(source, '_rule_entry'), 'problems.extend(_source_problems(source))'),
                  known=anchor(definition(source, '_known_entry'), "problems.extend(_source_problems(value['source']))"),
                  validator=anchor(definition(source, '_source_problems'), '_canonical(source) is None'),
                  match=anchor(definition(source, '_problem'), 'matches = exact_quote if src.strict else _legacy_match'),
                  legacy=anchor(definition(source, '_legacy_match'), 'return quote_matches(decode_text(raw)[0], words)')),
        REQUEST_TEST: dict(omitted_id=anchor(definition(src.tree(REQUEST_TEST), 'test_final_request_ids_and_stdin_keep_utc_time'),
                                             "_call(root, capsys, 'req', 'add', str(source))")),
        CITATION_TEST: dict(document=src.at(CITATION_TEST, 'test_a_strict_document_source_needs_authority_docs_and_its_exact_words'),
                            parsed=src.at(CITATION_TEST, 'test_a_strict_source_is_the_request_or_document_form_read_as_written'))}


def revise(original, role):
    form_counts(original)
    revised = deepcopy(original)
    rows = []
    for row in revised['forms']:
        if row['id'] == DOC_ID:
            require(row['scope'] == 'SDK and catalogs' and row['category'] == 'citation'
                    and row['syntax'] == 'doc PATH "words"', 'review document split')
            rows.extend([
                dict(row, id='source.document.sdk', scope='SDK direct source', previous_id=DOC_ID,
                     syntax='doc PATH[:LINE] WORDS (three shell tokens, e.g. doc spec.md:12 "two words")',
                     owner=SRC + ':parse,authority,_legacy_match',
                     purpose='Parse an optional numeric line hint. Match words with folded whitespace and ... elision.',
                     matcher=REQUEST + ':quote_matches'),
                dict(row, id='source.document.catalog', scope='rules.toml and known.toml', previous_id=DOC_ID,
                     syntax='doc PATH "words" (non-whitespace path token, literal double-quoted words)',
                     owner=SRC + ':_canonical,_source_problems,_problem',
                     purpose='Match literal text after newline normalization. No shell escapes or numeric line extraction.',
                     matcher=REQUEST + ':exact_quote')])
            continue
        if row['id'] == REQ_ID:
            require(row['syntax'] == 'req add FILE --id ID', 'review request syntax')
            row.update(syntax='req add FILE [--id ID]', owner=REQUEST + ':store_request,_store_locked',
                       optional_id_evidence=REQUEST_TEST,
                       identifier='Omitting --id generates an ID from UTC date and digest. Same archive record type.')
        rows.append(row)
    require({DOC_ID, REQ_ID} <= {r['id'] for r in original['forms']}, 'missing reviewed form')
    revised.update(forms=rows, reviewed_complete=False, status='independent draft, source inspection only',
                   review_scope='Split direct SDK document references and strict catalog document citations on both sides. Clarify optional archive ID.')
    counts = form_counts(revised)
    revised['counts'] = {
        role + '_forms': counts['forms-only'],
        role + '_forms_by_category': dict(sorted(Counter(r['category'] for r in rows).items())),
        'recorded_within_form_controls': len(revised['within_form_controls']),
        role + '_forms_plus_recorded_controls': counts['forms-and-controls']}
    return revised


def comparisons():
    # Keep all first-pass outputs unchanged and require them to reproduce exactly.
    prior = products()
    digests = {}
    for name, doc in prior.items():
        raw = (HERE / name).read_bytes()
        require(raw == encode(doc), 'original reconstruction changed: ' + name)
        digests[name] = sha256(raw).hexdigest()
    original, digests['forms_70.draft.json'] = read_draft('forms_70.draft.json')
    drafts = dict(reference=original, candidate=prior['forms_80.draft.json'])
    independent = {key: revise(doc, 'baseline' if key == 'reference' else 'candidate') for key, doc in drafts.items()}
    sources = dict(reference=Sources('old-src', OLD), candidate=Sources('next-src', NEXT))
    evidence = {k: inspect_version(src) for k, src in sources.items()}
    for k, src in sources.items():
        require(independent[k]['source'] == src.pin, 'review pin mismatch')
        src.evidence(independent[k])
    def summary(group):
        counts = {key: form_counts(doc) for key, doc in group.items()}
        for k, doc in group.items():
            counts[k]['citations'] = sum(row['category'] == 'citation' for row in doc['forms'])
            counts[k]['controls'] = len(doc['within_form_controls'])
        counts['delta'] = {k: v - counts['reference'][k] for k, v in counts['candidate'].items()}
        return counts
    changes = transitions(independent['reference'], independent['candidate'], FORM_GROUPS, lambda r: r['id'])
    require(changes == prior['diff.draft.json']['form_changes'], 'asymmetric review adjustments')
    report = dict(status='source-only independent review, no gate decision', reviewed_complete=False,
                  reference=OLD, candidate=NEXT, prior_sha256=digests,
                  inherited=summary(drafts), independent=summary(independent),
                  cli_counts=prior['diff.draft.json']['cli_counts'],
                  same_revision_on_both_sides={DOC_ID: ['source.document.sdk', 'source.document.catalog'],
                                               REQ_ID: 'req add FILE [--id ID]'},
                  form_changes=changes, reviewed_source_lines=evidence,
                  source_sha256={k: {file: src.digests[file] for file in evidence[k]} for k, src in sources.items()})
    return {'forms_70.independent.draft.json': independent['reference'],
            'forms_80.independent.draft.json': independent['candidate'], 'review.draft.json': report}


def encode(doc):
    return (json.dumps(doc, ensure_ascii=False, indent=2) + '\n').encode('utf-8')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--write', action='store_true', help='write only the independent review outputs')
    args = parser.parse_args()
    docs = comparisons()
    for name, doc in docs.items():
        path = HERE / name
        require(not path.is_symlink(), 'unexpected link')
        if args.write:
            path.write_bytes(encode(doc))
        else:
            require(path.read_bytes() == encode(doc), 'review changed: ' + name)
    print('Static drafts only. No gate decision.')
    for key in ('inherited', 'independent'):
        print(key, docs['review.draft.json'][key])


if __name__ == '__main__':
    main()
