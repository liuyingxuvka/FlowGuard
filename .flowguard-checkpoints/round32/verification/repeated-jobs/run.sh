set -eu
cd "$1"
export TMPDIR=$PWD/tmp NO_COLOR=1 PYTHONDONTWRITEBYTECODE=1
unset DATABASE_URL CENTRAL_DATABASE_URL PYTEST_ADDOPTS FLOWGUARD_PYTHON PYTHONPATH FORCE_COLOR
../venv/bin/python -I -B ../baseline/reap-processes.py --receipt "$2.receipt" -- ../venv/bin/python -I -B job-probe.py ../FlowGuard "$2.json"
