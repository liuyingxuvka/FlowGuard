"""Other homes are static pointers through the shared postings index."""

DUP = {
    "lib/__init__.py": "",
    "lib/standing.py": """
        def may_borrow(member, today):
            return (today - member.expires_on).days <= 3 and not member.suspended
    """,
    "lib/doors.py": """
        from datetime import timedelta

        def door_opens(m, now):
            if m.suspended:
                return False
            if now > m.expires_on + timedelta(days=3):
                return False
            return True
    """,
    "lib/rooms.py": """
        def cancel_window_open(booking, today):
            return (today - booking.created_on).days <= 3

        def price(booking):
            if booking.hours > 8:
                return booking.hours * 9
            return booking.hours * 10
    """,
    "lib/env.py": """
        import os

        def debug_on():
            return os.environ.get("APP_DEBUG", "") in ("1", "true", "yes")

        def verbose():
            flag = os.getenv("APP_VERBOSE")
            if flag not in ("1", "true", "yes"):
                return False
            return True
    """,
    "lib/misc.py": """
        def total(items):
            return sum(i.price for i in items)

        def label(item):
            if item.kind == "book":
                return "B"
            return "?"
    """,
}


def test_a_duplicate_decision_written_differently_is_an_other_home(repo):
    repo.write(DUP)
    m = repo.build()
    found = m.other_homes("lib.standing:may_borrow")
    strong = [h for h in found if h["strength"] == "strong"]
    assert strong and strong[0]["id"] == "lib.doors:door_opens", found
    assert "tests suspended" in strong[0]["reason"] and "3 days" in strong[0]["reason"]
    assert "lib.rooms:cancel_window_open" not in [h["id"] for h in strong]   # 3 days only: another decision
    assert "lib.misc:total" not in [h["id"] for h in found]
    worded = m.other_homes("lib.standing:may_borrow", words="3 grace days after expiry, unless suspended")
    assert worded[0]["id"] == "lib.doors:door_opens"
    sets = m.other_homes("lib.env:debug_on")
    assert sets and sets[0]["id"] == "lib.env:verbose" and "the same literal set" in sets[0]["reason"]


def test_full_review_reuses_site_records_and_matches_the_exact_function_view(repo):
    from contextlib import closing

    from flowguard.structure.homes import review_homes

    fields = ('amount_due', 'region_count', 'product_weight', 'account_count', 'state_count')
    policy = ('from .limits import LIMIT_1, LIMIT_2, LIMIT_3, LIMIT_4, LIMIT_5\n\n'
              'def permits(item):\n'
              + ''.join(f'    if item.{field} > LIMIT_{i}: return False\n' for i, field in enumerate(fields, 1))
              + '    return True\n')
    limits = ''.join(f'LIMIT_{i} = {101 + i}\n' for i in range(1, 6))
    repo.write({
        'app/__init__.py': '', 'app/limits.py': limits + limits.replace('LIMIT_', 'OTHER_'),
        'app/a.py': policy, 'app/b.py': policy, 'app/c.py': policy,
        'app/other.py': policy.replace('LIMIT_', 'OTHER_'),
        'app/wider.py': policy.replace('return True', 'if item.warehouse == "north": return False\n'
                                     '    if item.customer == "retail": return False\n'
                                     '    return True'),
        'tests/test_copy.py': policy.replace('from .limits', 'from app.limits'),
    })
    with closing(repo.build()) as graph:
        queries = []
        graph.con.set_trace_callback(queries.append)
        review = list(review_homes(graph.con))
        graph.con.set_trace_callback(None)
        assert [(home[0], candidate['id']) for home, candidate in review] == [
            ('app.a:permits', 'app.b:permits'), ('app.a:permits', 'app.c:permits'),
            ('app.b:permits', 'app.c:permits'),
        ]
        for home, candidate in review:
            assert (home, candidate) in list(review_homes(graph.con, home[0]))
            assert 'same decision sites (5 of 5 the home\'s sites)' in candidate['reason']
        assert len(queries) <= 16, f'{len(queries)} queries for three review pairs'
