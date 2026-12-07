import json
import subprocess
import sys
import sysconfig
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from fractions import Fraction
from pathlib import Path
from tempfile import TemporaryDirectory

from lining_lab import anchors, radiation, service, thermal
from lining_lab.audit import audit
from lining_lab.demo import InjectedFailure, abort, run
from lining_lab.examples import differences, fixtures
from lining_lab.input import Rejected, decode
from lining_lab.store import Store


ROOT = Path(__file__).resolve().parents[1]
PYTHON = sys.executable or str(Path(sysconfig.get_config_var("BINDIR"))/"python3")


def pair(front=0, liquid=0, back=0, back_liquid=0):
    return dict(front=dict(u=front, l=liquid), back=dict(u=back, l=back_liquid))


class Lab(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)/'lab.sqlite'
        self.store = Store(self.path)
        self.addCleanup(self.store.db.close)
        self.service = service.Service(self.store)

    def seed(self, mode, scene='test', **data):
        return self.service.create(dict(scene=scene, mode=mode, rule_version=1, seed=data))

    def args(self, scene='test', key=None, **data):
        state = self.store.scene(scene)
        return dict(scene=scene, key=key or f"k{state['version']}",
                    expected_version=state['version'], expected_tick=state['tick'], **data)

    def submit(self, command, **kwargs):
        return self.service.submit(command, self.args(**kwargs))

    def lining(self, q=0, r=0, vent=False):
        return self.submit('lining tick', q=q, r=r, vent=vent)

    def reject(self, code, fn, *args, **kwargs):
        with self.assertRaises(Rejected) as ctx:
            fn(*args, **kwargs)
        self.assertEqual(code, ctx.exception.code)
        return ctx.exception.blockers

    def test_import_sources(self):
        for module in (radiation, thermal, anchors, service):
            print(module.__file__, flush=True)
            self.assertEqual(Path(module.__file__).resolve().parent, ROOT/'lining_lab')

    def test_public_paths_idempotent_and_auditable(self):
        first = run(self.service)
        before = {scene: self.store.snapshot(scene) for scene in first}
        self.assertEqual(first, run(self.service))
        self.assertEqual(len(first), 13)
        for scene, snapshot in before.items():
            with self.subTest(scene=scene):
                self.assertEqual(snapshot, self.store.snapshot(scene))
                self.assertEqual(audit(self.path, scene)['status'], 'OK')
        closed = before['joint-closed']
        self.assertEqual(len(closed['history']['fragments']), 1)
        self.assertEqual(len(closed['history']['removals']), 1)
        self.assertEqual(closed['entities']['layers'][0]['data']['u'], '435/256')
        self.assertEqual(closed['entities']['anchors'][-1]['generation'], 1)
        self.assertEqual(before['joint-saturated']['history']['radiation'][0]['data']['overflow'], '4')
        self.assertEqual(before['joint-failed']['history']['rounds'][1]['data']['broken'], ['B'])

    def test_radiation_zero_opening_and_capacity_equality(self):
        self.seed('radiation')
        first = self.submit('radiation tick', e=8, f=0, h=1, u=64)['entries']['radiation'][0]
        self.assertEqual((first['q'], first['bypass'], first['r']), ('0', '8', '32'))
        equal = self.submit('radiation tick', e=4, f='1/2', h=1, u=0)['entries']['radiation'][0]
        self.assertEqual((equal['q'], equal['overflow'], equal['state']), ('2', '0', 'CLEAR'))

    def test_lining_boundary_cannot_cool_new_absorption(self):
        self.seed('lining', **pair())
        self.reject('BOUNDARY', self.lining, q=4, r='1/4')
        self.assertEqual(self.store.scene('test')['version'], 0)
        self.assertEqual(self.lining(q=4)['entries']['thermal'][0]['front']['u'], '15/4')

    def test_reverse_transfers_and_condensation_at_equality(self):
        self.seed('lining', **pair('56/15', 2, 8, 2))
        x = self.lining()['entries']['thermal'][0]
        self.assertEqual((x['conduction'], x['migration']), ('-4/15', '-7/30'))
        self.assertEqual(x['migration_transfer'], dict(source='back', destination='front', amount='7/30'))
        self.assertEqual(x['condensation'], ['7/30', '0'])
        self.assertEqual(x['front']['u'], '67/15')

    def test_equal_concentration_and_spall_threshold(self):
        self.seed('lining', **pair(12, 2, 12, 2))
        x = self.lining()['entries']['thermal'][0]
        self.assertEqual((x['conduction'], x['migration']), ('0', '0'))
        self.seed('lining', scene='threshold', **pair('128/15', 2))
        x = self.submit('lining tick', scene='threshold', q=0, r=0, vent=False)['entries']['thermal'][0]
        self.assertEqual((x['pressure'], x['chip'], x['front']['h']), ('3/4', True, '1'))

    def test_repeat_pressure_cooling_replacement_and_reset(self):
        self.seed('lining', **pair(23, 8))
        self.lining()
        second = self.lining()
        self.assertEqual(second['locks'], ['REPEAT_PRESSURE'])
        self.assertEqual(second['entries']['thermal'][0]['pressure'], '43015/12288')
        self.assertNotIn('fragments', second['entries'])
        self.reject('HOLD', self.lining, q=1)
        for _ in range(32):
            current = self.store.current('layers', 'test')
            front = current['front']
            if all(thermal.theta(x) <= 1 and x['v'] == '0' for x in current.values()):
                break
            # Choose a bounded rational cooling input within the exact boundary.
            heat = thermal.theta(front)
            r = Fraction(int(heat*1024), 1024)
            self.lining(r=f'{r.numerator}/{r.denominator}', vent=True)
        self.assertEqual(self.reject('PRECONDITION', self.submit, 'reset'), ('replace_front',))
        self.assertEqual(self.submit('lining replace')['state'], 'HOLD')
        self.assertEqual(self.submit('reset')['state'], 'READY')
        snapshot = self.store.snapshot('test')
        self.assertEqual(len(snapshot['history']['fragments']), 1)
        self.assertEqual(audit(self.path, 'test')['status'], 'OK')

    def test_anchor_capacity_equality_and_current_observation(self):
        self.seed('anchor', anchors=dict(A='1/4', B='1/4'))
        def observe(front, back=0, chip=False):
            return self.submit('anchor tick', theta_front=front, theta_back=back, chip=chip)
        self.assertEqual(observe('1/4')['entries']['rounds'][0]['broken'], [])
        self.assertEqual(observe(2, chip=True)['locks'], ['NO_ANCHOR'])
        self.reject('BOUNDARY', observe, 1, chip=True)
        self.reject('NOT_COLD', self.submit, 'anchor replace', slot='B', capacity=1)
        self.assertEqual(observe('1/2')['entries']['connection'][0]['anchors']['B']['state'], 'BROKEN')
        self.reject('PRECONDITION', self.submit, 'anchor replace', slot='A', capacity=1)
        self.submit('anchor replace', slot='B', capacity='1/4')
        self.assertEqual(self.reject('PRECONDITION', self.submit, 'reset'), ('reset_capacity', 'B'))
        self.assertEqual(self.store.current('anchors', 'test')['B']['state'], 'ACTIVE')
        observe('1/8')
        self.assertEqual(self.submit('reset')['state'], 'READY')
        self.assertEqual([(x['generation'], x['data']['state']) for x in
                          self.store.snapshot('test')['entities']['anchors'] if x['name']=='B'],
                         [(1, 'BROKEN'), (2, 'ACTIVE')])

    def test_joint_retains_simultaneous_locks(self):
        self.seed('joint', **pair(32, 8, 12), anchors=dict(A='1/4', B='1/4'))
        first = self.submit('tick', e=4, f=1, vent=False)
        self.assertEqual(first['locks'], ['NO_ANCHOR'])
        second = self.submit('tick', e=0, f=1, vent=False)
        self.assertEqual(second['locks'], ['NO_ANCHOR', 'REPEAT_PRESSURE'])

    def test_invalid_inputs(self):
        for text in ('{"a":1,"a":2}', 'NaN', 'Infinity', '1.0', '{'):
            with self.subTest(text=text):
                self.reject('INVALID_INPUT', decode, text)
        self.seed('radiation')
        args = self.args(e=4, f='1/2', h=2, u=0)
        for patch in (dict(e=True), dict(e='1/0'), dict(e='1/-2'), dict(e='1000001/1000000'),
                      dict(e='4'), dict(f='1/3'), dict(h=0), dict(u=65), dict(key='中'),
                      dict(extra=0), dict(expected_tick=False)):
            with self.subTest(patch=patch):
                self.reject('INVALID_INPUT', self.service.submit, 'radiation tick', dict(args, **patch))
        args.pop('e')
        self.reject('INVALID_INPUT', self.service.submit, 'radiation tick', args)
        self.reject('UNKNOWN_RULE_VERSION', self.service.create,
                    dict(scene='unknown', mode='radiation', rule_version=2, seed={}))
        self.reject('UNKNOWN_MODE', self.seed, 'unknown', scene='unknown')
        self.assertEqual(self.store.scene('test')['version'], 0)

    def test_key_fingerprint_stale_mode_and_seed_conflict(self):
        self.seed('joint', **pair(), anchors=dict(A=8, B=8))
        self.seed('joint', **pair('0/12'), anchors=dict(A='16/2', B=8))
        self.reject('SEED_CONFLICT', self.seed, 'joint', **pair(1), anchors=dict(A=8, B=8))
        self.reject('MODE_MISMATCH', self.submit, 'radiation tick', e=4, f=1, h=2, u=0)
        args = self.args(e=4, f='1/2', vent=False)
        first = self.service.submit('tick', args)
        equivalent = dict(reversed(list(dict(args, f='2/4', e='8/2').items())))
        self.assertEqual(first, self.service.submit('tick', equivalent))
        self.reject('KEY_CONFLICT', self.service.submit, 'tick', dict(args, expected_version=1))
        self.reject('STALE', self.service.submit, 'tick', dict(args, key='stale'))
        self.assertEqual(len(self.store.events('test')), 1)

    def test_write_limit_and_latest_key_replay(self):
        self.seed('radiation')
        for _ in range(256):
            req = self.args(e=0, f=0, h=2, u=0)
            last = self.service.submit('radiation tick', req)
        self.assertEqual(last['tick'], 256)
        self.reject('LIMIT', self.submit, 'radiation tick', e=0, f=0, h=2, u=0)
        self.assertEqual(self.service.submit('radiation tick', req), last)

    def test_rollback_reopen_and_reuse_key(self):
        self.seed('joint', **pair(), anchors=dict(A='3/4', B='3/2'))
        req = self.args(e=8, f='1/2', vent=False)
        with self.assertRaises(InjectedFailure):
            self.service.submit('tick', req, before_commit=abort)
        with Store(self.path) as reopened:
            self.assertEqual(reopened.scene('test')['tick'], 0)
            self.assertEqual(reopened.history('rounds', 'test'), [])
            self.assertTrue(all(x['state']=='ACTIVE' for x in reopened.current('anchors', 'test').values()))
            svc = service.Service(reopened)
            receipt = svc.submit('tick', req)
            self.assertEqual(receipt['locks'], ['NO_ANCHOR'])
            self.assertEqual(svc.submit('tick', req), receipt)
            self.assertEqual(len(reopened.history('rounds', 'test')), 2)

    def test_concurrent_different_keys_same_version(self):
        self.seed('radiation')
        barrier = threading.Barrier(2, timeout=5)
        def compete(key):
            with Store(self.path) as store:
                barrier.wait()
                try:
                    service.Service(store).submit('radiation tick', dict(scene='test', key=key,
                        expected_version=0, expected_tick=0, e=8, f=1, h=2, u=0))
                    return 'committed'
                except Rejected as exc:
                    return exc.code
        with ThreadPoolExecutor(2) as pool:
            self.assertCountEqual(pool.map(compete, ['left', 'right']), ['committed', 'STALE'])
        self.assertEqual(len(self.store.events('test')), 1)
        self.assertEqual(self.store.db.execute('PRAGMA journal_mode').fetchone()[0], 'wal')
        self.assertEqual(self.store.db.execute('PRAGMA foreign_keys').fetchone()[0], 1)

    def test_audit_localizes_modified_facts_and_projection(self):
        self.seed('radiation')
        self.submit('radiation tick', e=8, f=1, h=2, u=0)
        original = self.store.db.execute("SELECT body FROM radiation").fetchone()[0]
        self.store.db.execute("UPDATE radiation SET body=?", (json.dumps(dict(json.loads(original), q="3")),))
        result = audit(self.path, 'test')
        self.assertEqual((result['version'], result['entity'], result['field']), (1, 'radiation', '[0].data.q'))
        self.store.db.execute("UPDATE radiation SET body=?", (original,))
        cavity = self.store.current("cavities", "test")["cavity"]
        self.store.db.execute("UPDATE cavities SET body=?", (json.dumps(dict(cavity, state="CLEAR")),))
        self.assertEqual(audit(self.path, 'test')['entity'], 'cavities')
        self.store.db.execute("UPDATE cavities SET body=?", ('{',))
        self.assertEqual(audit(self.path, 'test')['field'], 'cavity[1].body')

    def test_public_cli_and_independent_recheck(self):
        def cli(*command, status=0):
            proc = subprocess.run([PYTHON, '-B', '-m', 'lining_lab', '--db', str(self.path),
                                   *command], cwd=ROOT, capture_output=True, text=True)
            self.assertEqual(proc.returncode, status, proc.stderr or proc.stdout)
            return json.loads(proc.stdout)
        self.assertEqual(cli('init')['schema_version'], 1)
        self.seed('radiation')
        boundary = self.path.parent/'boundary.json'
        boundary.write_text(json.dumps(self.args(e=8, f=1, h=1, u=0)), encoding='utf-8')
        self.assertEqual(cli('radiation', 'tick', '--input', str(boundary))['tick'], 1)
        self.assertEqual(cli('show', '--scene', 'test')['version'], 1)
        self.assertEqual(cli('audit', '--scene', 'test')['status'], 'OK')
        boundary.write_text('{', encoding='utf-8')
        self.assertEqual(cli('radiation', 'tick', '--input', str(boundary), status=2)['code'], 'INVALID_INPUT')
        subprocess.run([PYTHON, '-B', '-m', 'lining_lab.recheck'], cwd=ROOT,
                       capture_output=True, check=True)

    def test_fixture_writes_through_public_cli(self):
        path = self.path.parent/'input.json'
        cli = [PYTHON, '-B', '-m', 'lining_lab', '--db', str(self.path)]

        def invocation(command, status):
            proc = subprocess.run(cli + command, cwd=ROOT, capture_output=True, text=True)
            self.assertEqual(proc.returncode, status, proc.stdout + proc.stderr)
            return json.loads(proc.stdout)

        for case in fixtures():
            scene = case['seed']['scene']
            with self.subTest(scene=scene):
                path.write_text(json.dumps(case['seed']), encoding='utf-8')
                invocation(['init', '--seed', str(path)], 0)
                version = tick = 0
                for i, step in enumerate(case['steps']):
                    req = dict(step['args'], scene=scene, key=f'cli-{i}',
                               expected_version=version, expected_tick=tick)
                    path.write_text(json.dumps(req), encoding='utf-8')
                    outcome = invocation(step['command'].split() + ['--input', str(path)],
                                         2 if 'error' in step else 0)
                    if 'error' in step:
                        self.assertEqual(outcome['code'], step['error'])
                        self.assertEqual((outcome['version'], outcome['tick']), (version, tick))
                    else:
                        self.assertEqual(list(differences(step.get('checks', {}), outcome)), [])
                        version, tick = outcome['version'], outcome['tick']
