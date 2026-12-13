"""Engineering reference values used as defaults. Each one names its source; every default
can be overridden in the calculator, and anything without a published source is an input,
not a value here. Last verified: December 2026."""

ASHRAE_OCCUPANTS = ("ASHRAE Handbook—Fundamentals, Ch. 18, Table 1 (representative heat gains from occupants); "
                    "Btu/h values converted to W")
BMTPC = ("BMTPC, Thermal Properties of Building Materials and Technologies (Building Materials & Technology "
         "Promotion Council, Govt. of India), Table 1 wall U-values")
ASHRAE_FENESTRATION = ("ASHRAE Handbook—Fundamentals, fenestration chapter: single clear 3 mm glass, aluminium frame "
                       "without thermal break, U 6.63 W/m²·K; total-window SHGC 0.79")

# Wall U-values, W/m²·K
WALLS = {
    "brick_250": {"label": "Brick wall, 250 mm", "u": 2.41, "source": BMTPC},
    "aac_230": {"label": "AAC block wall, 230 mm, cement mortar & plaster", "u": 0.78, "source": BMTPC},
}

# Glass: U (W/m²·K) and whole-window SHGC
GLASS = {
    "single_clear": {"label": "Single clear glass, aluminium frame (U 6.63, SHGC 0.79)", "u": 6.63, "shgc": 0.79,
                     "source": ASHRAE_FENESTRATION},
}

# Heat per person, W (from ASHRAE's Btu/h table × 0.29307)
_BTU = 0.29307107017
ACTIVITIES = {key: {"label": label, "sensible": round(s * _BTU, 1), "latent": round(l * _BTU, 1), "source": ASHRAE_OCCUPANTS}
              for key, label, s, l in (
                  ("theater", "Seated at rest (theatre, waiting room)", 225, 105),
                  ("seated", "Seated, very light work (home, apartment)", 245, 155),
                  ("office", "Moderately active office work", 250, 200),
                  ("standing", "Standing, light work, walking (shop)", 250, 200),
                  ("walking", "Walking, standing (bank, pharmacy)", 250, 250),
                  ("restaurant", "Sedentary work (restaurant)", 275, 275),
                  ("bench", "Light bench work (factory)", 275, 475),
                  ("heavy", "Heavy work (factory)", 580, 870),
              )}

# Outside surface coefficient for summer and the long-wave correction for horizontal surfaces,
# as used with the sol-air temperature in ASHRAE Handbook—Fundamentals Ch. 18.
HO_SUMMER = 17.0                  # W/m²·K
ROOF_LONGWAVE_CORRECTION = 3.9    # K (ε·ΔR/h_o for horizontal surfaces; 0 for vertical)

# Common nominal AC capacities, TR (market sizes for split, cassette, ductable and package units)
NOMINAL_TR = (0.75, 1.0, 1.5, 2.0, 2.5, 3.0, 4.0, 5.0, 5.5, 6.0, 7.5, 8.5, 10.0, 11.0, 12.5, 15.0, 17.0, 20.0,
              25.0, 30.0, 40.0, 50.0, 60.0)

# IEC standard motor output ratings, kW (IEC 60072-1)
IEC_MOTOR_KW = (0.18, 0.25, 0.37, 0.55, 0.75, 1.1, 1.5, 2.2, 3.0, 4.0, 5.5, 7.5, 11.0, 15.0, 18.5, 22.0, 30.0,
                37.0, 45.0, 55.0, 75.0, 90.0, 110.0, 132.0, 160.0, 200.0, 250.0, 315.0)
IEC_MOTORS = "IEC 60072-1 standard motor output ratings"

# Steel pipe internal diameters, ASME B36.10M Schedule 40: (nominal, OD mm, wall mm)
SCH40 = (("1/2\"", 21.3, 2.77), ("3/4\"", 26.7, 2.87), ("1\"", 33.4, 3.38), ("1-1/4\"", 42.2, 3.56),
         ("1-1/2\"", 48.3, 3.68), ("2\"", 60.3, 3.91), ("2-1/2\"", 73.0, 5.16), ("3\"", 88.9, 5.49),
         ("4\"", 114.3, 6.02), ("5\"", 141.3, 6.55), ("6\"", 168.3, 7.11), ("8\"", 219.1, 8.18),
         ("10\"", 273.0, 9.27), ("12\"", 323.8, 10.31))
ASME = "ASME B36.10M, Schedule 40 steel pipe (internal diameter = outside diameter − 2 × wall)"

# Absolute roughness: (label, metres, source)
ROUGHNESS = {
    "galvanised": ("Galvanised steel duct", 0.09e-3, "ASHRAE Handbook—Fundamentals, Ch. 21 Duct Design (galvanised steel, 0.09 mm)"),
    "steel_pipe": ("Commercial steel pipe", 0.045e-3, "Moody (1944) / ASHRAE Fundamentals Ch. 22: commercial steel 0.045 mm"),
    "copper": ("Copper tube / drawn tubing", 0.0015e-3, "Moody (1944): drawn tubing 0.0015 mm"),
    "pvc": ("PVC / plastic pipe", 0.0015e-3, "Moody (1944): drawn tubing / smooth plastic 0.0015 mm"),
}

# Water near HVAC temperatures (IAPWS-95, rounded)
WATER = {"density": 999.7, "cp": 4.19, "viscosity": 1.306, "at": "10 °C"}
WATER_SOURCE = "IAPWS-95 properties of water at 10 °C (density 999.7 kg/m³, cp 4.19 kJ/kg·K, viscosity 1.306 mPa·s)"

# Latent heat of vaporisation of water at about 30 °C (steam tables), for cooling tower evaporation
H_FG_30C = 2430.0   # kJ/kg

_CATALOGUE = []


def set_catalogue(items):
    """Our AC types with their capacity range in TR (from the product catalogue), set by app.py."""
    _CATALOGUE[:] = items


def catalogue_for_tr(tr):
    return [item for item in _CATALOGUE if item["min"] <= tr <= item["max"]]
