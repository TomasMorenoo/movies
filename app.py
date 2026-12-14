from flask import Flask, render_template, request, redirect, url_for, session, send_from_directory, Response, jsonify, abort, g
import click
from models import db, Movie, User, OracleBlacklist, OracleShown, OracleRecommendation, ensure_schema
from tmdb_helper import search_movie, get_movie_details, get_movie_keywords
import oracle_helper
import mailer
import backup
import imdb_refresh
import escala
from functools import wraps
import re
import os
import csv
from io import StringIO
from dotenv import load_dotenv
import json
import logging
import time
import requests
from sqlalchemy import text
from datetime import datetime, timedelta
from concurrent.futures import ThreadPoolExecutor

load_dotenv()

GROQ_MODEL = os.getenv('GROQ_MODEL', 'openai/gpt-oss-120b')
STARTED_AT = time.time()

app = Flask(__name__)
app.logger.setLevel(logging.INFO)
app.secret_key = os.environ['SECRET_KEY']
if len(app.secret_key) < 32 or app.secret_key == 'fallback_dev_key_cambiar_en_prod':
    raise RuntimeError('SECRET_KEY debe tener al menos 32 caracteres aleatorios')
from security import configure_security
configure_security(app)
app.jinja_env.globals.update(franja=escala.franja, ESCALA=escala.FRANJAS)


@app.before_request
def _marcar_inicio():
    g.t0 = time.perf_counter()


@app.after_request
def _log_acceso(response):
    if not request.path.startswith('/static/') and hasattr(g, 't0'):
        app.logger.info(json.dumps({
            'event': 'http', 'method': request.method,
            'path': request.url_rule.rule if request.url_rule else request.path,
            'status': response.status_code,
            'ms': round((time.perf_counter() - g.t0) * 1000, 1),
        }))
    return response

app.config['SQLALCHEMY_DATABASE_URI'] = os.getenv('DATABASE_URL')
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False

db.init_app(app)

with app.app_context():
    try:
        db.create_all()
        ensure_schema()
    except Exception as e:
        app.logger.error(json.dumps({'event': 'schema_error', 'error': type(e).__name__}))

# --- RUTAS PWA ---
@app.route('/manifest.json')
def manifest():
    return send_from_directory('static', 'manifest.json')

@app.route('/sw.js')
def sw():
    return send_from_directory('static', 'sw.js')

@app.route('/health')
def health():
    started = time.perf_counter()
    try:
        db.session.execute(text('SELECT 1'))
        db_ok = True
    except Exception as e:
        app.logger.error(json.dumps({'event': 'health_db_error', 'error': type(e).__name__}))
        db_ok = False
    body = {'status': 'ok' if db_ok else 'degraded', 'db': 'ok' if db_ok else 'error',
            'uptime_s': round(time.time() - STARTED_AT),
            'db_ms': round((time.perf_counter() - started) * 1000)}
    return jsonify(body), 200 if db_ok else 503

# --- AUTENTICACIÓN Y REGISTRO ---
USERNAME_RE = re.compile(r'^[A-Za-z0-9_.]{3,30}$')
EMAIL_RE = re.compile(r'^[^@\s]+@[^@\s]+\.[^@\s]+$')


def app_url():
    return (os.getenv('APP_URL') or request.host_url).rstrip('/')


def find_user(identifier):
    identifier = identifier.strip().lower()
    if '@' in identifier:
        return User.query.filter(User.email == identifier).first()
    return User.query.filter(db.func.lower(User.username) == identifier).first()


def start_session(user):
    session.clear()
    session['user_id'] = user.id
    session['username'] = user.username
    session['needs_email'] = not user.email
    session['email_pending'] = bool(user.email) and not user.email_verified
    session['is_root'] = bool(user.is_root)
    session.permanent = True


def send_verify_mail(user):
    link = f"{app_url()}{url_for('verify_email', token=mailer.make_verify_token(app.secret_key, user))}"
    return mailer.send(
        user.email, 'Confirmá tu mail en Mobatai Vault',
        f"Hola {user.username}!\n\nGracias por sumarte a Mobatai Vault.\n"
        f"Confirmá tu mail entrando a este link (vence en 7 días):\n{link}\n\n"
        "Si no fuiste vos, ignorá este mensaje.")


def send_reset_mail(user):
    link = f"{app_url()}{url_for('reset_password', token=mailer.make_reset_token(app.secret_key, user))}"
    return mailer.send(
        user.email, 'Restablecer tu contraseña de Mobatai Vault',
        f"Hola {user.username}!\n\nPediste restablecer tu contraseña.\n"
        f"Entrá a este link para elegir una nueva (vence en 1 hora y sirve una sola vez):\n{link}\n\n"
        "Si no lo pediste, ignorá este mensaje: tu contraseña no cambia.")


def validar_registro(username, email, password, password_confirm):
    if not USERNAME_RE.match(username):
        return 'El usuario debe tener entre 3 y 30 caracteres: letras, números, punto o guion bajo.'
    if not EMAIL_RE.match(email) or len(email) > 254:
        return 'Ingresá un mail válido.'
    if len(password or '') < 12:
        return 'La contraseña debe tener al menos 12 caracteres.'
    if password != password_confirm:
        return 'Las contraseñas no coinciden.'
    if User.query.filter(db.func.lower(User.username) == username.lower()).first():
        return 'Ese nombre de usuario ya está en uso. Elegí otro.'
    if User.query.filter(User.email == email).first():
        return 'Ya existe una cuenta con ese mail. Iniciá sesión o restablecé tu contraseña.'
    return None


@app.route('/', methods=['GET', 'POST'])
def login():
    if session.get('user_id'):
        return redirect(url_for('index'))

    error = None
    if request.method == 'POST':
        user = find_user(request.form.get('username', ''))
        if user and user.check_password(request.form.get('password')):
            start_session(user)
            return redirect(url_for('index'))
        error = "Usuario/mail o contraseña incorrectos"

    return render_template('login.html', error=error, mode='login')

@app.route('/register', methods=['GET', 'POST'])
def register():
    if session.get('user_id'):
        return redirect(url_for('index'))

    error = None
    form = {}
    if request.method == 'POST':
        form = {'username': request.form.get('username', '').strip(),
                'email': request.form.get('email', '').strip().lower()}
        error = validar_registro(form['username'], form['email'],
                                 request.form.get('password'), request.form.get('password_confirm'))
        if not error:
            nuevo_usuario = User(username=form['username'], email=form['email'], email_verified=False)
            nuevo_usuario.set_password(request.form.get('password'))
            db.session.add(nuevo_usuario)
            db.session.commit()
            send_verify_mail(nuevo_usuario)
            start_session(nuevo_usuario)
            return redirect(url_for('index'))

    return render_template('login.html', error=error, mode='register', form=form)

@app.route('/verify/<token>')
def verify_email(token):
    data = mailer.read_verify_token(app.secret_key, token)
    user = db.session.get(User, data['uid']) if data else None
    if not user or user.email != data.get('email'):
        return render_template('login.html', mode='message', error='El link de confirmación no es válido o venció.')
    user.email_verified = True
    db.session.commit()
    if session.get('user_id') == user.id:
        session['email_pending'] = False
    return render_template('login.html', mode='message', info='¡Listo! Tu mail quedó confirmado.')

@app.route('/verify/resend', methods=['POST'])
def resend_verify():
    user = db.session.get(User, session.get('user_id')) if session.get('user_id') else None
    if not user:
        return redirect(url_for('login'))
    if user.email and not user.email_verified:
        send_verify_mail(user)
    return redirect(request.referrer or url_for('index'))

@app.route('/forgot', methods=['GET', 'POST'])
def forgot_password():
    if request.method == 'POST':
        email = request.form.get('email', '').strip().lower()
        user = User.query.filter(User.email == email).first() if EMAIL_RE.match(email) else None
        if user:
            send_reset_mail(user)
        app.logger.info(json.dumps({'event': 'password_reset_requested', 'found': bool(user)}))
        return render_template('login.html', mode='message',
                               info='Si ese mail está registrado, te mandamos un link para restablecer la contraseña. Revisá también spam.')
    return render_template('login.html', mode='forgot')

@app.route('/reset/<token>', methods=['GET', 'POST'])
def reset_password(token):
    data = mailer.read_reset_token(app.secret_key, token)
    user = db.session.get(User, data['uid']) if data else None
    if not user or user.password_hash[-16:] != data.get('ph'):
        return render_template('login.html', mode='message', error='El link para restablecer la contraseña no es válido, ya se usó o venció.')
    error = None
    if request.method == 'POST':
        password = request.form.get('password') or ''
        if len(password) < 12:
            error = 'La contraseña debe tener al menos 12 caracteres.'
        elif password != request.form.get('password_confirm'):
            error = 'Las contraseñas no coinciden.'
        else:
            user.set_password(password)
            user.email_verified = True
            db.session.commit()
            session.clear()
            return render_template('login.html', mode='message', info='Tu contraseña se actualizó. Ya podés iniciar sesión.')
    return render_template('login.html', mode='reset', error=error)

@app.route('/cuenta/email', methods=['GET', 'POST'])
def add_email():
    user = db.session.get(User, session.get('user_id')) if session.get('user_id') else None
    if not user:
        return redirect(url_for('login'))
    if user.email:
        session['needs_email'] = False
        return redirect(url_for('index'))
    error = None
    if request.method == 'POST':
        email = request.form.get('email', '').strip().lower()
        if not EMAIL_RE.match(email) or len(email) > 254:
            error = 'Ingresá un mail válido.'
        elif User.query.filter(User.email == email).first():
            error = 'Ese mail ya está asociado a otra cuenta.'
        else:
            user.email = email
            user.email_verified = False
            db.session.commit()
            send_verify_mail(user)
            start_session(user)
            return redirect(url_for('index'))
    return render_template('login.html', mode='add_email', error=error)

@app.before_request
def require_email():
    uid = session.get('user_id')
    if uid and 'needs_email' not in session:
        user = db.session.get(User, uid)
        if user:
            session['needs_email'] = not user.email
            session['email_pending'] = bool(user.email) and not user.email_verified
            session['is_root'] = bool(user.is_root)
    if session.get('needs_email') and request.endpoint not in (
            'add_email', 'logout', 'static', 'manifest', 'sw', 'health'):
        return redirect(url_for('add_email'))

@app.route('/logout', methods=['POST'])
def logout():
    session.clear()
    return redirect(url_for('login'))

# --- ADMIN (ROOT) ---
def root_required(view):
    @wraps(view)
    def wrapper(*args, **kwargs):
        user = db.session.get(User, session.get('user_id')) if session.get('user_id') else None
        if not user:
            return redirect(url_for('login'))
        if not user.is_root:
            abort(404)
        return view(user, *args, **kwargs)
    return wrapper


@app.cli.command('set-root')
@click.argument('username')
@click.option('--off', is_flag=True)
def set_root_command(username, off):
    user = User.query.filter(db.func.lower(User.username) == username.lower()).first()
    if not user:
        raise click.ClickException(f'No existe el usuario {username}')
    user.is_root = not off
    db.session.commit()
    click.echo(f"{user.username}: root={'no' if off else 'si'}")


@app.cli.command('refresh-imdb')
@click.option('--dias', default=0, show_default=True, help='Solo películas actualizadas hace más de N días (0 = todas).')
def refresh_imdb_command(dias):
    inicio = time.perf_counter()
    try:
        resumen = imdb_refresh.run(dias=dias)
    except Exception as e:
        db.session.rollback()
        detalle = 'No se pudo descargar el dataset de IMDb' if isinstance(e, requests.RequestException) else type(e).__name__
        app.logger.error(json.dumps({'event': 'imdb_refresh_error', 'error': type(e).__name__}))
        imdb_refresh.enviar_reporte(error=f'{detalle} ({type(e).__name__})')
        raise click.ClickException(detalle)
    segundos = round(time.perf_counter() - inicio, 1)
    app.logger.info(json.dumps({'event': 'imdb_refresh', 'segundos': segundos, **resumen}))
    imdb_refresh.enviar_reporte(resumen=resumen, segundos=segundos)
    click.echo(json.dumps(resumen, ensure_ascii=False))


@app.route('/admin')
@root_required
def admin(user):
    counts = {m.__table__.name: m.query.count() for m in backup.MODELS}
    activas = db.and_(Movie.is_watchlist.is_(False), Movie.abandoned.is_(False))
    vistas = db.func.count(Movie.id).filter(db.and_(activas, Movie.rating.isnot(None)))
    volver = db.func.count(Movie.id).filter(db.and_(activas, Movie.rating.is_(None)))
    usuarios = (db.session.query(User, db.func.count(Movie.id), vistas, volver,
                                 db.func.count(Movie.id).filter(Movie.is_watchlist.is_(True)),
                                 db.func.count(Movie.id).filter(Movie.abandoned.is_(True)))
                .outerjoin(Movie, Movie.user_id == User.id).group_by(User.id).order_by(User.id).all())
    return render_template('admin.html', counts=counts, usuarios=usuarios,
                           error=request.args.get('error'), info=request.args.get('info'))


@app.route('/admin/backup')
@root_required
def admin_backup(user):
    data = json.dumps(backup.export_data(), ensure_ascii=False, indent=1)
    app.logger.info(json.dumps({'event': 'admin_backup_download', 'user_id': user.id, 'bytes': len(data)}))
    filename = f"mobatai_vault_{datetime.utcnow().strftime('%Y%m%d-%H%M%S')}.json"
    return Response(data, mimetype='application/json',
                    headers={'Content-Disposition': f'attachment; filename={filename}'})


@app.route('/admin/restore', methods=['POST'])
@root_required
def admin_restore(user):
    archivo = request.files.get('backup')
    if request.form.get('confirm') != 'RESTAURAR':
        return redirect(url_for('admin', error='Escribí RESTAURAR para confirmar.'))
    if not user.check_password(request.form.get('password')):
        return redirect(url_for('admin', error='Contraseña incorrecta.'))
    if not archivo or not archivo.filename:
        return redirect(url_for('admin', error='Elegí un archivo de backup (.json).'))
    try:
        parsed = backup.parse(archivo.read())
    except backup.BackupInvalido as e:
        app.logger.warning(json.dumps({'event': 'admin_restore_invalid', 'user_id': user.id, 'reason': str(e)}))
        return redirect(url_for('admin', error=f'El archivo no es un backup válido de Mobatai Vault ({e}).'))
    username = user.username
    snapshot = backup.save_snapshot(os.getenv('BACKUP_DIR', os.path.join(app.instance_path, 'backups')))
    try:
        counts = backup.restore(parsed, username)
    except Exception as e:
        db.session.rollback()
        app.logger.error(json.dumps({'event': 'admin_restore_error', 'user_id': user.id, 'error': type(e).__name__}))
        return redirect(url_for('admin', error=f'No se pudo restaurar ({e if isinstance(e, backup.BackupInvalido) else type(e).__name__}). La base quedó como estaba.'))
    app.logger.warning(json.dumps({'event': 'admin_restore', 'user_id': user.id, 'counts': counts,
                                   'snapshot': os.path.basename(snapshot)}))
    session.clear()
    return render_template('login.html', mode='message',
                           info=f"Base restaurada: {counts['user']} usuarios y {counts['movie']} películas. Volvé a iniciar sesión.")

# --- BACKUP ---
@app.route('/dashboard/export')
def export_csv():
    if not session.get('user_id'):
        return redirect(url_for('login'))

    peliculas = Movie.query.filter_by(user_id=session['user_id']).all()

    def generate():
        data = StringIO()
        writer = csv.writer(data)
        writer.writerow(['ID', 'Titulo', 'Estado', 'Fecha Vista', 'Plataforma', 'Puntaje Vault', 'Puntaje IMDb', 'Opinion', 'Director', 'Generos'])
        yield data.getvalue()
        data.seek(0)
        data.truncate(0)

        for p in peliculas:
            estado = 'Watchlist' if p.is_watchlist else ('Abandonada' if p.abandoned else 'Colección')
            row = [
                p.tmdb_id, p.title, estado, p.date_watched or 'N/A',
                p.platform or 'N/A', p.rating or 'N/A', p.imdb_score or 'N/A',
                p.opinion or '', p.director, p.genres
            ]
            writer.writerow(["'" + v if isinstance(v, str) and v.lstrip().startswith(('=', '+', '-', '@')) else v for v in row])
            yield data.getvalue()
            data.seek(0)
            data.truncate(0)

    filename = f"mobatai_vault_{session['user_id']}_backup.csv"
    return Response(generate(), mimetype='text/csv', headers={"Content-Disposition": f"attachment; filename={filename}"})

# --- RUTAS PRINCIPALES ---
@app.route('/dashboard/index')
def index():
    if not session.get('user_id'):
        return redirect(url_for('login'))

    todas_las_pelis = Movie.query.filter_by(user_id=session['user_id']).all()

    vistas = [p for p in todas_las_pelis if not p.is_watchlist]
    pendientes = [p for p in todas_las_pelis if p.is_watchlist]

    vistas.sort(key=lambda x: (x.date_watched or '0000-00-00', x.created_at or datetime.min, x.id), reverse=True)
    pendientes.sort(key=lambda x: (x.created_at or datetime.min, x.id), reverse=True)

    ratings = [p.rating for p in vistas if p.rating is not None and not p.abandoned]
    promedio = round(sum(ratings) / len(ratings)) if ratings else 0

    plataformas = {}
    for p in vistas:
        if p.platform:
            plataformas[p.platform] = plataformas.get(p.platform, 0) + 1
    plataforma_fav = max(plataformas, key=plataformas.get) if plataformas else "N/A"

    efectivas = [p for p in vistas if p.rating is not None and not p.abandoned]
    stats = {'total': len(efectivas), 'promedio': promedio, 'plataforma': plataforma_fav}

    return render_template('index.html', peliculas=vistas, pendientes=pendientes, stats=stats)

@app.route('/dashboard/top10')
def top10():
    if not session.get('user_id'):
        return redirect(url_for('login'))
    peliculas = Movie.query.filter_by(user_id=session['user_id'])\
        .filter(Movie.rating.isnot(None), Movie.is_watchlist == False, Movie.abandoned == False)\
        .order_by(Movie.rating.desc()).limit(10).all()
    return render_template('top10.html', peliculas=peliculas, username=session.get('username'))

@app.route('/dashboard/stats')
def stats():
    if not session.get('user_id'):
        return redirect(url_for('login'))

    todas = Movie.query.filter_by(user_id=session['user_id']).all()
    vistas = [p for p in todas if not p.is_watchlist and not p.abandoned]
    abandonadas = [p for p in todas if p.abandoned]
    pendientes = [p for p in todas if p.is_watchlist]
    volver_a_ver = [p for p in vistas if p.rating is None]
    calificadas = [p for p in vistas if p.rating is not None]

    promedio = round(sum(p.rating for p in calificadas) / len(calificadas)) if calificadas else 0

    rangos = escala.contar(p.rating for p in calificadas)

    from collections import defaultdict
    por_mes = defaultdict(int)
    for p in calificadas:
        if p.date_watched and len(p.date_watched) >= 7:
            mes_key = p.date_watched[:7]
            por_mes[mes_key] += 1
    meses_sorted = sorted(por_mes.items())

    plataformas = defaultdict(int)
    for p in calificadas:
        if p.platform:
            plataformas[p.platform] += 1
    top_plataformas = sorted(plataformas.items(), key=lambda x: x[1], reverse=True)[:6]

    combos_count = defaultdict(int)
    for p in calificadas:
        if not p.genres:
            continue
        gs = [g.strip() for g in p.genres.split(',') if g.strip()]
        combo = " / ".join(sorted(gs[:2])) if len(gs) >= 2 else gs[0]
        combos_count[combo] += 1
    top_generos = sorted(combos_count.items(), key=lambda x: x[1], reverse=True)[:6]

    directores_count = defaultdict(int)
    for p in calificadas:
        if p.director and p.director != 'Desconocido':
            directores_count[p.director] += 1
    top_directores = sorted(directores_count.items(), key=lambda x: x[1], reverse=True)[:5]

    mejor = max(calificadas, key=lambda x: x.rating) if calificadas else None
    peor = min(calificadas, key=lambda x: x.rating) if calificadas else None

    con_fecha = [p for p in calificadas if p.date_watched]
    con_fecha_sorted = sorted(con_fecha, key=lambda x: x.date_watched)
    primera = con_fecha_sorted[0] if con_fecha_sorted else None
    ultima = con_fecha_sorted[-1] if con_fecha_sorted else None

    total_minutos = sum(p.runtime for p in calificadas if p.runtime)
    con_runtime = [p for p in calificadas if p.runtime]
    promedio_runtime = round(total_minutos / len(con_runtime)) if con_runtime else 0

    top_perfil, kw_evita = oracle_helper.build_taste_profile(calificadas)

    del_oraculo = [p for p in todas if p.from_oracle]
    evaluadas = sorted([p for p in del_oraculo if p.rating is not None and not p.abandoned and not p.is_watchlist],
                       key=lambda p: -p.rating)
    aciertos = sum(1 for p in evaluadas if p.rating >= escala.ME_GUSTO_DESDE)
    oraculo = {
        'mostradas': OracleRecommendation.query.filter_by(user_id=session['user_id']).count(),
        'agregadas': len(del_oraculo),
        'evaluadas': evaluadas,
        'pendientes': sum(1 for p in del_oraculo if not p.abandoned and (p.is_watchlist or p.rating is None)),
        'abandonadas': sum(1 for p in del_oraculo if p.abandoned),
        'aciertos': aciertos,
        'porcentaje': round(aciertos * 100 / len(evaluadas)) if evaluadas else None,
        'promedio': round(sum(p.rating for p in evaluadas) / len(evaluadas)) if evaluadas else None,
        'rangos': escala.contar(p.rating for p in evaluadas),
    }

    stats_data = {
        'total_vistas': len(calificadas),
        'total_minutos': total_minutos,
        'promedio_runtime': promedio_runtime,
        'total_calificadas': len(calificadas),
        'total_abandonadas': len(abandonadas),
        'total_pendientes': len(pendientes),
        'total_volver': len(volver_a_ver),
        'promedio': promedio,
        'rangos': rangos,
        'meses': meses_sorted,
        'top_plataformas': top_plataformas,
        'top_generos': top_generos,
        'top_directores': top_directores,
        'mejor': mejor,
        'peor': peor,
        'primera': primera,
        'ultima': ultima,
        'perfil_keywords': top_perfil,
        'perfil_evita': kw_evita,
        'oraculo': oraculo,
    }

    return render_template('stats.html', stats=stats_data)

@app.route('/dashboard/form', methods=['GET', 'POST'])
def form():
    if not session.get('user_id'):
        return redirect(url_for('login'))

    resultados = []
    if request.method == 'POST':
        query = request.form.get('query')
        resultados = search_movie(query)

    return render_template('form.html', resultados=resultados)

@app.route('/dashboard/save', methods=['POST'])
def save_movie():
    if not session.get('user_id'):
        return redirect(url_for('login'))

    tmdb_id = request.form.get('tmdb_id')
    title = request.form.get('title')
    poster_path = request.form.get('poster_path')

    is_watchlist = request.form.get('action') == 'watchlist'
    abandoned = request.form.get('abandoned') == 'on'

    rating_str = request.form.get('rating')
    rating = int(rating_str) if rating_str and rating_str.strip() != "" else None
    date_str = request.form.get('date_watched')
    date_watched = date_str if date_str and date_str.strip() != "" else None
    platform = request.form.get('platform')
    opinion = request.form.get('opinion')

    existe = Movie.query.filter_by(tmdb_id=tmdb_id, user_id=session['user_id']).first()

    if not existe:
        details = get_movie_details(tmdb_id)
        director = 'Desconocido'
        actores = ''
        generos = ''
        imdb_score = None
        runtime = None
        keywords_str = None

        if details:
            crew = details.get('credits', {}).get('crew', [])
            director = next((c['name'] for c in crew if c['job'] == 'Director'), 'Desconocido')

            cast = details.get('credits', {}).get('cast', [])
            actores = ", ".join([a['name'] for a in cast[:3]])

            generos_list = details.get('genres', [])
            generos = ", ".join([g['name'] for g in generos_list])

            imdb_id = details.get('imdb_id')
            if imdb_id:
                imdb_score = imdb_refresh.nota(imdb_id)
            runtime = details.get('runtime') or None

            kw_list = get_movie_keywords(tmdb_id)
            keywords_str = ", ".join(kw_list) if kw_list else None

        nueva_peli = Movie(
            user_id=session['user_id'],
            tmdb_id=tmdb_id, title=title, poster_path=poster_path,
            rating=rating, platform=platform, opinion=opinion, date_watched=date_watched,
            director=director, genres=generos, cast=actores, imdb_score=imdb_score,
            is_watchlist=is_watchlist, abandoned=abandoned, runtime=runtime,
            keywords=keywords_str, imdb_id=(details or {}).get('imdb_id'),
            imdb_updated_at=datetime.utcnow() if details else None
        )
        marcar_origen_oraculo(nueva_peli)
        db.session.add(nueva_peli)
        db.session.commit()

    return redirect(url_for('index'))

@app.route('/dashboard/delete/<int:id>', methods=['POST'])
def delete_movie(id):
    if not session.get('user_id'):
        return redirect(url_for('login'))

    pelicula = Movie.query.filter_by(id=id, user_id=session['user_id']).first_or_404()
    db.session.delete(pelicula)
    db.session.commit()
    return redirect(url_for('index'))

@app.route('/dashboard/edit/<int:id>', methods=['GET', 'POST'])
def edit_movie(id):
    if not session.get('user_id'):
        return redirect(url_for('login'))

    pelicula = Movie.query.filter_by(id=id, user_id=session['user_id']).first_or_404()

    if request.method == 'POST':
        date_str = request.form.get('date_watched')
        pelicula.date_watched = date_str if date_str and date_str.strip() != "" else None

        pelicula.platform = request.form.get('platform')

        rating_str = request.form.get('rating')
        pelicula.rating = int(rating_str) if rating_str and rating_str.strip() != "" else None

        pelicula.opinion = request.form.get('opinion')

        pelicula.abandoned = request.form.get('abandoned') == 'on'
        pelicula.is_watchlist = False

        pelicula.imdb_score = request.form.get('imdb_score')

        db.session.commit()
        return redirect(url_for('index'))

    return render_template('edit.html', peli=pelicula)

def mensaje_error_oracle(e, groq_status):
    if groq_status is None:
        if isinstance(e, requests.Timeout):
            return 'La IA tardó demasiado en responder. Probá de nuevo en un momento.'
        if isinstance(e, requests.ConnectionError):
            return 'No pudimos conectar con el servicio de IA. Probá de nuevo en unos minutos.'
    elif groq_status >= 400:
        return 'El servicio de IA no está disponible en este momento. Probá de nuevo en unos minutos.'
    elif isinstance(e, requests.RequestException):
        return 'No pudimos consultar el catálogo de películas (TMDB). Probá de nuevo en unos minutos.'
    return 'No se pudieron obtener recomendaciones. Intentá nuevamente.'


@app.route('/dashboard/oracle', methods=['GET', 'POST'])
def oracle():
    if not session.get('user_id'):
        return redirect(url_for('login'))

    if request.method == 'GET':
        return render_template('oracle.html')

    # --- LOGICA DEL POST ---
    mis_pelis = Movie.query.filter_by(user_id=session['user_id']).all()

    if len(mis_pelis) < 3:
        return jsonify({'error': "El Oráculo necesita más datos. Agregá al menos 3 películas a tu bóveda."})

    cantidad = ORACLE_PEDIDAS
    ya_mostradas = request.json.get('ya_mostradas', []) if request.is_json else []
    ya_mostradas_ids = {str(i) for i in request.json.get('ya_mostradas_ids', [])} if request.is_json else set()

    blacklist, shown = exclusiones_vigentes(session['user_id'])

    calificadas = [p for p in mis_pelis if p.rating is not None and not p.is_watchlist and not p.abandoned]
    top_perfil, kw_evita = oracle_helper.build_taste_profile(calificadas)

    historial_str = oracle_helper.build_historial(mis_pelis, blacklist, shown)
    perfil_str = oracle_helper._perfil_str(top_perfil, kw_evita)

    excluir_str = ""
    if ya_mostradas:
        excluir_str = f"\n\nPelículas que YA recomendé en ESTA misma consulta (NO repetir ninguna, ni siquiera el bonus): {', '.join(oracle_helper.limpiar(t) for t in ya_mostradas)}."

    prompt = oracle_helper.build_json_prompt(historial_str, perfil_str, excluir_str, cantidad)
    log = {'event': 'llm_call', 'provider': 'groq', 'model': GROQ_MODEL, 'user_id': session['user_id'],
           'requested': cantidad, 'prompt_chars': len(prompt), 'status': None}
    started = time.perf_counter()

    try:
        groq_key = os.getenv('GROQ_API_KEY')
        resp = requests.post(
            'https://api.groq.com/openai/v1/chat/completions',
            headers={'Authorization': f'Bearer {groq_key}', 'Content-Type': 'application/json'},
            json={
                'model': GROQ_MODEL,
                'messages': [{'role': 'user', 'content': prompt}],
                'temperature': 0.9,
                'top_p': 0.9,
                'reasoning_effort': 'low',
                'response_format': {'type': 'json_object'}
            },
            timeout=30
        )
        log['status'] = resp.status_code
        log['latency_ms'] = round((time.perf_counter() - started) * 1000)
        if resp.status_code == 429:
            app.logger.warning(json.dumps(log))
            return jsonify({'error': "El Oráculo está saturado (límite de la IA gratuita). Esperá unos segundos y volvé a intentar."})
        resp.raise_for_status()

        data = resp.json()
        usage = data.get('usage') or {}
        log.update({k: usage.get(k) for k in ('prompt_tokens', 'completion_tokens', 'total_tokens')})
        app.logger.info(json.dumps(log))

        try:
            contenido = data['choices'][0]['message']['content']
            todos = oracle_helper.parsear_respuesta(contenido, cantidad)
        except (KeyError, IndexError, TypeError, oracle_helper.RespuestaInvalida) as e:
            app.logger.warning(json.dumps({'event': 'llm_invalid_output', 'user_id': session['user_id'],
                                           'reason': str(e) or type(e).__name__}))
            return jsonify({'error': "El Oráculo respondió algo que no pudo interpretar. Probá de nuevo."})

        existing_tmdb_ids = {str(p.tmdb_id) for p in mis_pelis if p.tmdb_id}
        blacklist_ids = {str(b.tmdb_id) for b in blacklist if b.tmdb_id}
        shown_ids = {str(s.tmdb_id) for s in shown if s.tmdb_id}
        excluir_ids = existing_tmdb_ids | blacklist_ids | shown_ids | ya_mostradas_ids

        resultados_finales = []
        directores_fav, actores_fav = oracle_helper.directores_y_actores_favoritos(mis_pelis)
        afinidades = 0
        descartes = {'ya_en_boveda': 0, 'no_me_interesa': 0, 'oculta': 0, 'repetida': 0, 'sin_tmdb': 0}
        vistos_ids = set()

        def motivo_descarte(tmdb_id):
            tmdb_id = str(tmdb_id)
            if tmdb_id in existing_tmdb_ids:
                return 'ya_en_boveda'
            if tmdb_id in blacklist_ids:
                return 'no_me_interesa'
            if tmdb_id in shown_ids or tmdb_id in ya_mostradas_ids:
                return 'oculta'
            if tmdb_id in vistos_ids:
                return 'repetida'
            return None

        def enriquecer(rec):
            peli = oracle_helper.buscar_en_tmdb(rec['titulo'], rec['anio'])
            if not peli or str(peli['id']) in excluir_ids:
                return peli, None
            return peli, get_movie_details(peli['id'])

        t_tmdb = time.perf_counter()
        with ThreadPoolExecutor(max_workers=min(16, len(todos) or 1)) as pool:
            encontrados = list(pool.map(enriquecer, todos))
        tmdb_ms = round((time.perf_counter() - t_tmdb) * 1000)

        for rec, (peli, details) in zip(todos, encontrados):
            poster_fallback = '/static/mbvault-512.png'
            es_bonus = rec.get('bonus', False)

            if peli:
                orig_lang = peli.get('original_language', '')
                if orig_lang in ('en', 'es'):
                    display_title = peli.get('original_title') or peli.get('title')
                else:
                    display_title = peli.get('title')
                motivo = motivo_descarte(peli['id'])
                if motivo:
                    descartes[motivo] += 1
                else:
                    vistos_ids.add(str(peli['id']))
                    puntaje, motivos = oracle_helper.puntaje_afinidad(rec.get('potencial'), details, directores_fav, actores_fav)
                    afinidades += len(motivos)
                    resultados_finales.append({
                        '_puntaje': puntaje,
                        'titulo': display_title,
                        'original_title': rec['titulo'],
                        'poster': f"https://image.tmdb.org/t/p/w500{peli['poster_path']}" if peli.get('poster_path') else poster_fallback,
                        'sinopsis': oracle_helper.resumen_corto(peli.get('overview') or (details or {}).get('overview')) or 'Sin descripción disponible.',
                        'fecha': peli.get('release_date', '').split('-')[0] if peli.get('release_date') else rec['anio'],
                        'justificacion': oracle_helper.corregir_director(rec['justificacion'], details),
                        'tmdb_id': peli['id'],
                        'imdb_score': None,
                        '_imdb_id': (details or {}).get('imdb_id'),
                        'bonus': es_bonus
                    })
            else:
                descartes['sin_tmdb'] += 1
                resultados_finales.append({
                    'titulo': rec['titulo'],
                    'original_title': rec['titulo'],
                    'poster': poster_fallback,
                    'sinopsis': 'Detalles no encontrados en TMDB.',
                    'fecha': rec['anio'],
                    'justificacion': rec['justificacion'],
                    'tmdb_id': '',
                    'imdb_score': None,
                    'bonus': es_bonus
                })

        notas_imdb = imdb_refresh.notas(r.get('_imdb_id') for r in resultados_finales)
        for r in resultados_finales:
            r['imdb_score'] = notas_imdb.get(r.pop('_imdb_id', None))

        regulares = sorted((r for r in resultados_finales if not r['bonus']), key=lambda r: -(r.get('_puntaje') or 0))
        for r in resultados_finales:
            r.pop('_puntaje', None)
        bonus = [r for r in resultados_finales if r['bonus']]
        primero = regulares[:ORACLE_LOTE_1] + bonus[:1]
        segundo = regulares[ORACLE_LOTE_1:ORACLE_LOTE_1 + ORACLE_LOTE_2] + bonus[1:2]

        if not regulares:
            return jsonify({'error': "El Oráculo no encontró nada nuevo esta vez (probablemente repitió algo que ya viste o descartaste). Probá de nuevo."})

        registrar_recomendaciones(session['user_id'], primero)
        db.session.commit()

        app.logger.info(json.dumps({'event': 'oracle_result', 'user_id': session['user_id'],
                                    'returned': len(primero), 'next_batch': len(segundo),
                                    'discarded': descartes, 'affinity_boosts': afinidades, 'tmdb_ms': tmdb_ms,
                                    'total_ms': round((time.perf_counter() - started) * 1000)}))
        return jsonify({'success': True, 'peliculas': primero, 'siguientes': segundo})

    except Exception as e:
        if log['status'] is None:
            log['latency_ms'] = round((time.perf_counter() - started) * 1000)
        log['event'] = 'oracle_error'
        log['error'] = type(e).__name__
        app.logger.error(json.dumps(log))
        return jsonify({'error': mensaje_error_oracle(e, log['status'])}), 502

ORACLE_LOTE_1 = 3
ORACLE_LOTE_2 = 5
ORACLE_PEDIDAS = 12

DIAS_DESCARTADA = 60
DIAS_ORIGEN_ORACULO = 365


def registrar_recomendaciones(user_id, pelis):
    ahora = datetime.utcnow()
    existentes = {r.tmdb_id: r for r in OracleRecommendation.query.filter_by(user_id=user_id).all()}
    for p in pelis:
        try:
            tmdb_id = int(p.get('tmdb_id'))
        except (TypeError, ValueError):
            continue
        rec = existentes.get(tmdb_id)
        if rec:
            rec.recommended_at = ahora
            rec.bonus = bool(p.get('bonus'))
        else:
            existentes[tmdb_id] = OracleRecommendation(user_id=user_id, tmdb_id=tmdb_id, recommended_at=ahora,
                                                       title=str(p.get('titulo') or '')[:200], bonus=bool(p.get('bonus')))
            db.session.add(existentes[tmdb_id])


def marcar_origen_oraculo(peli):
    try:
        tmdb_id = int(peli.tmdb_id)
    except (TypeError, ValueError):
        return
    rec = OracleRecommendation.query.filter(
        OracleRecommendation.user_id == peli.user_id, OracleRecommendation.tmdb_id == tmdb_id,
        OracleRecommendation.recommended_at >= datetime.utcnow() - timedelta(days=DIAS_ORIGEN_ORACULO)).first()
    if rec:
        peli.from_oracle = True
        peli.oracle_recommended_at = rec.recommended_at
DIAS_OCULTA = 7


def exclusiones_vigentes(user_id):
    ahora = datetime.utcnow()
    blacklist = OracleBlacklist.query.filter(OracleBlacklist.user_id == user_id,
                                             OracleBlacklist.created_at >= ahora - timedelta(days=DIAS_DESCARTADA)).all()
    shown = OracleShown.query.filter(OracleShown.user_id == user_id,
                                     OracleShown.created_at >= ahora - timedelta(days=DIAS_OCULTA)).all()
    return blacklist, shown


@app.route('/dashboard/oracle/prompt')
def oracle_prompt():
    if not session.get('user_id'):
        return jsonify({'error': 'Sesión expirada'})
    mis_pelis = Movie.query.filter_by(user_id=session['user_id']).all()
    blacklist, shown = exclusiones_vigentes(session['user_id'])

    calificadas = [p for p in mis_pelis if p.rating is not None and not p.is_watchlist and not p.abandoned]
    top_perfil, kw_evita = oracle_helper.build_taste_profile(calificadas)

    historial_str = oracle_helper.build_historial(mis_pelis, blacklist, shown)
    perfil_str = oracle_helper._perfil_str(top_perfil, kw_evita)

    prompt = oracle_helper.build_manual_prompt(historial_str, perfil_str)
    return jsonify({'prompt': prompt})

@app.route('/dashboard/oracle/discard', methods=['POST'])
def oracle_discard():
    if not session.get('user_id'):
        return jsonify({'success': False, 'error': 'Sesión expirada'})
    data = request.json
    tmdb_id = data.get('tmdb_id')
    titulo = data.get('titulo')
    existe = OracleBlacklist.query.filter_by(user_id=session['user_id'], tmdb_id=tmdb_id).first()
    if existe:
        existe.created_at = datetime.utcnow()
    else:
        db.session.add(OracleBlacklist(user_id=session['user_id'], tmdb_id=tmdb_id, title=titulo))
    db.session.commit()
    return jsonify({'success': True})


@app.route('/dashboard/oracle/registrar', methods=['POST'])
def oracle_registrar():
    if not session.get('user_id'):
        return jsonify({'success': False, 'error': 'Sesión expirada'})
    pelis = (request.get_json(silent=True) or {}).get('peliculas')
    if not isinstance(pelis, list) or len(pelis) > 20 or not all(isinstance(p, dict) for p in pelis):
        abort(400)
    registrar_recomendaciones(session['user_id'], pelis)
    db.session.commit()
    return jsonify({'success': True})


@app.route('/dashboard/oracle/ocultar', methods=['POST'])
def oracle_ocultar():
    if not session.get('user_id'):
        return jsonify({'success': False, 'error': 'Sesión expirada'})
    data = request.get_json(silent=True) or {}
    ids, titulos = data.get('tmdb_ids', []), data.get('titulos', [])
    if not isinstance(ids, list) or not isinstance(titulos, list) or len(ids) != len(titulos) or len(ids) > 20:
        abort(400)
    existentes = {s.tmdb_id: s for s in OracleShown.query.filter_by(user_id=session['user_id']).all()}
    ahora = datetime.utcnow()
    for tmdb_id, titulo in zip(ids, titulos):
        try:
            tmdb_id = int(tmdb_id)
        except (TypeError, ValueError):
            continue
        if tmdb_id in existentes:
            existentes[tmdb_id].created_at = ahora
        else:
            existentes[tmdb_id] = OracleShown(user_id=session['user_id'], tmdb_id=tmdb_id, title=str(titulo)[:200])
            db.session.add(existentes[tmdb_id])
    db.session.commit()
    return jsonify({'success': True})

@app.route('/dashboard/oracle/add_watchlist', methods=['POST'])
def oracle_add_watchlist():
    if not session.get('user_id'):
        return jsonify({'success': False, 'error': 'Sesión expirada'})

    data = request.json
    tmdb_id = data.get('tmdb_id')
    titulo = data.get('titulo')
    poster = data.get('poster')

    existe = Movie.query.filter_by(user_id=session['user_id'], tmdb_id=tmdb_id).first()
    if existe:
        return jsonify({'success': False, 'error': 'Ya está en tu colección'})

    try:
        details = get_movie_details(tmdb_id)
        director = 'Desconocido'
        actores = ''
        generos = ''
        imdb_score = None

        if details:
            crew = details.get('credits', {}).get('crew', [])
            director = next((c['name'] for c in crew if c['job'] == 'Director'), 'Desconocido')

            cast = details.get('credits', {}).get('cast', [])
            actores = ", ".join([a['name'] for a in cast[:3]])

            generos_list = details.get('genres', [])
            generos = ", ".join([g['name'] for g in generos_list])

            imdb_id = details.get('imdb_id')
            if imdb_id:
                imdb_score = imdb_refresh.nota(imdb_id)

        kw_list = get_movie_keywords(tmdb_id)
        keywords_str = ", ".join(kw_list) if kw_list else None

        nueva_peli = Movie(
            user_id=session['user_id'],
            tmdb_id=tmdb_id,
            title=titulo,
            poster_path=poster.replace('https://image.tmdb.org/t/p/w500', '') if 'tmdb.org' in poster else None,
            director=director,
            cast=actores,
            genres=generos,
            imdb_score=imdb_score,
            keywords=keywords_str,
            imdb_id=(details or {}).get('imdb_id'),
            imdb_updated_at=datetime.utcnow() if details else None,
            is_watchlist=True,
            abandoned=False
        )
        marcar_origen_oraculo(nueva_peli)
        db.session.add(nueva_peli)
        db.session.commit()
        return jsonify({'success': True})
    except Exception as e:
        db.session.rollback()
        app.logger.error('Watchlist failure: %s', type(e).__name__)
        return jsonify({'success': False, 'error': 'No se pudo guardar la película.'}), 500

app.extensions['apply_security_limits']()

if __name__ == '__main__':
    app.run()
