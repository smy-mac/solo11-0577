from fractions import Fraction as F


def exchange(e, f, h, u):
    e, f, h, u = map(F, (e, f, h, u))
    capacity = 2 * h
    incidence = e * f
    q = min(incidence, capacity)
    bypass = e - incidence
    overflow = incidence - q
    if e != bypass + overflow + q:
        raise ArithmeticError('radiation balance')
    return dict(e=e, f=f, h=h, u=u, capacity=capacity, incidence=incidence,
                q=q, r=min(u, u / (2*h)), bypass=bypass, overflow=overflow,
                state='SATURATED' if overflow else 'CLEAR')
