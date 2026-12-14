import io
import json
import os
import tempfile
import unittest

os.environ.setdefault('SECRET_KEY', 'test-only-key-' + 'a' * 40)
os.environ.setdefault('DATABASE_URL', 'sqlite://')
os.environ.setdefault('COOKIE_SECURE', 'false')

from app import app
import backup
from models import db, User, Movie, OracleShown

PASS = 'long-password-123'


class AdminTests(unittest.TestCase):
    def setUp(self):
        app.config['TESTING'] = True
        app.config['WTF_CSRF_ENABLED'] = False
        for limiter in app.extensions['limiter']:
            limiter.reset()
        self.tmp = tempfile.TemporaryDirectory()
        os.environ['BACKUP_DIR'] = self.tmp.name
        with app.app_context():
            db.drop_all()
            db.create_all()
            root = User(username='Tomas', email='tomas@example.com', email_verified=True, is_root=True)
            root.set_password(PASS)
            other = User(username='otro', email='otro@example.com')
            other.set_password(PASS)
            db.session.add_all([root, other])
            db.session.flush()
            db.session.add(Movie(user_id=root.id, tmdb_id=1, title='Heat', rating=95))
            db.session.add(OracleShown(user_id=root.id, tmdb_id=2, title='Thief'))
            db.session.commit()
        self.client = app.test_client()

    def tearDown(self):
        app.config['WTF_CSRF_ENABLED'] = True
        os.environ.pop('BACKUP_DIR', None)
        self.tmp.cleanup()

    def login(self, username='Tomas'):
        self.client.post('/', data={'username': username, 'password': PASS})

    def restore(self, payload, password=PASS, confirm='RESTAURAR'):
        raw = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        return self.client.post('/admin/restore', content_type='multipart/form-data', data={
            'backup': (io.BytesIO(raw), 'backup.json'), 'password': password, 'confirm': confirm})

    def test_solo_root_entra_al_panel(self):
        self.assertEqual(self.client.get('/admin').status_code, 302)
        self.login('otro')
        for path in ('/admin', '/admin/backup'):
            self.assertEqual(self.client.get(path).status_code, 404)
        self.assertNotIn('Panel root', self.client.get('/dashboard/index').text)

    def test_root_ve_panel_y_descarga_backup(self):
        self.login()
        index = self.client.get('/dashboard/index').text
        self.assertIn('Panel root', index)
        self.assertRegex(index, r'>1</div>\s*<small[^>]*>Películas vistas</small>')
        panel = self.client.get('/admin').text
        self.assertIn('tomas@example.com', panel)
        self.assertIn('otro@example.com', panel)
        self.assertIn('verificado', panel)
        self.assertIn('sin verificar', panel)
        self.assertIn('1 vistas · 0 volver a ver · 0 watchlist · 0 aband.', panel)
        res = self.client.get('/admin/backup')
        self.assertIn('attachment', res.headers['Content-Disposition'])
        data = json.loads(res.data)
        self.assertEqual(data['format'], 'mobatai-vault-backup')
        self.assertEqual(len(data['tables']['user']), 2)
        self.assertEqual(data['tables']['movie'][0]['title'], 'Heat')

    def test_restaurar_ida_y_vuelta(self):
        self.login()
        snapshot = json.loads(self.client.get('/admin/backup').data)
        with app.app_context():
            Movie.query.delete()
            db.session.commit()
        res = self.restore(snapshot)
        self.assertIn('Base restaurada: 2 usuarios y 1 películas', res.text)
        with app.app_context():
            self.assertEqual(Movie.query.one().title, 'Heat')
            db.session.add(Movie(user_id=1, tmdb_id=3, title='Nueva'))
            db.session.commit()
        self.assertEqual(len(os.listdir(self.tmp.name)), 1)
        self.assertEqual(self.client.get('/admin').status_code, 302)

    def test_restaurar_backup_sin_root_marca_al_que_restaura(self):
        self.login()
        snapshot = json.loads(self.client.get('/admin/backup').data)
        for u in snapshot['tables']['user']:
            u.pop('is_root')
        self.restore(snapshot)
        with app.app_context():
            self.assertTrue(User.query.filter_by(username='Tomas').one().is_root)
            self.assertFalse(User.query.filter_by(username='otro').one().is_root)

    def test_restaurar_requiere_confirmacion_y_password(self):
        self.login()
        snapshot = json.loads(self.client.get('/admin/backup').data)
        self.assertIn('RESTAURAR', self.client.get(self.restore(snapshot, confirm='si').headers['Location']).text)
        self.assertIn('incorrecta', self.client.get(self.restore(snapshot, password='mal').headers['Location']).text)

    def test_archivos_invalidos_no_tocan_la_base(self):
        self.login()
        snapshot = json.loads(self.client.get('/admin/backup').data)
        roto = json.loads(json.dumps(snapshot))
        roto['tables']['movie'][0]['user_id'] = 999
        malo = json.loads(json.dumps(snapshot))
        malo['tables']['user'][0]['hack'] = 1
        for payload in (b'no es json', {'format': 'otro'}, roto, malo):
            res = self.restore(payload)
            self.assertIn('no es un backup válido', self.client.get(res.headers['Location']).text)
        with app.app_context():
            self.assertEqual(Movie.query.count(), 1)

    def test_comando_set_root(self):
        runner = app.test_cli_runner()
        result = runner.invoke(args=['set-root', 'OTRO'])
        self.assertIn('root=si', result.output)
        with app.app_context():
            self.assertTrue(User.query.filter_by(username='otro').one().is_root)
        self.assertIn('No existe', runner.invoke(args=['set-root', 'nadie']).output)

    def test_parse_rechaza_tipos(self):
        with app.app_context():
            data = backup.export_data()
        data['tables']['movie'][0]['rating'] = 'cien'
        with self.assertRaises(backup.BackupInvalido):
            backup.parse(json.dumps(data))


if __name__ == '__main__':
    unittest.main()
