import json
import sqlite3
from contextlib import contextmanager
from fractions import Fraction
from pathlib import Path

from .input import Rejected


FACTS = ('radiation', 'thermal', 'fragments', 'removals', 'connection',
         'rounds', 'maintenance', 'balance')
ENTITIES = ('cavities', 'layers', 'anchors', 'plates')


def encode(value):
    def fraction(x):
        if isinstance(x, Fraction):
            return str(x)
        raise TypeError(type(x))
    return json.dumps(value, default=fraction, sort_keys=True, ensure_ascii=False,
                      separators=(',', ':'), allow_nan=False)


class InvalidRecord(ValueError):
    def __init__(self, entity, version, field):
        self.entity, self.version, self.field = entity, version, field


def record(text, entity, version, field):
    try:
        return json.loads(text)
    except (ValueError, TypeError) as exc:
        raise InvalidRecord(entity, version, field) from exc


class Store:
    def __init__(self, path, readonly=False):
        target = Path(path).resolve().as_uri() + '?mode=ro' if readonly else path
        self.db = sqlite3.connect(target, uri=readonly, isolation_level=None, timeout=5)
        try:
            self.db.execute('PRAGMA foreign_keys=ON')
            self.db.execute('PRAGMA busy_timeout=5000')
            if not readonly:
                self.db.execute('PRAGMA journal_mode=WAL')
            version = self.db.execute('PRAGMA user_version').fetchone()[0]
            if version == 0 and not readonly:
                self.create()
            elif version != 1:
                raise Rejected('UNKNOWN_SCHEMA_VERSION', version)
        except BaseException:
            self.db.close()
            raise

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.db.close()

    @contextmanager
    def transaction(self, readonly=False):
        self.db.execute('BEGIN' if readonly else 'BEGIN IMMEDIATE')
        try:
            yield
            self.db.commit()
        except BaseException:
            self.db.rollback()
            raise

    def create(self):
        self.db.executescript('''
            BEGIN IMMEDIATE;
            CREATE TABLE IF NOT EXISTS scenes (
                id TEXT PRIMARY KEY, seed TEXT NOT NULL, version INTEGER NOT NULL,
                tick INTEGER NOT NULL, locks TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS events (
                scene TEXT REFERENCES scenes(id), version INTEGER, key TEXT NOT NULL,
                tick INTEGER NOT NULL, physical_tick INTEGER, command TEXT NOT NULL,
                request TEXT NOT NULL, receipt TEXT NOT NULL,
                PRIMARY KEY(scene, version), UNIQUE(scene,key), UNIQUE(scene,physical_tick));
        ''' + ''.join(f'''
            CREATE TABLE IF NOT EXISTS {table} (
                scene TEXT REFERENCES scenes(id), name TEXT, generation INTEGER,
                current INTEGER NOT NULL CHECK(current IN (0,1)), body TEXT NOT NULL,
                PRIMARY KEY(scene,name,generation));
            CREATE UNIQUE INDEX IF NOT EXISTS {table}_current
                ON {table}(scene,name) WHERE current=1;
        ''' for table in ENTITIES) + ''.join(f'''
            CREATE TABLE IF NOT EXISTS {table} (
                scene TEXT, version INTEGER, sequence INTEGER, body TEXT NOT NULL,
                PRIMARY KEY(scene,version,sequence),
                FOREIGN KEY(scene,version) REFERENCES events(scene,version));
        ''' for table in FACTS) + 'PRAGMA user_version=1; COMMIT;')

    def scene(self, scene):
        row = self.db.execute('SELECT seed,version,tick,locks FROM scenes WHERE id=?',
                              (scene,)).fetchone()
        if row is None:
            raise Rejected('UNKNOWN_SCENE', scene)
        seed, version, tick, locks = row
        return dict(seed=record(seed, 'scenes', 0, 'seed'), version=version, tick=tick,
                    locks=record(locks, 'scenes', version, 'locks'))

    def current(self, table, scene):
        return {name: json.loads(body) for name, body in self.db.execute(
            f'SELECT name,body FROM {table} WHERE scene=? AND current=1 ORDER BY name', (scene,))}

    def save(self, table, scene, name, body):
        generation = body.get('generation', 1)
        self.db.execute(f'UPDATE {table} SET current=0 WHERE scene=? AND name=? AND generation<>?',
                        (scene, name, generation))
        self.db.execute(f'''INSERT INTO {table} VALUES(?,?,?,1,?)
            ON CONFLICT(scene,name,generation) DO UPDATE SET body=excluded.body,current=1''',
                        (scene, name, generation, encode(body)))

    def history(self, table, scene):
        return [dict(version=v, sequence=s, data=record(body, table, v, f'[{s}].body')) for v, s, body in
                self.db.execute(f'SELECT version,sequence,body FROM {table} WHERE scene=? '
                                'ORDER BY version,sequence', (scene,))]

    def events(self, scene):
        return [dict(version=v, key=k, tick=t, physical_tick=p, command=c,
                     request=record(r, 'events', v, 'request'), receipt=record(o, 'events', v, 'receipt'))
                for v, k, t, p, c, r, o in self.db.execute(
                    'SELECT version,key,tick,physical_tick,command,request,receipt FROM events '
                    'WHERE scene=? ORDER BY version', (scene,))]

    def snapshot(self, scene):
        data = self.scene(scene)
        return dict(scene=scene, **data, state='HOLD' if data['locks'] else 'READY',
                    entities={table: [dict(name=n, generation=g, current=bool(c), data=record(b, table, data['version'], f'{n}[{g}].body'))
                                      for n, g, c, b in self.db.execute(
                        f'SELECT name,generation,current,body FROM {table} WHERE scene=? '
                        'ORDER BY name,generation', (scene,))] for table in ENTITIES},
                    events=self.events(scene), history={t: self.history(t, scene) for t in FACTS})
