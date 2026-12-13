"""Duct and air distribution: duct sizing, fan power, diffuser necks."""

import math

from .core import Calculator, Field, fmt, friction_factor, next_size, reynolds
from . import psychro
from .reference import IEC_MOTOR_KW, IEC_MOTORS, ROUGHNESS

DUCT_REF = "ASHRAE Handbook—Fundamentals, Ch. 21 Duct Design (Darcy-Weisbach with Colebrook friction factor; circular equivalent of rectangular ducts)"


def air_viscosity(t_c):
    """Dynamic viscosity of air, Pa·s, by Sutherland's law (reference 1.716e-5 Pa·s at 273.15 K, S = 110.4 K)."""
    t = t_c + 273.15
    return 1.716e-5 * (t / 273.15) ** 1.5 * (273.15 + 110.4) / (t + 110.4)


def equivalent_diameter(a, b):
    """Circular equivalent of a rectangular duct for equal friction and flow (Huebscher)."""
    return 1.30 * (a * b) ** 0.625 / (a + b) ** 0.25


def gradient(flow, diameter, area, rho, mu, eps):
    """Friction loss per metre, Pa/m, for a duct of hydraulic/equivalent diameter `diameter`
    carrying `flow` through cross-section `area`."""
    velocity = flow / area
    re = reynolds(velocity, diameter, rho, mu)
    f = friction_factor(re, eps / diameter)
    return f / diameter * rho * velocity ** 2 / 2, velocity, re, f


def round_up(value, step):
    return math.ceil(value / step - 1e-9) * step


# ---- Duct size -------------------------------------------------------------------------------

def compute_duct(v, r, mode):
    q = v["airflow"]
    t = v["air_temp"] if mode == "engineering" else 20.0
    altitude = v["altitude"] if mode == "engineering" else 0.0
    air = psychro.state(t, psychro.pressure_at(altitude), rh=0.5, field="air_temp")
    rho, mu = air["rho"], air_viscosity(t)
    label, eps, eps_source = ROUGHNESS["galvanised"] if v["roughness"] is None else ("Entered", v["roughness"], None)
    if eps_source:
        r.ref(eps_source)
    r.ref(DUCT_REF)
    r.ref(psychro.REFERENCE)
    r.label = "Engineering Calculation"
    r.formula("Velocity method: area = airflow ÷ velocity;  round D = √(4 × area ÷ π)")
    r.formula("Darcy-Weisbach: Δp/L = f ÷ D × ρ × V² ÷ 2")
    r.formula("Colebrook: 1/√f = −2 log₁₀(ε/3.7D + 2.51/(Re √f));  Re = ρVD/μ")
    r.step(f"Air at {fmt(t)} °C, 50 % RH, altitude {fmt(altitude)} m: density {fmt(rho, 4)} kg/m³, "
           f"viscosity {mu:.3e} Pa·s (Sutherland's law)")
    r.assume(f"Duct roughness {eps * 1000:g} mm ({label}).")

    # Required round diameter
    if v["method"] == "velocity":
        d_round = math.sqrt(4 * q / (math.pi * v["velocity"]))
        r.method = "Velocity method, then the friction loss checked with Darcy-Weisbach."
        r.step(f"Round duct for {fmt(v['velocity'])} m/s: D = √(4 × {fmt(q, 4)} ÷ (π × {fmt(v['velocity'])})) = {fmt(d_round * 1000)} mm")
    else:
        target = v["friction"]
        lo, hi = 0.01, 5.0
        for _ in range(80):        # bisection: bigger duct, lower friction
            mid = (lo + hi) / 2
            if gradient(q, mid, math.pi * mid ** 2 / 4, rho, mu, eps)[0] > target:
                lo = mid
            else:
                hi = mid
        d_round = hi
        r.method = "Equal-friction method: duct diameter found for the chosen friction rate (Darcy-Weisbach / Colebrook)."
        r.step(f"Round duct for {fmt(target)} Pa/m: solved D = {fmt(d_round * 1000)} mm")

    r.out("round_exact", "Round duct diameter (calculated)", d_round * 1000, unit="mm", digits=0)
    step = 0.05 if v["size_step"] is None else v["size_step"]
    d_sel = round_up(d_round, step)
    dp, vel, re, f = gradient(q, d_sel, math.pi * d_sel ** 2 / 4, rho, mu, eps)
    rows = [["Round", f"Ø {fmt(d_sel * 1000, 0)} mm", fmt(vel, 2), fmt(dp, 3), fmt(re, 0)]]
    r.out("round", "Round duct (rounded up)", f"Ø {fmt(d_sel * 1000, 0)} mm", highlight=v["shape"] == "round")
    r.step(f"Rounded up to the next {fmt(step * 1000, 0)} mm: Ø {fmt(d_sel * 1000, 0)} mm → velocity {fmt(vel, 2)} m/s, "
           f"Re {fmt(re, 0)}, f {fmt(f, 4)}, friction {fmt(dp, 3)} Pa/m")
    if v["shape"] == "round":
        r.out("velocity", "Velocity", vel, "velocity")
        r.out("friction", "Friction loss", dp, "pressure_gradient", highlight=True)

    if v["shape"] == "rectangular":
        # Fix one side (or the aspect ratio) and find the other side.
        if v["rect_by"] == "side":
            a = v["side"]
            if v["method"] == "velocity":
                b = q / v["velocity"] / a
                r.step(f"Other side for {fmt(v['velocity'])} m/s: {fmt(q, 4)} ÷ {fmt(v['velocity'])} ÷ {fmt(a, 3)} = {fmt(b * 1000)} mm")
            else:
                lo, hi = 0.001, 50.0
                for _ in range(80):
                    mid = (lo + hi) / 2
                    if equivalent_diameter(a, mid) < d_round:
                        lo = mid
                    else:
                        hi = mid
                b = hi
                r.step(f"Other side with equivalent diameter {fmt(d_round * 1000)} mm: {fmt(b * 1000)} mm")
        else:
            ratio = v["aspect"]
            if v["method"] == "velocity":
                area = q / v["velocity"]
                a = math.sqrt(area / ratio)
                b = a * ratio
            else:
                # De scales linearly with size at a fixed ratio
                unit_de = equivalent_diameter(1.0, ratio)
                a = d_round / unit_de
                b = a * ratio
            r.step(f"Aspect ratio {fmt(ratio)} : 1 → {fmt(b * 1000)} × {fmt(a * 1000)} mm before rounding")
        a_sel, b_sel = round_up(a, step), round_up(b, step)
        de = equivalent_diameter(a_sel, b_sel)
        dp_r, vel_r, re_r, _ = gradient(q, de, a_sel * b_sel, rho, mu, eps)
        big, small = max(a_sel, b_sel), min(a_sel, b_sel)
        r.formula("Rectangular duct: De = 1.30 × (a·b)^0.625 ÷ (a + b)^0.25;  friction from De, velocity from a × b")
        r.step(f"Rounded up: {fmt(big * 1000, 0)} × {fmt(small * 1000, 0)} mm, De {fmt(de * 1000)} mm, "
               f"velocity {fmt(vel_r, 2)} m/s, friction {fmt(dp_r, 3)} Pa/m")
        rows.append(["Rectangular", f"{fmt(big * 1000, 0)} × {fmt(small * 1000, 0)} mm", fmt(vel_r, 2), fmt(dp_r, 3), fmt(re_r, 0)])
        r.out("rect", "Rectangular duct (rounded up)", f"{fmt(big * 1000, 0)} × {fmt(small * 1000, 0)} mm", highlight=True)
        r.out("de", "Equivalent round diameter", de * 1000, unit="mm", digits=0)
        r.out("velocity", "Velocity", vel_r, "velocity")
        r.out("friction", "Friction loss", dp_r, "pressure_gradient", highlight=True)
        if big / small > 4:
            r.warn(f"Aspect ratio {fmt(big / small)} : 1 is high. Flat ducts use more sheet metal and lose more pressure; "
                   "keep it lower where space allows.")
        vel, dp = vel_r, dp_r
    r.table("Selected sizes", ["Shape", "Size", "Velocity (m/s)", "Friction (Pa/m)", "Reynolds no."], rows)
    if v["length"]:
        r.out("straight_loss", f"Friction loss over {fmt(v['length'])} m straight duct", dp * v["length"], "pressure")
        r.warn("Fittings (elbows, tees, dampers, transitions) add losses not included here; they need the fitting "
               "loss coefficients for the actual fittings.")
    r.assume(f"Ducts rounded up to the next {fmt(step * 1000, 0)} mm; use the sizes your fabricator makes.")
    r.warn("Suitable velocity and friction limits depend on noise needs and where the duct runs; choose them from your design "
           "standard (e.g. ASHRAE Fundamentals Ch. 21 or ISHRAE guidance).")


duct_size = Calculator(
    slug="duct-size",
    name="Duct Size Calculator",
    category="Duct and air distribution",
    summary="Round or rectangular duct size from airflow, by velocity or equal friction, with velocity and pressure loss.",
    purpose="Size supply and return ducts and check their velocity and friction loss.",
    fields=[
        Field("airflow", "Airflow", "airflow", "CFM", minimum=0, exclusive_min=True, maximum=100, section="Air"),
        Field("method", "Size by", type="select", default="friction", section="Method",
              options=(("friction", "Equal friction (pressure loss per metre)"), ("velocity", "Velocity"))),
        Field("friction", "Friction rate", "pressure_gradient", "Pa_m", minimum=0, exclusive_min=True, maximum=50,
              section="Method", show_if=("method", "friction"),
              help="Pressure loss per metre you design for, from your design standard."),
        Field("velocity", "Air velocity", "velocity", "m_s", minimum=0, exclusive_min=True, maximum=40, section="Method",
              show_if=("method", "velocity")),
        Field("shape", "Duct shape", type="select", default="rectangular", section="Shape",
              options=(("rectangular", "Rectangular"), ("round", "Round"))),
        Field("rect_by", "Rectangular size from", type="select", default="side", section="Shape",
              options=(("side", "One fixed side (e.g. ceiling depth)"), ("aspect", "Aspect ratio")),
              show_if=("shape", "rectangular")),
        Field("side", "Fixed side", "length", "mm", minimum=0.05, maximum=5, section="Shape", show_if=("rect_by", "side")),
        Field("aspect", "Aspect ratio (long : short)", None, ": 1", default=2, minimum=1, maximum=10, section="Shape",
              show_if=("rect_by", "aspect")),
        Field("size_step", "Round sizes up to every", "length", "mm", required=False, default=50, minimum=0.005, maximum=0.2,
              section="Shape"),
        Field("length", "Straight duct length (optional)", "length", "m", required=False, minimum=0, maximum=10000, section="Shape"),
        Field("air_temp", "Air temperature", "temperature", "C", default=13, minimum=-20, maximum=80, section="Air",
              modes=("engineering",)),
        Field("altitude", "Site altitude", "length", "m", default=0, minimum=-400, maximum=5000, section="Air", modes=("engineering",)),
        Field("roughness", "Duct roughness", "length", "mm", required=False, minimum=0, maximum=0.01, section="Air",
              modes=("engineering",), help="Leave empty for galvanised steel (0.09 mm)."),
    ],
    compute=compute_duct,
    example={"airflow": 1200, "airflow__unit": "CFM", "method": "friction", "friction": 0.8, "shape": "rectangular",
             "rect_by": "side", "side": 250, "side__unit": "mm", "size_step": 50, "size_step__unit": "mm", "length": 20},
    keywords="duct size sizing equal friction velocity rectangular round cfm",
)


# ---- Fan power ---------------------------------------------------------------------------------

def compute_fan(v, r, mode):
    q, dp = v["airflow"], v["pressure"]
    air_power = q * dp
    shaft = air_power / (v["fan_eff"] / 100)
    motor_out = shaft / (v["drive_eff"] / 100)
    electrical = motor_out / (v["motor_eff"] / 100)
    r.label = "Engineering Calculation"
    r.method = "Air power = airflow × fan total pressure, divided by the fan, drive and motor efficiencies."
    r.formula("Air power = Q × Δp_total")
    r.formula("Fan shaft power = air power ÷ η_fan;  motor output = shaft ÷ η_drive;  electrical input = motor output ÷ η_motor")
    r.step(f"Air power = {fmt(q, 4)} m³/s × {fmt(dp)} Pa = {fmt(air_power)} W")
    r.step(f"Shaft = {fmt(air_power)} ÷ {fmt(v['fan_eff'] / 100, 2)} = {fmt(shaft)} W; motor output = {fmt(shaft)} ÷ "
           f"{fmt(v['drive_eff'] / 100, 2)} = {fmt(motor_out)} W; input = {fmt(motor_out)} ÷ {fmt(v['motor_eff'] / 100, 2)} = {fmt(electrical)} W")
    r.out("input", "Electrical input power", electrical, "power", highlight=True)
    r.out("shaft", "Fan shaft power", shaft, "power")
    r.out("air", "Air power", air_power, "power")
    sized = motor_out * (1 + v["margin"] / 100)
    motor = next_size(sized / 1000, IEC_MOTOR_KW)
    r.out("motor", "Next standard motor size", f"{fmt(motor, 2).rstrip('0').rstrip('.')} kW" if motor else "Above 315 kW",
          highlight=True, note=f"Motor output needed {fmt(sized / 1000, 3)} kW" + (f" incl. {fmt(v['margin'])} % margin" if v["margin"] else ""))
    r.ref(IEC_MOTORS)
    if v["new_speed"]:
        n = v["new_speed"] / 100
        r.formula("Fan laws: Q₂ = Q₁ × (n₂/n₁);  Δp₂ = Δp₁ × (n₂/n₁)²;  P₂ = P₁ × (n₂/n₁)³")
        r.table(f"At {fmt(v['new_speed'])} % speed (fan laws)", ["Quantity", "Value"], [
            ["Airflow", f"{fmt(q * n * 3600)} m³/h ({fmt(q * n / 0.00047194745)} CFM)"],
            ["Pressure", f"{fmt(dp * n ** 2)} Pa"],
            ["Shaft power", f"{fmt(shaft * n ** 3 / 1000, 3)} kW"],
        ])
        r.assume("Fan laws assume the same fan, the same air density and a system whose resistance varies with the square of flow.")
    r.assume("Efficiencies are inputs: take the fan efficiency at the duty point from the fan maker's curve.")
    r.ref("ASHRAE Handbook—HVAC Systems and Equipment, Fans chapter (fan power and fan laws)")


fan_power = Calculator(
    slug="fan-power",
    name="Fan Power Calculator",
    category="Duct and air distribution",
    summary="Fan air power, shaft power, electrical input and motor size from airflow and pressure, with fan-law speed changes.",
    purpose="Estimate the power a fan needs and the motor to pick.",
    fields=[
        Field("airflow", "Airflow", "airflow", "CFM", minimum=0, exclusive_min=True, maximum=500),
        Field("pressure", "Fan total pressure", "pressure", "Pa", minimum=0, exclusive_min=True, maximum=20000,
              help="Total pressure the fan must develop: duct, filters, coils, grilles."),
        Field("fan_eff", "Fan efficiency", None, "%", minimum=5, maximum=95, help="From the fan curve at your duty point."),
        Field("drive_eff", "Drive (belt) efficiency", None, "%", default=100, minimum=50, maximum=100,
              help="100 % for a direct-drive fan."),
        Field("motor_eff", "Motor efficiency", None, "%", minimum=30, maximum=99, help="From the motor nameplate or data sheet."),
        Field("margin", "Motor sizing margin", None, "%", default=0, minimum=0, maximum=50),
        Field("new_speed", "Check a new fan speed (optional)", None, "% of current", required=False, minimum=10, maximum=150,
              modes=("engineering",)),
    ],
    compute=compute_fan,
    example={"airflow": 4000, "airflow__unit": "CFM", "pressure": 400, "fan_eff": 60, "drive_eff": 95, "motor_eff": 88,
             "margin": 10},
    keywords="fan power motor kw bhp static pressure fan laws",
)


# ---- Diffuser --------------------------------------------------------------------------------------

def compute_diffuser(v, r, mode):
    count = int(v["count"])
    per = v["airflow"] / count
    area = per / v["neck_velocity"]
    d = math.sqrt(4 * area / math.pi)
    side = math.sqrt(area)
    r.label = "Preliminary Estimate"
    r.method = "Airflow shared equally between diffusers; neck area from the chosen neck velocity."
    r.formula("Airflow per diffuser = total ÷ number;  neck area = airflow ÷ neck velocity")
    r.step(f"Per diffuser = {fmt(v['airflow'] * 3600)} m³/h ÷ {count} = {fmt(per * 3600)} m³/h")
    r.step(f"Neck area = {fmt(per, 4)} m³/s ÷ {fmt(v['neck_velocity'])} m/s = {fmt(area, 4)} m²")
    r.out("per", "Airflow per diffuser", per, "airflow", highlight=True)
    r.out("area", "Minimum neck area", area * 1e4, unit="cm²", digits=0)
    r.out("round", "Round neck (minimum)", d * 1000, unit="mm diameter", digits=0, highlight=True)
    r.out("square", "Square neck (minimum)", side * 1000, unit="mm side", digits=0, highlight=True)
    if v["neck"]:
        a = math.pi * v["neck"] ** 2 / 4 if v["neck_shape"] == "round" else v["neck"] ** 2
        r.out("actual", "Neck velocity with the chosen size", per / a, "velocity")
        r.step(f"Chosen {v['neck_shape']} neck {fmt(v['neck'] * 1000, 0)} mm: area {fmt(a, 4)} m², velocity {fmt(per / a, 2)} m/s")
    if v["area"]:
        r.out("per_area", "Air per floor area", v["airflow"] / v["area"] * 1000, unit="L/s per m²")
    r.warn("Throw, noise (NC) and pressure drop depend on the diffuser model: check them in the maker's catalogue "
           "for the airflow per diffuser shown here.")
    r.assume("Equal airflow to every diffuser.")


diffuser = Calculator(
    slug="diffuser",
    name="Diffuser & Grille Calculator",
    category="Duct and air distribution",
    summary="Airflow per diffuser and the minimum neck size for a chosen neck velocity.",
    purpose="Split the supply air between diffusers and find their neck sizes before checking the maker's catalogue.",
    fields=[
        Field("airflow", "Total supply airflow", "airflow", "CFM", minimum=0, exclusive_min=True, maximum=100),
        Field("count", "Number of diffusers", None, "", default=4, minimum=1, maximum=10000, type="integer"),
        Field("neck_velocity", "Neck velocity", "velocity", "m_s", minimum=0, exclusive_min=True, maximum=15,
              help="From the diffuser maker's catalogue for the noise level you need."),
        Field("neck_shape", "Chosen neck shape", type="select", default="square", section="Check a size (optional)",
              options=(("square", "Square"), ("round", "Round"))),
        Field("neck", "Chosen neck size (side or diameter)", "length", "mm", required=False, minimum=0.05, maximum=2,
              section="Check a size (optional)"),
        Field("area", "Room floor area", "area", "m2", required=False, minimum=0, exclusive_min=True, maximum=1e5,
              section="Check a size (optional)"),
    ],
    compute=compute_diffuser,
    example={"airflow": 1600, "airflow__unit": "CFM", "count": 4, "neck_velocity": 3, "neck_shape": "square",
             "neck": 300, "neck__unit": "mm", "area": 90},
    keywords="diffuser grille register neck size throw supply air",
)
