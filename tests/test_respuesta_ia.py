import json
import unittest

from oracle_helper import RespuestaInvalida, parsear_respuesta


def rec(**kw):
    base = {'title': 'Heat', 'original_title': 'Heat', 'year': '1995', 'director': 'Michael Mann',
            'why_it_fits': 'tension', 'feeling_after_watching': 'intensa'}
    base.update(kw)
    return base


class RespuestaIATests(unittest.TestCase):
    def test_respuesta_valida_mantiene_formato(self):
        texto = json.dumps({'recommendations': [rec()], 'bonus': {**rec(title='M', original_title='M'), 'why_it_is_essential': 'clasico'}})
        todos = parsear_respuesta(texto, 3)
        self.assertEqual(todos[0], {'titulo': 'Heat', 'anio': '1995', 'justificacion': 'Dir. Michael Mann. tension intensa', 'bonus': False})
        self.assertTrue(todos[-1]['bonus'])

    def test_acepta_bloque_markdown(self):
        texto = '```json\n' + json.dumps({'recommendations': [rec()]}) + '\n```'
        self.assertEqual(len(parsear_respuesta(texto, 3)), 1)

    def test_rechaza_json_roto_o_esquema_incorrecto(self):
        for texto in ('no es json', '[]', '{"hack": true}', '{"recommendations": "x"}', '{"recommendations": []}', None):
            with self.assertRaises(RespuestaInvalida):
                parsear_respuesta(texto, 3)

    def test_descarta_items_invalidos_y_acota(self):
        recs = [rec(), 'basura', {'title': ''}, rec(title={'x': 1}, original_title=None), rec(year=['x'])] + [rec()] * 20
        todos = parsear_respuesta(json.dumps({'recommendations': recs, 'bonus': 'nope'}), 3)
        self.assertEqual(len(todos), 3)
        self.assertEqual(todos[1]['anio'], '')
        self.assertFalse(any(t['bonus'] for t in todos))

    def test_trunca_textos_largos(self):
        todos = parsear_respuesta(json.dumps({'recommendations': [rec(why_it_fits='a' * 5000, title='t' * 900, original_title='')]}), 3)
        self.assertLessEqual(len(todos[0]['titulo']), 200)
        self.assertLess(len(todos[0]['justificacion']), 1200)


if __name__ == '__main__':
    unittest.main()
