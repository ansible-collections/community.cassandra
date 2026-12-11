from __future__ import (absolute_import, division, print_function)
__metaclass__ = type

import pytest

from ansible_collections.community.cassandra.plugins.modules import cassandra_role
from ansible_collections.community.cassandra.plugins.modules.cassandra_role import (
    build_table_permissions,
    current_table_permissions,
    normalise_table_permissions,
)


def row(resource, permission, role='app'):
    # Mimics a dict_factory row from LIST ALL OF, which cqlsh pads
    return {'role': role, 'username': role, 'resource': resource, 'permission': permission}


def test_normalise_flattens_and_lowercases():
    desired = normalise_table_permissions({
        'MyKs': {'T1': ['SELECT'], 't2': ['SELECT', 'MODIFY']},
        'other': {},
    })
    assert desired == {
        ('myks', 't1'): set(['SELECT']),
        ('myks', 't2'): set(['SELECT', 'MODIFY']),
    }


@pytest.mark.parametrize('value, message', [
    ({'ks': ['SELECT']}, 'keyspace ks must be a dict'),
    ({'ks': {'t': 'SELECT'}}, 'ks.t must be a list'),
    ({'ks': {'t': ['CREATE']}}, 'invalid permission CREATE for ks.t'),
    ({'ks': {'t': ['EXECUTE']}}, 'invalid permission EXECUTE for ks.t'),
])
def test_normalise_rejects_bad_input(value, message):
    with pytest.raises(ValueError) as excinfo:
        normalise_table_permissions(value)
    assert message in str(excinfo.value)


def test_current_ignores_other_resources_and_inherited_rows():
    rows = [
        row('<table ks.t1>', 'SELECT'),
        row(' <table ks.t1> ', ' MODIFY '),
        row('<keyspace ks>', 'SELECT'),
        row('<all keyspaces>', 'SELECT'),
        row('<table ks.t2>', 'SELECT', role='parent'),
    ]
    assert current_table_permissions(rows, 'app') == {('ks', 't1'): set(['SELECT', 'MODIFY'])}


def test_build_grants_missing_and_revokes_unlisted():
    current = {
        ('ks', 't1'): set(['SELECT', 'MODIFY']),
        ('ks', 'gone'): set(['SELECT']),
    }
    desired = {
        ('ks', 't1'): set(['SELECT']),
        ('ks', 't2'): set(['SELECT', 'MODIFY']),
    }
    assert build_table_permissions(current, desired, 'app') == {
        'grant': [
            "GRANT MODIFY ON TABLE ks.t2 TO 'app'",
            "GRANT SELECT ON TABLE ks.t2 TO 'app'",
        ],
        'revoke': [
            "REVOKE SELECT ON TABLE ks.gone FROM 'app'",
            "REVOKE MODIFY ON TABLE ks.t1 FROM 'app'",
        ],
    }


def test_build_is_idempotent():
    current = {('ks', 't1'): set(['SELECT'])}
    assert build_table_permissions(current, dict(current), 'app') == {'grant': [], 'revoke': []}


@pytest.mark.parametrize('held', [
    set(['ALTER', 'AUTHORIZE', 'DROP', 'MODIFY', 'SELECT']),  # 4.x
    set(['ALTER', 'AUTHORIZE', 'DROP', 'MODIFY', 'SELECT', 'UNMASK', 'SELECT_MASKED']),  # 5.0+
])
def test_build_all_permissions_already_held(held):
    current = {('ks', 't1'): held}
    desired = {('ks', 't1'): set(['ALL PERMISSIONS'])}
    assert build_table_permissions(current, desired, 'app') == {'grant': [], 'revoke': []}


def test_build_all_permissions_partially_held():
    current = {('ks', 't1'): set(['SELECT'])}
    desired = {('ks', 't1'): set(['ALL PERMISSIONS'])}
    assert build_table_permissions(current, desired, 'app') == {
        'grant': ["GRANT ALL PERMISSIONS ON TABLE ks.t1 TO 'app'"],
        'revoke': [],
    }


def test_build_narrowing_all_permissions_revokes_the_rest():
    current = {('ks', 't1'): set(['ALTER', 'AUTHORIZE', 'DROP', 'MODIFY', 'SELECT'])}
    desired = {('ks', 't1'): set(['SELECT'])}
    assert build_table_permissions(current, desired, 'app')['revoke'] == [
        "REVOKE ALTER ON TABLE ks.t1 FROM 'app'",
        "REVOKE AUTHORIZE ON TABLE ks.t1 FROM 'app'",
        "REVOKE DROP ON TABLE ks.t1 FROM 'app'",
        "REVOKE MODIFY ON TABLE ks.t1 FROM 'app'",
    ]


def test_build_empty_desired_revokes_everything():
    current = {('ks', 't1'): set(['SELECT'])}
    assert build_table_permissions(current, {}, 'app') == {
        'grant': [],
        'revoke': ["REVOKE SELECT ON TABLE ks.t1 FROM 'app'"],
    }


def test_documented_permissions_match_code():
    for permission in cassandra_role.TABLE_PERMISSIONS:
        assert permission in cassandra_role.DOCUMENTATION
