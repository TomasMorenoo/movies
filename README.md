# Mobatai Vault

Biblioteca personal de películas con recomendaciones generadas por IA ("Oráculo").
El usuario registra lo que vio, lo califica y opina; el Oráculo analiza ese historial
y devuelve un perfil de gustos y recomendaciones personalizadas.

## Origen

Empezó como un proyecto personal para llevar la estadística de cuántas películas
veo al año y cómo las puntúo. Con el tiempo sumó búsqueda en TMDB, estadísticas
y el Oráculo de recomendaciones con IA.

**Producción:** https://movies.mobatai.com  
**Health check:** https://movies.mobatai.com/health  
**Repositorio:** https://github.com/TomasMorenoo/movies

## Funcionalidades

- Registro / login con sesiones seguras.
- Alta de películas con búsqueda en TMDB (póster, director, géneros, reparto, keywords) y puntaje IMDb desde el dataset oficial de IMDb.
- Estados: vista, watchlist, abandonada, para re-ver.
- Top 10, estadísticas y exportación.
- Oráculo IA: análisis del perfil cinéfilo + recomendaciones + bonus, con exclusión de vistas/descartadas.
- PWA instalable.

## Próximamente: amistades y Oráculo grupal

- Agregar amigos y crear grupos.
- El Oráculo cruza los historiales de todos los integrantes y recomienda películas
  que les gusten a todos.

Caso típico: ver una película en pareja sin saber qué elegir porque a una persona
le gustan las románticas y a la otra las policiales. El Oráculo busca el punto
en común entre ambos perfiles.

## Arquitectura

```
Navegador (PWA, Jinja + JS)
        │ HTTPS
        ▼
Flask + Gunicorn (Docker) ──► Groq API (llama-3.3-70b-versatile)
        │                 └─► TMDB · IMDb dataset (diario)
        ▼
PostgreSQL 15 (Docker)
```

| Archivo | Responsabilidad |
|---|---|
| `app.py` | Rutas, auth, CRUD, endpoint del Oráculo |
| `oracle_helper.py` | Construcción de prompts y post-procesado de la respuesta IA |
| `tmdb_helper.py` | Integración TMDB (póster, director, reparto, géneros, keywords) |
| `imdb_refresh.py` | Descarga diaria del dataset de IMDb y actualización de puntajes |
| `security.py` | CSRF, rate limiting, validación de entrada, headers |
| `models.py` | Modelos SQLAlchemy |

## Stack

Python 3.10 · Flask · SQLAlchemy · PostgreSQL · Groq (Llama 3.3 70B) · TMDB · Docker · Gunicorn

## Ejecución local

```bash
python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env
python -c "import secrets; print(secrets.token_hex(32))"
python app.py
```

Completar `.env` con `SECRET_KEY` (el valor generado) y las API keys.

## Docker

```bash
docker compose up -d --build
```

Expone la app en el puerto `5001`.

## Tests

```bash
python -m unittest discover tests
```

## Puntajes de IMDb

- Al cargar una película (y en el Oráculo) la nota se busca en la copia local del dataset oficial de IMDb.
- Todos los días a las 3 AM se descarga el dataset oficial de IMDb (`title.ratings.tsv.gz`), reemplaza al anterior
  y actualiza el puntaje de todas las películas:

```bash
flask --app app refresh-imdb
```

Cron en el VPS:

```
0 3 * * * docker exec mobatai_vault flask --app app refresh-imdb >> $HOME/logs/mobatai_imdb.log 2>&1
```

Al terminar manda un mail a `IMDB_REPORT_EMAIL` con el resumen, o con el error si falló la descarga.

Datos: IMDb Non-Commercial Datasets (uso personal y no comercial).

## Seguridad

Ver [SECURITY.md](SECURITY.md).
