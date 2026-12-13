"""Airflow and ventilation: psychrometrics, CFM, air changes, fresh air, condensate."""

from dataclasses import replace

from .core import CP_AIR, STANDARD_AIR_DENSITY, Calculator, Field, InputError, fmt
from . import psychro

H_FG = 2501.0  # kJ/kg

ALTITUDE = Field("altitude", "Site altitude", "length", "m", default=0, minimum=-400, maximum=5000, section="Air",
                 help="Height above sea level, for air pressure and density.")


def humidity_fields(prefix, label, section, default_mode="rh", modes=("quick", "engineering")):
    """Dry bulb plus one humidity property, chosen by the user."""
    return [
        Field(f"{prefix}_db", f"{label} dry-bulb", "temperature", "C", minimum=-50, maximum=90, section=section, modes=modes),
        Field(f"{prefix}_by", f"{label} humidity given as", type="select", default=default_mode, section=section, modes=modes,
              options=(("rh", "Relative humidity"), ("wb", "Wet-bulb temperature"), ("dp", "Dew-point temperature"),
                       ("w", "Humidity ratio"))),
        Field(f"{prefix}_rh", f"{label} relative humidity", None, "%", minimum=0, maximum=100, section=section,
              show_if=(f"{prefix}_by", "rh"), modes=modes),
        Field(f"{prefix}_wb", f"{label} wet-bulb", "temperature", "C", minimum=-50, maximum=90, section=section,
              show_if=(f"{prefix}_by", "wb"), modes=modes),
        Field(f"{prefix}_dp", f"{label} dew point", "temperature", "C", minimum=-60, maximum=90, section=section,
              show_if=(f"{prefix}_by", "dp"), modes=modes),
        Field(f"{prefix}_w", f"{label} humidity ratio", None, "g/kg dry air", minimum=0, maximum=200, section=section,
              show_if=(f"{prefix}_by", "w"), modes=modes),
    ]


def read_state(v, prefix, pressure):
    by = v[f"{prefix}_by"]
    kwargs = {"rh": v[f"{prefix}_rh"] / 100 if by == "rh" else None,
              "wb": v[f"{prefix}_wb"] if by == "wb" else None,
              "dp": v[f"{prefix}_dp"] if by == "dp" else None,
              "w": v[f"{prefix}_w"] / 1000 if by == "w" else None}
    return psychro.state(v[f"{prefix}_db"], pressure, field=f"{prefix}_{by}", **kwargs)


def show_state(r, s, prefix, title):
    r.table(title, ["Property", "Value"], [
        ["Dry-bulb temperature", f"{fmt(s['db'])} °C ({fmt(s['db'] * 9 / 5 + 32)} °F)"],
        ["Wet-bulb temperature", f"{fmt(s['wb'])} °C ({fmt(s['wb'] * 9 / 5 + 32)} °F)"],
        ["Dew-point temperature", f"{fmt(s['dp'])} °C ({fmt(s['dp'] * 9 / 5 + 32)} °F)"],
        ["Relative humidity", f"{fmt(s['rh'] * 100, 1)} %"],
        ["Humidity ratio", f"{fmt(s['w'] * 1000, 2)} g/kg dry air ({fmt(s['w'] * 7000, 1)} grains/lb)"],
        ["Enthalpy", f"{fmt(s['h'] / 1000, 2)} kJ/kg dry air ({fmt((s['h'] / 1000) * 0.429923 + 7.68, 2)} BTU/lb)"],
        ["Specific volume", f"{fmt(s['v'], 4)} m³/kg dry air"],
        ["Density (moist air)", f"{fmt(s['rho'], 4)} kg/m³"],
    ])


# ---- Psychrometrics ------------------------------------------------------------------------

def compute_psychro(v, r, mode):
    pressure = psychro.pressure_at(v["altitude"]) if v["pressure_by"] == "altitude" else v["pressure"]
    if not 50_000 <= pressure <= 120_000:
        raise InputError("pressure", "Air pressure must be between 50 and 120 kPa.")
    entering = read_state(v, "in", pressure)
    r.method = "ASHRAE psychrometric equations (PsychroLib) from dry bulb, pressure and one humidity property."
    r.ref(psychro.REFERENCE)
    r.formula("Humidity ratio W = 0.621945 × p_w ÷ (p − p_w)")
    r.formula("Enthalpy h = 1.006 × t + W × (2501 + 1.86 × t)  kJ/kg dry air")
    r.formula("Specific volume v = 0.287042 × (t + 273.15) × (1 + 1.607858 × W) ÷ p  (p in kPa)")
    r.step(f"Air pressure = {fmt(pressure / 1000, 3)} kPa"
           + (f" (standard atmosphere at {fmt(v['altitude'])} m)" if v["pressure_by"] == "altitude" else ""))
    show_state(r, entering, "in", "Air state" if v["process"] == "no" else "Entering air")
    r.out("rh", "Relative humidity", entering["rh"] * 100, unit="%", digits=1, highlight=True)
    r.out("wb", "Wet-bulb", entering["wb"], "temperature")
    r.out("dp", "Dew point", entering["dp"], "temperature")
    r.out("w", "Humidity ratio", entering["w"] * 1000, unit="g/kg", digits=2)
    r.out("h", "Enthalpy", entering["h"] / 1000, unit="kJ/kg", digits=2)
    if v["process"] == "yes":
        leaving = read_state(v, "out", pressure)
        show_state(r, leaving, "out", "Leaving air")
        mass = v["airflow"] / entering["v"]
        total = mass * (entering["h"] - leaving["h"])
        latent = mass * (entering["w"] - leaving["w"]) * H_FG * 1000
        sensible = total - latent
        water = mass * (entering["w"] - leaving["w"])
        r.step(f"Dry-air mass flow = {fmt(v['airflow'], 4)} m³/s ÷ {fmt(entering['v'], 4)} m³/kg = {fmt(mass, 4)} kg/s")
        r.step(f"Total = {fmt(mass, 4)} × ({fmt(entering['h'] / 1000)} − {fmt(leaving['h'] / 1000)}) kJ/kg = {fmt(total)} W")
        r.step(f"Latent = {fmt(mass, 4)} × ({fmt(entering['w'], 5)} − {fmt(leaving['w'], 5)}) × {H_FG} kJ/kg = {fmt(latent)} W")
        r.formula("Coil load: Q_total = ṁ × (h_in − h_out);  Q_latent = ṁ × (W_in − W_out) × h_fg;  Q_sensible = Q_total − Q_latent")
        r.out("total", "Total coil load (cooling)", total, "capacity", highlight=True)
        r.out("sensible", "Sensible load", sensible, "capacity")
        r.out("latent", "Latent load", latent, "capacity")
        if total > 0:
            r.out("shf", "Sensible heat factor", sensible / total, digits=2)
        r.out("water", "Moisture removed", max(water, 0), "massflow")
        if total < 0:
            r.warn("Leaving air has more energy than entering air: this is heating, not cooling.")
        if leaving["db"] > entering["db"] and latent > 0:
            r.warn("Air gets warmer but drier: check the leaving condition.")
    r.assume("Psychrometric properties per ASHRAE Fundamentals equations; water vapour treated as an ideal gas mixture.")
    if mode == "quick":
        r.label = "Engineering Calculation"


psychrometrics = Calculator(
    slug="psychrometric",
    name="Psychrometric Calculator",
    category="Airflow and ventilation",
    summary="Moist-air properties (RH, wet bulb, dew point, enthalpy, density) and the cooling coil load between two air states.",
    purpose="Find any air property from two known ones, and the sensible, latent and total load of a cooling process.",
    fields=[
        Field("pressure_by", "Air pressure from", type="select", default="altitude", section="Air",
              options=(("altitude", "Site altitude"), ("pressure", "Barometric pressure"))),
        Field("altitude", "Site altitude", "length", "m", default=0, minimum=-400, maximum=5000, section="Air",
              show_if=("pressure_by", "altitude")),
        Field("pressure", "Barometric pressure", "pressure", "kPa", default=101.325, minimum=50_000, maximum=120_000,
              section="Air", show_if=("pressure_by", "pressure")),
        *humidity_fields("in", "Air", "Air state"),
        Field("process", "Calculate a cooling process?", type="select", default="no", section="Cooling process",
              options=(("no", "No, just this air state"), ("yes", "Yes: entering → leaving air"))),
        # Leaving-air fields: same as the entering ones, only used for a cooling process.
        *[replace(f, section="Cooling process", show_if=f.show_if or ("process", "yes"))
          for f in humidity_fields("out", "Leaving air", "Cooling process")],
        Field("airflow", "Airflow (at entering conditions)", "airflow", "m3_h", minimum=0, exclusive_min=True, maximum=1e3,
              section="Cooling process", show_if=("process", "yes")),
    ],
    compute=compute_psychro,
    example={"pressure_by": "altitude", "altitude": 500, "in_db": 27, "in_by": "rh", "in_rh": 55, "process": "yes",
             "out_db": 13, "out_by": "rh", "out_rh": 95, "airflow": 1700, "airflow__unit": "m3_h"},
    keywords="psychrometric humidity wet bulb dew point enthalpy coil load moisture",
)


# ---- CFM / airflow -----------------------------------------------------------------------------

def compute_cfm(v, r, mode):
    how = v["method"]
    r.label = "Engineering Calculation"
    if how == "sensible":
        if mode == "engineering":
            pressure = psychro.pressure_at(v["altitude"])
            air = psychro.state(v["air_temp"], pressure, rh=v["air_rh"] / 100, field="air_rh")
            rho, cp = air["rho"], (CP_AIR + 1.86 * air["w"]) * 1000
            r.step(f"Air at {fmt(v['air_temp'])} °C, {fmt(v['air_rh'])} % RH, {fmt(pressure / 1000, 2)} kPa: "
                   f"density {fmt(rho, 4)} kg/m³, cp {fmt(cp)} J/kg·K")
            r.ref(psychro.REFERENCE)
        else:
            rho, cp = STANDARD_AIR_DENSITY, CP_AIR * 1000
            r.assume("Standard air: density 1.204 kg/m³, cp 1.006 kJ/kg·K (the basis of the familiar 1.08 factor in "
                     "CFM = BTU/h ÷ (1.08 × ΔT °F)). Use Engineering mode for your actual air conditions and altitude.")
        flow = v["sensible"] / (rho * cp * v["dt"])
        r.formula("Airflow = sensible load ÷ (density × specific heat × ΔT)")
        r.formula("Imperial form for standard air: CFM = sensible BTU/h ÷ (1.08 × ΔT °F)")
        r.step(f"Airflow = {fmt(v['sensible'])} W ÷ ({fmt(rho, 4)} × {fmt(cp)} × {fmt(v['dt'])} K) = {fmt(flow, 4)} m³/s")
        r.method = "Sensible heat balance on the supply air."
    elif how == "ach":
        volume = v["volume"]
        flow = volume * v["ach"] / 3600
        r.formula("Airflow = room volume × air changes per hour ÷ 3600  (CFM = ft³ × ACH ÷ 60)")
        r.step(f"Airflow = {fmt(volume)} m³ × {fmt(v['ach'])} ÷ 3600 = {fmt(flow, 4)} m³/s")
        r.method = "Air changes per hour."
    else:
        flow = v["area"] * v["velocity"]
        r.formula("Airflow = duct area × air velocity  (CFM = ft² × FPM)")
        r.step(f"Airflow = {fmt(v['area'], 4)} m² × {fmt(v['velocity'])} m/s = {fmt(flow, 4)} m³/s")
        r.method = "Continuity: flow = area × velocity."
    r.out("flow", "Airflow", flow, "airflow", highlight=True)
    r.ref("ASHRAE Handbook—Fundamentals, Ch. 1 (moist-air properties) and Ch. 18 (supply air quantity)")


cfm = Calculator(
    slug="cfm",
    name="CFM / Airflow Calculator",
    category="Airflow and ventilation",
    summary="Airflow in CFM, m³/h, m³/s and L/s from a sensible load, from air changes, or from duct size and velocity.",
    purpose="Work out how much air a room or duct needs, in every common unit.",
    fields=[
        Field("method", "Calculate from", type="select", default="sensible", section="Method",
              options=(("sensible", "Sensible load and temperature difference"), ("ach", "Room volume and air changes per hour"),
                       ("duct", "Duct area and air velocity"))),
        Field("sensible", "Sensible cooling load", "capacity", "W", minimum=0, exclusive_min=True, maximum=1e9,
              section="Inputs", show_if=("method", "sensible")),
        Field("dt", "Room − supply air temperature difference", "temp_diff", "K", default=11, minimum=0, exclusive_min=True,
              maximum=40, section="Inputs", show_if=("method", "sensible")),
        Field("air_temp", "Supply air temperature", "temperature", "C", default=13, minimum=-20, maximum=60,
              section="Air conditions", show_if=("method", "sensible"), modes=("engineering",)),
        Field("air_rh", "Supply air relative humidity", None, "%", default=90, minimum=0, maximum=100,
              section="Air conditions", show_if=("method", "sensible"), modes=("engineering",)),
        Field("altitude", "Site altitude", "length", "m", default=0, minimum=-400, maximum=5000, section="Air conditions",
              show_if=("method", "sensible"), modes=("engineering",)),
        Field("volume", "Room volume", "volume", "m3", minimum=0, exclusive_min=True, maximum=1e7, section="Inputs",
              show_if=("method", "ach")),
        Field("ach", "Air changes per hour", None, "per hour", minimum=0, exclusive_min=True, maximum=200, section="Inputs",
              show_if=("method", "ach")),
        Field("area", "Duct cross-section area", "area", "m2", minimum=0, exclusive_min=True, maximum=100, section="Inputs",
              show_if=("method", "duct")),
        Field("velocity", "Air velocity", "velocity", "m_s", minimum=0, exclusive_min=True, maximum=50, section="Inputs",
              show_if=("method", "duct")),
    ],
    compute=compute_cfm,
    example={"method": "sensible", "sensible": 4.5, "sensible__unit": "kW", "dt": 11},
    keywords="cfm airflow m3/h l/s supply air duct velocity ach",
)


# ---- Air changes per hour -----------------------------------------------------------------------

def compute_ach(v, r, mode):
    volume = v["length"] * v["width"] * v["height"]
    r.step(f"Room volume = {fmt(v['length'])} × {fmt(v['width'])} × {fmt(v['height'])} = {fmt(volume)} m³")
    r.formula("ACH = airflow (m³/h) ÷ room volume (m³)   (ACH = CFM × 60 ÷ ft³)")
    r.out("volume", "Room volume", volume, "volume")
    r.label = "Engineering Calculation"
    r.method = "Air changes per hour from airflow and room volume."
    found = False
    for key, label in (("supply", "Supply"), ("outdoor", "Outdoor air"), ("exhaust", "Exhaust")):
        if v[key]:
            ach = v[key] * 3600 / volume
            r.out(f"{key}_ach", f"{label} air changes per hour", ach, unit="per hour", digits=1, highlight=key == "supply")
            r.step(f"{label}: {fmt(v[key] * 3600)} m³/h ÷ {fmt(volume)} m³ = {fmt(ach, 2)} ACH")
            found = True
    if v["target"]:
        need = v["target"] * volume / 3600
        r.out("needed", f"Airflow for {fmt(v['target'])} ACH", need, "airflow", highlight=True)
        r.step(f"Required airflow = {fmt(v['target'])} × {fmt(volume)} m³ ÷ 3600 = {fmt(need, 4)} m³/s")
        found = True
    if not found:
        raise InputError("supply", "Enter at least one airflow or a target ACH.")
    r.warn("Required air change rates depend on the use of the space and the applicable standard (e.g. ASHRAE 62.1/170, "
           "NBC India). This calculator does not choose them for you.")
    r.ref("Air change rate definition: ASHRAE Terminology")


ach = Calculator(
    slug="ach",
    name="Air Changes per Hour (ACH) Calculator",
    category="Airflow and ventilation",
    summary="Air changes per hour from supply, outdoor and exhaust airflow, or the airflow needed for a target ACH.",
    purpose="Check how often the air in a room is replaced, or how much air you need for a required rate.",
    fields=[
        Field("length", "Room length", "length", "m", minimum=0, exclusive_min=True, maximum=500, section="Room"),
        Field("width", "Room width", "length", "m", minimum=0, exclusive_min=True, maximum=500, section="Room"),
        Field("height", "Room height", "length", "m", default=3, minimum=0, exclusive_min=True, maximum=50, section="Room"),
        Field("supply", "Supply airflow", "airflow", "m3_h", required=False, minimum=0, maximum=1e3, section="Airflow"),
        Field("outdoor", "Outdoor (fresh) airflow", "airflow", "m3_h", required=False, minimum=0, maximum=1e3, section="Airflow"),
        Field("exhaust", "Exhaust airflow", "airflow", "m3_h", required=False, minimum=0, maximum=1e3, section="Airflow"),
        Field("target", "Target air changes per hour", None, "per hour", required=False, minimum=0, maximum=200, section="Airflow"),
    ],
    compute=compute_ach,
    example={"length": 8, "width": 6, "height": 3, "supply": 1200, "supply__unit": "m3_h", "outdoor": 150,
             "outdoor__unit": "m3_h", "target": 6},
    keywords="ach air changes per hour ventilation room",
)


# ---- Fresh air ----------------------------------------------------------------------------------------

def compute_fresh_air(v, r, mode):
    vbz = v["rp"] * v["people"] + v["ra"] * v["area"]            # L/s
    voz = vbz / v["ez"]
    r.label = "Engineering Calculation"
    r.method = "ASHRAE 62.1 Ventilation Rate Procedure for a single zone: Vbz = Rp·Pz + Ra·Az; Voz = Vbz ÷ Ez."
    r.formula("Breathing-zone outdoor air: Vbz = Rp × Pz + Ra × Az")
    r.formula("Zone outdoor air: Voz = Vbz ÷ Ez")
    r.step(f"Vbz = {fmt(v['rp'])} L/s·person × {fmt(v['people'])} + {fmt(v['ra'])} L/s·m² × {fmt(v['area'])} m² = {fmt(vbz)} L/s")
    r.step(f"Voz = {fmt(vbz)} ÷ {fmt(v['ez'])} = {fmt(voz)} L/s")
    r.out("voz", "Zone outdoor air required (Voz)", voz / 1000, "airflow", highlight=True)
    r.out("vbz", "Breathing-zone outdoor air (Vbz)", vbz / 1000, "airflow")
    exhaust = v["exhaust"] or 0.0
    if exhaust:
        r.out("exhaust", "Exhaust airflow", exhaust, "airflow")
        makeup = max(exhaust - voz / 1000, 0.0)
        r.out("makeup", "Extra make-up air to balance exhaust", makeup, "airflow")
        r.step(f"Make-up air = exhaust {fmt(exhaust * 1000)} L/s − outdoor air {fmt(voz)} L/s = {fmt(makeup * 1000)} L/s (not below 0)")
    if v["load"] == "yes":
        pressure = psychro.pressure_at(v["altitude"])
        out = psychro.state(v["out_db"], pressure, rh=v["out_rh"] / 100, field="out_rh")
        inside = psychro.state(v["in_db"], pressure, rh=v["in_rh"] / 100, field="in_rh")
        flow = max(voz / 1000, exhaust)
        mass = flow / out["v"]
        total = mass * (out["h"] - inside["h"])
        latent = mass * (out["w"] - inside["w"]) * H_FG * 1000
        recovered = total * v["recovery"] / 100
        r.step(f"Outdoor air load: {fmt(mass, 4)} kg/s × ({fmt(out['h'] / 1000)} − {fmt(inside['h'] / 1000)}) kJ/kg = {fmt(total)} W")
        if v["recovery"]:
            r.step(f"Heat recovery {fmt(v['recovery'])} % (applied to total energy) saves {fmt(recovered)} W")
            r.assume("Heat recovery effectiveness is applied to the total (enthalpy) load; for a sensible-only device "
                     "the latent saving would be lower.")
        r.out("oa_load", "Outdoor air cooling load", total - recovered, "capacity", highlight=True)
        r.out("oa_sensible", "of which sensible", (total - latent) * (1 - v["recovery"] / 100), "capacity")
        r.out("oa_latent", "of which latent", latent * (1 - v["recovery"] / 100), "capacity")
        r.ref(psychro.REFERENCE)
    r.assume("Rp, Ra and Ez are your inputs: take them from the standard that applies to the space "
             "(e.g. ASHRAE 62.1 Table 6-1 and Table 6-2, or NBC India Part 8).")
    r.warn("Single-zone method only. Multi-zone systems need the system ventilation efficiency calculation of ASHRAE 62.1.")
    r.ref("ANSI/ASHRAE Standard 62.1, Ventilation Rate Procedure (equations 6-1 and 6-2)")


fresh_air = Calculator(
    slug="fresh-air",
    name="Fresh Air & Exhaust Calculator",
    category="Airflow and ventilation",
    summary="Outdoor air needed for people and floor area (ASHRAE 62.1 method), make-up air, and the cooling load of that air.",
    purpose="Work out the fresh air a space needs and how much cooling it adds.",
    fields=[
        Field("people", "Number of people (Pz)", None, "people", minimum=0, maximum=1e5, type="integer", section="Space"),
        Field("area", "Floor area (Az)", "area", "m2", minimum=0, maximum=1e6, section="Space"),
        Field("rp", "Outdoor air per person (Rp)", "flow_per_person", "L_s", minimum=0, maximum=50, section="Space",
              help="From ASHRAE 62.1 Table 6-1 for your space type (e.g. office space 2.5 L/s per person)."),
        Field("ra", "Outdoor air per floor area (Ra)", "flow_per_area", "L_s_m2", minimum=0, maximum=10, section="Space",
              help="From ASHRAE 62.1 Table 6-1 (e.g. office space 0.3 L/s per m²)."),
        Field("ez", "Air distribution effectiveness (Ez)", None, "0–1.2", default=1.0, minimum=0.5, maximum=1.2, section="Space",
              help="1.0 for ceiling supply of cool air (ASHRAE 62.1 Table 6-4)."),
        Field("exhaust", "Exhaust airflow (toilets, kitchen, process)", "airflow", "L_s", required=False, default=0, minimum=0,
              maximum=1e3, section="Exhaust"),
        Field("load", "Also calculate the cooling load of this air?", type="select", default="no", section="Cooling load",
              options=(("no", "No"), ("yes", "Yes"))),
        Field("out_db", "Outdoor dry-bulb", "temperature", "C", minimum=-10, maximum=55, section="Cooling load", show_if=("load", "yes")),
        Field("out_rh", "Outdoor relative humidity", None, "%", minimum=0, maximum=100, section="Cooling load", show_if=("load", "yes")),
        Field("in_db", "Indoor dry-bulb", "temperature", "C", default=24, minimum=10, maximum=35, section="Cooling load", show_if=("load", "yes")),
        Field("in_rh", "Indoor relative humidity", None, "%", default=50, minimum=10, maximum=90, section="Cooling load", show_if=("load", "yes")),
        Field("altitude", "Site altitude", "length", "m", default=0, minimum=-400, maximum=5000, section="Cooling load", show_if=("load", "yes")),
        Field("recovery", "Heat recovery effectiveness", None, "%", default=0, minimum=0, maximum=90, section="Cooling load",
              show_if=("load", "yes")),
    ],
    compute=compute_fresh_air,
    example={"people": 20, "area": 150, "rp": 2.5, "ra": 0.3, "ez": 1.0, "exhaust": 100, "load": "yes",
             "out_db": 40, "out_rh": 30, "in_db": 24, "in_rh": 50, "altitude": 500, "recovery": 0},
    keywords="fresh air outdoor air ventilation ashrae 62.1 exhaust makeup",
)


# ---- Condensate --------------------------------------------------------------------------------------

def compute_condensate(v, r, mode):
    pressure = psychro.pressure_at(v["altitude"])
    entering = read_state(v, "in", pressure)
    leaving = read_state(v, "out", pressure)
    if leaving["w"] >= entering["w"]:
        raise InputError("out_db", "Leaving air must be drier than entering air for water to condense.")
    mass_air = v["airflow"] / entering["v"]
    water = mass_air * (entering["w"] - leaving["w"])            # kg/s per unit
    per_hour = water * 3600
    units = int(v["units"])
    r.label = "Engineering Calculation"
    r.method = "Moisture balance across the cooling coil: condensate = dry-air mass flow × drop in humidity ratio."
    r.formula("Condensate = ṁ_dry air × (W_in − W_out)")
    r.step(f"Dry-air mass flow = {fmt(v['airflow'], 4)} m³/s ÷ {fmt(entering['v'], 4)} m³/kg = {fmt(mass_air, 4)} kg/s")
    r.step(f"Condensate = {fmt(mass_air, 4)} × ({fmt(entering['w'], 5)} − {fmt(leaving['w'], 5)}) = {fmt(water * 1000, 3)} g/s "
           f"= {fmt(per_hour)} kg/h per unit")
    r.out("per_unit", "Condensate per unit", per_hour, unit="litres/hour", digits=2, highlight=True)
    r.out("total", f"Total for {units} unit(s)", per_hour * units, unit="litres/hour", digits=2, highlight=True)
    r.out("day", f"Per day ({fmt(v['hours'])} h of running)", per_hour * units * v["hours"], unit="litres/day", digits=1)
    r.assume("Condensate density taken as 1 kg per litre. Peak rate at the entered conditions; actual rates vary with load.")
    r.warn("Drain pipe size, slope and traps must follow the manufacturer's instructions and the plumbing code; "
           "this calculator gives the water quantity only.")
    r.ref(psychro.REFERENCE)


condensate = Calculator(
    slug="condensate",
    name="Condensate Drain Calculator",
    category="Installation",
    summary="How much water an AC coil drains, per unit, per hour and per day, from the air entering and leaving the coil.",
    purpose="Plan condensate drainage and drain pumps with the real amount of water.",
    fields=[
        ALTITUDE,
        Field("airflow", "Airflow through the coil", "airflow", "m3_h", minimum=0, exclusive_min=True, maximum=1e3, section="Air"),
        *humidity_fields("in", "Entering air", "Entering air"),
        *humidity_fields("out", "Leaving air", "Leaving air"),
        Field("units", "Number of indoor units", None, "units", default=1, minimum=1, maximum=1000, type="integer", section="Running"),
        Field("hours", "Running hours per day", None, "h", default=8, minimum=0, maximum=24, section="Running"),
    ],
    compute=compute_condensate,
    example={"altitude": 500, "airflow": 1100, "airflow__unit": "m3_h", "in_db": 26, "in_by": "rh", "in_rh": 55,
             "out_db": 13, "out_by": "rh", "out_rh": 95, "units": 4, "hours": 10},
    keywords="condensate drain water litres coil",
)
