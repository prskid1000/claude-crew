"""kitbag.py naming (bossy/kitbag_naming.py): tags check the vocabulary in the kit's own config.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area kitbag-naming. Exit codes: pytest's (0 pass, 1 a test failed)."""
import json, os
import os.path as osp

import pytest

from helpers import _py


@pytest.mark.real   # kitbag.py naming reads the kit copy's config
def test_naming_tags_dev_env(module_kit):
    cfg = osp.join(module_kit, 'skills', 'crafty', 'kit.local.json')
    with open(cfg, 'w', encoding='utf-8') as fh:
        json.dump({'steps': {'tags': {'kind': 'on', 'flow': 'on'}}}, fh)
    try:
        ok = _py(module_kit, 'kitlib/bossy/kitbag.py', 'naming', 'tags', '--have', 'feature,website', 'kind=chore', 'flow=dev-env')
        bad = _py(module_kit, 'kitlib/bossy/kitbag.py', 'naming', 'tags', 'flow=staging')
    finally:
        os.remove(cfg)
    assert ','.join(json.loads(ok.stdout)['tags']) == 'chore,dev-env,website'
    assert "flow tag 'staging': not in the vocabulary" in bad.stdout + bad.stderr
