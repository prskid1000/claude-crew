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


def test_a_rename_plan_gives_no_key_twice(kitbag):
    nm = kitbag.plugin('naming')
    cfg = {**nm.naming_cfg(), 'products': {'SHOP': 'Shop'}, 'areas': {'CAT': 'Catalogue'}}
    keys = lambda *titles: nm.plan_rows({'product': 'SHOP', 'area': 'CAT', 'items': [{'title': t} for t in titles]}, cfg)
    assert [r['key'][-1] for r in keys('Menu list opens', 'SHOP-CAT-001 [Bug] Cart opens', 'Search opens')] == ['2', '1', '3']
    assert all(any('is on 2 items' in p for p in r['problems']) for r in keys('SHOP-CAT-001 [Bug] Cart opens', 'SHOP-CAT-001 [Bug] Menu opens'))
