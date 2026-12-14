import unittest
from types import SimpleNamespace

import oracle_helper


def peli(**kw):
    base = dict(title='Peli', director=None, genres=None, keywords=None, cast=None, opinion=None,
                is_watchlist=False, abandoned=False, rating=None, from_oracle=False)
    base.update(kw)
    return SimpleNamespace(**base)


class HistorialTests(unittest.TestCase):
    def setUp(self):
        self.movies = [
            peli(title='Seven', rating=95, director='David Fincher', opinion='Final brutal', cast='Brad Pitt, Morgan Freeman'),
            peli(title='Zodiac', rating=80, director='David Fincher', from_oracle=True),
            peli(title='Meh Movie', rating=60),
            peli(title='Volver', rating=None),
            peli(title='Pendiente', is_watchlist=True),
            peli(title='Dejada', abandoned=True, from_oracle=True),
        ]
        self.h = oracle_helper.build_historial(self.movies, [SimpleNamespace(title='Odiada')], [SimpleNamespace(title='Reciente')])

    def test_secciones_por_estado_y_orden(self):
        for seccion in ('VISTAS Y PUNTUADAS', 'VISTAS SIN PUNTAJE', 'EN SU LISTA', 'ABANDONADAS',
                        'RESULTADOS DE RECOMENDACIONES ANTERIORES DEL ORACULO', 'LISTA DE EXCLUSION'):
            self.assertIn(seccion, self.h)
        self.assertLess(self.h.index('- Seven'), self.h.index('- Zodiac'))

    def test_resena_y_marca_del_oraculo(self):
        self.assertIn('reseña: "Final brutal"', self.h)
        self.assertIn('Zodiac [Dir. David Fincher] — Puntaje: 80/100 (Me gustó) — RECOMENDADA POR EL ORACULO', self.h)
        self.assertIn('Recomendadas por el Oraculo que agrego: 2 (evaluadas con puntaje: 1', self.h)
        self.assertIn('- Dejada — ABANDONADA (evidencia negativa)', self.h)

    def test_lista_de_exclusion_completa(self):
        exclusion = self.h.splitlines()[-1]
        for t in ('Seven', 'Zodiac', 'Volver', 'Pendiente', 'Dejada', 'Odiada', 'Reciente'):
            self.assertIn(t, exclusion)

    def test_prompt_sin_regla_anti_directores(self):
        prompt = oracle_helper.build_json_prompt(self.h, '', '', 12)
        self.assertNotIn('Nolan', prompt)
        self.assertIn('"potential"', prompt)
        self.assertIn('BONUS:', prompt)


class AfinidadTests(unittest.TestCase):
    movies = [peli(title=f'P{i}', rating=90, director='Denis Villeneuve', cast='Jake Gyllenhaal, Amy Adams') for i in range(2)] + \
             [peli(title='Mala', rating=40, director='Uwe Boll', cast='X'), peli(title='Mala2', rating=30, director='Uwe Boll', cast='X')]

    def details(self, director, actores):
        return {'credits': {'crew': [{'job': 'Director', 'name': director}], 'cast': [{'name': a} for a in actores]}}

    def test_favoritos_solo_de_peliculas_que_gustaron(self):
        directores, actores = oracle_helper.directores_y_actores_favoritos(self.movies)
        self.assertEqual(directores, {'denis villeneuve'})
        self.assertEqual(actores, {'jake gyllenhaal', 'amy adams'})

    def test_suma_uno_por_director_y_uno_por_actor_desde_7(self):
        d, a = oracle_helper.directores_y_actores_favoritos(self.movies)
        self.assertEqual(oracle_helper.puntaje_afinidad(7, self.details('Denis Villeneuve', ['Jake Gyllenhaal']), d, a),
                         (9, ['director', 'actor']))
        self.assertEqual(oracle_helper.puntaje_afinidad(8, self.details('Otro', ['Amy Adams']), d, a), (9, ['actor']))
        self.assertEqual(oracle_helper.puntaje_afinidad(6, self.details('Denis Villeneuve', ['Amy Adams']), d, a), (6, []))
        self.assertEqual(oracle_helper.puntaje_afinidad(None, None, d, a), (None, []))


class DirectorTests(unittest.TestCase):
    def test_usa_el_director_de_tmdb(self):
        details = {'credits': {'crew': [{'job': 'Director', 'name': 'Nicolas Winding Refn'}]}}
        self.assertEqual(oracle_helper.corregir_director('Dir. Ryan Gosling. Neo-noir tenso.', details),
                         'Dir. Nicolas Winding Refn. Neo-noir tenso.')
        self.assertEqual(oracle_helper.corregir_director('Dir. X. Algo.', None), 'Dir. X. Algo.')


class ResumenTests(unittest.TestCase):
    def test_corta_en_oracion_o_palabra(self):
        corto = 'Un viaje espacial para salvar a la humanidad.'
        self.assertEqual(oracle_helper.resumen_corto(corto), corto)
        largo = 'Primera oración que cuenta de qué trata la película con bastante detalle. ' + 'x ' * 200
        self.assertEqual(oracle_helper.resumen_corto(largo), 'Primera oración que cuenta de qué trata la película con bastante detalle.')
        sin_punto = 'palabra ' * 60
        r = oracle_helper.resumen_corto(sin_punto)
        self.assertTrue(r.endswith('palabra…') and len(r) <= 231)
        self.assertEqual(oracle_helper.resumen_corto(None), '')
