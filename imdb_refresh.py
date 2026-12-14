import gzip
import io
import os
from collections import defaultdict
from datetime import datetime, timedelta

import requests
from sqlalchemy import or_, and_

from models import db, Movie
from tmdb_helper import get_movie_details

DATASET_URL = 'https://datasets.imdbws.com/title.ratings.tsv.gz'


def _sin_nota():
    return or_(Movie.imdb_score.is_(None), Movie.imdb_score == '', Movie.imdb_score == 'N/A')


def candidatos(dias, ahora=None):
    ahora = ahora or datetime.utcnow()
    vencidas = or_(Movie.imdb_updated_at.is_(None), Movie.imdb_updated_at <= ahora - timedelta(days=dias))
    sin_nota_reintento = and_(_sin_nota(), Movie.imdb_updated_at < ahora - timedelta(days=1))
    grupos = defaultdict(list)
    for m in Movie.query.filter(or_(vencidas, sin_nota_reintento)).all():
        grupos[m.tmdb_id].append(m)
    return grupos


def dataset_path():
    return os.getenv('IMDB_DATASET_PATH') or os.path.join('instance', 'imdb', 'title.ratings.tsv.gz')


def descargar_dataset():
    path = dataset_path()
    os.makedirs(os.path.dirname(path) or '.', exist_ok=True)
    tmp = path + '.tmp'
    try:
        with requests.get(DATASET_URL, timeout=120, stream=True) as resp:
            resp.raise_for_status()
            with open(tmp, 'wb') as f:
                for chunk in resp.iter_content(chunk_size=1 << 20):
                    f.write(chunk)
        with gzip.open(tmp, 'rb') as check:
            check.readline()
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
    return path


def leer_ratings(fuente, ids):
    ratings = {}
    origen = io.BytesIO(fuente) if isinstance(fuente, bytes) else fuente
    with gzip.open(origen, 'rt', encoding='utf-8') as f:
        next(f, None)
        for linea in f:
            tconst, _, resto = linea.partition('\t')
            if tconst in ids:
                rating, _, votos = resto.strip().partition('\t')
                ratings[tconst] = (rating, int(votos or 0))
                if len(ratings) == len(ids):
                    break
    return ratings


def notas(imdb_ids):
    ids = {i for i in imdb_ids if i}
    path = dataset_path()
    if not ids or not os.path.exists(path):
        return {}
    try:
        return {k: v[0] for k, v in leer_ratings(path, ids).items()}
    except (OSError, EOFError):
        return {}


def nota(imdb_id):
    return notas([imdb_id]).get(imdb_id)


def run(dias=0, descargar=None):
    ahora = datetime.utcnow()
    grupos = candidatos(dias, ahora)
    resumen = {'peliculas': len(grupos), 'actualizadas': 0, 'cambios': 0,
               'sin_nota': 0, 'sin_imdb_id': 0}
    if not grupos:
        return resumen
    fuente = (descargar or descargar_dataset)()
    resumen['dataset_mb'] = round((len(fuente) if isinstance(fuente, bytes) else os.path.getsize(fuente)) / 1e6, 1)

    imdb_ids = {}
    for tmdb_id, movies in grupos.items():
        imdb_id = next((m.imdb_id for m in movies if m.imdb_id), None)
        if not imdb_id:
            imdb_id = (get_movie_details(tmdb_id) or {}).get('imdb_id')
        imdb_ids[tmdb_id] = imdb_id

    ratings = leer_ratings(fuente, {i for i in imdb_ids.values() if i})

    for tmdb_id, movies in grupos.items():
        imdb_id = imdb_ids[tmdb_id]
        nota = ratings.get(imdb_id, (None, 0))[0] if imdb_id else None
        if not imdb_id:
            resumen['sin_imdb_id'] += 1
        elif nota:
            resumen['actualizadas'] += 1
        else:
            resumen['sin_nota'] += 1
        for m in movies:
            m.imdb_updated_at = ahora
            if imdb_id:
                m.imdb_id = imdb_id
            if nota:
                if m.imdb_score != nota:
                    resumen['cambios'] += 1
                m.imdb_score = nota
    db.session.commit()
    return resumen


def enviar_reporte(resumen=None, error=None, segundos=None):
    import mailer
    to = os.getenv('IMDB_REPORT_EMAIL')
    if not to:
        return False
    fecha = datetime.now().strftime('%d/%m/%Y %H:%M')
    if error:
        asunto = 'Mobatai Vault: falló la actualización de IMDb'
        cuerpo = (f"La actualización de puntajes de IMDb del {fecha} falló.\n\n"
                  f"Error: {error}\n\n"
                  "Las notas quedaron como estaban y el dataset anterior se conservó. "
                  "Se vuelve a intentar mañana a las 3 AM, o se puede correr a mano con:\n"
                  "docker exec mobatai_vault flask --app app refresh-imdb")
    else:
        asunto = 'Mobatai Vault: puntajes de IMDb actualizados'
        cuerpo = (f"La actualización de puntajes de IMDb del {fecha} terminó bien.\n\n"
                  f"Dataset descargado: {resumen.get('dataset_mb', 0)} MB\n"
                  f"Películas revisadas: {resumen['peliculas']}\n"
                  f"Con nota: {resumen['actualizadas']}\n"
                  f"Notas que cambiaron: {resumen['cambios']}\n"
                  f"Todavía sin nota en IMDb: {resumen['sin_nota']}\n"
                  f"Sin id de IMDb en TMDB: {resumen['sin_imdb_id']}\n"
                  f"Duración: {segundos} s")
    return mailer.send(to, asunto, cuerpo)
