"""spec.py: runs a web project's *.spec.ts / *.test.ts through spec.mjs under node (ref-ok: spec.mjs stays JS, owner 2026-12-04)
(it bundles the product's TypeScript with the project's own esbuild and a JS jasmine/jest shim). Same arguments, output and exit code:
  python -X utf8 <kit>/kitlib/crafty/spec.py [--dir <project>] [--tsconfig <file>] [--real-angular] [<spec> ...]
Exit codes: as the node script's (0 all passed · 1 a failure / bundle error / NOT RUN spec · 2 no esbuild, no spec found or usage) · 127 no node.
"""
import os, shutil, subprocess, sys


def main(argv):
    """Run JS/TS test specs via the Node spec runner with configured timeout."""
    node = shutil.which('node')
    if not node:
        print('spec.py: node is not on PATH (the TypeScript specs run under node)', file=sys.stderr)
        return 127
    here = os.path.dirname(os.path.abspath(__file__))
    sys.path.insert(0, os.path.dirname(here))   # skills/: _kit
    from _kit import params
    env = dict(os.environ, KIT_SPEC_TIMEOUT_MS=str(int(params.num('tests.specTimeoutMs', 5000))))   # ref-ok: the node script reads no kit config
    mjs = os.path.join(here, 'spec.mjs')   # ref-ok: node runs the .mjs, never a .py
    return subprocess.run([node, mjs, *argv], env=env).returncode   # stdio inherited: the specs' output streams as it runs


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
