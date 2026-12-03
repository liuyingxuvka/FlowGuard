"""Resolve one Python receiver description for reads, writes and calls."""


CONTAINER_METHODS = {
    'list': frozenset('append extend insert remove pop clear sort reverse'.split()),
    'dict': frozenset('update setdefault pop popitem clear'.split()),
    'set': frozenset('add remove discard pop clear update difference_update intersection_update symmetric_difference_update'.split()),
    'deque': frozenset('append appendleft extend extendleft pop popleft clear insert remove reverse rotate'.split()),
}
PYTHON_MUTATORS = frozenset().union(*CONTAINER_METHODS.values())


class ReceiverTypes:
    def __init__(self, records, canonical, is_class):
        self._canonical = canonical
        self._class = is_class
        self._names = {}
        self._fields = {}
        self._containers = {}
        self._declared = set()
        for data in records:
            for row in data.get('field_types', ()):
                field = row['field']
                owner, dot, member = field.partition(':')[2].rpartition('.')
                if dot:
                    module = field.partition(':')[0]
                    key = self._name(f'{module}:{owner}') + '.' + member
                else:
                    key = self._name(field.removesuffix('()')) + '()'
                if row.get('declared') or row.get('constructs'):
                    self._declared.add(key)
                    proof = self._containers.setdefault(key, (set(), set()))
                    proof[int(not row.get('declared'))].add(row.get('container'))
                if not row['type'] and (row.get('declared') or row.get('class_default')):
                    continue
                sources = self._fields.setdefault(key, (set(), set()))
                value = self._name(row['type']) if row['type'] else None
                if value and value.endswith('()') and self._class(value.removesuffix('()')):
                    value = value.removesuffix('()')
                sources[int(bool(row.get('inferred')))].add(value)

    def _name(self, value):
        suffix = '()' if value.endswith('()') else ''
        ident = value.removesuffix('()')
        if ident not in self._names:
            self._names[ident] = self._canonical(ident) or ident
        return self._names[ident] + suffix

    def _next(self, key):
        declared, inferred = self._fields.get(key, (set(), set()))
        known = (declared | inferred) - {None}
        if len(known) > 1:
            return False  # evidence explicitly points to different classes
        if len(known) == 1 and (declared or None not in inferred):
            return next(iter(known))
        return None

    def declares(self, kind, field):
        return self._name(kind) + '.' + field in self._declared

    def mutates(self, kind, field, method):
        if method in ('item assign', 'item delete'):
            return True
        declared, constructed = self._containers.get(kind + '.' + field, (set(), set()))
        proof = declared or constructed
        return len(proof) == 1 and method in CONTAINER_METHODS.get(next(iter(proof)), ())

    def resolve(self, kind, path=()):
        """Class ID, None when unproved, False when the declaration or assignments conflict."""
        kind = self._name(kind)
        seen = set()
        for part in ('', *path):
            if part:
                kind = self._next(kind + '.' + part)
            while kind and kind.endswith('()'):
                if kind in seen:
                    return None
                seen.add(kind)
                called = kind.removesuffix('()')
                kind = called if self._class(called) else self._next(kind)
            if not kind:
                return kind
        return kind
