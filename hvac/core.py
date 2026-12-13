"""The calculation engine shared by every HVAC calculator.

Each calculator (hvac/cooling.py, air.py, duct.py, water.py, energy.py, converter.py)
declares its input fields and a compute() function.
This module does the rest the same way for all of them:

- Units: every input is converted to SI on the way in (the "canonical" units below), every
  formula works in SI only, and results are shown in SI and Imperial on the way out. So a
  formula is written once, here on the server, and never in the browser.
- Checking: required fields, numbers that are numbers, and physical limits (no negative
  lengths, RH within 0-100 %). A calculator adds its own cross-checks by raising InputError.
- Results: outputs, the formulas used, each step with its numbers, assumptions, warnings and
  references, plus a calculation ID that is the same for the same inputs (reproducible).

Nothing here is estimated by an AI: every number comes from the formulas in these files.
"""

import hashlib
import json
import math
from dataclasses import dataclass
from datetime import datetime, timezone

# ---- Units ----------------------------------------------------------------------------
# For each kind of quantity: unit key -> (label, factor to SI). Temperature is handled by
# to_si()/from_si() because it has an offset. The first unit of each kind is the SI one.
UNITS = {
    "temperature": {"C": ("°C", None), "F": ("°F", None), "K": ("K", None)},
    "temp_diff": {"K": ("K (°C)", 1.0), "F": ("°F", 5 / 9)},
    "length": {"m": ("m", 1.0), "mm": ("mm", 0.001), "ft": ("ft", 0.3048), "in": ("in", 0.0254)},
    "area": {"m2": ("m²", 1.0), "ft2": ("ft²", 0.09290304)},
    "volume": {"m3": ("m³", 1.0), "ft3": ("ft³", 0.028316846592), "L": ("L", 0.001)},
    # Cooling / heating capacity (thermal power). Kept apart from mechanical power so a
    # horsepower is never mistaken for a ton of refrigeration.
    "capacity": {"W": ("W", 1.0), "kW": ("kW", 1000.0), "BTU_h": ("BTU/h", 0.29307107017),
                 "TR": ("TR", 3516.8528420667), "kcal_h": ("kcal/h", 1.163)},
    "power": {"W": ("W", 1.0), "kW": ("kW", 1000.0), "HP": ("HP (mechanical)", 745.69987158)},
    "airflow": {"m3_s": ("m³/s", 1.0), "m3_h": ("m³/h", 1 / 3600), "L_s": ("L/s", 0.001),
                "CFM": ("CFM", 0.00047194745)},
    "waterflow": {"m3_s": ("m³/s", 1.0), "m3_h": ("m³/h", 1 / 3600), "L_s": ("L/s", 0.001),
                  "LPM": ("L/min", 1 / 60000), "GPM": ("US GPM", 6.30901964e-5)},
    "velocity": {"m_s": ("m/s", 1.0), "fpm": ("ft/min (FPM)", 0.00508), "fps": ("ft/s", 0.3048)},
    "pressure": {"Pa": ("Pa", 1.0), "kPa": ("kPa", 1000.0), "bar": ("bar", 1e5), "psi": ("psi", 6894.757293168),
                 "mmWC": ("mm WC", 9.80665), "inWC": ("in WC", 249.08891), "mWC": ("m WC (head)", 9806.65)},
    "pressure_gradient": {"Pa_m": ("Pa/m", 1.0), "inWC_100ft": ("in WC per 100 ft", 249.08891 / 30.48)},
    "mass": {"kg": ("kg", 1.0), "g": ("g", 0.001), "lb": ("lb", 0.45359237)},
    "mass_per_length": {"g_m": ("g/m", 1.0), "oz_ft": ("oz/ft", 28.349523125 / 0.3048)},
    "massflow": {"kg_s": ("kg/s", 1.0), "kg_h": ("kg/h", 1 / 3600), "lb_h": ("lb/h", 0.45359237 / 3600)},
    "density": {"kg_m3": ("kg/m³", 1.0)},
    "specific_heat": {"kJ_kgK": ("kJ/kg·K", 1.0)},
    "viscosity": {"mPa_s": ("mPa·s (cP)", 1.0)},
    "u_value": {"W_m2K": ("W/m²·K", 1.0), "BTU_hft2F": ("BTU/h·ft²·°F", 5.678263341)},
    "irradiance": {"W_m2": ("W/m²", 1.0), "BTU_hft2": ("BTU/h·ft²", 3.154590745)},
    "energy": {"kWh": ("kWh", 1.0)},
    "flow_per_person": {"L_s": ("L/s per person", 1.0), "CFM": ("CFM per person", 0.47194745)},
    "flow_per_area": {"L_s_m2": ("L/s per m²", 1.0), "CFM_ft2": ("CFM per ft²", 0.47194745 / 0.09290304)},
}

# Units shown for results, SI first or Imperial first.
DISPLAY = {
    "temperature": ("C", "F"), "temp_diff": ("K", "F"), "length": ("m", "mm", "ft", "in"),
    "area": ("m2", "ft2"), "volume": ("m3", "ft3"), "capacity": ("kW", "TR", "BTU_h", "W"),
    "power": ("kW", "W", "HP"), "airflow": ("m3_h", "L_s", "CFM", "m3_s"),
    "waterflow": ("m3_h", "L_s", "LPM", "GPM"), "velocity": ("m_s", "fpm"),
    "pressure": ("Pa", "kPa", "inWC", "mWC"), "pressure_gradient": ("Pa_m", "inWC_100ft"),
    "mass": ("kg", "g", "lb"), "massflow": ("kg_h", "kg_s", "lb_h"),
}
IMPERIAL_FIRST = {"temperature": "F", "temp_diff": "F", "length": "ft", "area": "ft2", "volume": "ft3",
                  "capacity": "BTU_h", "airflow": "CFM", "waterflow": "GPM", "velocity": "fpm",
                  "pressure": "inWC", "pressure_gradient": "inWC_100ft", "mass": "lb", "massflow": "lb_h",
                  "u_value": "BTU_hft2F", "irradiance": "BTU_hft2", "flow_per_person": "CFM",
                  "flow_per_area": "CFM_ft2", "mass_per_length": "oz_ft"}


def to_si(value, kind, unit):
    if kind == "temperature":
        return {"C": value, "F": (value - 32) * 5 / 9, "K": value - 273.15}[unit]
    return value * UNITS[kind][unit][1]


def from_si(value, kind, unit):
    if kind == "temperature":
        return {"C": value, "F": value * 9 / 5 + 32, "K": value + 273.15}[unit]
    return value / UNITS[kind][unit][1]


def unit_label(kind, unit):
    return UNITS[kind][unit][0]


def fmt(value, digits=None):
    """A readable number: 3 significant figures for small values, thousands separators."""
    if value is None or isinstance(value, str):
        return value
    if not math.isfinite(value):
        return "—"
    if digits is None:
        size = abs(value)
        digits = 0 if size >= 1000 else 1 if size >= 100 else 2 if size >= 1 else 3 if size >= 0.01 else 5
    text = f"{value:,.{digits}f}"
    return "0" if text.strip("-0.,") == "" else text


def show(value, kind, system="si", digits=None):
    """A value in every display unit of its kind, the chosen system's unit first."""
    units = list(DISPLAY.get(kind, tuple(UNITS[kind])))
    if system == "imperial" and kind in IMPERIAL_FIRST and IMPERIAL_FIRST[kind] in units:
        units.remove(IMPERIAL_FIRST[kind])
        units.insert(0, IMPERIAL_FIRST[kind])
    return [f"{fmt(from_si(value, kind, u), digits)} {unit_label(kind, u)}" for u in units]


# ---- Fields and checking --------------------------------------------------------------

class InputError(Exception):
    """Raised by a calculator for an input that makes the calculation impossible."""

    def __init__(self, field_name, message):
        super().__init__(message)
        self.field = field_name
        self.message = message


@dataclass
class Field:
    name: str
    label: str
    kind: str = None            # unit kind from UNITS; None for plain numbers
    unit: str = None            # default unit shown in the form (SI); plain numbers: a label
    default: object = None      # in the field's default unit
    required: bool = True
    minimum: float = None       # in SI
    maximum: float = None       # in SI
    help: str = ""
    type: str = "number"        # number | integer | select | text
    options: tuple = ()         # select: ((value, label), ...)
    modes: tuple = ("quick", "engineering")
    section: str = "Inputs"
    show_if: tuple = None       # (other field, allowed values...): only used when it matches
    exclusive_min: bool = False


@dataclass
class Calculator:
    slug: str
    name: str
    category: str
    summary: str
    purpose: str
    fields: list
    compute: object
    example: dict
    label: str = "Engineering Calculation"   # or "Preliminary Estimate"
    version: str = "1.0"
    modes: tuple = ("quick", "engineering")
    keywords: str = ""

    def field_map(self):
        return {f.name: f for f in self.fields}


def field_active(f, values, mode):
    if mode not in f.modes:
        return False
    if f.show_if:
        other, *allowed = f.show_if
        return values.get(other) in allowed
    return True


def active_fields(calc, raw, mode):
    """Names of the fields in use for these form values, the same way parse() decides it
    (used to show and hide fields when the page is drawn)."""
    values, active = {}, set()
    for f in sorted(calc.fields, key=lambda f: f.type != "select"):
        if not field_active(f, values, mode):
            values[f.name] = None
            continue
        active.add(f.name)
        if f.type == "select":
            text = str((raw or {}).get(f.name) or "")
            values[f.name] = text if text in [str(v) for v, _ in f.options] else str(f.default)
    return active


def parse(calc, raw, mode):
    """Turn submitted form values into SI numbers. Returns (values, units_used, errors)."""
    values, units, errors = {}, {}, {}
    raw = raw or {}
    # Selects first: other fields can depend on them (show_if).
    ordered = sorted(calc.fields, key=lambda f: f.type != "select")
    for f in ordered:
        if not field_active(f, values, mode):
            values[f.name] = None
            continue
        text = raw.get(f.name)
        text = "" if text is None else str(text).strip()
        if f.type == "select":
            choices = [str(v) for v, _ in f.options]
            if text == "" and f.default is not None:
                text = str(f.default)
            if text not in choices:
                errors[f.name] = "Please choose an option."
            values[f.name] = text
            continue
        if f.type == "text":
            values[f.name] = text[:200]
            continue
        if text == "" and f.default not in (None, ""):
            text = str(f.default)      # blank means "use the suggested value shown in the form"
        if text == "":
            if f.required:
                errors[f.name] = "This value is needed."
            values[f.name] = None
            continue
        try:
            number = float(text.replace(",", ""))
        except ValueError:
            errors[f.name] = "Please enter a number."
            continue
        if not math.isfinite(number) or abs(number) > 1e12:
            errors[f.name] = "Please enter a realistic number."
            continue
        if f.type == "integer" and number != int(number):
            errors[f.name] = "Please enter a whole number."
            continue
        unit = f.unit
        if f.kind:
            chosen = str(raw.get(f"{f.name}__unit") or f.unit)
            unit = chosen if chosen in UNITS[f.kind] else f.unit
            number = to_si(number, f.kind, unit)
        units[f.name] = unit
        if f.minimum is not None and (number < f.minimum or (f.exclusive_min and number <= f.minimum)):
            errors[f.name] = (f"Must be more than {limit_text(f, f.minimum, unit)}." if f.exclusive_min
                              else f"Must be at least {limit_text(f, f.minimum, unit)}.")
        elif f.maximum is not None and number > f.maximum:
            errors[f.name] = f"Must be at most {limit_text(f, f.maximum, unit)}."
        values[f.name] = number
    return values, units, errors


def limit_text(f, value_si, unit=None):
    """A limit in the unit the visitor chose (or the field's own unit)."""
    if f.kind:
        unit = unit if unit in UNITS[f.kind] else f.unit
        return f"{fmt(from_si(value_si, f.kind, unit))} {unit_label(f.kind, unit)}"
    return f"{fmt(value_si)}{(' ' + f.unit) if f.unit else ''}"


# ---- Results ---------------------------------------------------------------------------

class Result:
    """What a calculator returns: outputs plus everything needed to check them by hand."""

    def __init__(self, system="si"):
        self.system = system
        self.outputs, self.tables, self.formulas, self.steps = [], [], [], []
        self.assumptions, self.warnings, self.references = [], [], []
        self.method = ""
        self.label = None

    def out(self, key, label, value, kind=None, unit="", digits=None, highlight=False, note=""):
        """One result. With a unit kind, shown in every display unit; else with `unit`."""
        if kind:
            shown = show(value, kind, self.system, digits)
            raw = {"value": value, "unit": unit_label(kind, list(UNITS[kind])[0])}
        else:
            shown = [f"{fmt(value, digits)}{(' ' + unit) if unit else ''}" if not isinstance(value, str) else value]
            raw = {"value": value, "unit": unit}
        self.outputs.append({"key": key, "label": label, "display": shown, "raw": raw,
                             "highlight": highlight, "note": note})
        return value

    def table(self, title, columns, rows):
        self.tables.append({"title": title, "columns": columns, "rows": rows})

    def formula(self, text):
        self.formulas.append(text)

    def step(self, text):
        self.steps.append(text)

    def assume(self, text):
        self.assumptions.append(text)

    def warn(self, text):
        self.warnings.append(text)

    def ref(self, text):
        if text not in self.references:
            self.references.append(text)


def run(calc, raw, mode="quick", system="si"):
    """Check the inputs and run a calculator. Returns (response, errors)."""
    mode = mode if mode in calc.modes else calc.modes[0]
    system = "imperial" if system == "imperial" else "si"
    values, units, errors = parse(calc, raw, mode)
    if errors:
        return None, errors
    result = Result(system)
    try:
        calc.compute(values, result, mode)
    except InputError as error:
        return None, {error.field: error.message}
    except (ZeroDivisionError, ValueError, OverflowError) as error:
        return None, {"_form": f"These inputs can't be calculated ({type(error).__name__}). Please check them."}
    normalised = {k: v for k, v in values.items() if v is not None}
    fingerprint = json.dumps({"c": calc.slug, "v": calc.version, "m": mode, "i": normalised},
                             sort_keys=True, default=str)
    response = {
        "calculation_id": "HC-" + hashlib.sha256(fingerprint.encode()).hexdigest()[:10].upper(),
        "calculator": calc.name,
        "slug": calc.slug,
        "label": result.label or calc.label,
        "mode": mode,
        "method": result.method,
        "method_version": calc.version,
        "unit_system": system,
        "inputs": {k: v for k, v in (raw or {}).items() if not k.startswith("_")},
        "normalised_inputs": normalised,
        "outputs": result.outputs,
        "tables": result.tables,
        "formulas": result.formulas,
        "steps": result.steps,
        "assumptions": result.assumptions,
        "warnings": result.warnings,
        "references": result.references,
        "calculated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    return response, {}


# ---- Shared engineering helpers ---------------------------------------------------------

G = 9.80665                       # standard gravity, m/s²
CP_AIR = 1.006                    # dry air specific heat, kJ/kg·K (ASHRAE Fundamentals Ch. 1)
STANDARD_AIR_DENSITY = 1.204      # kg/m³ at 20 °C, 101.325 kPa (ASHRAE "standard air")


def reynolds(velocity, diameter, density, viscosity_pa_s):
    return density * velocity * diameter / viscosity_pa_s


def friction_factor(re, relative_roughness):
    """Darcy friction factor: laminar 64/Re; turbulent Colebrook-White solved by iteration
    (started from Swamee-Jain). The transition zone (2300 < Re < 4000) uses Colebrook and is
    flagged by the caller."""
    if re <= 0:
        raise ValueError("Reynolds number must be positive")
    if re < 2300:
        return 64 / re
    f = 0.25 / math.log10(relative_roughness / 3.7 + 5.74 / re ** 0.9) ** 2
    for _ in range(50):
        new = (-2 * math.log10(relative_roughness / 3.7 + 2.51 / (re * math.sqrt(f)))) ** -2
        if abs(new - f) < 1e-12:
            break
        f = new
    return f


def next_size(value, sizes):
    """The smallest standard size at or above value (None if value is above them all)."""
    return next((s for s in sizes if s >= value - 1e-9), None)


ASHRAE_FUNDAMENTALS = "ASHRAE Handbook—Fundamentals (2021)"
