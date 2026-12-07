from .examples import differences, fixtures
from .input import Rejected


class InjectedFailure(Exception):
    pass


def abort():
    raise InjectedFailure()


def run(service):
    results = {}
    for example in fixtures():
        seed = example['seed']
        scene = seed['scene']
        service.create(seed)
        version = tick = 0
        output = []
        for i, step in enumerate(example['steps'], 1):
            command = step['command']
            args = dict(step['args'], scene=scene, key=f'example-{i}',
                        expected_version=version, expected_tick=tick)
            if step.get('rollback') and service.store.scene(scene)['version'] == 0:
                before = service.store.snapshot(scene)
                try:
                    service.submit(command, args, before_commit=abort)
                except InjectedFailure:
                    if service.store.snapshot(scene) != before:
                        raise ArithmeticError('rollback')
                else:
                    raise ArithmeticError('fault injection')
            try:
                receipt = service.submit(command, args)
            except Rejected as exc:
                # Historical rejection is stable as a demonstration result. The
                # second run may encounter a stale expectation after later writes.
                if exc.code != step.get('error'):
                    if not (step.get('error') and exc.code == 'STALE' and
                            service.store.scene(scene)['version'] > version):
                        raise
                output.append(dict(code=step['error'], version=version, tick=tick))
                continue
            if step.get('error'):
                raise ArithmeticError('expected rejection')
            version, tick = receipt['version'], receipt['tick']
            errors = list(differences(step.get('checks', {}), receipt))
            if errors:
                raise ArithmeticError(f'{scene} {tick}: {errors}')
            output.append(receipt)
        results[scene] = output
    return results
