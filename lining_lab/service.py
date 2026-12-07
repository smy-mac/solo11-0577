import json
from fractions import Fraction as F

from . import anchors, radiation, thermal
from .input import Rejected, request, seed_input
from .store import encode


ALLOWED = {'joint': {'tick', 'lining replace', 'anchor replace', 'reset'},
           'lining': {'lining tick', 'lining replace', 'reset'},
           'anchor': {'anchor tick', 'anchor replace', 'reset'},
           'radiation': {'radiation tick'}}
UNITS = {'e': 'J', 'f': '1', 'h': 'cm', 'u': 'J', 'l': 'g', 'v': 'g',
         'capacity_radiation': 'J', 'incidence': 'J', 'bypass': 'J', 'overflow': 'J',
         'q': 'J', 'r': 'J', 'conduction': 'J', 'evaporation': 'g', 'migration': 'g',
         'migration_energy': 'J', 'exhaust': 'g', 'exhaust_energy': 'J', 'condensation': 'g',
         'pressure': 'kPa', 'theta_front': 'K', 'theta_back': 'K', 'demand': 'N',
         'load': 'N', 'capacity_anchor': 'N', 'balance_water': 'g', 'balance_energy': 'J'}


def new_anchor(capacity, generation=1):
    return dict(capacity=capacity, generation=generation, state='ACTIVE')


class Service:
    def __init__(self, store):
        self.store = store
        self.db = store.db

    def create(self, obj):
        return self.create_normalized(seed_input(obj))

    def create_normalized(self, seed):
        scene, mode, data = (seed[k] for k in ('scene', 'mode', 'seed'))
        with self.store.transaction():
            previous = self.db.execute('SELECT seed FROM scenes WHERE id=?', (scene,)).fetchone()
            if previous is not None:
                if previous[0] != encode(seed):
                    raise Rejected('SEED_CONFLICT', scene)
                return dict(scene=scene, version=0, tick=0, state='READY')
            self.db.execute('INSERT INTO scenes VALUES(?,?,0,0,?)', (scene, encode(seed), '[]'))
            for name in ('front', 'back'):
                if name in data:
                    self.store.save('layers', scene, name, dict(thermal.layer(**data[name]), generation=1))
            if 'anchors' in data:
                for slot, cap in data['anchors'].items():
                    self.store.save('anchors', scene, slot, new_anchor(cap))
                self.store.save('plates', scene, 'panel', dict(h='2', theta_front='0', theta_back='0'))
            if mode in ('joint', 'radiation'):
                self.store.save('cavities', scene, 'cavity', dict(state='UNSAMPLED'))
        return dict(scene=scene, version=0, tick=0, state='READY')

    def submit(self, command, obj, before_commit=None):
        return self.submit_normalized(command, request(command, obj), before_commit)

    def submit_normalized(self, command, req, before_commit=None):
        scene = req['scene']
        with self.store.transaction():
            current = self.store.scene(scene)
            prior = self.db.execute('SELECT command,request,receipt FROM events WHERE scene=? AND key=?',
                                    (scene, req['key'])).fetchone()
            if prior is not None:
                if prior[:2] != (command, encode(req)):
                    raise Rejected('KEY_CONFLICT', req['key'])
                return json.loads(prior[2])
            if (req['expected_version'], req['expected_tick']) != (current['version'], current['tick']):
                raise Rejected('STALE', 'expected_version_or_tick')
            if current['version'] >= 256:
                raise Rejected('LIMIT', '256')
            mode = current['seed']['mode']
            if command not in ALLOWED[mode]:
                raise Rejected('MODE_MISMATCH', mode)
            version = current['version'] + 1
            physical = command.endswith('tick')
            tick = current['tick'] + physical
            operation = Operation(self.store, scene, mode, set(current['locks']), version)
            if physical:
                operation.tick(command, req)
            else:
                operation.repair(command, req)
            operation.conserve(current['seed']['seed'])
            locks = sorted(operation.locks)
            receipt = dict(scene=scene, version=version, tick=tick,
                           state='HOLD' if locks else 'READY', locks=locks,
                           event=dict(command=command, key=req['key']), units=UNITS,
                           entries=operation.entries, reasons=sorted(operation.reasons | set(locks)))
            self.db.execute('INSERT INTO events VALUES(?,?,?,?,?,?,?,?)',
                            (scene, version, req['key'], tick, tick if physical else None,
                             command, encode(req), encode(receipt)))
            for table, records in operation.entries.items():
                for sequence, record in enumerate(records, 1):
                    self.db.execute(f'INSERT INTO {table} VALUES(?,?,?,?)',
                                    (scene, version, sequence, encode(record)))
            self.db.execute('UPDATE scenes SET version=?,tick=?,locks=? WHERE id=?',
                            (version, tick, encode(locks), scene))
            if before_commit:
                before_commit()
            return json.loads(encode(receipt))


class Operation:
    def __init__(self, store, scene, mode, locks, version):
        self.store, self.scene, self.mode, self.locks, self.version = store, scene, mode, locks, version
        self.layers = store.current('layers', scene)
        self.anchors = store.current('anchors', scene)
        self.plate = store.current('plates', scene).get('panel')
        self.entries = {}
        self.reasons = set()

    def add(self, ledger, **record):
        self.entries.setdefault(ledger, []).append(record)

    def save(self, table, name, body):
        self.store.save(table, self.scene, name, body)

    def tick(self, command, req):
        if self.locks and ((command == 'tick' and F(req['e'])) or
                           (command == 'lining tick' and F(req['q']))):
            raise Rejected('HOLD', *sorted(self.locks))
        radiation_entry = None
        if command in ('tick', 'radiation tick'):
            before = self.layers['front'] if command == 'tick' else req
            radiation_entry = radiation.exchange(req['e'], req['f'], before['h'], before['u'])
            previous = self.store.current('cavities', self.scene)['cavity']
            self.add('radiation', **radiation_entry, previous_state=previous['state'])
            self.save('cavities', 'cavity', radiation_entry)
            self.reasons.add(radiation_entry['state'])
        chip = False
        if self.layers:
            boundary = radiation_entry or req
            front, back, fragment, repeat, detail = thermal.advance(
                self.layers['front'], self.layers['back'], F(boundary['q']), F(boundary['r']), req['vent'])
            chip = fragment is not None
            if chip:
                self.add('fragments', **fragment, id=f'{self.scene}-chip-{self.version}',
                         generation=front['generation'])
                self.reasons.add('SPALL')
            if repeat:
                self.locks.add('REPEAT_PRESSURE')
            self.layers = dict(front=front, back=back)
            for name, item in self.layers.items():
                self.save('layers', name, item)
            self.add('thermal', **detail, front=front, back=back, chip=chip, repeat=repeat)
        if self.anchors:
            if self.layers:
                front, back = (thermal.theta(self.layers[k]) for k in ('front', 'back'))
                h = self.layers['front']['h']
            else:
                front, back = F(req['theta_front']), F(req['theta_back'])
                chip = req['chip']
                if chip and F(self.plate['h']) == 1:
                    raise Rejected('BOUNDARY', 'chip_on_thin')
                h = F(1) if chip else F(self.plate['h'])
            self.plate = dict(h=h, theta_front=front, theta_back=back)
            self.save('plates', 'panel', self.plate)
            total = anchors.demand(front, back)
            rounds, detached, empty = anchors.distribute(self.anchors, total, chip)
            self.add('connection', **self.plate, demand=total, chip=chip, detached=detached,
                     anchors=self.anchors, no_anchor=empty)
            if detached:
                self.reasons.add('DETACHED')
            for i, detail in enumerate(rounds, 1):
                self.add('rounds', round=i, **detail)
                if detail['broken']:
                    self.reasons.add('BROKEN')
            if empty:
                self.locks.add('NO_ANCHOR')
            for slot, item in self.anchors.items():
                self.save('anchors', slot, item)

    def cold(self):
        if self.layers:
            blockers = [name for name, item in self.layers.items()
                        if thermal.theta(item) > 1 or F(item['v'])]
        else:
            blockers = [key for key in ('theta_front', 'theta_back') if F(self.plate[key]) > 1]
        if blockers:
            raise Rejected('NOT_COLD', *blockers)

    def repair(self, command, req):
        self.cold()
        references = {}
        if command == 'lining replace':
            old = self.layers['front']
            if F(old['h']) != 1:
                raise Rejected('PRECONDITION', 'front_not_thin')
            self.add('removals', **old, id=f'{self.scene}-removal-{self.version}')
            new = dict(thermal.layer(), generation=old['generation']+1)
            self.layers['front'] = new
            self.save('layers', 'front', new)
            if self.plate:
                self.plate.update(h='2', theta_front='0', theta_back=thermal.theta(self.layers['back']))
                self.save('plates', 'panel', self.plate)
            references = dict(old_generation=old['generation'], new_generation=new['generation'])
        elif command == 'anchor replace':
            slot = req['slot']
            old = self.anchors[slot]
            if old['state'] == 'ACTIVE' or (slot == 'A' and F(self.plate['h']) != 2):
                raise Rejected('PRECONDITION', 'anchor_active_or_thin')
            new = new_anchor(req['capacity'], old['generation']+1)
            self.anchors[slot] = new
            self.save('anchors', slot, new)
            references = dict(slot=slot, old_generation=old['generation'], new_generation=new['generation'],
                              capacity=req['capacity'])
        else:
            if not self.locks:
                raise Rejected('PRECONDITION', 'not_hold')
            if 'REPEAT_PRESSURE' in self.locks and F(self.layers['front']['h']) != 2:
                raise Rejected('PRECONDITION', 'replace_front')
            if self.anchors:
                active = {k: v for k, v in self.anchors.items() if v['state'] == 'ACTIVE'}
                if not active:
                    raise Rejected('PRECONDITION', 'no_active_anchor')
                check = anchors.share(active, anchors.demand(self.plate['theta_front'], self.plate['theta_back']))
                if check['broken']:
                    raise Rejected('PRECONDITION', 'reset_capacity', *check['broken'])
                references.update(check)
            self.locks.clear()
        self.add('maintenance', command=command,
                 layers={k: v['generation'] for k, v in self.layers.items()},
                 anchors={k: v['generation'] for k, v in self.anchors.items()}, **references)

    def conserve(self, seed):
        if not self.layers:
            return
        def records(table):
            return [x['data'] for x in self.store.history(table, self.scene)] + self.entries.get(table, [])

        start_water, start_energy = thermal.inventory([seed['front'], seed['back']])
        current_water, current_energy = thermal.inventory(self.layers.values())
        temps = records('thermal')
        rays = records('radiation')
        supply = sum((F(x['e']) for x in rays), F(0)) if self.mode == 'joint' else sum(
            (F(x['q']) for x in temps), F(0))
        exhaust = sum((F(x['exhaust']) for x in temps), F(0))
        retired = {t: thermal.inventory(records(t)) for t in ('fragments', 'removals')}
        water = dict(initial=start_water, current=current_water, exhaust=exhaust,
                     fragments=retired['fragments'][0], removals=retired['removals'][0])
        energy = dict(initial=start_energy, current=current_energy, supply=supply, exhaust=2*exhaust,
                      fragments=retired['fragments'][1], removals=retired['removals'][1],
                      bypass=sum((F(x['bypass']) for x in rays), F(0)),
                      overflow=sum((F(x['overflow']) for x in rays), F(0)),
                      cooling=sum((F(x['r']) for x in temps), F(0)))
        if (start_water != sum(v for k, v in water.items() if k != 'initial') or
                start_energy+supply != sum(v for k, v in energy.items() if k not in ('initial', 'supply'))):
            raise ArithmeticError('conservation')
        self.add('balance', water=water, energy=energy)
