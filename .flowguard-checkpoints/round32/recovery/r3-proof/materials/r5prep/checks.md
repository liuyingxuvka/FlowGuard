# Coexisting Python monitoring callbacks

These disposable probes imported the observer from the unmodified tmp/observe-r5 tree. Experimental behavior was injected only in each probe process. No project suite, product edit, timing measurement, or external project was used. The two interpreters were 3.12.14 and 3.13.5.

## Replay

From the external work directory

```bash
source env.sh
cd audit/r5prep/observer-second
export TMPDIR="$PWD"
for p in env312 env313
do
    "$WORK/$p/bin/python" -B -I hub.py
    for mode in stable instruction late transient
    do
        "$WORK/$p/bin/python" -B -I third.py "$mode"
    done
    "$WORK/$p/bin/python" -B -I line.py
    "$WORK/$p/bin/python" -B -I fourth.py stable
    "$WORK/$p/bin/python" -B -I fifth.py stable
    "$WORK/$p/bin/python" -B -I fifth.py transient
    for probe in dynamic dynresume dynlast
    do
        "$WORK/$p/bin/python" -B -I "$probe.py"
    done
done
```

The saved outputs use env312 and env313 suffixes. Set display order varies across runs. In these records S, R, Y, T, L and I mean PY_START, PY_RETURN, PY_YIELD, PY_RESUME, LINE and INSTRUCTION. The main comparison in third.py through fifth.py checks a multiset of actual foreign callbacks by phase, event and offset, using a separate execution without the hub as reference. The pre- and post-observation calls exercise prior disabling and delivery after cleanup. The raw CPython experiments raw.py, transitions.py and line.py use small unrelated functions.

## Findings shared by both interpreters

* hub.py reproduces a regression from clearing and reinstalling I. If a foreign global I becomes active after handler binding and before a static recording starts, the external tool receives 28 instruction notifications over two observed calls and 14 on the post-cleanup call in the original version. The proposed clear-and-reinstall change reduces both counts to zero while preserving the reported foreign mask. Prior foreign local I also loses all delivery in the original version. A warm invocation with prior S causes non-handler instructions to be disabled twice after the change.
* third.py primes the intersection with S, R, Y when installing the first I, temporarily with KEEP false and continuously with KEEP true. Neither variant differed from the foreign callback oracle or repeatedly disabled non-handler instructions in 448 stable cases each. There were 16 missed first handler calls in each variant, all in a multiline handler with a foreign LINE callback returning DISABLE. All 160 preexisting foreign I cases returned unavailable handler evidence without changing foreign notifications. Independent entry and recording evidence was declined only when overlapping events would damage delivery.
* A late persistent S, R, Y, I or S|I change was detected at unbind in all 320 exercised cases. A temporary tool active only for one observed call disappeared before final comparison and left a wrong handler result in 48 of 48 cases. A second comparison in the existing local registration path, including when the mask would stay unchanged, detected those 48 in fifth.py. A change introduced and withdrawn entirely between observations can evade snapshot comparisons.
* line.py isolates a foreign LINE callback returning DISABLE. The observed handler's first offset is delivered 0, 1, 1 times over three calls. Continuously enabling LINE on the hub also produces 1, 1, 1. However, fourth.py demonstrates that this restores the foreign callbacks previously disabled before the hub arrived in 96 of 384 cases. Do not add LINE on the hub to work around this. A safe conservative option is to report handler evidence as unavailable for external LINE. It remains possible to observe entries and ordinary records unless I also overlaps.
* dynresume.py shows a dynamic predicate record with ambient T first loses handler events for calls during and after activation. dynlast.py primes T too and restores all three calls. Global PY_THROW and PY_UNWIND alone did not reproduce the problem. Predicate-based global observations can independently disrupt foreign I|T before local registration. dynamic.py also shows a RuntimeError raised by a blanket guard in the local registration method escapes into project code for predicate-based calls with I|S or I|R. Static record startup and handler binding catch that error, but dispatch and add_code have no such handler.
* fifth.py uses temporary overlap priming for S, R, Y, T, declines I and LINE for handler binding, and compares masks in local registration and unbind. Of 448 stable cases, 320 compatible cases had all expected handler calls, and 128 with LINE were unavailable. Foreign callback counts and disabled offsets were preserved in all. The experiment is deliberately incomplete for dynamic global interactions.

## Scope of a small repair

Use only the hub's own tool and avoid restart_events. Prime overlap during first handler activation, before code executes. Restoring the exact intended local mask immediately by removing only the temporary boundary events keeps I continuously enabled and avoids leftover PY_START in an outer observer. Ensure a partial installation remains registered for cleanup even if restoring the mask raises.

Snapshot effective foreign masks by tool and code at binding. Check them on the existing registration path and on unbind, including nested bindings. Mark the affected evidence unavailable whenever registration is unsafe or a change was detected. When I is already present, even sharing a different event may disrupt it. In particular a prior foreign I|S loses instruction delivery if the hub adds S alone. Report a problem in the affected observer's own issue path and preserve the project's actual calls. Avoid a blanket exception from callbacks.

A compact regression should warm before the first boundary addition, verify a second named hit and an untaken handler, count disabled offsets, then make a post-cleanup call. Include another observer with actual callback counts for both local and global delivery, a disabled first-line callback on a multiline handler, a persistent and a temporary change, and a dynamic observer with T. An unchanged public mask alone did not establish that delivery continued.
