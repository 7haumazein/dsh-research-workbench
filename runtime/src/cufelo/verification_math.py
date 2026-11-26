"""Printed precision and named financial operations, adapted from the supplied numcheck skill."""
from dataclasses import dataclass
from decimal import Decimal


@dataclass
class Interval:
    low: Decimal
    high: Decimal

    @classmethod
    def printed(cls, value, step):
        return cls(value-step/2,value+step/2)

    def __add__(self,other):return Interval(self.low+other.low,self.high+other.high)
    def __sub__(self,other):return Interval(self.low-other.high,self.high-other.low)
    def __mul__(self,other):
        values=[a*b for a in (self.low,self.high) for b in (other.low,other.high)]
        return Interval(min(values),max(values))
    def __truediv__(self,other):
        if other.low<=0<=other.high:raise ZeroDivisionError('Calculation denominator spans zero')
        values=[a/b for a in (self.low,self.high) for b in (other.low,other.high)]
        return Interval(min(values),max(values))
    def overlaps(self,other):return self.low<other.high and other.low<self.high
    def values(self):return [str(self.low),str(self.high)]


def operation(name,values):
    hundred=Interval(Decimal(100),Decimal(100)) if isinstance(values[0],Interval) else Decimal(100)
    one=Interval(Decimal(1),Decimal(1)) if isinstance(values[0],Interval) else Decimal(1)
    if name=='ratio_pct':return values[0]/values[1]*hundred
    if name=='ratio':return values[0]/values[1]
    if name=='leverage_pct':return values[0]/values[1]*hundred
    if name=='ownership_sum':return values[0]+values[1]
    if name=='cumulative_difference':return values[0]-values[1]
    if name=='growth_pct':return (values[0]/values[1]-one)*hundred
    if name=='gross_margin_pct':return (values[0]-values[1])/values[0]*hundred
    if name=='eps_latest_shares':return values[0]/values[1]
    raise ValueError('Unknown financial operation')
