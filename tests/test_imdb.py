import gzip
import os
import unittest
from datetime import datetime, timedelta
from unittest.mock import MagicMock, patch

os.environ.setdefault('SECRET_KEY', 'test-only-key-' + 'a' * 40)
os.environ.setdefault('DATABASE_URL', 'sqlite://')
os.environ.setdefault('COOKIE_SECURE', 'false')

from app import app
import imdb_refresh
from models import db, Movie, User

DATASET = gzip.compress(
    b'tconst\taverageRating\tnumVotes\n'
    b'tt0000001\t5.0\t10\n'
    b'tt32261958\t6.0\t45277\n'
    b'tt35538033\t7.4\t194894\n'
    b'tt15239678\t8.4\t815445\n')


class ImdbRefreshTests(unittest.TestCase):
    def setUp(self):
        app.config['TESTING'] = True
        self.ctx = app.app_context()
        self.ctx.push()
        db.drop_all()
        db.create_all()
        u = User(username='tomas', email='t@example.com', password_hash='x')
        db.session.add(u)
        db.session.flush()
        hace_40 = datetime.utcnow() - timedelta(days=40)
        hace_5 = datetime.utcnow() - timedelta(days=5)
        db.session.add_all([
            Movie(user_id=u.id, tmdb_id=1283515, title='Verity', imdb_id='tt32261958', imdb_score=None, imdb_updated_at=hace_5),
            Movie(user_id=u.id, tmdb_id=1423191, title='Resident Evil', imdb_score=None),
            Movie(user_id=u.id, tmdb_id=693134, title='Dune 2', imdb_id='tt15239678', imdb_score='8.3', imdb_updated_at=hace_40),
            Movie(user_id=u.id, tmdb_id=27205, title='Inception', imdb_id='tt1375666', imdb_score='8.8', imdb_updated_at=hace_5),
            Movie(user_id=u.id, tmdb_id=999, title='Sin IMDb', imdb_score=None),
        ])
        db.session.commit()

    def tearDown(self):
        db.session.remove()
        self.ctx.pop()

    def details(self, tmdb_id):
        return {1423191: {'imdb_id': 'tt35538033'}, 999: {'imdb_id': None}}.get(tmdb_id)

    def test_actualiza_desde_dataset(self):
        with patch('imdb_refresh.get_movie_details', side_effect=self.details):
            resumen = imdb_refresh.run(dias=30, descargar=lambda: DATASET)
        notas = {m.title: m.imdb_score for m in Movie.query.all()}
        self.assertEqual(notas['Verity'], '6.0')
        self.assertEqual(notas['Resident Evil'], '7.4')
        self.assertEqual(notas['Dune 2'], '8.4')
        self.assertEqual(notas['Inception'], '8.8')
        self.assertIsNone(notas['Sin IMDb'])
        resumen.pop('dataset_mb')
        self.assertEqual(resumen, {'peliculas': 4, 'actualizadas': 3, 'cambios': 3, 'sin_nota': 0, 'sin_imdb_id': 1})
        self.assertEqual(Movie.query.filter_by(title='Resident Evil').one().imdb_id, 'tt35538033')

    def test_segunda_corrida_no_hace_nada(self):
        with patch('imdb_refresh.get_movie_details', side_effect=self.details):
            imdb_refresh.run(dias=30, descargar=lambda: DATASET)
        descarga = MagicMock(return_value=DATASET)
        self.assertEqual(imdb_refresh.run(dias=30, descargar=descarga)['peliculas'], 0)
        descarga.assert_not_called()

    def test_por_defecto_actualiza_todas(self):
        with patch('imdb_refresh.get_movie_details', side_effect=self.details):
            self.assertEqual(imdb_refresh.run(dias=30, descargar=lambda: DATASET)['peliculas'], 4)
            self.assertEqual(imdb_refresh.run(descargar=lambda: DATASET)['peliculas'], 5)

    def test_descarga_reemplaza_el_archivo_anterior(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, 'imdb', 'title.ratings.tsv.gz')
            os.makedirs(os.path.dirname(path))
            with open(path, 'wb') as f:
                f.write(b'viejo')
            resp = MagicMock()
            resp.iter_content.return_value = [DATASET]
            resp.__enter__.return_value = resp
            with patch.dict(os.environ, {'IMDB_DATASET_PATH': path}), \
                 patch('imdb_refresh.requests.get', return_value=resp):
                self.assertEqual(imdb_refresh.descargar_dataset(), path)
            with open(path, 'rb') as f:
                self.assertEqual(f.read(), DATASET)
            self.assertEqual(os.listdir(os.path.dirname(path)), ['title.ratings.tsv.gz'])
            self.assertEqual(imdb_refresh.leer_ratings(path, {'tt35538033'}), {'tt35538033': ('7.4', 194894)})

    def test_descarga_rota_conserva_el_anterior(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, 'title.ratings.tsv.gz')
            with open(path, 'wb') as f:
                f.write(DATASET)
            resp = MagicMock()
            resp.iter_content.return_value = [b'<html>error</html>']
            resp.__enter__.return_value = resp
            with patch.dict(os.environ, {'IMDB_DATASET_PATH': path}), \
                 patch('imdb_refresh.requests.get', return_value=resp), \
                 self.assertRaises(OSError):
                imdb_refresh.descargar_dataset()
            with open(path, 'rb') as f:
                self.assertEqual(f.read(), DATASET)
            self.assertEqual(os.listdir(d), ['title.ratings.tsv.gz'])

    def test_nota_desde_archivo_local(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, 'title.ratings.tsv.gz')
            with patch.dict(os.environ, {'IMDB_DATASET_PATH': path}):
                self.assertIsNone(imdb_refresh.nota('tt35538033'))
                with open(path, 'wb') as f:
                    f.write(DATASET)
                self.assertEqual(imdb_refresh.nota('tt35538033'), '7.4')
                self.assertIsNone(imdb_refresh.nota('tt9999999'))
                self.assertIsNone(imdb_refresh.nota(None))
                self.assertEqual(imdb_refresh.notas(['tt32261958', 'tt15239678', None]),
                                 {'tt32261958': '6.0', 'tt15239678': '8.4'})

    def test_al_guardar_pelicula_usa_el_dataset(self):
        import tempfile
        app.config['WTF_CSRF_ENABLED'] = False
        try:
            with tempfile.TemporaryDirectory() as d:
                path = os.path.join(d, 'title.ratings.tsv.gz')
                with open(path, 'wb') as f:
                    f.write(DATASET)
                client = app.test_client()
                with client.session_transaction() as sess:
                    sess['user_id'] = User.query.one().id
                details = {'imdb_id': 'tt35538033', 'credits': {'crew': [], 'cast': []}, 'genres': [], 'runtime': 100}
                with patch.dict(os.environ, {'IMDB_DATASET_PATH': path}), \
                     patch('app.get_movie_details', return_value=details), \
                     patch('app.get_movie_keywords', return_value=[]):
                    res = client.post('/dashboard/save', data={'tmdb_id': '555', 'title': 'Nueva', 'rating': '80'})
                self.assertEqual(res.status_code, 302)
                m = Movie.query.filter_by(tmdb_id=555).one()
                self.assertEqual((m.imdb_score, m.imdb_id), ('7.4', 'tt35538033'))
                self.assertIsNotNone(m.imdb_updated_at)
        finally:
            app.config['WTF_CSRF_ENABLED'] = True

    def test_mail_cuando_sale_bien(self):
        with patch.dict(os.environ, {'IMDB_REPORT_EMAIL': 'yo@example.com'}), \
             patch('imdb_refresh.get_movie_details', side_effect=self.details), \
             patch('imdb_refresh.descargar_dataset', return_value=DATASET), \
             patch('mailer.send', return_value=True) as send:
            result = app.test_cli_runner().invoke(args=['refresh-imdb'])
        self.assertEqual(result.exit_code, 0)
        to, asunto, cuerpo = send.call_args[0]
        self.assertEqual(to, 'yo@example.com')
        self.assertIn('actualizados', asunto)
        self.assertIn('Con nota: 3', cuerpo)

    def test_mail_cuando_falla_la_descarga(self):
        import requests
        with patch.dict(os.environ, {'IMDB_REPORT_EMAIL': 'yo@example.com'}), \
             patch('imdb_refresh.get_movie_details', side_effect=self.details), \
             patch('imdb_refresh.descargar_dataset', side_effect=requests.ConnectionError()), \
             patch('mailer.send', return_value=True) as send:
            result = app.test_cli_runner().invoke(args=['refresh-imdb'])
        self.assertNotEqual(result.exit_code, 0)
        to, asunto, cuerpo = send.call_args[0]
        self.assertIn('falló', asunto)
        self.assertIn('ConnectionError', cuerpo)
        self.assertIsNone(Movie.query.filter_by(title='Verity').one().imdb_score)

    def test_sin_mail_configurado_no_manda(self):
        with patch.dict(os.environ, {}, clear=False), \
             patch('imdb_refresh.get_movie_details', side_effect=self.details), \
             patch('imdb_refresh.descargar_dataset', return_value=DATASET), \
             patch('mailer.send') as send:
            os.environ.pop('IMDB_REPORT_EMAIL', None)
            app.test_cli_runner().invoke(args=['refresh-imdb'])
        send.assert_not_called()

    def test_comando_cli(self):
        with patch('imdb_refresh.get_movie_details', side_effect=self.details), \
             patch('imdb_refresh.descargar_dataset', return_value=DATASET):
            result = app.test_cli_runner().invoke(args=['refresh-imdb'])
        self.assertIn('"peliculas": 5, "actualizadas": 3', result.output)


if __name__ == '__main__':
    unittest.main()
