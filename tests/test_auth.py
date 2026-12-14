import os
import re
import unittest
from unittest.mock import patch

os.environ.setdefault('SECRET_KEY', 'test-only-key-' + 'a' * 40)
os.environ.setdefault('DATABASE_URL', 'sqlite://')
os.environ.setdefault('COOKIE_SECURE', 'false')

from app import app
import mailer
from models import db, User

PASS = 'long-password-123'


class AuthTests(unittest.TestCase):
    def setUp(self):
        app.config['TESTING'] = True
        app.config['WTF_CSRF_ENABLED'] = False
        for limiter in app.extensions['limiter']:
            limiter.reset()
        with app.app_context():
            db.drop_all()
            db.create_all()
        self.client = app.test_client()
        self.sent = []
        self.mail_patch = patch('mailer.send', side_effect=lambda to, subject, text, html=None: self.sent.append((to, subject, text)) or True)
        self.mail_patch.start()

    def tearDown(self):
        self.mail_patch.stop()
        app.config['WTF_CSRF_ENABLED'] = True

    def register(self, username='Tester', email='Tester@Example.com', password=PASS, confirm=PASS):
        return self.client.post('/register', data={'username': username, 'email': email,
                                                   'password': password, 'password_confirm': confirm})

    def link(self):
        return re.search(r'https?://\S+', self.sent[-1][2])[0].replace('http://localhost', '')

    def test_registro_manda_mail_y_confirma(self):
        self.assertEqual(self.register().status_code, 302)
        self.assertEqual(self.sent[0][0], 'tester@example.com')
        self.assertIn('Confirmá', self.client.get('/dashboard/index').text)
        res = self.client.get(self.link())
        self.assertIn('confirmado', res.text)
        with app.app_context():
            self.assertTrue(User.query.one().email_verified)

    def test_usuario_y_mail_unicos(self):
        self.register()
        self.client.post('/logout')
        self.assertIn('ya está en uso', self.register(username='tester', email='otro@example.com').text)
        self.assertIn('Ya existe una cuenta', self.register(username='otro', email='TESTER@example.com').text)

    def test_validaciones_de_registro(self):
        self.assertIn('entre 3 y 30', self.register(username='a b').text)
        self.assertIn('mail válido', self.register(email='no-es-mail').text)
        self.assertIn('no coinciden', self.register(confirm=PASS + 'x').text)
        with app.app_context():
            self.assertEqual(User.query.count(), 0)

    def test_login_con_usuario_o_mail(self):
        self.register()
        self.client.post('/logout')
        self.assertEqual(self.client.post('/', data={'username': 'tester@example.com', 'password': PASS}).status_code, 302)
        self.client.post('/logout')
        self.assertEqual(self.client.post('/', data={'username': 'TESTER', 'password': PASS}).status_code, 302)

    def test_restaurar_contrasena_un_solo_uso(self):
        self.register()
        self.client.post('/logout')
        res = self.client.post('/forgot', data={'email': 'tester@example.com'})
        self.assertIn('Si ese mail está registrado', res.text)
        link = self.link()
        res = self.client.post(link, data={'password': 'nueva-password-456', 'password_confirm': 'nueva-password-456'})
        self.assertIn('se actualizó', res.text)
        self.assertIn('no es válido', self.client.get(link).text)
        self.assertEqual(self.client.post('/', data={'username': 'tester', 'password': 'nueva-password-456'}).status_code, 302)

    def test_forgot_no_revela_si_existe(self):
        res = self.client.post('/forgot', data={'email': 'nadie@example.com'})
        self.assertIn('Si ese mail está registrado', res.text)
        self.assertEqual(self.sent, [])

    def test_token_invalido_o_vencido(self):
        self.assertIn('no es válido', self.client.get('/reset/basura').text)
        self.assertIn('no es válido', self.client.get('/verify/basura').text)
        self.register()
        with app.app_context():
            token = mailer.make_reset_token(app.secret_key, User.query.one())
        with patch('mailer.RESET_MAX_AGE', -1):
            self.assertIn('no es válido', self.client.get(f'/reset/{token}').text)

    def test_usuario_viejo_sin_mail_debe_cargarlo(self):
        with app.app_context():
            u = User(username='Tomas')
            u.set_password(PASS)
            db.session.add(u)
            db.session.commit()
        self.client.post('/', data={'username': 'tomas', 'password': PASS})
        self.assertIn('/cuenta/email', self.client.get('/dashboard/index').headers['Location'])
        self.assertEqual(self.client.get('/health').status_code, 200)
        self.client.post('/cuenta/email', data={'email': 'tomas@example.com'})
        self.assertEqual(self.client.get('/dashboard/index').status_code, 200)
        self.assertEqual(self.sent[-1][0], 'tomas@example.com')


if __name__ == '__main__':
    unittest.main()
