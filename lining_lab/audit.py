from pathlib import Path
from tempfile import TemporaryDirectory

from .input import Rejected, stored_request, stored_seed
from .service import Service
from .store import InvalidRecord, Store


def difference(expected, actual, path=''):
    if type(expected) is not type(actual):
        return path, expected, actual
    if isinstance(expected, dict):
        for key in sorted(expected.keys() | actual.keys()):
            where = f'{path}.{key}' if path else key
            if key not in expected or key not in actual:
                return where, expected.get(key), actual.get(key)
            if diff := difference(expected[key], actual[key], where):
                return diff
    elif isinstance(expected, list):
        for i, (a, b) in enumerate(zip(expected, actual)):
            if diff := difference(a, b, f'{path}[{i}]'):
                return diff
        if len(expected) != len(actual):
            return path + '.length', len(expected), len(actual)
    elif expected != actual:
        return path, expected, actual
    return None


def audit(path, scene):
    try:
        with Store(path, readonly=True) as source, source.transaction(readonly=True):
            original = source.snapshot(scene)
    except InvalidRecord as exc:
        return mismatch(scene, exc.version, exc.entity, (exc.field, 'valid JSON', None))
    with TemporaryDirectory() as tmp, Store(Path(tmp)/'replay.sqlite') as replay:
        service = Service(replay)
        try:
            seed = stored_seed(original['seed'])
            if seed['scene'] != scene:
                return mismatch(scene, 0, 'seed', ('scene', scene, seed['scene']))
            service.create_normalized(seed)
        except (Rejected, TypeError, ValueError) as exc:
            return mismatch(scene, 0, 'seed', ('seed', 'canonical', type(exc).__name__))
        positions = {name: 0 for name in original['history']}
        for index, event in enumerate(original['events']):
            version = index + 1
            try:
                command = event['command']
                request = stored_request(command, event['request'])
                if request['scene'] != scene:
                    return mismatch(scene, version, 'events', ('request.scene', scene, request['scene']))
                service.submit_normalized(command, request)
            except (Rejected, ArithmeticError, KeyError, TypeError, ValueError) as exc:
                return mismatch(scene, version, 'events', ('replay', 'accepted', type(exc).__name__))
            actual = replay.snapshot(scene)
            if diff := difference(actual['events'][-1], event):
                return mismatch(scene, version, 'events', diff)
            for name, history in original['history'].items():
                start = positions[name]
                end = start
                while end < len(history) and history[end]['version'] <= version:
                    end += 1
                if diff := difference(actual['history'][name][start:], history[start:end]):
                    return mismatch(scene, version, name, diff)
                positions[name] = end
        actual = replay.snapshot(scene)
        for name, rows in actual['entities'].items():
            if diff := difference(rows, original['entities'][name]):
                return mismatch(scene, actual['version'], name, diff)
        if diff := difference(actual, original):
            return mismatch(scene, actual['version'], 'snapshot', diff)
    return dict(scene=scene, version=original['version'], tick=original['tick'], status='OK')


def mismatch(scene, version, entity, diff):
    field, expected, actual = diff
    return dict(scene=scene, version=version, code='AUDIT_DIFFERENCE', blockers=[entity],
                entity=entity, field=field, expected=expected, actual=actual)
