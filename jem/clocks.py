"""Exact rational picosecond clock configuration and floor-quantized edges."""
from fractions import Fraction
import re
import hashlib
from .project import ValidationError, MAX_TIME, ticks, _uint

TIME={"ps":1,"ns":1000,"us":10**6,"ms":10**9,"s":10**12}
FREQ={"hz":1,"khz":1000,"mhz":10**6,"ghz":10**9}
NUMBER=r"\d+(?:\.\d+)?(?:/\d+)?"

def quantity(value,units,default,label):
    m=re.fullmatch(rf"({NUMBER})\s*([A-Za-z]+)?",str(value).strip())
    try:
        if not m:raise ValueError
        return Fraction(m[1])*units[(m[2] or default).lower()]
    except (ValueError,ZeroDivisionError,KeyError):
        raise ValidationError(f"Invalid {label}: {value!r}") from None

def configure_clock(params,id):
    if "frequency" in params and "period" in params:
        raise ValidationError(f"{id}: specify frequency or period, not both")
    if "frequency" in params:
        f=quantity(params["frequency"],FREQ,"hz","frequency")
        if f<=0:raise ValidationError(f"{id}: frequency must be positive")
        period=Fraction(10**12,1)/f
    else:period=quantity(params.get("period","10ns"),TIME,"ps","period")
    if not 2<=period<=MAX_TIME:
        raise ValidationError(f"{id}: clock period must be 2ps..maximum time")
    half=period/2
    if half.denominator>MAX_TIME:
        raise ValidationError(f"{id}: rational half-period denominator too large")
    whole,rem=divmod(half.numerator,half.denominator)
    if "first_edge" in params:
        first=ticks(params["first_edge"]);first_rem=0
    else:
        first=int(period);first_rem=(2*rem)%half.denominator
    if first<1:raise ValidationError(f"{id}: first edge must be positive")
    jitter=ticks(params.get("jitter",0))
    if 2*jitter>=whole or jitter>=first:raise ValidationError(f"{id}: clock jitter must be less than half the minimum edge interval")
    seed=_uint(params.get("seed",int.from_bytes(hashlib.sha256(id.encode()).digest()[:8],"big")),64,id)
    return {"param":jitter,"table":[seed],"period":int(period),"first":first,"half":whole,"half_rem":rem,
            "half_den":half.denominator,"first_rem":first_rem,
            "period_exact_ps":{"numerator":period.numerator,"denominator":period.denominator}}
