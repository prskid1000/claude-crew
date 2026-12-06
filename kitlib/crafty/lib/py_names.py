"""py_names.py: undefined names in Python files (a NameError at run time that compileall never sees; tidy-17, 2026-12-04).
Runs under the repo's own interpreter (crafty stack 'python' compile step, after compileall); stdlib only, then the first tool the
interpreter has: ruff or flake8 (--select F821,F822,F823), else pyflakes (its undefined-name messages only); none: skipped.
Usage: <repo python> <kit>/kitlib/crafty/lib/py_names.py <file|folder> ...
Exit codes: 0 clean or no tool (a note on stderr) · 1 undefined names (printed as the tool prints them) · 2 usage."""
import importlib.util, os, subprocess, sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))   # <kit>/kitlib under the repo's python
import _kit  # noqa: E402,F401  (its import hides every child's window)

SELECT = 'F821,F822,F823'   # undefined name, undefined name in __all__, local used before assignment
SKIP = {'.venv', 'venv', 'node_modules', '.git', '__pycache__', 'build', 'dist'}


def py_files(args):
    """The .py files of the given files and folders (a folder: walked, virtualenvs and build output skipped)."""
    out = []
    for a in args:
        if os.path.isdir(a):
            for r, ds, fs in os.walk(a):
                ds[:] = [d for d in ds if d not in SKIP]
                out += [os.path.join(r, f) for f in fs if f.endswith('.py')]
        elif a.endswith('.py') and os.path.isfile(a):
            out.append(a)
    return out


def pyflakes_names(files):
    """pyflakes' undefined-name messages only (it has no --select), as printed lines."""
    from pyflakes import api, messages, reporter

    hits = []

    class Only(reporter.Reporter):
        def flake(self, m):
            if isinstance(m, (messages.UndefinedName, messages.UndefinedExport, messages.UndefinedLocal)):
                hits.append(str(m))
    for f in files:
        api.checkPath(f, Only(sys.stdout, sys.stderr))
    return hits


def main(argv):
    """CLI entrypoint running ruff, flake8, or pyflakes F821/F822/F823 undefined-name checks on Python paths."""
    if not argv or argv[0] in ('-h', '--help'):
        print(__doc__.strip(), file=sys.stderr)
        return 2
    files = py_files(argv)
    if not files:
        return 0
    tool = next((m for m in ('ruff', 'flake8') if importlib.util.find_spec(m)), '')
    if tool:
        r = subprocess.run([sys.executable, '-m', tool, *(['check', '--quiet', '--force-exclude'] if tool == 'ruff' else []), '--select', SELECT, *argv])   # the tool walks folders with the repo's excludes
        return 1 if r.returncode else 0
    if not importlib.util.find_spec('pyflakes'):
        print('py_names: no ruff, flake8 or pyflakes in this interpreter: undefined names not checked', file=sys.stderr)
        return 0
    hits = pyflakes_names(files)
    for h in hits:
        print(h)
    return 1 if hits else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
