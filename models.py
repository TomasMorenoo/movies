from flask_sqlalchemy import SQLAlchemy
from werkzeug.security import generate_password_hash, check_password_hash
from datetime import datetime

db = SQLAlchemy()

class User(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(50), unique=True, nullable=False)
    password_hash = db.Column(db.String(256), nullable=False)
    email = db.Column(db.String(254), unique=True, nullable=True)
    email_verified = db.Column(db.Boolean, default=False, nullable=False)
    is_root = db.Column(db.Boolean, default=False, nullable=False)

    movies = db.relationship('Movie', backref='owner', lazy=True)

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)

class Movie(db.Model):
    id = db.Column(db.Integer, primary_key=True)

    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)

    tmdb_id = db.Column(db.Integer, nullable=False)
    title = db.Column(db.String(200), nullable=False)
    poster_path = db.Column(db.String(200))

    is_watchlist = db.Column(db.Boolean, default=False)
    abandoned = db.Column(db.Boolean, default=False)

    rating = db.Column(db.Integer, nullable=True)
    platform = db.Column(db.String(50), nullable=True)
    opinion = db.Column(db.Text, nullable=True)
    date_watched = db.Column(db.String(20), nullable=True)

    director = db.Column(db.String(100), nullable=True)
    genres = db.Column(db.String(200), nullable=True)
    cast = db.Column(db.String(300), nullable=True)

    imdb_score = db.Column(db.String(10), nullable=True)
    runtime = db.Column(db.Integer, nullable=True)
    keywords = db.Column(db.Text, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=True)

    def __repr__(self):
        return f'<Movie {self.title}>'

class OracleBlacklist(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    tmdb_id = db.Column(db.Integer, nullable=False)
    title = db.Column(db.String(200), nullable=False)

class OracleShown(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    tmdb_id = db.Column(db.Integer, nullable=False)
    title = db.Column(db.String(200), nullable=False)


USER_COLUMNS = {
    'email': 'VARCHAR(254)',
    'email_verified': 'BOOLEAN NOT NULL DEFAULT FALSE',
    'is_root': 'BOOLEAN NOT NULL DEFAULT FALSE',
}


def ensure_schema():
    inspector = db.inspect(db.engine)
    if 'user' not in inspector.get_table_names():
        return
    existing = {c['name'] for c in inspector.get_columns('user')}
    with db.engine.begin() as conn:
        for name, ddl in USER_COLUMNS.items():
            if name not in existing:
                conn.execute(db.text(f'ALTER TABLE "user" ADD COLUMN {name} {ddl}'))
        conn.execute(db.text('CREATE UNIQUE INDEX IF NOT EXISTS ix_user_email ON "user" (email)'))
