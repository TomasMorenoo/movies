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


class OracleBase(unittest.TestCase):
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


class OracleLoggingTests(OracleBase):
    def test_tmdb_en_paralelo_conserva_el_orden(self):
        import time as _t
        titulos = [r['title'] for r in LLM_CONTENT['recommendations']]

        def lento(titulo, anio):
            _t.sleep(0.3)
            return {'id': abs(hash(titulo)) % 100000 + 1000, 'title': titulo, 'original_title': titulo,
                    'original_language': 'en', 'poster_path': None, 'overview': '', 'release_date': '2000-01-01'}

        with patch('app.requests.post', return_value=groq_response()), \
             patch('app.oracle_helper.buscar_en_tmdb', side_effect=lento), \
             patch('app.get_movie_details', return_value=None), \
             self.assertLogs(app.logger, level='INFO') as logs:
            t0 = _t.perf_counter()
            result = self.client.post('/dashboard/oracle', json={'cantidad': 3})
            dur = _t.perf_counter() - t0
        data = result.get_json()
        self.assertTrue(data['success'])
        self.assertLess(dur, 1.0)
        done = next(json.loads(r.getMessage()) for r in logs.records if 'oracle_result' in r.getMessage())
        self.assertIn('tmdb_ms', done)
        devueltos = [p['original_title'] for p in data['peliculas'] if not p['bonus']]
        self.assertEqual(devueltos, [t for t in titulos if t in devueltos])
        self.assertEqual(devueltos[:3], titulos[:3])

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


class OracleExclusionTests(OracleBase):
    def ids_tmdb(self, titulo):
        return abs(hash(titulo)) % 100000 + 1000

    def envejecer(self, modelo, dias):
        from datetime import datetime, timedelta
        with app.app_context():
            for fila in modelo.query.all():
                fila.created_at = datetime.utcnow() - timedelta(days=dias)
            db.session.commit()

    def excluidas(self):
        from app import exclusiones_vigentes
        with app.app_context():
            blacklist, shown = exclusiones_vigentes(self.user_id)
            return {b.tmdb_id for b in blacklist}, {s.tmdb_id for s in shown}

    def test_consultar_no_guarda_mostradas(self):
        from models import OracleShown
        self.post_oracle(groq_response())
        with app.app_context():
            self.assertEqual(OracleShown.query.count(), 0)

    def test_no_me_interesa_dura_60_dias(self):
        from models import OracleBlacklist
        self.assertTrue(self.client.post('/dashboard/oracle/discard', json={'tmdb_id': 555, 'titulo': 'X'}).get_json()['success'])
        self.assertEqual(self.excluidas()[0], {555})
        self.envejecer(OracleBlacklist, 59)
        self.assertEqual(self.excluidas()[0], {555})
        self.envejecer(OracleBlacklist, 61)
        self.assertEqual(self.excluidas()[0], set())
        self.client.post('/dashboard/oracle/discard', json={'tmdb_id': 555, 'titulo': 'X'})
        self.assertEqual(self.excluidas()[0], {555})

    def test_volver_a_consultar_oculta_7_dias(self):
        from models import OracleShown
        res = self.client.post('/dashboard/oracle/ocultar', json={'tmdb_ids': [11, 12], 'titulos': ['A', 'B']})
        self.assertTrue(res.get_json()['success'])
        self.assertEqual(self.excluidas()[1], {11, 12})
        self.envejecer(OracleShown, 6)
        self.assertEqual(self.excluidas()[1], {11, 12})
        self.envejecer(OracleShown, 8)
        self.assertEqual(self.excluidas()[1], set())
        self.client.post('/dashboard/oracle/ocultar', json={'tmdb_ids': [11], 'titulos': ['A']})
        self.assertEqual(self.excluidas()[1], {11})
        with app.app_context():
            self.assertEqual(OracleShown.query.count(), 2)

    def test_ocultadas_no_se_recomiendan(self):
        titulo = 'Peli 0'
        self.client.post('/dashboard/oracle/ocultar', json={'tmdb_ids': [self.ids_tmdb(titulo)], 'titulos': [titulo]})
        result, _ = self.post_oracle(groq_response())
        self.assertNotIn(titulo, [p['original_title'] for p in result.get_json()['peliculas']])

    def test_bonus_salta_candidatos_ya_vistos(self):
        contenido = dict(LLM_CONTENT)
        contenido['bonus'] = [
            {'title': 'Vista 0', 'original_title': 'Vista 0', 'year': '1990', 'director': 'Y', 'why_it_is_essential': 'e'},
            {'title': 'Peli 0', 'original_title': 'Peli 0', 'year': '1990', 'director': 'Y', 'why_it_is_essential': 'e'},
            {'title': 'Clasico', 'original_title': 'Clasico', 'year': '1990', 'director': 'Y', 'why_it_is_essential': 'e'},
        ]
        resp = groq_response()
        resp.json.return_value['choices'][0]['message']['content'] = json.dumps(contenido)
        vista = {'id': 100, 'title': 'Vista 0', 'original_title': 'Vista 0', 'original_language': 'en',
                 'poster_path': None, 'overview': '', 'release_date': '1990-01-01'}
        tmdb = lambda titulo, anio: vista if titulo == 'Vista 0' else {
            'id': abs(hash(titulo)) % 100000 + 1000, 'title': titulo, 'original_title': titulo,
            'original_language': 'en', 'poster_path': None, 'overview': '', 'release_date': '2000-01-01'}
        with patch('app.requests.post', return_value=resp), \
             patch('app.oracle_helper.buscar_en_tmdb', side_effect=tmdb), \
             patch('app.get_movie_details', return_value=None), \
             self.assertLogs(app.logger, level='INFO'):
            data = self.client.post('/dashboard/oracle', json={'cantidad': 3}).get_json()
        self.assertEqual([p['original_title'] for p in data['peliculas'] if p['bonus']], ['Clasico'])

    def test_una_consulta_arma_los_dos_lotes(self):
        contenido = dict(LLM_CONTENT)
        contenido['recommendations'] = [{'title': t, 'original_title': t, 'year': '2000', 'director': 'X', 'why_it_fits': 'a'}
                                        for t in ['Vista 0', 'Peli 1', 'Peli 1'] + [f'Nueva {i}' for i in range(9)]]
        contenido['bonus'] = [{'title': t, 'original_title': t, 'year': '1970', 'director': 'Y', 'why_it_is_essential': 'e'}
                              for t in ('Nueva 0', 'Clasico A', 'Clasico B', 'Clasico C')]
        resp = groq_response()
        resp.json.return_value['choices'][0]['message']['content'] = json.dumps(contenido)
        ficha = lambda i, t: {'id': i, 'title': t, 'original_title': t, 'original_language': 'en',
                              'poster_path': None, 'overview': '', 'release_date': '2000-01-01'}
        tmdb = lambda titulo, anio: ficha(100, titulo) if titulo == 'Vista 0' else ficha(abs(hash(titulo)) % 100000 + 1000, titulo)
        with patch('app.requests.post', return_value=resp) as post, \
             patch('app.oracle_helper.buscar_en_tmdb', side_effect=tmdb), \
             patch('app.get_movie_details', return_value=None), \
             self.assertLogs(app.logger, level='INFO') as logs:
            data = self.client.post('/dashboard/oracle', json={}).get_json()
        self.assertEqual(post.call_count, 1)
        titulos = lambda lote: [p['original_title'] for p in lote]
        self.assertEqual(titulos(data['peliculas']), ['Peli 1', 'Nueva 0', 'Nueva 1', 'Clasico A'])
        self.assertEqual(titulos(data['siguientes']), ['Nueva 2', 'Nueva 3', 'Nueva 4', 'Nueva 5', 'Nueva 6', 'Clasico B'])
        resultado = [json.loads(r.split(':', 2)[2]) for r in logs.output if 'oracle_result' in r][0]
        self.assertEqual(resultado['discarded']['ya_en_boveda'], 1)
        self.assertEqual(resultado['discarded']['repetida'], 2)
        self.assertEqual(resultado['next_batch'], 6)

    def test_afinidad_reordena_por_director_favorito(self):
        with app.app_context():
            for m in Movie.query.all():
                m.director = 'Denis Villeneuve'
            db.session.commit()
        contenido = dict(LLM_CONTENT)
        contenido['recommendations'] = [{'title': t, 'original_title': t, 'year': '2000', 'director': 'X', 'why_it_fits': 'a', 'potential': p}
                                        for t, p in (('Alta', 8), ('Media', 8), ('Baja', 6))]
        resp = groq_response()
        resp.json.return_value['choices'][0]['message']['content'] = json.dumps(contenido)
        tmdb = lambda titulo, anio: {'id': abs(hash(titulo)) % 100000 + 1000, 'title': titulo, 'original_title': titulo,
                                     'original_language': 'en', 'poster_path': None, 'overview': '', 'release_date': '2000-01-01'}
        detalles = lambda tmdb_id: {'credits': {'crew': [{'job': 'Director', 'name': 'Denis Villeneuve' if tmdb_id == tmdb('Media', '')['id'] else 'Otro'}], 'cast': []}}
        with patch('app.requests.post', return_value=resp), \
             patch('app.oracle_helper.buscar_en_tmdb', side_effect=tmdb), \
             patch('app.get_movie_details', side_effect=detalles), \
             self.assertLogs(app.logger, level='INFO') as logs:
            data = self.client.post('/dashboard/oracle', json={}).get_json()
        self.assertEqual([p['original_title'] for p in data['peliculas'] if not p['bonus']], ['Media', 'Alta', 'Baja'])
        self.assertNotIn('_puntaje', data['peliculas'][0])
        resultado = [json.loads(r.split(':', 2)[2]) for r in logs.output if 'oracle_result' in r][0]
        self.assertEqual(resultado['affinity_boosts'], 1)

    def test_ocultar_valida_el_payload(self):
        for body in ({'tmdb_ids': [1, 2], 'titulos': ['A']}, {'tmdb_ids': 'x', 'titulos': []},
                     {'tmdb_ids': list(range(21)), 'titulos': ['t'] * 21}):
            self.assertEqual(self.client.post('/dashboard/oracle/ocultar', json=body).status_code, 400)
