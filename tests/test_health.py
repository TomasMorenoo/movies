import os
import unittest
from unittest.mock import patch

os.environ.setdefault('SECRET_KEY', 'test-only-key-' + 'a' * 40)
os.environ.setdefault('DATABASE_URL', 'sqlite://')
os.environ.setdefault('COOKIE_SECURE', 'false')

from app import app
from models import db


class HealthTests(unittest.TestCase):
    def setUp(self):
        self.client = app.test_client()

    def test_health_ok_sin_login(self):
        res = self.client.get('/health')
        self.assertEqual(res.status_code, 200)
        body = res.get_json()
        self.assertEqual(body['status'], 'ok')
        self.assertEqual(body['db'], 'ok')
        self.assertEqual(res.headers['Cache-Control'], 'no-store')

    def test_health_db_caida(self):
        with patch.object(db.session, 'execute', side_effect=RuntimeError('down')), \
             self.assertLogs(app.logger, level='ERROR'):
            res = self.client.get('/health')
        self.assertEqual(res.status_code, 503)
        self.assertEqual(res.get_json()['db'], 'error')
        self.assertNotIn('down', res.text)


if __name__ == '__main__':
    unittest.main()
