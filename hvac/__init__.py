"""HVAC calculators for arcooling.in.

Every calculation runs here, on the server, from the formulas in these files. The pages only
send inputs to /api/hvac/calculate/<slug> and show what comes back, so a formula exists in
exactly one place. See hvac/core.py for how units, checking and results work."""

from .core import UNITS, active_fields, run  # noqa: F401
from . import air, converter, cooling, duct, energy, reference, vrf, water  # noqa: F401

CATEGORIES = ("Cooling and capacity", "Airflow and ventilation", "Duct and air distribution", "Chilled water",
              "Electrical and energy", "Installation", "Unit conversion")

CALCULATORS = [
    cooling.room_heat_load, cooling.ac_tonnage,
    air.psychrometrics, air.cfm, air.ach, air.fresh_air,
    duct.duct_size, duct.fan_power, duct.diffuser,
    water.chilled_water_flow, water.pipe_size, water.pipe_friction, water.pump, water.chiller_capacity, water.cooling_tower,
    energy.electrical_load, energy.energy_efficiency, energy.operating_cost,
    air.condensate, energy.refrigerant_charge, vrf.vrf_system,
    converter.unit_converter,
]
BY_SLUG = {c.slug: c for c in CALCULATORS}
assert len(BY_SLUG) == len(CALCULATORS), "duplicate calculator slug"
assert all(c.category in CATEGORIES for c in CALCULATORS), "unknown calculator category"


def grouped():
    """[(category, [calculators])] in display order."""
    return [(cat, [c for c in CALCULATORS if c.category == cat]) for cat in CATEGORIES]
