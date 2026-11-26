import base64

import pytest

from hajiri.core import crypto


@pytest.fixture(autouse=True)
def _secrets(settings):
    """Fixed test secrets; the field cipher is cached, so it is reset around each test."""
    settings.DATA_ENCRYPTION_KEY = base64.b64encode(bytes(range(32))).decode()
    settings.PASSWORD_PEPPER = 'test-pepper-0123456789'
    # New hashes at the original cost (p=1) keep the suite fast; production
    # uses p=3.
    settings.PASSWORD_SCRYPT_P = 1
    crypto.field_cipher.cache_clear()
    yield
    crypto.field_cipher.cache_clear()


@pytest.fixture(autouse=True, scope='session')
def _browser_fetch_metadata():
    """The test client acts like the web app in a current browser: every request carries `Sec-Fetch-Site: same-origin`,
    which browsers set themselves on same-site fetches. Cookie writes need it (or an Origin of this site).
    A test of a foreign or non-browser request overrides it: HTTP_SEC_FETCH_SITE='cross-site', or None to send none."""
    from django.test.client import RequestFactory
    original = RequestFactory._base_environ

    def _base_environ(self, **request):
        environ = original(self, **request)
        environ.setdefault('HTTP_SEC_FETCH_SITE', 'same-origin')
        if environ['HTTP_SEC_FETCH_SITE'] is None:
            del environ['HTTP_SEC_FETCH_SITE']
        return environ

    RequestFactory._base_environ = _base_environ
    yield
    RequestFactory._base_environ = original


@pytest.fixture
def company(db):
    from hajiri.db.models import Company
    return Company.objects.create(code='ACME', name_en='Acme Pvt. Ltd.')


@pytest.fixture(autouse=True, scope='session')
def _test_flush():
    """TransactionTestCase tests empty every table with TRUNCATE afterwards. The audit and punch tables refuse TRUNCATE
    unless hajiri.maintenance_truncate is on for the transaction, which only a role allowed to TRUNCATE can
    use, so the flush turns it on. In the run as the least-privileged runtime role, that role may not TRUNCATE at all,
    so the flush goes over the owner's connection,
    HAJIRI_TEST_FLUSH_DATABASE_URL, instead: test infrastructure only, the role gets no right."""
    import os

    from django.db.backends.postgresql.operations import DatabaseOperations
    url = os.environ.get('HAJIRI_TEST_FLUSH_DATABASE_URL')
    allow = "SELECT set_config('hajiri.maintenance_truncate', 'on', true)"
    original = DatabaseOperations.execute_sql_flush

    def execute_sql_flush(self, sql_list):
        if not url:
            return original(self, [allow, *sql_list])
        import psycopg
        with psycopg.connect(url) as owner:
            for sql in (allow, *sql_list):
                owner.execute(sql)

    DatabaseOperations.execute_sql_flush = execute_sql_flush
    yield
    DatabaseOperations.execute_sql_flush = original
