"""check's test step for pytest-style files in a venv without pytest: <venv python> borrowed_pytest.py <kit site-packages> <files>.
The borrowed packages come last on the path, so the venv's own win."""
import os, sys

sys.path.append(sys.argv[1])
sys.path.insert(0, os.getcwd())
os.environ['PYTEST_DISABLE_PLUGIN_AUTOLOAD'] = '1'
import pytest  # noqa: E402

sys.exit(pytest.main(['-q', '-p', 'no:cacheprovider', *sys.argv[2:]]))
