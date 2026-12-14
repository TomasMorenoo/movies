import json
import os
import unittest
from unittest.mock import MagicMock, patch

os.environ.setdefault('SECRET_KEY', 'test-only-key-' + 'a' * 40)
os.environ.setdefault('DATABASE_URL', 'sqlite://')
os.environ.setdefault('COOKIE_SECURE', 'false')

from app import app
from models import db, Movie, User

LLM_CONTENT = {
    'analysis': {},
    'recommendations': [{'title': f'Peli {i}', 'original_title': f'Peli {i}', 'year': '2000',
                         'director': 'X', 'why_it_fits': 'a', 'feeling_after_watching': 'b'} for i in range(6)],
    'bonus': {'title': 'Bonus', 'original_title': 'Bonus', 'year': '1990', 'director': 'Y',
              'why_it_is_essential': 'c', 'feeling_after_watching': 'd'},
}


def groq_response(status=200):
    resp = MagicMock(status_code=status)
    resp.json.return_value = {
        'choices': [{'message': {'content': json.dumps(LLM_CONTENT)}}],
        'usage': {'prompt_tokens': 900, 'completion_tokens': 400, 'total_tokens': 1300},
    }
    return resp


class OracleLoggingTests(unittest.TestCase):
    def setUp(self):
        app.config['TESTING'] = True
        app.config['WTF_CSRF_ENABLED'] = False
        for limiter in app.extensions['limiter']:
            limiter.reset()
        with app.app_context():
            db.drop_all()
            db.create_all()
            user = User(username='tester', email='tester@example.com', password_hash='x')
            db.session.add(user)
            db.session.flush()
            for i in range(3):
                db.session.add(Movie(user_id=user.id, tmdb_id=100 + i, title=f'Vista {i}', rating=80))
            db.session.commit()
            self.user_id = user.id
        self.client = app.test_client()
        with self.client.session_transaction() as sess:
            sess['user_id'] = self.user_id

    def tearDown(self):
        app.config['WTF_CSRF_ENABLED'] = True

    def post_oracle(self, response):
        tmdb = lambda titulo, anio: {'id': abs(hash(titulo)) % 100000 + 1000, 'title': titulo, 'original_title': titulo,
                                     'original_language': 'en', 'poster_path': None, 'overview': '', 'release_date': '2000-01-01'}
        with patch('app.requests.post', return_value=response), \
             patch('app.oracle_helper.buscar_en_tmdb', side_effect=tmdb), \
             patch('app.get_movie_details', return_value=None), \
             self.assertLogs(app.logger, level='INFO') as logs:
            result = self.client.post('/dashboard/oracle', json={'cantidad': 3})
        todos = [json.loads(r.getMessage()) for r in logs.records]
        self.assertEqual(todos[-1]['event'], 'http')
        self.assertEqual(todos[-1]['path'], '/dashboard/oracle')
        self.assertEqual(todos[-1]['status'], result.status_code)
        self.assertIsInstance(todos[-1]['ms'], float)
        return result, [l for l in todos if l['event'] != 'http']

    def test_logs_latency_status_and_tokens(self):
        result, logs = self.post_oracle(groq_response())
        self.assertTrue(result.get_json()['success'])
        call = next(l for l in logs if l['event'] == 'llm_call')
        self.assertEqual(call['status'], 200)
        self.assertEqual(call['total_tokens'], 1300)
        self.assertIn('latency_ms', call)
        self.assertNotIn('Vista', json.dumps(logs))
        done = next(l for l in logs if l['event'] == 'oracle_result')
        self.assertEqual(done['returned'], 4)

    def test_salida_invalida_de_la_ia(self):
        resp = groq_response()
        resp.json.return_value['choices'][0]['message']['content'] = '{"hack": true}'
        result, logs = self.post_oracle(resp)
        self.assertEqual(result.status_code, 200)
        self.assertIn('no pudo interpretar', result.get_json()['error'])
        self.assertEqual(logs[-1]['event'], 'llm_invalid_output')

    def test_timeout_de_groq_da_mensaje_claro(self):
        import requests
        with patch('app.requests.post', side_effect=requests.Timeout()), \
             self.assertLogs(app.logger, level='ERROR') as logs:
            result = self.client.post('/dashboard/oracle', json={'cantidad': 3})
        self.assertEqual(result.status_code, 502)
        self.assertIn('tardó demasiado', result.get_json()['error'])
        self.assertIn('Timeout', logs.output[0])

    def test_mensajes_por_tipo_de_falla(self):
        import requests
        from app import mensaje_error_oracle
        self.assertIn('conectar con el servicio de IA', mensaje_error_oracle(requests.ConnectionError(), None))
        self.assertIn('no está disponible', mensaje_error_oracle(requests.HTTPError(), 503))
        self.assertIn('TMDB', mensaje_error_oracle(requests.Timeout(), 200))
        self.assertIn('Intentá nuevamente', mensaje_error_oracle(ValueError(), 200))

    def test_logs_rate_limit(self):
        result, logs = self.post_oracle(groq_response(429))
        self.assertIn('saturado', result.get_json()['error'])
        self.assertEqual(logs[0]['status'], 429)


if __name__ == '__main__':
    unittest.main()
