"""Resolve one Python receiver description for reads, writes and calls."""


class ReceiverTypes:
    def __init__(self, records, canonical, is_class):
        self._canonical = canonical
        self._class = is_class
        self._names = {}
        self._fields = {}
        for data in records:
            for row in data.get('field_types', ()):
                field = row['field']
                owner, dot, member = field.partition(':')[2].rpartition('.')
                if dot:
                    module = field.partition(':')[0]
                    key = self._name(f'{module}:{owner}') + '.' + member
                else:
                    key = self._name(field.removesuffix('()')) + '()'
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
