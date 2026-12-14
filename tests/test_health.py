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


class AccessLogTests(unittest.TestCase):
    def test_log_de_acceso_no_expone_tokens(self):
        import json
        client = app.test_client()
        with self.assertLogs(app.logger, level='INFO') as logs:
            client.get('/reset/token-secreto-123')
            client.get('/health')
        eventos = [json.loads(r.getMessage()) for r in logs.records]
        http = [e for e in eventos if e['event'] == 'http']
        self.assertEqual(http[0]['path'], '/reset/<token>')
        self.assertEqual(http[1], {**http[1], 'path': '/health', 'status': 200, 'method': 'GET'})
        self.assertNotIn('token-secreto-123', ''.join(logs.output))
