import os
from werkzeug.security import generate_password_hash
import psycopg2
import psycopg2.extras

if not os.environ.get("DATABASE_URL"):
    _env_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.env")
    if not os.path.exists(_env_path):
        _env_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "config.env")
    if os.path.exists(_env_path):
        with open(_env_path, encoding="utf-8") as _f:
            for _line in _f:
                _line = _line.strip()
                if _line and not _line.startswith("#") and "=" in _line:
                    _k, _v = _line.split("=", 1)
                    os.environ.setdefault(_k.strip(), _v.strip())

_DATABASE_URL = os.environ.get("DATABASE_URL", "").strip().replace("\n", "").replace("\r", "").replace(" ", "")
if _DATABASE_URL.startswith("postgres://"):
    _DATABASE_URL = _DATABASE_URL.replace("postgres://", "postgresql://", 1)


class _Row(dict):
    def __getitem__(self, key):
        if isinstance(key, int):
            return list(self.values())[key]
        return super().__getitem__(key)

    def __getattr__(self, key):
        try:
            return self[key]
        except KeyError:
            raise AttributeError(key)


class _Cursor:
    def __init__(self, cur):
        self._cur = cur

    def fetchone(self):
        r = self._cur.fetchone()
        return _Row(r) if r else None

    def fetchall(self):
        return [_Row(r) for r in (self._cur.fetchall() or [])]

    def __iter__(self):
        for r in self._cur:
            yield _Row(r)


class _Conn:
    def __init__(self):
        self._conn = psycopg2.connect(_DATABASE_URL)
        self._conn.autocommit = False

    def execute(self, sql, params=None):
        sql = sql.replace("?", "%s")
        cur = self._conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
        cur.execute(sql, params or ())
        return _Cursor(cur)

    def commit(self):
        self._conn.commit()

    def rollback(self):
        self._conn.rollback()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        if exc_type is None:
            self._conn.commit()
        else:
            self._conn.rollback()
        self._conn.close()
        return False


def get_conn():
    return _Conn()


def init_db():
    with get_conn() as conn:
        cur = conn.execute("""
            SELECT table_name FROM information_schema.tables WHERE table_schema='public'
        """)
        existing = {r["table_name"] for r in cur.fetchall()}

        if "admins" not in existing:
            conn.execute("""
                CREATE TABLE admins (
                    id SERIAL PRIMARY KEY,
                    name TEXT NOT NULL,
                    email TEXT UNIQUE NOT NULL,
                    password_hash TEXT NOT NULL,
                    role TEXT DEFAULT 'admin',
                    created_at TIMESTAMP DEFAULT NOW()
                )
            """)

        if "my_homes" not in existing:
            conn.execute("""
                CREATE TABLE my_homes (
                    id SERIAL PRIMARY KEY,
                    name TEXT NOT NULL,
                    address TEXT NOT NULL,
                    region TEXT DEFAULT '',
                    description TEXT DEFAULT '',
                    max_guests INTEGER DEFAULT 1,
                    price_per_night INTEGER DEFAULT 0,
                    contact TEXT DEFAULT '',
                    email TEXT DEFAULT '',
                    image_url TEXT DEFAULT '',
                    created_at TIMESTAMP DEFAULT NOW()
                )
            """)

        if "reservations" not in existing:
            conn.execute("""
                CREATE TABLE reservations (
                    id SERIAL PRIMARY KEY,
                    home_id INTEGER REFERENCES my_homes(id) ON DELETE CASCADE,
                    home_name TEXT,
                    home_address TEXT,
                    guest_name TEXT NOT NULL,
                    phone TEXT NOT NULL,
                    num_guests INTEGER DEFAULT 1,
                    checkin DATE,
                    checkout DATE,
                    notes TEXT DEFAULT '',
                    status TEXT DEFAULT 'pending',
                    created_at TIMESTAMP DEFAULT NOW()
                )
            """)


def migrate():
    with get_conn() as conn:
        admin_cols = [r["column_name"] for r in conn.execute(
            "SELECT column_name FROM information_schema.columns WHERE table_name='admins'"
        ).fetchall()]
        if "role" not in admin_cols:
            conn.execute("ALTER TABLE admins ADD COLUMN role TEXT DEFAULT 'admin'")

        home_cols = [r["column_name"] for r in conn.execute(
            "SELECT column_name FROM information_schema.columns WHERE table_name='my_homes'"
        ).fetchall()]
        if "email" not in home_cols:
            conn.execute("ALTER TABLE my_homes ADD COLUMN email TEXT DEFAULT ''")
            admin_email = os.environ.get("ADMIN_EMAIL", "eujinna@gmail.com")
            conn.execute("UPDATE my_homes SET email=%s WHERE email='' OR email IS NULL", (admin_email,))


def create_default_admin():
    email = os.environ.get("ADMIN_EMAIL", "eujinna@gmail.com")
    password = os.environ.get("ADMIN_PASSWORD", "admin1234")
    with get_conn() as conn:
        exists = conn.execute("SELECT 1 FROM admins WHERE email=%s", (email,)).fetchone()
        if not exists:
            conn.execute(
                "INSERT INTO admins (name, email, password_hash, role) VALUES (%s, %s, %s, %s)",
                ("관리자", email, generate_password_hash(password), "admin")
            )
        else:
            conn.execute(
                "UPDATE admins SET password_hash=%s, role='admin' WHERE email=%s",
                (generate_password_hash(password), email)
            )


def create_guest_account():
    with get_conn() as conn:
        exists = conn.execute("SELECT 1 FROM admins WHERE email=%s", ("test",)).fetchone()
        if not exists:
            conn.execute(
                "INSERT INTO admins (name, email, password_hash, role) VALUES (%s, %s, %s, %s)",
                ("test", "test", generate_password_hash("test"), "guest")
            )


if _DATABASE_URL:
    try:
        init_db()
        migrate()
        create_default_admin()
        create_guest_account()
    except Exception as _e:
        import logging as _logging
        _logging.getLogger(__name__).warning(f"DB 초기화 실패: {_e}")
