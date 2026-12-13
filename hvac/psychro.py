"""Moist-air properties (psychrometrics), from PsychroLib: the ASHRAE Handbook—Fundamentals
(2017, Ch. 1) equations, MIT licence. Everything here is in SI: °C, Pa, kg/kg, J/kg."""

import psychrolib

from .core import InputError

psychrolib.SetUnitSystem(psychrolib.SI)

REFERENCE = "PsychroLib 2.5 (ASHRAE Handbook—Fundamentals 2017, Ch. 1 psychrometric equations)"
TEMP_RANGE = (-50.0, 90.0)   # PsychroLib's validity range for dry-bulb temperature, °C


def pressure_at(altitude_m):
    """Standard atmospheric pressure at an altitude (ASHRAE Fundamentals Ch. 1, Eq. 3)."""
    return psychrolib.GetStandardAtmPressure(altitude_m)


def state(db, pressure, *, rh=None, wb=None, dp=None, w=None, field="db"):
    """A full moist-air state from dry bulb plus ONE of RH (0-1), wet bulb, dew point or
    humidity ratio. Physically impossible combinations raise InputError on `field`."""
    if not TEMP_RANGE[0] <= db <= TEMP_RANGE[1]:
        raise InputError(field, "Dry-bulb temperature must be between −50 °C and 90 °C.")
    try:
        if rh is not None:
            if not 0 <= rh <= 1:
                raise InputError(field, "Relative humidity must be between 0 and 100 %.")
            w = psychrolib.GetHumRatioFromRelHum(db, rh, pressure)
        elif wb is not None:
            if wb > db + 1e-9:
                raise InputError(field, "Wet-bulb temperature can't be higher than the dry-bulb temperature.")
            w = psychrolib.GetHumRatioFromTWetBulb(db, wb, pressure)
        elif dp is not None:
            if dp > db + 1e-9:
                raise InputError(field, "Dew-point temperature can't be higher than the dry-bulb temperature.")
            w = psychrolib.GetHumRatioFromTDewPoint(dp, pressure)
        if w is None or w < 0:
            raise InputError(field, "These conditions give negative moisture: please check them.")
        rh = psychrolib.GetRelHumFromHumRatio(db, w, pressure)
        if rh > 1 + 1e-6:
            raise InputError(field, "This much moisture is more than air at this temperature can hold (over 100 % RH).")
        rh = min(rh, 1.0)
        return {
            "db": db, "w": w, "rh": rh,
            "wb": psychrolib.GetTWetBulbFromHumRatio(db, w, pressure),
            "dp": psychrolib.GetTDewPointFromHumRatio(db, w, pressure),
            "h": psychrolib.GetMoistAirEnthalpy(db, w),            # J/kg dry air
            "v": psychrolib.GetMoistAirVolume(db, w, pressure),     # m³/kg dry air
            "rho": psychrolib.GetMoistAirDensity(db, w, pressure),  # kg/m³ moist air
            "p": pressure,
        }
    except InputError:
        raise
    except Exception:   # PsychroLib refuses values outside its validity range
        raise InputError(field, "These air conditions are outside the range that can be calculated.") from None
