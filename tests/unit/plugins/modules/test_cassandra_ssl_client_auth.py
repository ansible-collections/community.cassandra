from __future__ import (absolute_import, division, print_function)
__metaclass__ = type

# The cassandra_keyspace, cassandra_role and cassandra_table modules share the
# same client side SSL certificate support (ssl_client_auth*), so every test
# below runs against all three.

import ssl

import pytest

from ansible_collections.community.cassandra.plugins.modules import (
    cassandra_keyspace,
    cassandra_role,
    cassandra_table,
)

try:
    from unittest.mock import patch
except ImportError:
    from mock import patch

MODULES = [cassandra_keyspace, cassandra_role, cassandra_table]
MODULE_IDS = [m.__name__.rsplit('.', maxsplit=1)[-1] for m in MODULES]

# message of the fail_json the modules reach once the SSL context is built and
# the fake clusters refuse to connect
REACHED_SESSION = 'Error connecting to cluster: reached session'


class ExitJson(Exception):
    pass


class FailJson(Exception):
    pass


class FakeModule(object):

    def __init__(self, argument_spec=None, supports_check_mode=False):
        self.params = dict(FakeModule.params)
        self.check_mode = self.params.pop('_check_mode', False)

    def exit_json(self, **kwargs):
        raise ExitJson(kwargs)

    def fail_json(self, **kwargs):
        raise FailJson(kwargs)


class ReachedSession(Exception):
    """Raised by the fake clusters instead of connecting anywhere."""


def base_params(module):
    """The params main() reads before it builds the SSL context."""
    params = {
        'login_user': None,
        'login_password': None,
        'ssl': False,
        'ssl_cert_reqs': 'CERT_NONE',
        'ssl_ca_certs': '',
        'ssl_client_auth': False,
        'ssl_client_cert': '',
        'ssl_client_cert_key': '',
        'ssl_client_cert_pass': '',
        'login_host': ['127.0.0.1'],
        'login_port': 9042,
        'name': 'test_entity',
        'state': 'present',
        'consistency_level': 'LOCAL_ONE',
    }
    if module is cassandra_keyspace:
        params.update({
            'replication_factor': 1,
            'durable_writes': True,
            'data_centres': None,
        })
    elif module is cassandra_role:
        params.update({
            'password': None,
            'update_password': False,
            'super_user': False,
            'login': True,
            'options': None,
            'data_centres': None,
            'keyspace_permissions': None,
            'roles': None,
            'debug': False,
        })
    elif module is cassandra_table:
        params.update({
            'keyspace': 'test_keyspace',
            'columns': [{'id': 'uuid'}],
            'primary_key': ['id'],
            'clustering': None,
            'partition_key': [],
            'table_options': None,
            'is_type': False,
            'debug': False,
        })
    return params


def run_main(module, params):
    """Run main() with AnsibleModule, the driver check and the cluster access
    faked; the fake clusters raise ReachedSession on connect(). Returns the
    exception main() raised and a dict capturing the ssl_context handed to
    get_read_and_write_sessions()."""
    FakeModule.params = params
    captured = {}

    class FakeCluster(object):

        def connect(self):
            raise ReachedSession('reached session')

    def fake_get_read_and_write_sessions(login_host, login_port, auth_provider,
                                         ssl_context, consistency_level):
        captured['ssl_context'] = ssl_context
        cluster = FakeCluster()
        return (cluster, cluster)

    class AuthenticationFailed(Exception):
        # without the cassandra-driver installed the modules do not define it
        pass

    with patch.object(module, 'AnsibleModule', FakeModule), \
            patch.object(module, 'HAS_CASSANDRA_DRIVER', True), \
            patch.object(module, 'AuthenticationFailed', AuthenticationFailed, create=True), \
            patch.object(module, 'get_read_and_write_sessions', fake_get_read_and_write_sessions):
        with pytest.raises((ExitJson, FailJson)) as exc:
            module.main()
    return exc.value, captured


def fail_msg(res):
    assert isinstance(res, FailJson), res
    return res.args[0]['msg']


class FakeSSLContext(object):
    """Records how the modules configure an SSL context."""

    def __init__(self, protocol=None):
        self.protocol = protocol
        self.check_hostname = None
        self.verify_mode = None
        self.load_verify_locations_calls = []
        self.load_cert_chain_calls = []

    def load_verify_locations(self, *args, **kwargs):
        self.load_verify_locations_calls.append((args, kwargs))

    def load_cert_chain(self, *args, **kwargs):
        self.load_cert_chain_calls.append((args, kwargs))


class TestSslClientAuthValidation:

    @pytest.mark.parametrize('module', MODULES, ids=MODULE_IDS)
    def test_client_auth_requires_client_cert(self, module):
        params = base_params(module)
        params.update(ssl=True, ssl_client_auth=True)
        res = run_main(module, params)[0]
        assert fail_msg(res) == 'ssl_client_cert is required when ssl_client_auth is True'

    @pytest.mark.parametrize('module', MODULES, ids=MODULE_IDS)
    def test_missing_client_cert_file(self, module):
        params = base_params(module)
        params.update(ssl=True, ssl_client_auth=True,
                      ssl_client_cert='/nonexistent/client.pem')
        res = run_main(module, params)[0]
        assert fail_msg(res) == 'ssl_client_cert certificate: File not found'

    @pytest.mark.parametrize('module', MODULES, ids=MODULE_IDS)
    def test_missing_client_cert_key_file(self, module, tmp_path):
        cert = tmp_path / 'client.pem'
        cert.write_text('not a real certificate')
        params = base_params(module)
        params.update(ssl=True, ssl_client_auth=True,
                      ssl_client_cert=str(cert),
                      ssl_client_cert_key='/nonexistent/client.key')
        res = run_main(module, params)[0]
        assert fail_msg(res) == 'ssl_client_cert_key file: File not found'

    @pytest.mark.parametrize('module', MODULES, ids=MODULE_IDS)
    def test_existing_cert_files_are_accepted(self, module, tmp_path):
        cert = tmp_path / 'client.pem'
        key = tmp_path / 'client.key'
        cert.write_text('not a real certificate')
        key.write_text('not a real key')
        params = base_params(module)
        params.update(ssl=True, ssl_client_auth=True,
                      ssl_client_cert=str(cert), ssl_client_cert_key=str(key))
        # FakeSSLContext: the files are not real PEMs, the test only checks
        # that the os.path.exists validation accepts them
        with patch.object(module, 'SSLContext', FakeSSLContext):
            res = run_main(module, params)[0]
        # the validation passed and the module got as far as the fake session
        assert fail_msg(res) == REACHED_SESSION


class TestSslContext:

    @pytest.mark.parametrize('module', MODULES, ids=MODULE_IDS)
    def test_cert_none_does_not_raise(self, module):
        # PROTOCOL_TLS_CLIENT enables check_hostname by default, which makes
        # verify_mode=CERT_NONE raise ValueError; CERT_NONE is the default of
        # ssl_cert_reqs
        params = base_params(module)
        params.update(ssl=True, ssl_cert_reqs='CERT_NONE')
        res, captured = run_main(module, params)
        assert fail_msg(res) == REACHED_SESSION
        context = captured['ssl_context']
        assert context.check_hostname is False
        assert context.verify_mode == ssl.CERT_NONE

    @pytest.mark.parametrize('module', MODULES, ids=MODULE_IDS)
    def test_cert_required_loads_ca_and_client_chain(self, module, tmp_path):
        ca = tmp_path / 'ca.pem'
        cert = tmp_path / 'client.pem'
        key = tmp_path / 'client.key'
        for path in (ca, cert, key):
            path.write_text('not a real certificate')
        params = base_params(module)
        params.update(ssl=True, ssl_cert_reqs='CERT_REQUIRED',
                      ssl_ca_certs=str(ca), ssl_client_auth=True,
                      ssl_client_cert=str(cert), ssl_client_cert_key=str(key),
                      ssl_client_cert_pass='secret')

        with patch.object(module, 'SSLContext', FakeSSLContext):
            res, captured = run_main(module, params)

        assert fail_msg(res) == REACHED_SESSION
        context = captured['ssl_context']
        assert context.protocol is ssl.PROTOCOL_TLS_CLIENT
        assert context.check_hostname is False
        assert context.verify_mode == ssl.CERT_REQUIRED
        assert context.load_verify_locations_calls == [((str(ca),), {})]
        assert context.load_cert_chain_calls == [((), {'certfile': str(cert),
                                                       'keyfile': str(key),
                                                       'password': 'secret'})]

    @pytest.mark.parametrize('module', MODULES, ids=MODULE_IDS)
    def test_bundled_cert_pem_needs_no_key(self, module, tmp_path):
        cert = tmp_path / 'client.pem'
        cert.write_text('certificate and key in one file')
        params = base_params(module)
        params.update(ssl=True, ssl_client_auth=True, ssl_client_cert=str(cert))

        with patch.object(module, 'SSLContext', FakeSSLContext):
            res, captured = run_main(module, params)

        assert fail_msg(res) == REACHED_SESSION
        context = captured['ssl_context']
        assert context.load_cert_chain_calls == [((), {'certfile': str(cert),
                                                       'keyfile': None,
                                                       'password': None})]

    @pytest.mark.parametrize('module', MODULES, ids=MODULE_IDS)
    def test_no_context_without_ssl(self, module, tmp_path):
        # the client certificate files are validated even without ssl, but no
        # context is built
        cert = tmp_path / 'client.pem'
        cert.write_text('not a real certificate')
        params = base_params(module)
        params.update(ssl=False, ssl_client_auth=True, ssl_client_cert=str(cert))
        res, captured = run_main(module, params)
        assert fail_msg(res) == REACHED_SESSION
        assert captured['ssl_context'] is None
