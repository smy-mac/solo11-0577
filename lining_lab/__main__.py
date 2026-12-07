import argparse
import sqlite3
import sys
from pathlib import Path

from .audit import audit
from .demo import run
from .input import Rejected, decode, ident
from .service import Service, UNITS
from .store import InvalidRecord, Store, encode


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Rejected('INVALID_INPUT', message)


def parser():
    p = Parser(description='余厚留痕 · 离线热湿教学台')
    p.add_argument('--db', required=True, metavar='PATH')
    root = p.add_subparsers(dest='command', required=True)
    root.add_parser('init').add_argument('--seed')
    root.add_parser('demo')
    for name in ('show', 'audit'):
        root.add_parser(name).add_argument('--scene', required=True)
    for name in ('tick', 'reset'):
        root.add_parser(name).add_argument('--input', required=True)
    for bench in ('radiation', 'lining', 'anchor'):
        children = root.add_parser(bench).add_subparsers(dest='action', required=True)
        children.add_parser('tick').add_argument('--input', required=True)
        if bench != 'radiation':
            children.add_parser('replace').add_argument('--input', required=True)
    return p


def read(path):
    try:
        return decode(Path(path).read_text(encoding='utf-8'))
    except UnicodeError:
        raise Rejected('INVALID_INPUT', 'UTF-8') from None
    except OSError as exc:
        raise Rejected('INVALID_INPUT', 'input_file', type(exc).__name__) from None


def main(argv=None):
    scene = None
    db = None
    try:
        args = parser().parse_args(argv)
        db = args.db
        command = args.command
        if command in ('show', 'audit'):
            scene = ident(args.scene, 'scene')
        if command == 'audit':
            result = audit(db, scene)
            print(encode(result))
            return 2 if 'code' in result else 0
        with Store(db, readonly=command == 'show') as store:
            service = Service(store)
            if command == 'init':
                if args.seed:
                    obj = read(args.seed)
                    scene = obj.get('scene') if isinstance(obj, dict) else None
                    result = service.create(obj)
                else:
                    result = dict(status='OK', schema_version=1)
            elif command == 'demo':
                result = dict(scenes=run(service))
            elif command == 'show':
                with store.transaction(readonly=True):
                    result = dict(store.snapshot(scene), units=UNITS)
            else:
                obj = read(args.input)
                scene = obj.get('scene') if isinstance(obj, dict) else None
                action = getattr(args, 'action', None)
                result = service.submit(f'{command} {action}' if action else command, obj)
        print(encode(result))
        return 0
    except Rejected as exc:
        result = dict(code=exc.code, blockers=exc.blockers)
        status = 2
    except (sqlite3.Error, OSError, ArithmeticError, InvalidRecord) as exc:
        result = dict(code='STORAGE_ERROR', blockers=[type(exc).__name__])
        status = 3
    if isinstance(scene, str) and db is not None:
        result['scene'] = scene
        try:
            with Store(db, readonly=True) as store:
                current = store.scene(scene)
                result.update(version=current['version'], tick=current['tick'])
        except (Rejected, sqlite3.Error, OSError, InvalidRecord):
            pass
    print(encode(result))
    return status


if __name__ == '__main__':
    sys.exit(main())
