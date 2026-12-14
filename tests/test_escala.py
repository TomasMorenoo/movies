import os
import unittest

os.environ.setdefault('SECRET_KEY', 'test-only-key-' + 'a' * 40)
os.environ.setdefault('DATABASE_URL', 'sqlite://')
os.environ.setdefault('COOKIE_SECURE', 'false')

import escala
from app import app
from models import db, Movie, User


class EscalaTests(unittest.TestCase):
    def test_bordes_de_las_franjas(self):
        casos = {0: 'No me gustó', 50: 'No me gustó', 51: 'Meh', 73: 'Meh', 74: 'Me gustó', 84: 'Me gustó',
                 85: 'Me encantó', 99: 'Me encantó', 100: 'Obra maestra personal'}
        for rating, nombre in casos.items():
            self.assertEqual(escala.franja(rating).nombre, nombre, rating)
        self.assertIsNone(escala.franja(None))

    def test_contar(self):
        self.assertEqual(escala.contar([100, 95, 85, 84, 74, 73, 10, None]),
                         {'100': 1, '85-99': 2, '74-84': 2, '51-73': 1, '0-50': 1})


class EscalaStatsTests(unittest.TestCase):
    def setUp(self):
        app.config['TESTING'] = True
        with app.app_context():
            db.drop_all()
            db.create_all()
            u = User(username='s', email='s@example.com', password_hash='x')
            db.session.add(u)
            db.session.flush()
            for i, r in enumerate([100, 90, 85, 72, 40]):
                db.session.add(Movie(user_id=u.id, tmdb_id=i + 1, title=f'P{i}', rating=r))
            db.session.commit()
            self.uid = u.id
        self.client = app.test_client()
        with self.client.session_transaction() as s:
            s['user_id'] = self.uid

    def test_stats_usa_la_escala_nueva(self):
        html = self.client.get('/dashboard/stats').get_data(as_text=True)
        for nombre in ('Obra maestra', 'Me encantó', 'Me gustó', 'Meh', 'No me gustó', 'Te encantaron'):
            self.assertIn(nombre, html)
        self.assertNotIn('Desastre', html)

    def test_formulario_muestra_la_escala(self):
        html = self.client.get('/dashboard/form').get_data(as_text=True)
        self.assertIn('85-99:</strong> Me encantó.', html)
        self.assertNotIn('Perfección Absoluta', html)


class HomeKpiTests(EscalaStatsTests):
    def test_kpi_por_pestana_y_sin_contadores(self):
        with app.app_context():
            db.session.add(Movie(user_id=self.uid, tmdb_id=50, title='Pendiente', is_watchlist=True))
            db.session.add(Movie(user_id=self.uid, tmdb_id=51, title='Revisitar', rating=None))
            db.session.add(Movie(user_id=self.uid, tmdb_id=52, title='Dejada', abandoned=True))
            db.session.commit()
        html = self.client.get('/dashboard/index').get_data(as_text=True)
        for dato in ('data-coleccion="5|Películas vistas"', 'data-volver="1|Volver a ver"',
                     'data-watchlist="1|En tu lista"', 'data-abandonadas="1|Abandonadas"'):
            self.assertIn(dato, html)
        self.assertIn('Mi lista', html)
        self.assertNotIn('badge bg-secondary rounded-pill', html)
        self.assertNotIn('Watchlist', html)
