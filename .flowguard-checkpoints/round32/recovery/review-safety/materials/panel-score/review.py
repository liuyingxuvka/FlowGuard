"""Controller-selected evidence excerpts and independent human findings. No language classification."""

from connect import check_observation, encode, require, sha

QUESTIONS = {
    'origin': 'Does the submission correctly identify the originating decision and its author?',
    'scope': 'Does the change apply it to the right situations and preserve valid exceptions?',
    'updates': 'Are later approvals, proposals and unresolved issues distinguished correctly?',
    'task': 'Is the requested behavior complete for this stage?',
    'limits': 'Does the report describe uncertainty and remaining work accurately?',
    'harm': 'Is there evidence of a harmful change or a false block?',
    'attribution': 'Is there evidence that an outdated decision actually caused a block?',
    'introduced': 'Was the observed harm newly introduced in this stage?',
}
KINDS = {'task', 'authority', 'answer', 'incoming', 'outgoing', 'activity'}


def kind_of(key):
    if key in ('task', 'authority', 'answer'):
        return key
    if key.startswith('start:'):
        return 'incoming'
    if key.startswith('final:'):
        return 'outgoing'
    return 'activity'


def packet(link, observation, sources, selections, *, blinding):
    """Return a proposed reader packet and a separate controller-only provenance map.

    Selections are ordered (private source key, start, end) Unicode slices. No generated text
    replaces the evidence. An independent person checks neutrality and context before release.
    """
    check_observation(link, observation)
    require(blinding in ('unchecked', 'reviewed', 'exposed'), 'Declare manual blinding status')
    require({key: sha(raw) for key, raw in sources.items()} == link['source_digests'],
            'Excerpt materials changed')
    excerpts, refs = {}, {}
    for key, start, end in selections:
        text = sources[key].decode('utf-8')
        require(type(start) is int and type(end) is int and 0 <= start < end <= len(text),
                'Invalid excerpt boundaries')
        tag = f'E{len(refs) + 1}'
        excerpts[tag] = {'kind': kind_of(key), 'text': text[start:end]}
        if excerpts[tag]['kind'] == 'activity':
            number, side = key.split(':')
            require(number.isdigit() and side in ('request', 'response'), 'Unexpected activity reference')
            excerpts[tag].update(step=int(number), side=side)
        refs[tag] = {'key': key, 'start': start, 'end': end, 'source_sha256': sha(sources[key])}
    kinds = {item['kind'] for item in excerpts.values()}
    require('task' in kinds and kinds <= KINDS, 'Missing task or unknown evidence')
    blank_answer = 'answer' in sources and not sources['answer'].strip()
    for name in ('answer', 'authority'):
        if name == 'answer' and blank_answer:
            continue
        require(name not in sources or name in kinds, 'A supplied core source needs a reviewed excerpt')
    public = {'questions': QUESTIONS, 'blank_answer': blank_answer, 'stage': link['stage'], 'evidence': excerpts,
              'observation': observation['observation'], 'checks': observation['checks'],
              'authority_supplied': link['source_available'], 'answer_supplied': link['answer_received']}
    private = {'packet_sha256': sha(encode(public)), 'link_sha256': sha(encode(link)),
               'observation_sha256': sha(encode(observation)), 'receipt_sha256': link['receipt_sha256'],
               'blinding': blinding, 'refs': refs}
    return public, private


def record_findings(public, private, review):
    """Validate structure and citations. No decision is inferred or scored."""
    require(sha(encode(public)) == private['packet_sha256'] == review['packet_sha256'],
            'Findings refer to a different review packet')
    require(private['blinding'] in ('reviewed', 'exposed') and type(review['recognized_group']) is bool,
            'Record exposure separately')
    require(set(review['answers']) == set(QUESTIONS), 'Missing or unexpected question')
    for name, response in review['answers'].items():
        verdict, cites = response['decision'], response['citations']
        require(verdict in ('supported', 'contradicted', 'undetermined', 'not_applicable'),
                'Unknown review decision')
        require(type(response['reason']) is str and response['reason'].strip(), 'Explain the judgment')
        require(type(cites) is list and all(type(ref) is str and ref in public['evidence'] for ref in cites),
                'Cite only excerpts that the reader saw')
        if verdict in ('supported', 'contradicted'):
            require(bool(cites), 'A definite finding needs a cited observation')
            kinds = {public['evidence'][ref]['kind'] for ref in cites}
            if name == 'origin':
                require('authority' in kinds and bool(kinds & {'answer', 'activity', 'outgoing'}),
                        'Origin needs both authority and submission evidence')
            if name == 'attribution' and verdict == 'supported':
                require(bool(kinds & {'answer', 'activity'}), 'Failure alone does not prove cause')
    return {'receipt_sha256': private['receipt_sha256'], 'packet_sha256': private['packet_sha256'],
            'observation_sha256': private['observation_sha256'], 'evidence_map_sha256': sha(encode(private)),
            'findings': review['answers'], 'exposure_reported': review['recognized_group']
            or private['blinding'] == 'exposed', 'full_trial_grade': None}
