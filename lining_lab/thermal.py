from fractions import Fraction as F

from .input import Rejected


def layer(u=0, l=0):
    return dict(u=F(u), l=F(l), v=F(0), h=F(2), state='FULL')


def theta(item):
    return F(item['u']) / (2 * F(item['h']))


def advance(front, back, q, r, vent):
    front, back = [dict(item, **{k: F(item[k]) for k in ('u', 'l', 'v', 'h')})
                   for item in (front, back)]
    if q > 2*front['h'] or r > min(front['u'], theta(front)):
        raise Rejected('BOUNDARY', 'q_or_r')
    front['u'] += q - r
    conduction = (theta(front)-theta(back)) / (front['h']+back['h'])
    front['u'] -= conduction
    back['u'] += conduction
    evaporation = []
    for item in (front, back):
        ev = min(item['l'], item['u']/2, max(F(0), theta(item)-1))
        evaporation.append(ev)
        item['u'] -= 2*ev
        item['l'] -= ev
        item['v'] += ev
    migration = (front['v']/front['h'] - back['v']/back['h']) / 2
    front['v'] -= migration
    back['v'] += migration
    exhaust = min(F(1), front['v']) if vent else F(0)
    front['v'] -= exhaust
    condensation = []
    for item in (front, back):
        amount = item['v'] if theta(item) <= 1 else F(0)
        condensation.append(amount)
        item['v'] -= amount
        item['l'] += amount
        item['u'] += 2*amount
    pressure = 2*front['v']/front['h']
    fragment = None
    repeat = pressure >= F(3, 4) and front['h'] == 1
    if pressure >= F(3, 4) and front['h'] == 2:
        fragment = {k: front[k]/2 for k in ('u', 'l', 'v')}
        front.update(fragment, h=F(1), state='THIN')
        fragment['h'] = F(1)
    def direction(value):
        if value == 0:
            return dict(source=None, destination=None, amount=abs(value))
        source, destination = ('front', 'back') if value > 0 else ('back', 'front')
        return dict(source=source, destination=destination, amount=abs(value))

    return front, back, fragment, repeat, dict(
        q=q, r=r, vent=vent, conduction=conduction, evaporation=evaporation,
        conduction_transfer=direction(conduction), migration_transfer=direction(migration),
        migration=migration, migration_energy=2*migration, exhaust=exhaust,
        exhaust_energy=2*exhaust, condensation=condensation, pressure=pressure,
        theta_front=theta(front), theta_back=theta(back))


def inventory(items):
    return (sum((F(x['l'])+F(x.get('v', 0)) for x in items), F(0)),
            sum((F(x['u'])+2*F(x.get('v', 0)) for x in items), F(0)))
