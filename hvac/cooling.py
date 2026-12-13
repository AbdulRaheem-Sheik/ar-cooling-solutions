"""Cooling and capacity: room heat load and AC tonnage."""

from .core import ASHRAE_FUNDAMENTALS, CP_AIR, Calculator, Field, InputError, fmt, next_size
from . import psychro
from .reference import (
    ACTIVITIES, GLASS, HO_SUMMER, NOMINAL_TR, ROOF_LONGWAVE_CORRECTION, WALLS, catalogue_for_tr,
)

H_FG_0C = 2501.0   # kJ/kg, latent heat of vaporisation of water at 0 °C (ASHRAE Fundamentals Ch. 1)

# ---- Room heat load ---------------------------------------------------------------------

ROOM_FIELDS = [
    Field("length", "Room length", "length", "m", required=True, minimum=0, exclusive_min=True, maximum=500, section="Room"),
    Field("width", "Room width", "length", "m", required=True, minimum=0, exclusive_min=True, maximum=500, section="Room"),
    Field("height", "Ceiling height", "length", "m", default=3.0, minimum=1.5, maximum=30, section="Room"),

    Field("outdoor_db", "Outdoor design dry-bulb", "temperature", "C", minimum=-10, maximum=55, section="Design conditions",
          help="The design summer temperature for your city (e.g. from ISHRAE or ASHRAE climatic data), not today's weather."),
    Field("outdoor_humidity", "Outdoor humidity given as", type="select", default="rh",
          options=(("rh", "Relative humidity"), ("wb", "Wet-bulb temperature")), section="Design conditions"),
    Field("outdoor_rh", "Outdoor relative humidity", None, "%", minimum=0, maximum=100, section="Design conditions",
          show_if=("outdoor_humidity", "rh")),
    Field("outdoor_wb", "Outdoor design wet-bulb", "temperature", "C", minimum=-10, maximum=40, section="Design conditions",
          show_if=("outdoor_humidity", "wb")),
    Field("indoor_db", "Indoor design temperature", "temperature", "C", default=24, minimum=16, maximum=32, section="Design conditions"),
    Field("indoor_rh", "Indoor relative humidity", None, "%", default=50, minimum=20, maximum=80, section="Design conditions"),
    Field("altitude", "Site altitude", "length", "m", default=0, minimum=-400, maximum=5000, section="Design conditions",
          help="Height above sea level, used for air density (Hyderabad is roughly 500 m)."),

    Field("wall_area", "Outside wall area (gross)", "area", "m2", default=0, minimum=0, maximum=10000, section="Walls",
          help="Area of walls facing outdoors, including windows (they're subtracted). Leave 0 for an inside room."),
    Field("wall_type", "Wall construction", type="select", default="brick_250",
          options=tuple((key, f"{w['label']} (U {w['u']})") for key, w in WALLS.items()) + (("custom", "Other: enter U-value"),),
          section="Walls"),
    Field("wall_u", "Wall U-value", "u_value", "W_m2K", minimum=0.05, maximum=10, section="Walls", show_if=("wall_type", "custom"),
          help="Overall heat transmittance of the wall, including surface films."),
    Field("wall_irradiance", "Solar radiation on walls (average)", "irradiance", "W_m2", default=0, minimum=0, maximum=1200,
          section="Walls", modes=("engineering",), help="Leave 0 to ignore sun on walls. Use solar data for the orientation and month."),
    Field("wall_absorptance", "Wall solar absorptance", None, "0–1", default=0.7, minimum=0, maximum=1, section="Walls",
          modes=("engineering",), help="About 0.4 for white paint up to 0.9 for dark surfaces."),

    Field("roof_exposed", "Roof exposed to the sun?", type="select", default="no",
          options=(("no", "No: floor above is air-conditioned or shaded"), ("yes", "Yes: top floor / exposed roof")), section="Roof"),
    Field("roof_u", "Roof U-value", "u_value", "W_m2K", minimum=0.05, maximum=10, section="Roof", show_if=("roof_exposed", "yes"),
          help="From your architect, or the BMTPC / ECBC tables for your roof build-up."),
    Field("roof_irradiance", "Solar radiation on the roof", "irradiance", "W_m2", default=900, minimum=0, maximum=1200,
          section="Roof", show_if=("roof_exposed", "yes"),
          help="Peak sun on a flat roof. 900 W/m² is an assumed clear-sky summer value; use solar data for your site where available."),
    Field("roof_absorptance", "Roof solar absorptance", None, "0–1", default=0.7, minimum=0, maximum=1, section="Roof",
          show_if=("roof_exposed", "yes"), help="About 0.3 for white reflective coating up to 0.9 for dark concrete."),

    Field("window_area", "Window glass area", "area", "m2", default=0, minimum=0, maximum=10000, section="Windows"),
    Field("glass_type", "Glass", type="select", default="single_clear",
          options=tuple((key, g["label"]) for key, g in GLASS.items()) + (("custom", "Other: enter U-value and SHGC"),), section="Windows"),
    Field("window_u", "Window U-value", "u_value", "W_m2K", minimum=0.3, maximum=10, section="Windows", show_if=("glass_type", "custom")),
    Field("window_shgc", "Window SHGC", None, "0–1", minimum=0, maximum=1, section="Windows", show_if=("glass_type", "custom"),
          help="Solar heat gain coefficient of the whole window, from the glass maker."),
    Field("window_irradiance", "Solar radiation on the windows", "irradiance", "W_m2", default=400, minimum=0, maximum=1200,
          section="Windows", help="Peak sun on the glass. 400 W/m² is an assumption; use 0 for windows that never get direct sun."),
    Field("shading_factor", "Shading factor", None, "0–1", default=1.0, minimum=0, maximum=1, section="Windows",
          help="Share of the sun that reaches the glass: 1 = no shading, 0.5 = half blocked by sunshades or blinds."),

    Field("occupants", "Number of people", None, "people", default=2, minimum=0, maximum=10000, type="integer", section="People & equipment"),
    Field("activity", "Activity", type="select", default="office",
          options=tuple((key, a["label"]) for key, a in ACTIVITIES.items()) + (("custom", "Other: enter heat per person"),),
          section="People & equipment"),
    Field("person_sensible", "Sensible heat per person", "capacity", "W", minimum=0, maximum=1000, section="People & equipment",
          show_if=("activity", "custom")),
    Field("person_latent", "Latent heat per person", "capacity", "W", minimum=0, maximum=1000, section="People & equipment",
          show_if=("activity", "custom")),
    Field("lighting", "Lighting (total watts)", "capacity", "W", default=0, minimum=0, maximum=1e7, section="People & equipment"),
    Field("equipment", "Equipment (total watts)", "capacity", "W", default=0, minimum=0, maximum=1e8, section="People & equipment",
          help="TVs, computers, fridges and so on, as their actual running power."),
    Field("equipment_factor", "Equipment usage factor", None, "0–1", default=1.0, minimum=0, maximum=1, section="People & equipment",
          help="Share of the equipment's rated power that is actually running and heating the room at the peak hour."),
    Field("process", "Process / other sensible heat", "capacity", "W", default=0, minimum=0, maximum=1e8, section="People & equipment",
          modes=("engineering",), help="Machines, ovens or other heat sources in the room (commercial and industrial spaces)."),

    Field("fresh_air", "Fresh (outdoor) air supplied", "airflow", "L_s", default=0, minimum=0, maximum=1e5, section="Air",
          help="Outdoor air brought in by the system. Use the Fresh Air calculator to work it out."),
    Field("infiltration_ach", "Infiltration (air leaking in)", None, "air changes/h", default=0.5, minimum=0, maximum=10,
          section="Air", help="0.5 per hour is an assumption for a closed room; leaky rooms or frequent door opening are higher."),
    Field("supply_dt", "Supply air temperature difference", "temp_diff", "K", default=11, minimum=4, maximum=20, section="Air",
          help="Room temperature minus supply air temperature; used for the supply airflow."),
    Field("margin", "Safety margin", None, "%", default=0, minimum=0, maximum=50, section="Air",
          help="Optional extra allowance, shown separately. Nothing else is added without being listed."),
]


def compute_room_load(v, r, mode):
    pressure = psychro.pressure_at(v["altitude"])
    outdoor = psychro.state(v["outdoor_db"], pressure, field="outdoor_rh" if v["outdoor_humidity"] == "rh" else "outdoor_wb",
                            rh=v["outdoor_rh"] / 100 if v["outdoor_humidity"] == "rh" else None,
                            wb=v["outdoor_wb"] if v["outdoor_humidity"] == "wb" else None)
    indoor = psychro.state(v["indoor_db"], pressure, rh=v["indoor_rh"] / 100, field="indoor_rh")
    to, ti = outdoor["db"], indoor["db"]
    dt = to - ti
    floor = v["length"] * v["width"]
    volume = floor * v["height"]
    if v["window_area"] > v["wall_area"] > 0:
        raise InputError("window_area", "Window area can't be larger than the outside wall area.")
    wall_net = max(v["wall_area"] - v["window_area"], 0.0)

    r.method = ("Steady-state heat balance: conduction U·A·ΔT (sol-air temperature for sunlit roofs"
                + (" and walls" if mode == "engineering" else "") + "), glass solar gain A·SHGC·I, internal gains, "
                "and outdoor air by enthalpy difference.")
    r.label = "Preliminary Estimate" if mode == "quick" else "Engineering Calculation"
    r.ref(f"{ASHRAE_FUNDAMENTALS}, Ch. 18 Nonresidential Cooling and Heating Load Calculations (heat balance, sol-air temperature, occupant gains)")
    r.ref(psychro.REFERENCE)

    rows = []

    def add(name, sensible, latent=0.0):
        rows.append([name, sensible, latent])

    # Walls
    wall_u = v["wall_u"] if v["wall_type"] == "custom" else WALLS[v["wall_type"]]["u"]
    if v["wall_type"] != "custom":
        r.ref(WALLS[v["wall_type"]]["source"])
    wall_t = to
    if mode == "engineering" and v["wall_irradiance"]:
        wall_t = to + v["wall_absorptance"] * v["wall_irradiance"] / HO_SUMMER
        r.step(f"Wall sol-air temperature = {fmt(to)} + {fmt(v['wall_absorptance'])} × {fmt(v['wall_irradiance'])} ÷ {HO_SUMMER} = {fmt(wall_t)} °C")
    q_wall = wall_u * wall_net * (wall_t - ti)
    add("Walls", q_wall)
    if wall_net:
        r.step(f"Walls: U {fmt(wall_u)} × net area {fmt(wall_net)} m² (gross {fmt(v['wall_area'])} − windows {fmt(v['window_area'])}) "
               f"× ({fmt(wall_t)} − {fmt(ti)}) K = {fmt(q_wall)} W")

    # Roof
    q_roof = 0.0
    if v["roof_exposed"] == "yes":
        sol_air = to + v["roof_absorptance"] * v["roof_irradiance"] / HO_SUMMER - ROOF_LONGWAVE_CORRECTION
        q_roof = v["roof_u"] * floor * (sol_air - ti)
        r.step(f"Roof sol-air temperature = {fmt(to)} + {fmt(v['roof_absorptance'])} × {fmt(v['roof_irradiance'])} ÷ {HO_SUMMER} "
               f"− {ROOF_LONGWAVE_CORRECTION} = {fmt(sol_air)} °C")
        r.step(f"Roof: U {fmt(v['roof_u'])} × {fmt(floor)} m² × ({fmt(sol_air)} − {fmt(ti)}) K = {fmt(q_roof)} W")
        r.assume(f"Sunlit surfaces: outside surface coefficient h_o = {HO_SUMMER} W/m²·K; long-wave correction "
                 f"{ROOF_LONGWAVE_CORRECTION} K for the roof, 0 for walls ({ASHRAE_FUNDAMENTALS}, Ch. 18).")
    add("Roof", q_roof)

    # Windows
    if v["glass_type"] == "custom":
        win_u, shgc = v["window_u"], v["window_shgc"]
        if v["window_area"] and (win_u is None or shgc is None):
            raise InputError("window_u", "Enter the window U-value and SHGC.")
    else:
        win_u, shgc = GLASS[v["glass_type"]]["u"], GLASS[v["glass_type"]]["shgc"]
        if v["window_area"]:
            r.ref(GLASS[v["glass_type"]]["source"])
    q_win_cond = (win_u or 0) * v["window_area"] * dt
    q_win_solar = v["window_area"] * (shgc or 0) * v["window_irradiance"] * v["shading_factor"]
    add("Window conduction", q_win_cond)
    add("Window solar gain", q_win_solar)
    if v["window_area"]:
        r.step(f"Window conduction: U {fmt(win_u)} × {fmt(v['window_area'])} m² × {fmt(dt)} K = {fmt(q_win_cond)} W")
        r.step(f"Window solar: {fmt(v['window_area'])} m² × SHGC {fmt(shgc)} × {fmt(v['window_irradiance'])} W/m² "
               f"× shading {fmt(v['shading_factor'])} = {fmt(q_win_solar)} W")

    # People
    if v["activity"] == "custom":
        per_s, per_l = v["person_sensible"], v["person_latent"]
    else:
        per_s, per_l = ACTIVITIES[v["activity"]]["sensible"], ACTIVITIES[v["activity"]]["latent"]
        if v["occupants"]:
            r.ref(ACTIVITIES[v["activity"]]["source"])
    n = int(v["occupants"])
    add("People", n * per_s, n * per_l)
    if n:
        r.step(f"People: {n} × {fmt(per_s)} W sensible = {fmt(n * per_s)} W; {n} × {fmt(per_l)} W latent = {fmt(n * per_l)} W")

    # Internal gains
    q_equip = v["equipment"] * v["equipment_factor"]
    add("Lighting", v["lighting"])
    add("Equipment", q_equip)
    if v["equipment"]:
        r.step(f"Equipment: {fmt(v['equipment'])} W × usage {fmt(v['equipment_factor'])} = {fmt(q_equip)} W")
    if mode == "engineering":
        add("Process / other", v["process"] or 0.0)
    r.assume("All lighting power becomes room heat at the peak hour (no heat removed by return-air light fittings).")

    # Outdoor air: total from enthalpy difference, latent from moisture difference, sensible the rest,
    # so the outdoor air is counted once.
    infil_flow = v["infiltration_ach"] * volume / 3600
    fresh_flow = v["fresh_air"]
    for name, flow in (("Fresh air", fresh_flow), ("Infiltration", infil_flow)):
        mass = flow / outdoor["v"]                                 # kg dry air / s
        total = mass * (outdoor["h"] - indoor["h"])                # W
        latent = mass * (outdoor["w"] - indoor["w"]) * H_FG_0C * 1000
        add(name, total - latent, latent)
        if flow:
            r.step(f"{name}: {fmt(flow * 1000)} L/s ÷ {fmt(outdoor['v'], 4)} m³/kg = {fmt(mass, 4)} kg/s; "
                   f"total = {fmt(mass, 4)} × ({fmt(outdoor['h'] / 1000)} − {fmt(indoor['h'] / 1000)}) kJ/kg = {fmt(total)} W, "
                   f"latent = {fmt(mass, 4)} × ({fmt(outdoor['w'], 5)} − {fmt(indoor['w'], 5)}) × {H_FG_0C} kJ/kg = {fmt(latent)} W")
    r.step(f"Infiltration airflow = {fmt(v['infiltration_ach'])} ACH × {fmt(volume)} m³ ÷ 3600 = {fmt(infil_flow * 1000)} L/s")

    sensible = sum(row[1] for row in rows)
    latent = sum(row[2] for row in rows)
    total = sensible + latent
    if total <= 0:
        raise InputError("outdoor_db", "These inputs give no cooling load (the room loses heat). Please check the temperatures.")
    with_margin = total * (1 + v["margin"] / 100)

    r.formula("Conduction: Q = U × A × ΔT   (ΔT from the sol-air temperature for sunlit surfaces)")
    r.formula("Sol-air temperature: T_sa = T_o + α × I ÷ h_o − ε·ΔR ÷ h_o")
    r.formula("Glass solar gain: Q = A × SHGC × I × shading factor")
    r.formula("Outdoor air: Q_total = ṁ × (h_out − h_in);  Q_latent = ṁ × (W_out − W_in) × h_fg;  Q_sensible = Q_total − Q_latent")
    r.formula("Capacity in TR = total load (W) ÷ 3,516.85")

    r.table("Heat gain breakdown", ["Source", "Sensible (W)", "Latent (W)", "Total (W)", "Share"],
            [[name, fmt(s, 0), fmt(l, 0), fmt(s + l, 0), f"{(s + l) / total * 100:.1f} %"] for name, s, l in rows if s or l])

    r.out("total", "Total cooling load", total, "capacity", highlight=True)
    if v["margin"]:
        r.out("total_margin", f"With {fmt(v['margin'])} % safety margin", with_margin, "capacity", highlight=True)
    r.out("sensible", "Total sensible load", sensible, "capacity")
    r.out("latent", "Total latent load", latent, "capacity")
    r.out("shf", "Sensible heat factor (SHF)", sensible / total, digits=2)
    design = with_margin
    tr = design / 3516.8528420667
    nominal = next_size(tr, NOMINAL_TR)
    r.out("nominal", "Next common nominal AC size", f"{fmt(nominal, 2).rstrip('0').rstrip('.')} TR" if nominal else "Above 60 TR: split across several units",
          note="Nominal ratings are at the maker's rated conditions; check the unit's capacity at your design outdoor temperature.")

    matches = catalogue_for_tr(tr)
    if matches:
        r.table("AC types in our range that cover this capacity", ["Type", "Our capacity range"],
                [[{"text": m["name"], "href": m["url"]}, m["capacity"]] for m in matches])

    # Supply air needed to carry the sensible load at the chosen supply temperature difference.
    cp_moist = (CP_AIR + 1.86 * indoor["w"]) * 1000
    supply = sensible / (indoor["rho"] * cp_moist * v["supply_dt"])
    r.out("supply", "Supply airflow", supply, "airflow")
    r.step(f"Supply airflow = {fmt(sensible)} W ÷ ({fmt(indoor['rho'], 3)} kg/m³ × {fmt(cp_moist)} J/kg·K × {fmt(v['supply_dt'])} K) "
           f"= {fmt(supply * 1000)} L/s")
    r.out("floor_area", "Floor area", floor, "area")
    r.out("density", "Load per floor area", total / floor, unit="W/m²")
    if v["margin"]:
        r.step(f"Safety margin: {fmt(total)} W × (1 + {fmt(v['margin'])} %) = {fmt(with_margin)} W")

    r.assume(f"Outdoor air density and enthalpy at {fmt(pressure / 1000)} kPa (standard atmosphere at {fmt(v['altitude'])} m).")
    r.assume("Steady state at the peak hour: the delay and damping of heat by heavy walls and roofs is not modelled, "
             "which tends to overstate the load of heavy construction.")
    if v["roof_exposed"] == "yes" or v["window_area"]:
        r.warn("Solar radiation values are inputs, not looked-up data. For design, use solar data for the site, orientation and month.")
    if v["equipment"] and v["equipment_factor"] == 1:
        r.warn("Equipment usage factor is 1: rated (nameplate) power usually overstates the heat equipment gives off.")
    if dt <= 0:
        r.warn("Outdoor temperature is not above indoor: conduction through walls and windows reduces the load.")
    r.warn("Peak loads of different rooms rarely happen at the same hour. Adding room peaks overstates a central system's capacity.")
    r.warn("This is a single room/zone estimate. Final equipment selection needs the manufacturer's performance data.")


room_heat_load = Calculator(
    slug="room-heat-load",
    name="Room Heat Load Calculator",
    category="Cooling and capacity",
    summary="Cooling load of a room or zone from its walls, roof, windows, people, lights, equipment and fresh air.",
    purpose="Size the AC for a home, office, shop or small commercial or industrial space, and see where the heat comes from.",
    fields=ROOM_FIELDS,
    compute=compute_room_load,
    example={"length": 6, "width": 5, "height": 3, "outdoor_db": 40, "outdoor_humidity": "rh", "outdoor_rh": 30,
             "indoor_db": 24, "indoor_rh": 50, "altitude": 500, "wall_area": 33, "wall_type": "brick_250",
             "roof_exposed": "yes", "roof_u": 2.5, "roof_irradiance": 900, "roof_absorptance": 0.7,
             "window_area": 4, "glass_type": "single_clear", "window_irradiance": 400, "shading_factor": 0.7,
             "occupants": 4, "activity": "office", "lighting": 200, "equipment": 800, "equipment_factor": 0.75,
             "fresh_air": 30, "infiltration_ach": 0.5, "supply_dt": 11, "margin": 0},
    keywords="heat load cooling load tonnage room office residential commercial industrial btu",
)


# ---- AC tonnage ------------------------------------------------------------------------------

def compute_tonnage(v, r, mode):
    if v["load_input"] == "split":
        sensible, latent = v["sensible"], v["latent"]
        load = sensible + latent
        r.step(f"Total load = sensible {fmt(sensible)} W + latent {fmt(latent)} W = {fmt(load)} W")
        r.out("shf", "Sensible heat factor (SHF)", sensible / load, digits=2)
    else:
        load = v["load"]
    if load <= 0:
        raise InputError("load" if v["load_input"] == "total" else "sensible", "The cooling load must be more than zero.")
    design = load * (1 + v["margin"] / 100)
    tr = design / 3516.8528420667
    r.label = "Engineering Calculation"
    r.method = "Unit conversion of a calculated cooling load to refrigeration tons, with an optional visible margin."
    r.formula("TR = cooling load (BTU/h) ÷ 12,000")
    r.formula("TR = cooling load (kW) ÷ 3.51685")
    if v["margin"]:
        r.step(f"With {fmt(v['margin'])} % margin: {fmt(load)} W × {fmt(1 + v['margin'] / 100, 2)} = {fmt(design)} W")
    r.step(f"{fmt(design)} W ÷ 3,516.85 W/TR = {fmt(tr, 3)} TR  (= {fmt(design / 0.29307107017)} BTU/h ÷ 12,000)")
    r.out("tr", "Required capacity", design, "capacity", highlight=True)
    nominal = next_size(tr, NOMINAL_TR)
    r.out("nominal", "Next common nominal size", f"{fmt(nominal, 2).rstrip('0').rstrip('.')} TR" if nominal
          else "Above 60 TR: several units or a central plant", highlight=True)
    matches = catalogue_for_tr(tr)
    if matches:
        r.table("AC types in our range that cover this capacity", ["Type", "Our capacity range"],
                [[{"text": m["name"], "href": m["url"]}, m["capacity"]] for m in matches])
    r.assume("1 TR = 12,000 BTU/h = 3.51685 kW (exact by definition of the refrigeration ton).")
    r.warn("Nominal capacity is at the manufacturer's rating conditions. At higher outdoor temperatures the real capacity is lower: "
           "check the manufacturer's performance table at your design conditions.")
    r.warn("For a load estimate from room details, use the Room Heat Load Calculator first.")
    r.ref("Refrigeration ton definition: 12,000 BTU/h (ASHRAE Terminology)")


ac_tonnage = Calculator(
    slug="ac-tonnage",
    name="AC Tonnage Calculator",
    category="Cooling and capacity",
    summary="Convert a cooling load into tons (TR), find the next standard AC size and the AC types that fit.",
    purpose="Turn a heat load into an AC size and see which of our AC types come in that capacity.",
    fields=[
        Field("load_input", "Cooling load given as", type="select", default="total",
              options=(("total", "Total cooling load"), ("split", "Sensible and latent loads")), section="Cooling load"),
        Field("load", "Total cooling load", "capacity", "W", minimum=0, exclusive_min=True, maximum=1e9, section="Cooling load",
              show_if=("load_input", "total")),
        Field("sensible", "Sensible load", "capacity", "W", minimum=0, maximum=1e9, section="Cooling load", show_if=("load_input", "split")),
        Field("latent", "Latent load", "capacity", "W", minimum=-1e8, maximum=1e9, section="Cooling load", show_if=("load_input", "split")),
        Field("margin", "Safety margin", None, "%", default=0, minimum=0, maximum=50, section="Cooling load"),
    ],
    compute=compute_tonnage,
    example={"load_input": "total", "load": "5.6", "load__unit": "kW", "margin": 10},
    keywords="ton tr btu kw ac size capacity split window cassette",
)
