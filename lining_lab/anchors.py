from fractions import Fraction as F


def demand(front, back):
    return 2*abs(F(front)-F(back))


def share(active, total):
    load = total / len(active)
    loads = {slot: dict(generation=item['generation'], load=load,
                        capacity=F(item['capacity'])) for slot, item in active.items()}
    broken = [slot for slot, item in loads.items() if load > item['capacity']]
    return dict(loads=loads, broken=broken)


def distribute(items, total, chip):
    detached = chip and items['A']['state'] == 'ACTIVE'
    if detached:
        items['A']['state'] = 'DETACHED'
    rounds = []
    while active := {k: v for k, v in items.items() if v['state'] == 'ACTIVE'}:
        result = share(active, total)
        rounds.append(result)
        if not result['broken']:
            break
        for slot in result['broken']:
            items[slot]['state'] = 'BROKEN'
    return rounds, detached, not any(x['state'] == 'ACTIVE' for x in items.values())
