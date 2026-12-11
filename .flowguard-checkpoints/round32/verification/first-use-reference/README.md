# FlowGuard 7.0.0 first-use baseline

This is an independent 7.0.0 measurement for the fresh Python parts of GW4 and GW5. It covers only the public synthetic fixture. It does not determine the candidate's gate result or the separate historical-project brief.

## Reproduction

FlowGuard source is `1978ef770b86001ab427941ea8888c304fefbe3d`. The interpreter is the pre-existing reference virtual environment at `$WORK/reference-7.0.0/venv311/bin/python`. Runtime provenance measured CPython 3.11.18, module and distribution version 7.0.0, and repository-relative origin `flowguard/__init__.py`. Use two newly created outer directories. The script creates their checkouts, external process sandboxes and results itself.

```sh
WORK=$(cat /workspace/scratch/fg32/work.path)
run=$(mktemp -d "$WORK/gw-prep/off-tree-first-use-70.XXXXXX")
python3.12 -I -B "$WORK/gw-prep/measure-first-use.py" \
  "$WORK/reference-7.0.0/venv311/bin/python" \
  "$WORK/reference-7.0.0/source" \
  1978ef770b86001ab427941ea8888c304fefbe3d \
  "$run/first-use" "$run/artifacts"
```

The two checkouts reproduce the four file bytes in the shipped `tests/test_public_docs.py` ordinary-initialization test. They start with the `# Importer` heading, pytest's `tests` path, a single fallback in `load.py`, and a single synthetic test file. Both Python files deliberately raise if imported. Their fixture commit is `139a86c451daa2f6c83215e73efce21b52f6bc70`. The recipe uses the same fixed author and commit metadata in both roots.

Each product command ran from its respective checkout. In `measurements.json`, `$FLOWGUARD_PYTHON` is the reference interpreter above and `$CHECKOUT` is the full path to the respective fresh directory. These placeholders keep receipts reusable across machines. Raw byte counts come from captured stdout before any path substitution.

```sh
"$FLOWGUARD_PYTHON" -m flowguard --root "$CHECKOUT" show AGENTS.md
"$FLOWGUARD_PYTHON" -m flowguard --root "$CHECKOUT" init
# Separate checkout at the same fixture commit, before initialization.
"$FLOWGUARD_PYTHON" -m flowguard --root "$CHECKOUT" new-task
```

The harness uses isolated HOME, Git, cache, config, temporary, state and data locations. Its manifests compare paths, entry types and file bytes by SHA-256. They do not compare file timestamps. Byte hashes of generated databases and repository metadata are useful for comparing a command's before/after state within its own fixture. These hashes are not cross-machine equality criteria.

## Observations

- Preview and initialization exited 0. The matching six named setup paths were `AGENTS.md`, `pyproject.toml`, `conftest.py`, `tests/test_flowguard_intent.py`, `.flowguard/pytest-enabled` and `.flowguard/ci.yml`. The preview changed no tracked, generated or external files. Initialization modified the first two files and added the other four. It created three directories (`.flowguard`, `.flowguard/cache`, `tests/intent`) and three expected disposable cache files (`.flowguard/cache/.gitignore`, `map.sqlite` and `task.sqlite` in that cache directory). It removed no entries, created no vendor instruction file and changed no observed `.git` or outside-sandbox entry.
- `AGENTS.md` grew from 11 to 2,054 bytes, an exact increase of **2,043 bytes**. The generated block is **2,042 bytes and 10 lines**, including its delimiters and their terminating newlines. Those block bytes match the committed 7.0.0 source. A newly inserted separating LF accounts for the additional growth byte. Preserve the raw growth separately from the block size and from any candidate cap.
- The fresh `new-task` command exited 0. Its two printed lines occupy **197 raw bytes including the final LF**. The independently stated text-body measure after removing just the one final LF is **196 bytes**. Use the raw count when comparing raw output. The script records both and makes no gate verdict from this convention difference. `new-task` created two cache directories and three cache files, with no observed `.git` or outside-sandbox changes.
- The independent repeat produced byte-for-byte identical generated AGENTS files, command stdout/stderr and the measurement summary. The retained snapshots cover the initialization run's project, Git metadata and isolated external folders. The brief has its own delta in the summary.
