import json
import os
from datetime import datetime

from models import db, User, Movie, OracleBlacklist, OracleShown, OracleRecommendation

FORMAT = 'mobatai-vault-backup'
VERSION = 1
MODELS = [User, Movie, OracleBlacklist, OracleShown, OracleRecommendation]


class BackupInvalido(ValueError):
    pass


def _row(obj, table):
    out = {}
    for col in table.columns:
        v = getattr(obj, col.key)
        out[col.name] = v.isoformat() if isinstance(v, datetime) else v
    return out


def export_data():
    tables = {}
    for model in MODELS:
        table = model.__table__
        tables[table.name] = [_row(o, table) for o in model.query.order_by(model.id).all()]
    return {'format': FORMAT, 'version': VERSION,
            'created_at': datetime.utcnow().isoformat(timespec='seconds') + 'Z',
            'tables': tables}


def _coerce(col, value):
    if value is None:
        return None
    py = col.type.python_type
    if py is datetime:
        return datetime.fromisoformat(str(value).rstrip('Z'))
    if py is bool:
        if not isinstance(value, bool):
            raise BackupInvalido(f'{col.table.name}.{col.name}')
        return value
    if py is int:
        if isinstance(value, bool) or not isinstance(value, int):
            raise BackupInvalido(f'{col.table.name}.{col.name}')
        return value
    if not isinstance(value, str):
        raise BackupInvalido(f'{col.table.name}.{col.name}')
    if getattr(col.type, 'length', None) and len(value) > col.type.length:
        raise BackupInvalido(f'{col.table.name}.{col.name}')
    return value


def parse(raw):
    try:
        payload = json.loads(raw)
    except (ValueError, UnicodeDecodeError) as e:
        raise BackupInvalido('json') from e
    if not isinstance(payload, dict) or payload.get('format') != FORMAT or payload.get('version') != VERSION:
        raise BackupInvalido('formato')
    tables = payload.get('tables')
    if not isinstance(tables, dict):
        raise BackupInvalido('tables')

    parsed = {}
    for model in MODELS:
        table = model.__table__
        rows = tables.get(table.name, [])
        if not isinstance(rows, list):
            raise BackupInvalido(table.name)
        cols = {c.name: c for c in table.columns}
        out = []
        for row in rows:
            if not isinstance(row, dict) or 'id' not in row or set(row) - set(cols):
                raise BackupInvalido(table.name)
            clean = {}
            for name, col in cols.items():
                if name in row:
                    clean[name] = _coerce(col, row[name])
                elif not col.nullable and col.default is None and col.server_default is None:
                    raise BackupInvalido(f'{table.name}.{name}')
                elif col.default is not None and not callable(col.default.arg):
                    clean[name] = col.default.arg
            out.append(clean)
        parsed[table.name] = out

    user_ids = {u['id'] for u in parsed['user']}
    for name in ('movie', 'oracle_blacklist', 'oracle_shown', 'oracle_recommendation'):
        if any(r['user_id'] not in user_ids for r in parsed[name]):
            raise BackupInvalido(f'{name}.user_id')
    if not parsed['user']:
        raise BackupInvalido('sin usuarios')
    return parsed


def restore(parsed, keep_root_username):
    if not any(u.get('is_root') for u in parsed['user']):
        match = [u for u in parsed['user'] if u['username'].lower() == keep_root_username.lower()]
        if not match:
            raise BackupInvalido('sin root')
        match[0]['is_root'] = True

    for model in reversed(MODELS):
        db.session.execute(model.__table__.delete())
    for model in MODELS:
        rows = parsed[model.__table__.name]
        if rows:
            db.session.execute(model.__table__.insert(), rows)
    if db.engine.dialect.name == 'postgresql':
        for model in MODELS:
            name = model.__table__.name
            db.session.execute(db.text(
                f"SELECT setval(pg_get_serial_sequence('\"{name}\"', 'id'), "
                f"COALESCE((SELECT MAX(id) FROM \"{name}\"), 0) + 1, false)"))
    db.session.commit()
    return {name: len(rows) for name, rows in parsed.items()}


def save_snapshot(directory):
    os.makedirs(directory, exist_ok=True)
    path = os.path.join(directory, f"pre-restore-{datetime.utcnow().strftime('%Y%m%d-%H%M%S')}.json")
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(export_data(), f, ensure_ascii=False)
    return path
