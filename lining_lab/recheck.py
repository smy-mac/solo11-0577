"""Independent rational worksheet for the public examples."""
import argparse
import json
from pathlib import Path
from fractions import Fraction as R

from .examples import FIXTURES, differences, fixtures


def exact(value):
    if isinstance(value, R):
        return str(value)
    if isinstance(value, list):
        return [exact(v) for v in value]
    if isinstance(value, dict):
        return {k: exact(v) for k, v in value.items()}
    return value


class Worksheet:
    def __init__(self, seed):
        self.wall = {name: dict(u=R(seed[name]['u']), l=R(seed[name]['l']),
                                v=R(0), h=R(2), generation=1)
                     for name in ('front', 'back') if name in seed}
        self.bolts = {key: dict(capacity=R(value), generation=1, state='ACTIVE')
                      for key, value in seed.get('anchors', {}).items()}
        self.depth = 2
        self.temperatures = (R(0), R(0))
        self.hold = False

    def radiant(self, args):
        face = self.wall.get('front', args)
        source, opening, heat, depth = (R(x) for x in
                                         (args['e'], args['f'], face['u'], face['h']))
        incident = source*opening
        spill = max(R(0), incident-2*depth)
        return dict(incidence=incident, overflow=spill, bypass=source-incident,
                    q=incident-spill, r=heat/(2*depth), state='SATURATED' if spill else 'CLEAR')

    def layers(self, absorbed, rejected, vent):
        faces = list(self.wall.values())
        u0, u1 = (x['u'] for x in faces)
        h0, h1 = (x['h'] for x in faces)
        net = absorbed-rejected
        flow = ((u0+net)/(2*h0)-u1/(2*h1))/(h0+h1)
        vaporized = []
        for x, energy in zip(faces, (u0+net-flow, u1+flow)):
            grams = max(R(0), min(x['l'], energy/2, energy/(2*x['h'])-1))
            vaporized.append(grams)
            x.update(u=energy-2*grams, l=x['l']-grams, v=x['v']+grams)
        transfer = faces[0]['v']/(2*h0)-faces[1]['v']/(2*h1)
        gases = (faces[0]['v']-transfer, faces[1]['v']+transfer)
        emitted = min(R(1), gases[0]) if vent else R(0)
        condensed = []
        for x, gas in zip(faces, (gases[0]-emitted, gases[1])):
            water = gas if x['u'] <= 2*x['h'] else R(0)
            condensed.append(water)
            x.update(u=x['u']+2*water, l=x['l']+water, v=gas-water)
        pressure = faces[0]['v']*2/h0
        shard = None
        if pressure >= R(3, 4):
            if h0 == 2:
                shard = {k: faces[0][k]/2 for k in ('u', 'l', 'v')}
                shard['h'] = R(1)
                faces[0].update(shard)
            else:
                self.hold = True
        self.depth = faces[0]['h']
        self.temperatures = tuple(x['u']/(2*x['h']) for x in faces)
        return dict(q=absorbed, r=rejected, conduction=flow, evaporation=vaporized,
                    migration=transfer, condensation=condensed, exhaust=emitted,
                    pressure=pressure, front=faces[0].copy(), back=faces[1].copy(),
                    chip=shard is not None), shard

    def loading(self, chip):
        load = 2*abs(self.temperatures[0]-self.temperatures[1])
        detached = chip and self.bolts['A']['state'] == 'ACTIVE'
        if detached:
            self.bolts['A']['state'] = 'DETACHED'
        positions = [k for k, v in self.bolts.items() if v['state'] == 'ACTIVE']
        rounds = []
        while positions:
            equal = load/len(positions)
            failed = [k for k in positions if self.bolts[k]['capacity'] < equal]
            rounds.append(dict(loads={k: {'load': equal} for k in positions}, broken=failed))
            if not failed:
                break
            for k in failed:
                self.bolts[k]['state'] = 'BROKEN'
                positions.remove(k)
        if not positions:
            self.hold = True
        return dict(demand=load, detached=detached, anchors=self.bolts), rounds

    def maintenance(self, command, args, entries):
        if max(self.temperatures) > 1 or any(x['v'] for x in self.wall.values()):
            return 'NOT_COLD'
        detail = {}
        if command == 'lining replace':
            old = self.wall['front']
            if old['h'] == 2:
                return 'PRECONDITION'
            entries['removals'] = [old]
            self.wall['front'] = dict(u=R(0), l=R(0), v=R(0), h=R(2), generation=old['generation']+1)
            self.depth = 2
            self.temperatures = (R(0), self.temperatures[1])
        elif command == 'anchor replace':
            slot = args['slot']
            old = self.bolts[slot]
            if old['state'] == 'ACTIVE' or (slot == 'A' and self.depth != 2):
                return 'PRECONDITION'
            self.bolts[slot] = dict(capacity=R(args['capacity']), generation=old['generation']+1, state='ACTIVE')
        else:
            active = [k for k in self.bolts if self.bolts[k]['state'] == 'ACTIVE']
            if not self.hold or (self.bolts and not active):
                return 'PRECONDITION'
            if active:
                each = 2*abs(self.temperatures[0]-self.temperatures[1])/len(active)
                if any(each > self.bolts[k]['capacity'] for k in active):
                    return 'PRECONDITION'
                detail['loads'] = {k: {'load': each} for k in active}
            self.hold = False
        entries['maintenance'] = [dict(detail, layers={k: v['generation'] for k,v in self.wall.items()},
                                              anchors={k: v['generation'] for k,v in self.bolts.items()})]
        return None

    def calculate(self, command, args):
        entries = {}
        if command.endswith('tick'):
            if self.hold and any(R(args.get(key, 0)) for key in ('e', 'q')):
                return dict(code='HOLD')
            chip = False
            if command in ('tick', 'radiation tick'):
                boundary = self.radiant(args)
                entries['radiation'] = [boundary]
            else:
                boundary = args
            if self.wall:
                values, shard = self.layers(R(boundary['q']), R(boundary['r']), args['vent'])
                entries['thermal'] = [values]
                if shard:
                    entries['fragments'] = [shard]
                    chip = True
            if command == 'anchor tick':
                chip = args['chip']
                self.depth -= int(chip)
                self.temperatures = R(args['theta_front']), R(args['theta_back'])
            if self.bolts:
                connection, rounds = self.loading(chip)
                entries.update(connection=[connection], rounds=rounds)
        elif error := self.maintenance(command, args, entries):
            return dict(code=error)
        return exact(dict(entries=entries, state='HOLD' if self.hold else 'READY'))


def check(path):
    errors = []
    count = 0
    for case in fixtures(path):
        seed = case['seed']
        sheet = Worksheet(seed['seed'])
        tick = 0
        for step in case['steps']:
            command = step['command']
            result = sheet.calculate(command, step['args'])
            expected = dict(code=step['error']) if 'error' in step else step.get('checks', {})
            if command.endswith('tick') and 'error' not in step:
                tick += 1
            if 'code' in result and 'error' not in step:
                expected = dict(expected, code=None)
            errors.extend(dict(scene=seed['scene'], tick=tick, **error)
                          for error in differences(expected, result))
            count += 1
    return dict(status='DIFFERENCE' if errors else 'OK', checks=count, differences=errors)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--fixtures', default=FIXTURES, type=Path)
    result = check(parser.parse_args().fixtures)
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 2 if result['differences'] else 0


if __name__ == '__main__':
    raise SystemExit(main())
