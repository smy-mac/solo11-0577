import json
import re
from fractions import Fraction as F


class Rejected(Exception):
    def __init__(self, code, *blockers):
        self.code, self.blockers = code, blockers


def fail(field):
    raise Rejected('INVALID_INPUT', field)


def decode(text):
    def pairs(items):
        result = {}
        for k, v in items:
            if k in result:
                fail(k)
            result[k] = v
        return result

    try:
        return json.loads(text, object_pairs_hook=pairs, parse_float=fail, parse_constant=fail)
    except ValueError:
        fail('JSON')


def fields(obj, names):
    if not isinstance(obj, dict) or obj.keys() != set(names.split()):
        fail(names)


def ident(x, name):
    if not isinstance(x, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,48}', x):
        fail(name)
    return x


def numeric(x, name, low, high, choices=None):
    if type(x) is int and abs(x) <= 1000000:
        value = F(x)
    elif isinstance(x, str) and re.fullmatch(r'-?[0-9]+/[0-9]+', x):
        try:
            p, q = (int(v) for v in x.split('/'))
        except ValueError:
            fail(name)
        if abs(p) > 1000000 or not 0 < q <= 1000000:
            fail(name)
        value = F(p, q)
    else:
        fail(name)
    if not low <= value <= high or (choices is not None and value not in choices):
        fail(name)
    return str(value)


MODES = {'joint': 'front back anchors', 'lining': 'front back',
         'anchor': 'anchors', 'radiation': ''}
CAPACITY = (F(1, 4), 8)


def seed_input(obj):
    fields(obj, 'scene mode rule_version seed')
    ident(obj['scene'], 'scene')
    if type(obj['rule_version']) is not int or obj['rule_version'] != 1:
        raise Rejected('UNKNOWN_RULE_VERSION', 'rule_version')
    mode = obj['mode']
    if not isinstance(mode, str) or mode not in MODES:
        raise Rejected('UNKNOWN_MODE', 'mode')
    data = obj['seed']
    fields(data, MODES[mode])
    normalized = {}
    for name in data:
        if name == 'anchors':
            fields(data[name], 'A B')
            normalized[name] = {k: numeric(v, k, *CAPACITY) for k, v in data[name].items()}
        else:
            fields(data[name], 'u l')
            normalized[name] = {k: numeric(data[name][k], k, 0, high)
                                for k, high in [('u', 32), ('l', 8)]}
    return dict(obj, seed=normalized)


PARAMS = {'tick': 'e f vent', 'radiation tick': 'e f h u',
          'lining tick': 'q r vent', 'anchor tick': 'theta_front theta_back chip',
          'lining replace': '', 'anchor replace': 'slot capacity', 'reset': ''}
RANGES = {'e': (0, 8), 'f': (0, 1, (0, F(1, 2), 1)), 'h': (1, 2, (1, 2)),
          'u': (0, 64), 'q': (0, 4), 'r': (0, 1000000), 'theta_front': (0, 32),
          'theta_back': (0, 32), 'capacity': CAPACITY}


def request(command, obj):
    fields(obj, 'scene key expected_version expected_tick ' + PARAMS[command])
    out = dict(obj)
    for k, v in obj.items():
        if k in ('scene', 'key'):
            ident(v, k)
        elif k in RANGES:
            out[k] = numeric(v, k, *RANGES[k])
        elif k in ('vent', 'chip'):
            if type(v) is not bool:
                fail(k)
        elif k == 'slot':
            if v not in ('A', 'B'):
                fail(k)
        elif type(v) is not int or v < 0:
            fail(k)
    return out


def stored_seed(obj):
    """Validate a canonical seed read from the event store."""
    fields(obj, 'scene mode rule_version seed')
    data = obj['seed']
    if not isinstance(data, dict):
        fail('seed')
    restored = {name: {k: restore(v) for k, v in values.items()}
                if isinstance(values, dict) else values for name, values in data.items()}
    if seed_input(dict(obj, seed=restored)) != obj:
        fail('canonical_seed')
    return obj


def restore(value):
    if isinstance(value, str) and re.fullmatch(r'-?[0-9]+', value):
        return int(value)
    return value


def stored_request(command, obj):
    fields(obj, 'scene key expected_version expected_tick ' + PARAMS[command])
    restored = {k: restore(v) if k in RANGES else v for k, v in obj.items()}
    if request(command, restored) != obj:
        fail('canonical_request')
    return obj
