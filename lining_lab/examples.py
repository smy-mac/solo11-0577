import json
from pathlib import Path


FIXTURES = Path(__file__).resolve().parent.parent / 'fixtures' / 'acceptance.json'


def fixtures(path=FIXTURES):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def differences(expected, actual, path=''):
    if isinstance(expected, dict) and isinstance(actual, dict):
        for key, value in expected.items():
            where = f'{path}.{key}' if path else key
            if key in actual:
                yield from differences(value, actual[key], where)
            else:
                yield dict(field=where, expected=value, missing=True)
    elif isinstance(expected, list) and isinstance(actual, list) and len(expected) == len(actual):
        for i, (value, received) in enumerate(zip(expected, actual)):
            yield from differences(value, received, f'{path}[{i}]')
    elif type(expected) is not type(actual) or expected != actual:
        yield dict(field=path, expected=expected, actual=actual)
