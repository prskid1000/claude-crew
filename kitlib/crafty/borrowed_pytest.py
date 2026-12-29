"""check's test step for pytest-style files in a venv without pytest: <venv python> borrowed_pytest.py <kit site-packages> <files>.
The borrowed packages come last on the path, so the venv's own win.
Usage: borrowed_pytest.py <kit site-packages> <test files>
Exit codes: pytest's own (0 ok, 1 failed, 2 interrupted, 4 usage, 5 no tests)."""
import os, sys

kit = sys.argv[1]
sys.path[0] = os.getcwd()   # not this script's folder
os.environ['PYTEST_DISABLE_PLUGIN_AUTOLOAD'] = '1'
sys.path.append(kit)
import pytest, packaging.version, packaging.requirements  # noqa: E402
sys.path.remove(kit)   # a package the venv lacks stays missing

sys.exit(pytest.main(['-q', '-p', 'no:cacheprovider', *sys.argv[2:]]))
