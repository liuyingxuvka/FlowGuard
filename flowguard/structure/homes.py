"""Other homes (C-5): functions elsewhere that seem to decide what one node decides.

A single decision-site postings query over the generated store. Candidates come
from the postings index (token -> nodes): only nodes sharing a realized decision-site
signature are scored, and only a strong match (a site kind that names the decision) is a candidate.
The public ranking uses coverage score and identity.
A candidate is a pointer, not proof.
"""
from __future__ import annotations

import json
import math
from collections import Counter, defaultdict

from flowguard.map.common import begin_write
from . import features as ff
from . import decide
from .store import unpack

FUNCS = "('function','method')"


class Scorer:
    def __init__(self, con):
        self.con = con
        self.n = con.execute(f"SELECT COUNT(*) FROM node WHERE kind IN {FUNCS}").fetchone()[0] or 1
        self._df: dict[str, int] = {}


    def df(self, toks) -> dict[str, int]:
        need = [t for t in toks if t not in self._df]
        for i in range(0, len(need), 500):
            chunk = need[i:i + 500]
            for t in chunk:
                self._df[t] = 0
            for tok, count in self.con.execute(
                    f"SELECT t.tok, COUNT(*) FROM tok t JOIN post p ON p.tid = t.tid WHERE t.tok IN "
                    f"({','.join('?' * len(chunk))}) GROUP BY t.tok", chunk):
                self._df[tok] = count
        return self._df


    def row(self, ident: str):
        return self.con.execute("SELECT nid, id, kind, shape, size FROM node WHERE id = ?", (ident,)).fetchone()

    def common(self) -> frozenset:
        """Common decision fields from the same signature index used by candidate ranking."""
        build = self.con.execute("SELECT v FROM meta WHERE k='build'").fetchone()[0]
        cached = self.con.execute("SELECT v FROM meta WHERE k='common'").fetchone()
        if cached and json.loads(cached[0])[0] == build:
            return frozenset(json.loads(cached[0])[1])
        parts: dict[int, set] = {}
        for nid, tok in self.con.execute(
                "SELECT p.nid, t.tok FROM post p JOIN tok t ON t.tid = p.tid WHERE t.kind IN "
                "('sg') AND t.tok LIKE 'sg:field:%'"):
            body = tok[len('sg:field:'):]
            parts.setdefault(nid, set()).update(ff.name_parts(body))
        count = Counter(p for s in parts.values() for p in s)
        out = sorted(p for p, c in count.items() if c > ff.GENERIC_SHARE * self.n) if self.n >= 40 else []
        if not self.con.in_transaction:
            begin_write(self.con)
        self.con.execute("INSERT OR REPLACE INTO meta VALUES('common', ?)", (json.dumps([build, out]),))
        self.con.commit()
        return frozenset(out)














# ---- decision-site matching ---------------------------------------------------------------------------

SIG_WEIGHT = {"id": 3.0, "env": 3.0, "cfg": 2.5, "set": 3.0, "tup": 2.5, "v": 2.5, "f": 2.5, "field": 0.5, "r": 1.5, "n": 1.5, "t": 1.0,
              "m": 1.0, "s": 1.5, "k": 1.0, "p": 1.0, "flag": 0.8}
STRONG_SIG = {"id", "env", "cfg", "set", "tup", "v", "f"}   # one shared site of these kinds names the decision
SHOWN_FIRST = ("id", "env", "v", "set", "f", "tup", "cfg", "n", "t", "m", "s", "k", "p", "flag")
RARE_SHARE = 0.002                                          # a large number in fewer functions than this is rare
REVIEW_SITES = 5


def rare_frequency(df, n):
    return df <= max(5, RARE_SHARE * n)


def site_text(field: str, op: str, const: str) -> str:
    if op in ("is None", "is not None", "truth"):
        return f"{field} {op if op != 'truth' else ''}".strip()
    return f"{field} {OPS.get(op, op)} {const}".strip()


def sig_kind(tok: str) -> str:
    if tok.startswith("env:"):
        return "env"
    return tok[3:].split(":", 1)[0]


def _pick_rows(rows: list, line: int, text: str = "") -> list:
    """The map's sites of one realized site: those on its line (the engine counts the test's line, the map
    the statement's), else those of the nearest statement before it; among several, the ones whose sides
    the realized site's text names."""
    here = [r for r in rows if r[0] == line] or [r for r in rows if r[0] == max((x[0] for x in rows if x[0] <= line),
                                                                                  default=-1)]
    if text and len(here) > 1:
        named = [r for r in here if (r[1] and r[1] in text) or (r[3] and r[3] in text)]
        return named or here
    return here


def _parsed_site(row):
    line, field, op, const, encoded = row
    return line, field, op, const, set(json.loads(encoded or '[]'))


def _distinct_groups(groups):
    merged = {}                                          # one group per distinct signature set
    for group in groups:
        merged.setdefault(frozenset(group['sigs']), group)
    return list(merged.values())


def _home_groups(ident, rows, extra, raw):
    groups = [dict(node=ident, line=line, field=field, text=site_text(field, op, const), sigs=sigs)
              for line, field, op, const, sigs in rows if sigs]
    covered = {tok for group in groups for tok in group['sigs']}
    groups.extend(dict(node=ident, line=0, text=tok, sigs={tok}) for tok in extra if tok not in covered)
    groups.extend(dict(node=ident, line=line, field='', text=kind + ' ' + repr(text), sigs={'sg:r:' + text})
                  for line, kind, text in unpack(raw).get('results', [])
                  if text.strip().casefold() not in ('', 'pass', 'error', 'ok'))
    return _distinct_groups(groups)


def _site_rows(con, ident):
    return con.execute('SELECT line, field, op, const, sigs FROM site WHERE node = ? ORDER BY line', (ident,))


def site_groups(con, fid: str, sites=None) -> tuple[list[dict], str]:
    """The decision-site signature groups of a home: one per realized site (`sites`: [(node, line, text)],
    sites of the home or of functions it calls), or, without them, one per decision site of the home plus
    its environment variables and config keys. Returns (groups, mode)."""
    if sites is None:
        rows = [_parsed_site(row) for row in _site_rows(con, fid)]
        extra = [tok for (tok,) in con.execute(
            "SELECT t.tok FROM post p JOIN tok t ON t.tid = p.tid JOIN node n ON n.nid = p.nid "
            "WHERE n.id = ? AND (t.kind = 'env' OR t.tok LIKE 'sg:cfg:%') ORDER BY t.tok", (fid,))]
        row = con.execute('SELECT raw FROM node WHERE id=?', (fid,)).fetchone()
        return _home_groups(fid, rows, extra, row[0] if row else None), "the home's sites"
    groups = []
    by_node: dict = {}
    for node, line, text in (sites or ()):
        if node not in by_node:
            by_node[node] = _site_rows(con, node).fetchall()
        for row in _pick_rows(by_node[node], line, text):
            at, field, op, const, sigs = _parsed_site(row)
            if sigs:
                groups.append(dict(node=node, line=at, field=field, text=site_text(field, op, const), sigs=sigs))
    return _distinct_groups(groups), 'realized sites'


OPS = {"Lt": "<", "Gt": ">", "LtE": "<=", "GtE": ">=", "Eq": "==", "NotEq": "!=", "In": "in", "NotIn": "not in",
       "truth": "", "has": "has", "lacks": "lacks"}


class _ReviewIndex:
    def __init__(self, con):
        self._common = None
        self.nodes = {}
        self.homes = []
        self.raw = {}
        self.sites = defaultdict(list)
        self.extra = defaultdict(list)
        self.groups = {}
        self.df = Counter()
        self.postings = defaultdict(list)
        self.signatures = defaultdict(set)
        self.up, self.down = defaultdict(set), defaultdict(set)
        self.env = {}
        for nid, ident, file, line, qual, raw in con.execute(
                f'SELECT n.nid,n.id,n.file,n.line,n.qual,n.raw FROM node n JOIN file f ON f.path=n.file '
                f'WHERE n.kind IN {FUNCS} AND f.is_test=0 ORDER BY n.id'):
            self.nodes[nid] = (ident, file, line, 0)
            self.homes.append((ident, file, line, qual))
            self.raw[ident] = raw
        for ident, *row in con.execute(
                f'SELECT s.node,s.line,s.field,s.op,s.const,s.sigs FROM site s JOIN node n ON n.id=s.node '
                f'JOIN file f ON f.path=n.file WHERE n.kind IN {FUNCS} AND f.is_test=0 ORDER BY s.node,s.line,s.rowid'):
            self.sites[ident].append(_parsed_site(row))
        for tok, nid, extra in con.execute(
                "SELECT t.tok,p.nid,t.kind='env' OR t.tok LIKE 'sg:cfg:%' FROM tok t JOIN post p ON p.tid=t.tid "
                "WHERE t.kind IN ('sg','env') ORDER BY t.tok,p.nid"):
            self.df[tok] += 1                             # frequency includes every posting, even tests
            if nid in self.nodes:
                self.signatures[nid].add(tok)
                if sig_kind(tok) in STRONG_SIG or sig_kind(tok) in ('n', 'r'):
                    self.postings[tok].append(nid)
                if extra:
                    self.extra[self.nodes[nid][0]].append(tok)
        for src, dst in con.execute("SELECT src,dst FROM edge WHERE kind='calls'"):
            self.up[dst].add(src)
            self.down[src].add(dst)
        for ident, value, line in con.execute("SELECT node,value,line FROM key WHERE kind='env' ORDER BY line"):
            self.env.setdefault((ident, value), (line,))

    def common(self, scorer):
        if self._common is None:
            self._common = scorer.common()
        return self._common

    def site_groups(self, ident):
        if ident not in self.groups:
            self.groups[ident] = _home_groups(ident, self.sites[ident], self.extra[ident], self.raw[ident])
        return self.groups[ident], "the home's sites"


def _coverage(matched, total):
    return matched >= REVIEW_SITES and 5 * matched >= 4 * total


def _review_hits(con, groups, df, strong, index):
    order = {tok: i for i, tok in enumerate(dict.fromkeys(t for group in groups for t in group['sigs']))}
    definite = {tok for tok in order if df.get(tok, 0) > 0 and strong(tok)}
    if index is None:
        postings = {tok: [nid for (nid,) in con.execute(
            'SELECT p.nid FROM post p JOIN tok t ON t.tid=p.tid WHERE t.tok=?', (tok,))] for tok in definite}
    else:
        postings = index.postings
    possible = defaultdict(set)
    for gi, group in enumerate(groups):
        for tok in group['sigs'] & definite:
            for nid in postings.get(tok, ()):
                possible[nid].add(gi)
    matches = []
    for nid, counted in possible.items():
        if not _coverage(len(counted), len(groups)):
            continue
        if index is None:
            signatures = {tok for (tok,) in con.execute(
                'SELECT t.tok FROM post p JOIN tok t ON t.tid=p.tid WHERE p.nid=?', (nid,))}
        else:
            signatures = index.signatures[nid]
        shared = signatures & order.keys()
        matched = {gi: overlap for gi, group in enumerate(groups) if (overlap := group['sigs'] & shared)}
        # Strong signatures suffice for recall. Full overlaps keep scores, reason text and the
        # original posting order (first shared signature in group order, then posting's node id).
        matches.append((min(order[tok] for tok in shared), nid, matched))
    return {nid: matched for _, nid, matched in sorted(matches)}


def site_homes(con, fid: str, sites=None, words: str = "", exclude=(), groups=None, *, review=False, scorer=None,
               _index=None) -> list[dict]:
    """Other homes by decision-site matching: every function holding a site with one of the home's (or the
    rule's realized) site signatures, with a coverage score weighted by kind x idf.
    A function that does much else is still a candidate. Listed only when it shares one site of a
    strong kind (a constant identity, an environment variable or config key, a literal set, tuple or
    version, a value on a field of the same name, or a large rare number). Each result names the
    matched sites. `review` uses only strong matches and requires at least five and 80% in both directions."""
    sc = scorer or Scorer(con)
    if _index is None and sc.row(fid) is None:
        raise KeyError(f"no node {fid} on the map")
    if groups is None:
        groups, mode = _index.site_groups(fid) if _index is not None else site_groups(con, fid, sites)
    else:
        groups = [group for group in groups if group["sigs"]]
        mode = 'old sites'
    if not groups or review and len(groups) < REVIEW_SITES:
        return []
    common = sc.common() if _index is None else _index.common(sc)
    toks = sorted({t for g in groups for t in g["sigs"]})
    df = sc.df(toks) if _index is None else _index.df
    n = sc.n

    def weight(t):
        return SIG_WEIGHT.get(sig_kind(t), 1.0) * math.log(1 + n / max(df.get(t, 0), 1))

    def strong(t):
        kind = sig_kind(t)
        if kind == "f":
            return t[5:].partition("@")[0] not in common
        if kind == "n":
            body = t[5:].removeprefix("bytes:")
            try:
                return abs(float(body)) >= decide.BIG and rare_frequency(df.get(t, 0), n)
            except ValueError:
                return False
        if kind == 'r':
            return rare_frequency(df.get(t, 0), n)
        return kind in STRONG_SIG
    skip = set(exclude) | {fid} | {g["node"] for g in groups}
    hits: dict[int, dict[int, set]] = {}               # candidate -> {group: the group's signatures it shares}
    if review:
        hits = _review_hits(con, groups, df, strong, _index)
    else:
        for gi, g in enumerate(groups):
            for t in g["sigs"]:
                if df.get(t, 0) <= 0:
                    continue
                for (nid,) in con.execute("SELECT p.nid FROM post p JOIN tok t ON t.tid = p.tid WHERE t.tok = ?", (t,)):
                    hits.setdefault(nid, {}).setdefault(gi, set()).add(t)

    def order(t):
        return (SHOWN_FIRST.index(sig_kind(t)) if sig_kind(t) in SHOWN_FIRST else 99, t)
    best_of = [max(weight(t) for t in g["sigs"]) for g in groups]
    if _index is None:
        up = {s for (s,) in con.execute("SELECT src FROM edge WHERE dst = ? AND kind = 'calls'", (fid,))}
        down = {d for (d,) in con.execute("SELECT dst FROM edge WHERE src = ? AND kind = 'calls'", (fid,))}
    else:
        up, down = _index.up[fid], _index.down[fid]
    out = []
    for nid, matched in hits.items():
        row = (_index.nodes[nid] if _index is not None else con.execute(
            f"SELECT n.id,n.file,n.line,f.is_test FROM node n JOIN file f ON f.path=n.file "
            f"WHERE n.nid=? AND n.kind IN {FUNCS}", (nid,)).fetchone())
        if row is None or row[0] in skip or review and row[3]:
            continue
        cid = row[0]
        crow = [_parsed_site(site) for site in _site_rows(con, cid)] if _index is None else _index.sites[cid]
        rsigs = [r[4] for r in crow]
        # Only a strong decision-site match names the same decision; weaker shared kinds (a field name,
        # a predicate, half of the sites) were 3.0's weak candidates and were removed for their noise.
        if review:
            proofs = {gi: ts for gi, ts in matched.items() if group_strong(groups[gi]["sigs"], ts, rsigs, strong)}
            if not _coverage(len(proofs), len(groups)):
                continue
            remote_groups = site_groups(con, cid)[0] if _index is None else _index.site_groups(cid)[0]
            remote = [group['sigs'] for group in remote_groups]
            home_sigs = [group['sigs'] for group in groups]
            reverse = sum(any(group_strong(sigs, sigs & other, [other], strong) for other in home_sigs) for sigs in remote)
            if not _coverage(reverse, len(remote)):
                continue
            matched = proofs
        elif not any(group_strong(groups[gi]['sigs'], ts, rsigs, strong) for gi, ts in matched.items()):
            continue
        got = sum(max(weight(t) for t in ts) for ts in matched.values())
        score = got / sum(best_of)
        shown = []
        for gi, ts in sorted(matched.items(), key=lambda kv: (min(order(t) for t in kv[1]), kv[0])):
            said = sorted(ts, key=order)
            t = said[0]
            at = next((r for r in crow if not r[4].isdisjoint(ts)), None)
            if at is None and t.startswith("env:"):
                key = (_index.env.get((cid, t[4:])) if _index is not None else con.execute(
                    "SELECT line FROM key WHERE node = ? AND kind = 'env' AND value = ? ORDER BY line",
                    (cid, t[4:])).fetchone())
                where = f"L{key[0]} " if key else ""
            else:
                where = f"L{at[0]} {site_text(at[1], at[2], at[3])}"[:60] + " " if at else ""
            shown.append(f"{where}({', '.join(dict.fromkeys(decide.say_signature(x) for x in said[:2]))})")
        relation = "calls the home" if cid in up else "called by the home" if cid in down else ""
        out.append({"id": cid, "file": row[1], "line": row[2], "score": round(min(score, 1.0), 2), "relation": relation, "how": "sites",
                    "strength": "strong", "matched": len(matched), "of": len(groups),
                    "reason": f"same decision sites ({len(matched)} of {len(groups)} {mode}): " + "; ".join(shown[:3])
                              + (f"; +{len(shown) - 3} more" if len(shown) > 3 else ""),
                    "sites": shown})
    return out


def review_homes(con, ident=None):
    """Strong production pairs for `check --all`, or the same candidates for one exact function view."""
    sc = Scorer(con)
    if ident is not None:
        source = con.execute(f'SELECT n.file,n.line,n.qual FROM node n JOIN file f ON f.path=n.file '
                             f'WHERE n.id=? AND n.kind IN {FUNCS} AND f.is_test=0', (ident,)).fetchone()
        if source:
            for candidate in site_homes(con, ident, review=True, scorer=sc):
                yield (ident, *source), candidate
        return
    index = _ReviewIndex(con)
    seen = set()
    for home in index.homes:
        if len(index.sites[home[0]]) < REVIEW_SITES:
            continue
        for candidate in site_homes(con, home[0], review=True, scorer=sc, _index=index):
            pair = frozenset((home[0], candidate['id']))
            if pair not in seen:
                seen.add(pair)
                yield home, candidate


def group_strong(gsigs: set, shared: set, rsigs: list[set], strong) -> bool:
    """Does a candidate's match of one home site name that decision? Its shared signatures must include a
    strong one, at a candidate site that does not compare with another named constant: two sites that
    compare with differently named constants of equal value (RETURN_DAYS and LOYALTY_DAYS, both 30 days)
    are two decisions that happen to agree today. Environment and config signatures are the function's."""
    home_ids = {t for t in gsigs if t.startswith("sg:id:")}
    for t in shared:
        if not strong(t):
            continue
        if t.startswith(("env:", "sg:cfg:")) or t.startswith(("sg:id:",'sg:r:')):
            return True
        for rs in rsigs:
            if t in rs:
                own_ids = {x for x in rs if x.startswith("sg:id:")}
                if not (home_ids and own_ids and not home_ids & own_ids):
                    return True
    return False


def other_homes(con, fid: str, k=None, words: str = "", decides=None,
                not_same=(), sites=None) -> list[dict]:
    """One postings query over the declared decision sites; never execute candidates."""
    if Scorer(con).row(fid) is None:
        raise KeyError(f"no node {fid} on the map")
    if decides:
        words += ' ' + (decides if isinstance(decides,str) else ' '.join(decides))
    by_site = site_homes(con, fid, sites, words, not_same)
    return by_site[:k] if k is not None else by_site


def ranked(candidates, k=None):
    """The public candidate order and limit, applied after all homes merge."""
    rows = sorted(candidates, key=lambda row: (-row['score'], row['id']))
    return rows[:k] if k is not None else rows
