"""Chilled water: flow, pipe size, pipe friction, pump, chiller capacity, cooling tower."""

import math

from .core import G, Calculator, Field, InputError, fmt, friction_factor, next_size, reynolds
from .reference import ASME, H_FG_30C, IEC_MOTOR_KW, IEC_MOTORS, ROUGHNESS, SCH40, WATER, WATER_SOURCE

PIPE_REF = "Darcy-Weisbach equation with the Colebrook friction factor (ASHRAE Handbook—Fundamentals, Ch. 22 Pipe Design)"
TR = 3516.8528420667


def fluid_fields(modes=("engineering",)):
    """Water properties; Engineering mode lets the user enter them (e.g. for glycol, from the supplier's data)."""
    return [
        Field("density", "Fluid density", "density", "kg_m3", default=WATER["density"], minimum=500, maximum=2000,
              section="Fluid", modes=modes, help=f"Water at {WATER['at']}: {WATER['density']} kg/m³."),
        Field("cp", "Fluid specific heat", "specific_heat", "kJ_kgK", default=WATER["cp"], minimum=1, maximum=5,
              section="Fluid", modes=modes, help=f"Water: {WATER['cp']} kJ/kg·K."),
        Field("viscosity", "Fluid viscosity", "viscosity", "mPa_s", default=WATER["viscosity"], minimum=0.1, maximum=100,
              section="Fluid", modes=modes, help=f"Water at {WATER['at']}: {WATER['viscosity']} mPa·s."),
    ]


def fluid(v, r):
    rho = v.get("density") or WATER["density"]
    cp = v.get("cp") or WATER["cp"]
    mu = (v.get("viscosity") or WATER["viscosity"]) / 1000
    if v.get("density") is None or rho == WATER["density"]:
        r.assume(f"Fluid is water at {WATER['at']}: density {WATER['density']} kg/m³, cp {WATER['cp']} kJ/kg·K, "
                 f"viscosity {WATER['viscosity']} mPa·s.")
        r.ref(WATER_SOURCE)
    else:
        r.assume(f"Fluid properties as entered: density {fmt(rho)} kg/m³, cp {fmt(cp)} kJ/kg·K, viscosity {fmt(mu * 1000, 3)} mPa·s.")
    return rho, cp, mu


def sch40():
    return [(name, (od - 2 * wall) / 1000) for name, od, wall in SCH40]


def pipe_loss(flow, d, rho, mu, eps):
    area = math.pi * d ** 2 / 4
    vel = flow / area
    re = reynolds(vel, d, rho, mu)
    f = friction_factor(re, eps / d)
    return f / d * rho * vel ** 2 / 2, vel, re, f


ROUGH_OPTIONS = tuple((k, f"{label} ({eps * 1000:g} mm)") for k, (label, eps, _) in ROUGHNESS.items() if k != "galvanised")


# ---- Chilled water flow ------------------------------------------------------------------------

def compute_flow(v, r, mode):
    rho, cp, _ = fluid(v, r)
    flow = v["load"] / (rho * cp * 1000 * v["dt"])
    r.label = "Engineering Calculation"
    r.method = "Heat balance on the water: load = mass flow × specific heat × temperature difference."
    r.formula("Flow = load ÷ (ρ × cp × ΔT)")
    r.formula("Imperial rule (water): GPM = BTU/h ÷ (500 × ΔT °F);  about 2.4 GPM per TR at 10 °F ΔT")
    r.step(f"Flow = {fmt(v['load'])} W ÷ ({fmt(rho)} × {fmt(cp * 1000)} × {fmt(v['dt'])}) = {fmt(flow * 1000, 3)} L/s")
    r.out("flow", "Water flow", flow, "waterflow", highlight=True)
    r.out("per_tr", "Flow per TR", flow / (v["load"] / TR) * 1000, unit="L/s per TR", digits=3)
    if v["supply"] is not None:
        r.out("return", "Return water temperature", v["supply"] + v["dt"], "temperature")
    r.ref("Sensible heat equation for water (ASHRAE Handbook—HVAC Systems and Equipment, hydronic systems)")


chilled_water_flow = Calculator(
    slug="chilled-water-flow",
    name="Chilled Water Flow Calculator",
    category="Chilled water",
    summary="Chilled or condenser water flow (m³/h, L/s, GPM) from the cooling load and water temperature difference.",
    purpose="Find the water flow a chiller, AHU or FCU coil needs.",
    fields=[
        Field("load", "Cooling load", "capacity", "TR", minimum=0, exclusive_min=True, maximum=1e9),
        Field("dt", "Water temperature difference (ΔT)", "temp_diff", "K", default=5.5, minimum=0, exclusive_min=True,
              maximum=30, help="Return minus supply temperature."),
        Field("supply", "Supply water temperature (optional)", "temperature", "C", required=False, minimum=-10, maximum=60),
        *fluid_fields(),
    ],
    compute=compute_flow,
    example={"load": 100, "load__unit": "TR", "dt": 5.5, "supply": 7},
    keywords="chilled water flow gpm m3/h delta t chiller coil",
)


# ---- Pipe size -----------------------------------------------------------------------------------

def compute_pipe_size(v, r, mode):
    rho, _, mu = fluid(v, r)
    _, eps, eps_ref = ROUGHNESS["steel_pipe"]
    r.ref(ASME)
    r.ref(eps_ref)
    r.ref(PIPE_REF)
    q = v["flow"]
    rows, chosen = [], None
    for name, d in sch40():
        dp, vel, re, _ = pipe_loss(q, d, rho, mu, eps)
        ok = (v["max_velocity"] is None or vel <= v["max_velocity"]) and (v["max_friction"] is None or dp <= v["max_friction"])
        if ok and chosen is None:
            chosen = (name, d, dp, vel, re)
        if 0.05 < vel < 15:
            rows.append([name, fmt(d * 1000, 1), fmt(vel, 2), fmt(dp, 0), "✓" if ok else ""])
    if v["max_velocity"] is None and v["max_friction"] is None:
        raise InputError("max_velocity", "Enter a velocity limit, a friction limit, or both.")
    r.label = "Engineering Calculation"
    r.method = "Each Schedule 40 size checked with Darcy-Weisbach; the smallest that meets your limits is chosen."
    r.formula("Velocity V = Q ÷ (π D² ÷ 4);  Δp/L = f ÷ D × ρ × V² ÷ 2")
    r.table("Schedule 40 steel pipe check", ["Size", "Inside dia. (mm)", "Velocity (m/s)", "Friction (Pa/m)", "Meets limits"], rows)
    if not chosen:
        r.warn("No size up to 12\" meets your limits: use several pipes or a larger pipe sized by the designer.")
        r.out("size", "Pipe size", "Above 12\" Schedule 40", highlight=True)
        return
    name, d, dp, vel, re = chosen
    r.step(f"Smallest size meeting the limits: {name} (ID {fmt(d * 1000, 1)} mm), velocity {fmt(vel, 2)} m/s, friction {fmt(dp)} Pa/m")
    r.out("size", "Pipe size (Schedule 40 steel)", name, highlight=True)
    r.out("velocity", "Velocity", vel, "velocity")
    r.out("friction", "Friction loss", dp, "pressure_gradient", highlight=True)
    r.out("head", "Friction head per 100 m", dp * 100 / (rho * G), unit="m of water", digits=2)
    r.assume("Commercial steel pipe, roughness 0.045 mm, Schedule 40 inside diameters. Old pipes get rougher.")
    r.warn("Velocity and friction limits are your design choice (noise, erosion, pump energy); take them from your design standard.")


pipe_size = Calculator(
    slug="pipe-size",
    name="Chilled Water Pipe Size Calculator",
    category="Chilled water",
    summary="Smallest Schedule 40 steel pipe that meets your velocity and friction limits, with every size compared.",
    purpose="Pick chilled or condenser water pipe sizes.",
    fields=[
        Field("flow", "Water flow", "waterflow", "m3_h", minimum=0, exclusive_min=True, maximum=10),
        Field("max_velocity", "Maximum velocity", "velocity", "m_s", required=False, minimum=0.1, maximum=10, section="Limits"),
        Field("max_friction", "Maximum friction loss", "pressure_gradient", "Pa_m", required=False, minimum=1, maximum=5000,
              section="Limits"),
        *fluid_fields(),
    ],
    compute=compute_pipe_size,
    example={"flow": 60, "flow__unit": "m3_h", "max_velocity": 2.4, "max_friction": 400},
    keywords="pipe size chilled water schedule 40 velocity friction",
)


# ---- Pipe friction --------------------------------------------------------------------------------

def compute_pipe_friction(v, r, mode):
    rho, _, mu = fluid(v, r)
    if v["pipe"] == "custom":
        d = v["diameter"]
        if d is None:
            raise InputError("diameter", "Enter the inside diameter.")
    else:
        d = dict(sch40())[v["pipe"]]
        r.ref(ASME)
    label, eps, eps_ref = ROUGHNESS[v["material"]]
    r.ref(eps_ref)
    r.ref(PIPE_REF)
    dp, vel, re, f = pipe_loss(v["flow"], d, rho, mu, eps)
    total_len = v["length"] + (v["fittings"] or 0)
    total = dp * total_len
    r.label = "Engineering Calculation"
    r.method = "Darcy-Weisbach with the Colebrook friction factor."
    r.formula("Re = ρ V D ÷ μ;  1/√f = −2 log₁₀(ε/3.7D + 2.51/(Re √f))")
    r.formula("Δp = f × (L ÷ D) × ρ V² ÷ 2;  head = Δp ÷ (ρ g)")
    r.step(f"Velocity = {fmt(v['flow'], 5)} m³/s ÷ (π × {fmt(d, 4)}² ÷ 4) = {fmt(vel, 3)} m/s")
    r.step(f"Re = {fmt(rho)} × {fmt(vel, 3)} × {fmt(d, 4)} ÷ {mu:.4g} = {fmt(re, 0)};  f = {fmt(f, 5)} (ε = {eps * 1000:g} mm)")
    r.step(f"Δp per metre = {fmt(f, 5)} ÷ {fmt(d, 4)} × {fmt(rho)} × {fmt(vel, 3)}² ÷ 2 = {fmt(dp)} Pa/m")
    r.step(f"Total = {fmt(dp)} Pa/m × {fmt(total_len)} m (pipe {fmt(v['length'])} m + fittings {fmt(v['fittings'] or 0)} m) = {fmt(total)} Pa")
    r.out("total", "Total pressure drop", total, "pressure", highlight=True)
    r.out("head", "Total head loss", total / (rho * G), unit="m of water", digits=2, highlight=True)
    r.out("gradient", "Friction loss per metre", dp, "pressure_gradient")
    r.out("velocity", "Velocity", vel, "velocity")
    r.out("re", "Reynolds number", re, digits=0)
    r.out("f", "Friction factor", f, digits=4)
    if 2300 <= re < 4000:
        r.warn("Flow is in the transition zone between laminar and turbulent; friction is uncertain here.")
    if v["fittings"] is None:
        r.warn("No fittings allowance entered: elbows, valves and strainers add losses. Enter their equivalent length.")
    r.assume(f"Pipe roughness {eps * 1000:g} mm ({label}).")


pipe_friction = Calculator(
    slug="pipe-friction",
    name="Pipe Friction Loss Calculator",
    category="Chilled water",
    summary="Pressure drop and head loss in a water pipe from flow, size, length and fittings (Darcy-Weisbach).",
    purpose="Work out the pressure drop of a pipe run, for pump selection.",
    fields=[
        Field("flow", "Water flow", "waterflow", "m3_h", minimum=0, exclusive_min=True, maximum=10),
        Field("pipe", "Pipe", type="select", default="2\"",
              options=tuple((n, f"{n} Schedule 40 steel") for n, _, _ in SCH40) + (("custom", "Other: enter inside diameter"),)),
        Field("diameter", "Inside diameter", "length", "mm", minimum=0.003, maximum=3, show_if=("pipe", "custom")),
        Field("material", "Pipe material", type="select", default="steel_pipe", options=ROUGH_OPTIONS),
        Field("length", "Straight pipe length", "length", "m", minimum=0, exclusive_min=True, maximum=100000),
        Field("fittings", "Equivalent length of fittings", "length", "m", required=False, minimum=0, maximum=100000,
              help="Sum of the equivalent lengths of elbows, valves and so on, from fitting data."),
        *fluid_fields(),
    ],
    compute=compute_pipe_friction,
    example={"flow": 20, "flow__unit": "m3_h", "pipe": "2-1/2\"", "material": "steel_pipe", "length": 80, "fittings": 25},
    keywords="pipe friction pressure drop head loss darcy",
)


# ---- Pump ----------------------------------------------------------------------------------------------

def compute_pump(v, r, mode):
    rho = v["density"] or WATER["density"]
    head = v["head"] if v["head_by"] == "head" else v["pressure"] / (rho * G)
    hydraulic = rho * G * v["flow"] * head
    shaft = hydraulic / (v["pump_eff"] / 100)
    electrical = shaft / (v["motor_eff"] / 100)
    r.label = "Engineering Calculation"
    r.method = "Hydraulic power ρ·g·Q·H, divided by pump and motor efficiencies."
    r.formula("Hydraulic power = ρ × g × Q × H")
    r.formula("Shaft power = hydraulic ÷ η_pump;  electrical input = shaft ÷ η_motor")
    if v["head_by"] == "pressure":
        r.step(f"Head = {fmt(v['pressure'])} Pa ÷ ({fmt(rho)} × {G}) = {fmt(head)} m")
    r.step(f"Hydraulic = {fmt(rho)} × {G} × {fmt(v['flow'], 5)} m³/s × {fmt(head)} m = {fmt(hydraulic)} W")
    r.step(f"Shaft = {fmt(hydraulic)} ÷ {fmt(v['pump_eff'] / 100, 2)} = {fmt(shaft)} W; input = {fmt(shaft)} ÷ {fmt(v['motor_eff'] / 100, 2)} = {fmt(electrical)} W")
    r.out("input", "Electrical input power", electrical, "power", highlight=True)
    r.out("shaft", "Pump shaft power", shaft, "power")
    r.out("hydraulic", "Hydraulic power", hydraulic, "power")
    r.out("head", "Pump head", head, unit="m", digits=1)
    sized = shaft * (1 + v["margin"] / 100)
    motor = next_size(sized / 1000, IEC_MOTOR_KW)
    r.out("motor", "Next standard motor size", f"{fmt(motor, 2).rstrip('0').rstrip('.')} kW" if motor else "Above 315 kW",
          highlight=True, note=f"Shaft power {fmt(sized / 1000, 3)} kW" + (f" incl. {fmt(v['margin'])} % margin" if v["margin"] else ""))
    r.ref(IEC_MOTORS)
    r.ref("Pump power equation (Hydraulic Institute / ASHRAE Handbook—HVAC Systems and Equipment, Pumps chapter)")
    r.assume("Head is the total head at the duty point: pipe and fitting losses, coil and chiller pressure drops, valves.")
    r.warn("Check the pump curve: the actual efficiency and power depend on where the duty point sits on it.")
    if v["density"] is None:
        r.assume(f"Water density {WATER['density']} kg/m³.")


pump = Calculator(
    slug="pump",
    name="Pump Head & Power Calculator",
    category="Chilled water",
    summary="Pump hydraulic power, shaft power, electrical input and motor size from flow and head.",
    purpose="Estimate the power and motor size of a chilled or condenser water pump.",
    fields=[
        Field("flow", "Water flow", "waterflow", "m3_h", minimum=0, exclusive_min=True, maximum=10),
        Field("head_by", "Pump duty given as", type="select", default="head",
              options=(("head", "Head (metres of water)"), ("pressure", "Pressure"))),
        Field("head", "Total head", "length", "m", minimum=0, exclusive_min=True, maximum=1000, show_if=("head_by", "head")),
        Field("pressure", "Total pressure rise", "pressure", "kPa", minimum=0, exclusive_min=True, maximum=1e7,
              show_if=("head_by", "pressure")),
        Field("pump_eff", "Pump efficiency", None, "%", minimum=5, maximum=95, help="From the pump curve at the duty point."),
        Field("motor_eff", "Motor efficiency", None, "%", minimum=30, maximum=99),
        Field("margin", "Motor sizing margin", None, "%", default=0, minimum=0, maximum=50),
        Field("density", "Fluid density", "density", "kg_m3", required=False, minimum=500, maximum=2000, modes=("engineering",),
              help="Leave empty for water."),
    ],
    compute=compute_pump,
    example={"flow": 60, "flow__unit": "m3_h", "head_by": "head", "head": 25, "pump_eff": 70, "motor_eff": 90, "margin": 10},
    keywords="pump head power kw motor chilled water",
)


# ---- Chiller capacity ----------------------------------------------------------------------------

def compute_chiller(v, r, mode):
    if v["method"] == "water":
        rho, cp, _ = fluid(v, r)
        load = v["flow"] * rho * cp * 1000 * v["dt"]
        r.formula("Load = flow × ρ × cp × ΔT")
        r.step(f"Load = {fmt(v['flow'], 5)} m³/s × {fmt(rho)} × {fmt(cp * 1000)} × {fmt(v['dt'])} = {fmt(load)} W")
    else:
        load = v["load"] * v["diversity"]
        r.step(f"Peak load = connected {fmt(v['load'])} W × diversity {fmt(v['diversity'], 2)} = {fmt(load)} W")
        r.formula("Peak load = sum of zone loads × diversity factor")
    design = load * (1 + v["margin"] / 100)
    n = int(v["chillers"])
    standby = int(v["standby"])
    per = design / n
    r.label = "Preliminary Estimate"
    r.method = "Plant load (with diversity and visible margin) shared between the duty chillers; standby units added on top."
    if v["margin"]:
        r.step(f"With {fmt(v['margin'])} % future/safety margin: {fmt(design)} W")
    r.step(f"Per duty chiller = {fmt(design)} ÷ {n} = {fmt(per)} W = {fmt(per / TR, 1)} TR")
    r.formula("Capacity per chiller = design load ÷ number of duty chillers")
    r.out("design", "Plant design load", design, "capacity", highlight=True)
    r.out("per", "Capacity per chiller", per, "capacity", highlight=True)
    r.out("total", f"Installed: {n} duty + {standby} standby", per * (n + standby), "capacity")
    r.assume("Chillers share the load equally. Part-load efficiency and staging are not considered.")
    r.warn("The diversity factor is your input: use one from an hourly building load analysis, not a guess.")
    r.warn("Chiller capacity depends on the leaving water and condenser conditions: select from the manufacturer's data at your design conditions.")
    r.ref("ASHRAE Handbook—HVAC Systems and Equipment, chilled water systems (plant sizing and diversity)")


chiller_capacity = Calculator(
    slug="chiller-capacity",
    name="Chiller Capacity Calculator",
    category="Chilled water",
    summary="Chiller plant load and capacity per chiller, from zone loads with diversity, or from water flow and ΔT.",
    purpose="Plan how many chillers of what size a building needs.",
    label="Preliminary Estimate",
    fields=[
        Field("method", "Load from", type="select", default="load", section="Load",
              options=(("load", "Total of zone loads"), ("water", "Chilled water flow and ΔT"))),
        Field("load", "Sum of zone peak loads", "capacity", "TR", minimum=0, exclusive_min=True, maximum=1e9, section="Load",
              show_if=("method", "load")),
        Field("diversity", "Diversity factor", None, "0–1", default=1.0, minimum=0.3, maximum=1, section="Load",
              show_if=("method", "load"), help="Building peak ÷ sum of zone peaks, from an hourly load analysis. 1 = none."),
        Field("flow", "Chilled water flow", "waterflow", "m3_h", minimum=0, exclusive_min=True, maximum=100, section="Load",
              show_if=("method", "water")),
        Field("dt", "Chilled water ΔT", "temp_diff", "K", default=5.5, minimum=0, exclusive_min=True, maximum=30, section="Load",
              show_if=("method", "water")),
        Field("margin", "Future / safety margin", None, "%", default=0, minimum=0, maximum=50, section="Plant"),
        Field("chillers", "Number of duty chillers", None, "", default=2, minimum=1, maximum=20, type="integer", section="Plant"),
        Field("standby", "Number of standby chillers", None, "", default=0, minimum=0, maximum=10, type="integer", section="Plant"),
        *fluid_fields(),
    ],
    compute=compute_chiller,
    example={"method": "load", "load": 420, "load__unit": "TR", "diversity": 0.85, "margin": 10, "chillers": 2, "standby": 1},
    keywords="chiller capacity plant tr diversity standby",
)


# ---- Cooling tower -------------------------------------------------------------------------------

def compute_tower(v, r, mode):
    q = v["capacity"]
    cop = v["cop"] if v["eff_by"] == "cop" else TR / (v["kw_tr"] * 1000)
    rejection = q * (1 + 1 / cop)
    rho, cp = WATER["density"], WATER["cp"]
    flow = rejection / (rho * cp * 1000 * v["range"])
    evap = rejection / (H_FG_30C * 1000)            # kg/s
    coc = v["coc"]
    blowdown = evap / (coc - 1)
    drift = flow * rho * v["drift"] / 100
    makeup = evap + blowdown + drift
    leaving = v["wb"] + v["approach"]
    entering = leaving + v["range"]
    r.label = "Engineering Calculation"
    r.method = "Heat rejection = cooling + compressor input; water flow from the range; evaporation from latent heat; blowdown from cycles of concentration."
    r.formula("Heat rejection = cooling capacity × (1 + 1 ÷ COP)")
    r.formula("Condenser water flow = heat rejection ÷ (ρ × cp × range)")
    r.formula("Evaporation = heat rejection ÷ h_fg;  blowdown = evaporation ÷ (cycles − 1);  make-up = evaporation + blowdown + drift")
    r.formula("Leaving water = wet-bulb + approach;  entering water = leaving + range")
    if v["eff_by"] == "kw_tr":
        r.step(f"COP = 3.517 ÷ {fmt(v['kw_tr'], 3)} kW/TR = {fmt(cop, 2)}")
    r.step(f"Heat rejection = {fmt(q)} W × (1 + 1 ÷ {fmt(cop, 2)}) = {fmt(rejection)} W")
    r.step(f"Flow = {fmt(rejection)} ÷ ({rho} × {cp * 1000:g} × {fmt(v['range'])}) = {fmt(flow * 3600)} m³/h")
    r.step(f"Evaporation = {fmt(rejection)} W ÷ {H_FG_30C:g} kJ/kg = {fmt(evap * 3600)} kg/h")
    r.step(f"Blowdown = {fmt(evap * 3600)} ÷ ({fmt(coc)} − 1) = {fmt(blowdown * 3600)} kg/h")
    r.out("rejection", "Heat rejection", rejection, "capacity", highlight=True)
    r.out("flow", "Condenser water flow", flow, "waterflow", highlight=True)
    r.out("leaving", "Water leaving the tower", leaving, "temperature")
    r.out("entering", "Water entering the tower", entering, "temperature")
    r.out("evap", "Evaporation loss", evap * 3600, unit="litres/hour", digits=0)
    r.out("blowdown", "Blowdown", blowdown * 3600, unit="litres/hour", digits=0)
    r.out("drift", "Drift loss", drift * 3600, unit="litres/hour", digits=0)
    r.out("makeup", "Make-up water", makeup * 3600, unit="litres/hour", digits=0, highlight=True)
    r.out("makeup_day", f"Make-up per day ({fmt(v['hours'])} h)", makeup * 3600 * v["hours"] / 1000, unit="m³/day", digits=1)
    r.assume(f"All heat leaves by evaporation, latent heat {H_FG_30C:g} kJ/kg (water at about 30 °C, steam tables); "
             "this slightly overstates evaporation.")
    r.assume(f"Water density {rho} kg/m³ and cp {cp} kJ/kg·K.")
    r.warn("Approach, range, drift and cycles of concentration are inputs: take them from the tower maker and your water treatment supplier.")
    r.warn("Tower selection must use the manufacturer's rating at your design wet-bulb.")
    r.ref("ASHRAE Handbook—HVAC Systems and Equipment, Cooling Towers chapter (heat rejection, water balance)")
    r.ref(WATER_SOURCE)


cooling_tower = Calculator(
    slug="cooling-tower",
    name="Cooling Tower Calculator",
    category="Chilled water",
    summary="Heat rejection, condenser water flow, water temperatures, evaporation, blowdown and make-up water.",
    purpose="Size the condenser water side of a water-cooled chiller and estimate its water use.",
    fields=[
        Field("capacity", "Chiller cooling capacity", "capacity", "TR", minimum=0, exclusive_min=True, maximum=1e9, section="Chiller"),
        Field("eff_by", "Chiller efficiency given as", type="select", default="kw_tr", section="Chiller",
              options=(("kw_tr", "kW per TR"), ("cop", "COP"))),
        Field("kw_tr", "Chiller kW/TR", None, "kW/TR", minimum=0.2, maximum=3, section="Chiller", show_if=("eff_by", "kw_tr"),
              help="From the chiller data sheet at design conditions."),
        Field("cop", "Chiller COP", None, "", minimum=1, maximum=15, section="Chiller", show_if=("eff_by", "cop")),
        Field("range", "Range (entering − leaving water)", "temp_diff", "K", default=5.5, minimum=1, maximum=20, section="Tower"),
        Field("wb", "Design ambient wet-bulb", "temperature", "C", minimum=0, maximum=35, section="Tower"),
        Field("approach", "Approach (leaving water − wet-bulb)", "temp_diff", "K", minimum=1, maximum=15, section="Tower"),
        Field("coc", "Cycles of concentration", None, "", minimum=1.1, maximum=15, section="Water", help="From your water treatment plan."),
        Field("drift", "Drift loss", None, "% of flow", default=0, minimum=0, maximum=1, section="Water",
              help="From the tower maker's data."),
        Field("hours", "Running hours per day", None, "h", default=12, minimum=0, maximum=24, section="Water"),
    ],
    compute=compute_tower,
    example={"capacity": 200, "capacity__unit": "TR", "eff_by": "kw_tr", "kw_tr": 0.65, "range": 5.5, "wb": 27,
             "approach": 4, "coc": 4, "drift": 0.005, "hours": 12},
    keywords="cooling tower heat rejection condenser water makeup evaporation blowdown",
)
