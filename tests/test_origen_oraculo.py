import os
import unittest
from datetime import datetime, timedelta
from unittest.mock import patch

os.environ.setdefault('SECRET_KEY', 'test-only-key-' + 'a' * 40)
os.environ.setdefault('DATABASE_URL', 'sqlite://')
os.environ.setdefault('COOKIE_SECURE', 'false')

from app import app
from models import db, Movie, User, OracleRecommendation
from test_oracle import OracleBase, groq_response


class OrigenOraculoTests(OracleBase):
    def recomendar(self, tmdb_id, dias=0):
        with app.app_context():
            db.session.add(OracleRecommendation(user_id=self.user_id, tmdb_id=tmdb_id, title='R',
                                                recommended_at=datetime.utcnow() - timedelta(days=dias)))
            db.session.commit()

    def guardar(self, tmdb_id, **extra):
        with patch('app.get_movie_details', return_value=None), patch('app.get_movie_keywords', return_value=[]):
            self.client.post('/dashboard/save', data={'tmdb_id': str(tmdb_id), 'title': 'X', 'rating': '80', **extra})
        with app.app_context():
            return Movie.query.filter_by(user_id=self.user_id, tmdb_id=tmdb_id).one()

    def test_consulta_registra_el_primer_lote(self):
        result, _ = self.post_oracle(groq_response())
        mostradas = {p['tmdb_id'] for p in result.get_json()['peliculas']}
        with app.app_context():
            self.assertEqual({r.tmdb_id for r in OracleRecommendation.query.all()}, mostradas)
            self.assertEqual(OracleRecommendation.query.filter_by(bonus=True).count(), 1)

    def test_registrar_segundo_lote_y_actualiza_fecha(self):
        self.recomendar(77, dias=30)
        res = self.client.post('/dashboard/oracle/registrar', json={'peliculas': [
            {'tmdb_id': 77, 'titulo': 'A', 'bonus': False}, {'tmdb_id': '78', 'titulo': 'B', 'bonus': True}, {'tmdb_id': 'x'}]})
        self.assertTrue(res.get_json()['success'])
        with app.app_context():
            self.assertEqual(OracleRecommendation.query.count(), 2)
            self.assertGreater(OracleRecommendation.query.filter_by(tmdb_id=77).one().recommended_at,
                               datetime.utcnow() - timedelta(minutes=1))
            self.assertTrue(OracleRecommendation.query.filter_by(tmdb_id=78).one().bonus)

    def test_registrar_valida_payload(self):
        for body in ({'peliculas': 'x'}, {'peliculas': [1]}, {'peliculas': [{}] * 21}):
            self.assertEqual(self.client.post('/dashboard/oracle/registrar', json=body).status_code, 400)

    def test_agregar_a_mano_dentro_del_anio_cuenta_como_oraculo(self):
        self.recomendar(501, dias=300)
        peli = self.guardar(501)
        self.assertTrue(peli.from_oracle)
        self.assertIsNotNone(peli.oracle_recommended_at)

    def test_fuera_del_anio_o_sin_recomendacion_no_cuenta(self):
        self.recomendar(502, dias=366)
        self.assertFalse(self.guardar(502).from_oracle)
        self.assertFalse(self.guardar(503).from_oracle)

    def test_agregar_a_la_lista_desde_el_oraculo_cuenta(self):
        self.recomendar(504)
        with patch('app.get_movie_details', return_value=None), patch('app.get_movie_keywords', return_value=[]):
            res = self.client.post('/dashboard/oracle/add_watchlist', json={'tmdb_id': 504, 'titulo': 'Z', 'poster': ''})
        self.assertTrue(res.get_json()['success'])
        with app.app_context():
            self.assertTrue(Movie.query.filter_by(tmdb_id=504).one().from_oracle)

    def test_logo_en_la_tarjeta(self):
        self.recomendar(505)
        self.guardar(505)
        html = self.client.get('/dashboard/index').get_data(as_text=True)
        self.assertEqual(html.count('class="oracle-badge"'), 1)


class AciertosStatsTests(OracleBase):
    def test_bloque_de_aciertos(self):
        with app.app_context():
            for i, (rating, extra) in enumerate([(90, {}), (76, {}), (60, {}), (None, {'is_watchlist': True}),
                                                 (None, {'abandoned': True})]):
                db.session.add(Movie(user_id=self.user_id, tmdb_id=900 + i, title=f'Orac{i}', rating=rating,
                                     from_oracle=True, **extra))
                db.session.add(OracleRecommendation(user_id=self.user_id, tmdb_id=900 + i, title=f'Orac{i}'))
            db.session.add(OracleRecommendation(user_id=self.user_id, tmdb_id=999, title='Nunca agregada'))
            db.session.commit()
        html = self.client.get('/dashboard/stats').get_data(as_text=True)
        self.assertIn('Aciertos del Oráculo', html)
        self.assertIn('67%', html)
        self.assertIn('75/100', html)
        for t in ('Orac0', 'Orac1', 'Orac2'):
            self.assertIn(t, html)
        self.assertNotIn('Orac3 <b', html)
        self.assertIn('1 abandonada', html)

    def test_sin_resultados(self):
        html = self.client.get('/dashboard/stats').get_data(as_text=True)
        self.assertIn('Todavía no puntuaste ninguna película que te haya recomendado el Oráculo', html)
