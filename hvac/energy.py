"""Electrical and energy: electrical load, efficiency ratings, running cost, refrigerant charge."""

import math

from .core import Calculator, Field, fmt

TR = 3516.8528420667
BTU = 0.29307107017


# ---- Electrical load ---------------------------------------------------------------------------

def compute_electrical(v, r, mode):
    n = int(v["units"])
    p = v["power"] * n
    pf = v["pf"]
    kva = p / pf
    if v["phase"] == "three":
        current = p / (math.sqrt(3) * v["voltage"] * pf)
        r.formula("Three-phase current I = P ÷ (√3 × V_line × PF)")
        r.step(f"I = {fmt(p)} W ÷ (1.732 × {fmt(v['voltage'])} V × {fmt(pf, 2)}) = {fmt(current, 2)} A per phase")
    else:
        current = p / (v["voltage"] * pf)
        r.formula("Single-phase current I = P ÷ (V × PF)")
        r.step(f"I = {fmt(p)} W ÷ ({fmt(v['voltage'])} V × {fmt(pf, 2)}) = {fmt(current, 2)} A")
    r.formula("Apparent power S = P ÷ PF")
    if n > 1:
        r.step(f"Total input = {fmt(v['power'])} W × {n} units = {fmt(p)} W")
    r.label = "Engineering Calculation"
    r.method = "Running current from real power, voltage and power factor."
    r.out("current", "Running current" + (" per phase" if v["phase"] == "three" else ""), current, unit="A", digits=1, highlight=True)
    r.out("kw", "Total input power", p, "power")
    r.out("kva", "Apparent power", kva / 1000, unit="kVA", digits=2, highlight=True)
    r.assume("Balanced load on all three phases." if v["phase"] == "three" else "Single-phase supply.")
    r.warn("Starting current of compressors and motors is several times the running current; MCB, cable and "
           "starter selection need the manufacturer's data (MOCP / MCA on the nameplate) and IS 732 / the electrical code.")
    r.warn("Use the maximum input power from the nameplate or data sheet, not the cooling capacity.")
    r.ref("Basic AC power relations, P = V·I·PF (single-phase) and P = √3·V·I·PF (three-phase)")


electrical_load = Calculator(
    slug="electrical-load",
    name="AC Electrical Load Calculator",
    category="Electrical and energy",
    summary="Running current and kVA of AC units from their input power, voltage, phase and power factor.",
    purpose="Check the electrical load of one or more AC units before planning the supply.",
    fields=[
        Field("power", "Input power per unit", "power", "kW", minimum=0, exclusive_min=True, maximum=1e7,
              help="Electrical input from the nameplate or data sheet."),
        Field("units", "Number of units", None, "", default=1, minimum=1, maximum=1000, type="integer"),
        Field("phase", "Supply", type="select", default="single",
              options=(("single", "Single phase"), ("three", "Three phase"))),
        Field("voltage", "Voltage (line-to-line for three phase)", None, "V", default=230, minimum=100, maximum=11000),
        Field("pf", "Power factor", None, "0–1", minimum=0.3, maximum=1, help="From the data sheet."),
    ],
    compute=compute_electrical,
    example={"power": 1.6, "power__unit": "kW", "units": 3, "phase": "single", "voltage": 230, "pf": 0.95},
    keywords="electrical load current amps kva power factor three phase",
)


# ---- Energy efficiency --------------------------------------------------------------------------

def compute_efficiency(v, r, mode):
    r.label = "Engineering Calculation"
    r.formula("COP = cooling output (kW) ÷ power input (kW)")
    r.formula("EER = cooling output (BTU/h) ÷ power input (W) = COP × 3.412")
    r.formula("kW/TR = power input (kW) ÷ cooling output (TR) = 3.517 ÷ COP")
    how = v["method"]
    if how == "measured":
        cop = v["capacity"] / v["input"]
        r.step(f"COP = {fmt(v['capacity'])} W ÷ {fmt(v['input'])} W = {fmt(cop, 3)}")
        r.method = "Efficiency from cooling output and power input at the same conditions."
    elif how == "seasonal":
        iseer = v["season_cooling"] / v["season_energy"]
        r.formula("ISEER = total cooling delivered in the season (kWh) ÷ total energy used (kWh)  (IS 1391 / BEE method)")
        r.step(f"ISEER = {fmt(v['season_cooling'])} kWh ÷ {fmt(v['season_energy'])} kWh = {fmt(iseer, 2)}")
        r.out("iseer", "ISEER (seasonal)", iseer, digits=2, highlight=True)
        r.method = "Seasonal ratio from seasonal cooling and energy totals."
        r.warn("A seasonal rating must come from seasonal totals worked out per IS 1391 / BEE (temperature bins and part-load tests). "
               "It can't be calculated from one capacity and power reading.")
        r.ref("BEE Star Labelling for room air conditioners / IS 1391: ISEER definition")
        return
    else:
        given = v["value"]
        cop = {"cop": given, "eer": given / 3.412141633, "kw_tr": TR / 1000 / given}[v["metric"]]
        r.step(f"COP from the entered {dict(METRICS)[v['metric']]}: {fmt(cop, 3)}")
        r.method = "Conversion between efficiency ratings at the same conditions."
    r.out("cop", "COP", cop, digits=2, highlight=True)
    r.out("eer", "EER", cop * 3.412141633, unit="BTU/h per W", digits=2, highlight=True)
    r.out("kw_tr", "kW per TR", TR / 1000 / cop, unit="kW/TR", digits=3, highlight=True)
    r.assume("All ratings are at the same operating conditions. Ratings at different conditions are not comparable.")
    r.warn("ISEER (Indian seasonal rating) can't be derived from a single COP or EER; use the Seasonal option with seasonal totals.")
    r.ref("1 W = 3.412142 BTU/h; 1 TR = 3.51685 kW")


METRICS = (("cop", "COP"), ("eer", "EER (BTU/h per W)"), ("kw_tr", "kW per TR"))

energy_efficiency = Calculator(
    slug="energy-efficiency",
    name="Energy Efficiency (COP / EER / kW per TR) Calculator",
    category="Electrical and energy",
    summary="COP, EER and kW/TR from capacity and input power, conversions between them, and ISEER from seasonal totals.",
    purpose="Compare the efficiency of AC units and chillers in the rating you need.",
    fields=[
        Field("method", "Calculate from", type="select", default="measured",
              options=(("measured", "Cooling capacity and power input"), ("convert", "One rating → the others"),
                       ("seasonal", "Seasonal totals (ISEER)"))),
        Field("capacity", "Cooling capacity", "capacity", "kW", minimum=0, exclusive_min=True, maximum=1e9, show_if=("method", "measured")),
        Field("input", "Power input", "power", "kW", minimum=0, exclusive_min=True, maximum=1e9, show_if=("method", "measured")),
        Field("metric", "Rating you have", type="select", default="eer", options=METRICS, show_if=("method", "convert")),
        Field("value", "Rating value", None, "", minimum=0, exclusive_min=True, maximum=100, show_if=("method", "convert")),
        Field("season_cooling", "Total cooling in the season", "energy", "kWh", minimum=0, exclusive_min=True, maximum=1e9,
              show_if=("method", "seasonal")),
        Field("season_energy", "Total energy used in the season", "energy", "kWh", minimum=0, exclusive_min=True, maximum=1e9,
              show_if=("method", "seasonal")),
    ],
    compute=compute_efficiency,
    example={"method": "measured", "capacity": 5.2, "capacity__unit": "kW", "input": 1.45, "input__unit": "kW"},
    keywords="cop eer kw/tr iseer efficiency star rating",
)


# ---- Operating cost -------------------------------------------------------------------------------

def compute_cost(v, r, mode):
    hours = v["hours"] * v["days"]
    rows = []
    results = []
    for key, name in (("a", v["name_a"] or "Unit A"), ("b", v["name_b"] or "Unit B")):
        power = v[f"power_{key}"]
        if power is None:
            continue
        load = v["load"] / 100
        kwh = power / 1000 * load * hours
        cost = kwh * v["tariff"]
        results.append((name, kwh, cost, v[f"price_{key}"]))
        rows.append([name, f"{fmt(power / 1000, 2)} kW", f"{fmt(kwh, 0)} kWh", f"₹ {fmt(cost, 0)}", f"₹ {fmt(cost / 12, 0)}"])
        r.step(f"{name}: {fmt(power / 1000, 2)} kW × {fmt(load, 2)} × {fmt(hours, 0)} h = {fmt(kwh, 0)} kWh × ₹{fmt(v['tariff'])} = ₹{fmt(cost, 0)} a year")
    r.label = "Preliminary Estimate"
    r.method = "Energy = input power × average load × hours; cost = energy × tariff."
    r.formula("Annual energy (kWh) = input power (kW) × average load factor × hours per day × days per year")
    r.formula("Annual cost = annual energy × tariff (₹/kWh)")
    r.table("Running cost", ["Unit", "Input power", "Energy / year", "Cost / year", "Cost / month"], rows)
    name, kwh, cost, price = results[0]
    r.out("cost_a", f"{name}: cost per year", cost, unit="₹", digits=0, highlight=True)
    if len(results) == 2:
        name_b, kwh_b, cost_b, price_b = results[1]
        r.out("cost_b", f"{name_b}: cost per year", cost_b, unit="₹", digits=0, highlight=True)
        saving = abs(cost - cost_b)
        cheaper = name if cost < cost_b else name_b
        r.out("saving", f"{cheaper} saves per year", saving, unit="₹", digits=0, highlight=True)
        r.out("kwh_saving", "Energy saved per year", abs(kwh - kwh_b), unit="kWh", digits=0)
        if price is not None and price_b is not None and saving > 0:
            extra = (price - price_b) if cheaper == name else (price_b - price)
            if extra > 0:
                r.out("payback", "Simple payback of the extra price", extra / saving, unit="years", digits=1)
                r.step(f"Payback = extra price ₹{fmt(extra, 0)} ÷ saving ₹{fmt(saving, 0)} a year = {fmt(extra / saving, 1)} years")
            else:
                r.out("payback", "Simple payback", "Immediate: the efficient unit is not dearer")
    r.assume(f"Average load factor {fmt(v['load'])} % of rated input over the running hours (your input).")
    r.assume("Flat tariff; slab tariffs, fixed charges and taxes are not included.")
    r.warn("Real consumption varies with weather, settings and inverter part-load operation. Compare units with the "
           "same rating method (e.g. BEE annual energy figure for room ACs).")


operating_cost = Calculator(
    slug="operating-cost",
    name="AC Running Cost Calculator",
    category="Electrical and energy",
    summary="Yearly and monthly electricity cost of an AC in rupees, and the saving and payback when comparing two units.",
    purpose="See what an AC costs to run and whether a more efficient one pays back.",
    label="Preliminary Estimate",
    fields=[
        Field("name_a", "Unit A name", type="text", required=False, default="", section="Unit A"),
        Field("power_a", "Unit A input power", "power", "kW", minimum=0, exclusive_min=True, maximum=1e7, section="Unit A"),
        Field("price_a", "Unit A price (optional)", None, "₹", required=False, minimum=0, maximum=1e9, section="Unit A"),
        Field("name_b", "Unit B name", type="text", required=False, default="", section="Unit B (optional)"),
        Field("power_b", "Unit B input power", "power", "kW", required=False, minimum=0, exclusive_min=True, maximum=1e7,
              section="Unit B (optional)"),
        Field("price_b", "Unit B price (optional)", None, "₹", required=False, minimum=0, maximum=1e9, section="Unit B (optional)"),
        Field("hours", "Running hours per day", None, "h", default=8, minimum=0, exclusive_min=True, maximum=24, section="Use"),
        Field("days", "Days per year", None, "days", default=240, minimum=1, maximum=366, type="integer", section="Use"),
        Field("load", "Average load factor", None, "%", default=100, minimum=10, maximum=100, section="Use",
              help="Average share of rated input actually drawn. 100 % = always at full power."),
        Field("tariff", "Electricity tariff", None, "₹/kWh", minimum=0, exclusive_min=True, maximum=100, section="Use",
              help="From your electricity bill."),
    ],
    compute=compute_cost,
    example={"name_a": "3-star 1.5 TR", "power_a": 1.6, "power_a__unit": "kW", "price_a": 34000, "name_b": "5-star 1.5 TR",
             "power_b": 1.25, "power_b__unit": "kW", "price_b": 41000, "hours": 8, "days": 240, "load": 80, "tariff": 9},
    keywords="running cost electricity bill rupees saving payback star",
)


# ---- Refrigerant charge -------------------------------------------------------------------------

REFRIGERANTS = (("R32", "R32", "A2L"), ("R410A", "R410A", "A1"), ("R22", "R22", "A1"), ("R454B", "R454B", "A2L"),
                ("R290", "R290 (propane)", "A3"), ("R134a", "R134a", "A1"), ("R407C", "R407C", "A1"), ("other", "Other", None))
SAFETY_REF = "ISO 817 / ASHRAE Standard 34 refrigerant safety classes"


def compute_charge(v, r, mode):
    extra_len = max(v["length"] - v["precharged"], 0)
    extra = extra_len * v["per_m"] / 1000          # kg
    total = v["factory"] + extra
    r.label = "Manufacturer-Based Selection"
    r.method = "Additional charge = extra pipe length × the manufacturer's additional charge per metre."
    r.formula("Additional charge = (actual pipe length − pre-charged length) × charge per metre")
    r.formula("Total charge = factory charge + additional charge")
    r.step(f"Extra length = {fmt(v['length'])} − {fmt(v['precharged'])} = {fmt(extra_len)} m")
    r.step(f"Additional = {fmt(extra_len)} m × {fmt(v['per_m'])} g/m = {fmt(extra * 1000, 0)} g")
    r.out("extra", "Additional charge", extra * 1000, unit="g", digits=0, highlight=True)
    r.out("total", "Total system charge", total, "mass", highlight=True)
    if v["length"] < v["precharged"]:
        r.warn("Pipe is shorter than the pre-charged length: follow the manufacturer's instructions (usually no charge is removed).")
    cls = dict((k, c) for k, _, c in REFRIGERANTS)[v["refrigerant"]]
    if cls:
        r.out("class", "Safety class", cls)
        r.ref(SAFETY_REF)
    if cls in ("A2L", "A3"):
        r.warn(f"{v['refrigerant']} is flammable (class {cls}). The maximum charge for the room size is limited by IEC 60335-2-40; "
               "check the manufacturer's minimum room area for this total charge, and use tools rated for flammable refrigerants.")
    if v["refrigerant"] == "R22":
        r.warn("R22 is being phased out under the Montreal Protocol; new supply is restricted.")
    r.assume("The charge per metre and pre-charged length are from the outdoor unit's installation manual (your inputs).")
    r.warn("Always charge by weight per the manufacturer's manual and check the maximum allowed pipe length and height difference.")


refrigerant_charge = Calculator(
    slug="refrigerant-charge",
    name="Refrigerant Additional Charge Calculator",
    category="Installation",
    summary="Additional and total refrigerant charge for long pipe runs, from the manufacturer's charge per metre, with safety warnings.",
    purpose="Work out how much gas to add for the actual pipe length of a split or VRF installation.",
    label="Manufacturer-Based Selection",
    fields=[
        Field("refrigerant", "Refrigerant", type="select", default="R32", options=tuple((k, n) for k, n, _ in REFRIGERANTS)),
        Field("factory", "Factory charge", "mass", "kg", minimum=0, maximum=1000, help="From the outdoor unit nameplate."),
        Field("precharged", "Pre-charged pipe length", "length", "m", minimum=0, maximum=200,
              help="Pipe length already covered by the factory charge (installation manual)."),
        Field("length", "Actual pipe length (one way)", "length", "m", minimum=0, exclusive_min=True, maximum=1000),
        Field("per_m", "Additional charge per metre", "mass_per_length", "g_m", minimum=0, maximum=1000,
              help="From the installation manual for your liquid pipe size."),
    ],
    compute=compute_charge,
    example={"refrigerant": "R32", "factory": 1.05, "precharged": 7.5, "length": 15, "per_m": 12},
    keywords="refrigerant charge gas additional r32 r410a pipe length",
)
