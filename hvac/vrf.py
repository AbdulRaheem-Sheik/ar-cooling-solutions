"""VRV / VRF system check: connection ratio, refrigerant charge over several liquid-pipe sizes,
refrigerant concentration in the smallest room, and pipe length / height limits.

Everything that differs between manufacturers (allowed connection ratio, charge per metre for
each pipe size, length and height limits) is an input from the maker's installation manual,
and so is the refrigerant concentration limit for the room (from the manual or the safety
standard). Nothing here is a manufacturer's figure."""

from .core import Calculator, Field, InputError, fmt
from .energy import REFRIGERANTS, SAFETY_REF

IDU_ROWS = 8
# Common copper liquid-pipe outside diameters in VRF installations, mm (inch sizes 1/4" to 1-1/8").
LIQUID_PIPES = (("6.35", '6.35 mm (1/4")'), ("9.52", '9.52 mm (3/8")'), ("12.7", '12.7 mm (1/2")'),
                ("15.88", '15.88 mm (5/8")'), ("19.05", '19.05 mm (3/4")'), ("22.22", '22.22 mm (7/8")'),
                ("25.4", '25.4 mm (1")'), ("28.58", '28.58 mm (1-1/8")'))
TR = 3516.8528420667


def pipe_key(size):
    return size.replace(".", "_")


def build_fields():
    fields = [
        Field("odu", "Outdoor unit cooling capacity", "capacity", "kW", minimum=0, exclusive_min=True, maximum=1e7,
              section="Outdoor unit", help="Rated cooling capacity of the outdoor unit (or combination) from the data sheet."),
        Field("ratio_min", "Lowest allowed connection ratio", None, "%", minimum=10, maximum=200, section="Outdoor unit",
              help="From the manufacturer's manual for this outdoor unit (often written as a % range)."),
        Field("ratio_max", "Highest allowed connection ratio", None, "%", minimum=10, maximum=200, section="Outdoor unit",
              help="From the same manual. Some makers allow more than 100 % only with conditions."),
    ]
    for i in range(1, IDU_ROWS + 1):
        sec = "Indoor units"
        fields.append(Field(f"idu{i}_name", f"Type {i}: name", type="text", required=False, default="", section=sec))
        fields.append(Field(f"idu{i}_cap", f"Type {i}: capacity each", "capacity", "kW", required=(i == 1),
                            minimum=0, exclusive_min=True, maximum=1e6, section=sec))
        fields.append(Field(f"idu{i}_qty", f"Type {i}: quantity", None, "units", required=False, default=1 if i == 1 else None,
                            minimum=1, maximum=500, type="integer", section=sec))
    fields += [
        Field("refrigerant", "Refrigerant", type="select", default="R410A", section="Refrigerant charge",
              options=tuple((k, n) for k, n, _ in REFRIGERANTS)),
        Field("factory", "Factory charge of the outdoor unit(s)", "mass", "kg", minimum=0, maximum=1000, section="Refrigerant charge",
              help="From the outdoor unit nameplate."),
    ]
    for size, label in LIQUID_PIPES:
        key = pipe_key(size)
        fields.append(Field(f"len_{key}", f"Liquid pipe {label}: total length", "length", "m", required=False, minimum=0,
                            maximum=10000, section="Refrigerant charge"))
        fields.append(Field(f"gpm_{key}", f"Liquid pipe {label}: charge per metre", "mass_per_length", "g_m", required=False,
                            minimum=0, maximum=2000, section="Refrigerant charge",
                            help="From the installation manual's additional charge table." if size == "6.35" else ""))
    fields += [
        Field("other_charge", "Other additional charge required by the manual", "mass", "kg", required=False, default=0,
              minimum=0, maximum=1000, section="Refrigerant charge",
              help="Any fixed extra the manual asks for (e.g. per outdoor unit or per indoor unit)."),
        Field("room_area", "Smallest room served: floor area", "area", "m2", required=False, minimum=0, exclusive_min=True,
              maximum=1e5, section="Room safety check", help="The smallest room with an indoor unit or pipes of this system."),
        Field("room_height", "Smallest room served: ceiling height", "length", "m", required=False, default=3, minimum=1,
              maximum=30, section="Room safety check"),
        Field("limit", "Refrigerant concentration limit", "density", "kg_m3", required=False, minimum=0.01, maximum=2,
              section="Room safety check",
              help="From the manufacturer's manual or the refrigerant safety standard (EN 378 / ISO 5149 / IS 660) for this refrigerant."),
        Field("pipe_actual", "Longest pipe run (actual)", "length", "m", required=False, minimum=0, maximum=2000, section="Pipe limits"),
        Field("pipe_allowed", "Maximum allowed pipe run", "length", "m", required=False, minimum=0, maximum=2000, section="Pipe limits",
              help="From the manual."),
        Field("height_actual", "Height difference outdoor ↔ indoor", "length", "m", required=False, minimum=0, maximum=500, section="Pipe limits"),
        Field("height_allowed", "Maximum allowed height difference", "length", "m", required=False, minimum=0, maximum=500,
              section="Pipe limits"),
    ]
    return fields


def compute_vrf(v, r, mode):
    r.label = "Manufacturer-Based Selection"
    r.method = ("Connection ratio = total indoor capacity ÷ outdoor capacity; additional charge = each liquid-pipe length × "
                "its charge per metre; room concentration = total charge ÷ room volume. All limits are the values you "
                "entered from the manufacturer's manual or the safety standard.")
    r.formula("Connection ratio = Σ (indoor capacity × quantity) ÷ outdoor capacity × 100 %")
    r.formula("Additional charge = Σ (liquid pipe length × charge per metre) + other additions")
    r.formula("Total charge = factory charge + additional charge")
    r.formula("Concentration = total charge ÷ smallest room volume  (kg/m³), compared with the limit")

    # Indoor units and connection ratio
    rows, total = [], 0.0
    for i in range(1, IDU_ROWS + 1):
        cap, qty = v[f"idu{i}_cap"], v[f"idu{i}_qty"]
        if cap is None and qty is None:
            continue
        if cap is None:
            raise InputError(f"idu{i}_cap", "Enter the capacity for this indoor unit type, or clear its quantity.")
        qty = int(qty or 1)
        name = v[f"idu{i}_name"] or f"Type {i}"
        total += cap * qty
        rows.append([name, f"{fmt(cap / 1000, 2)} kW ({fmt(cap / TR, 2)} TR)", str(qty), f"{fmt(cap * qty / 1000, 2)} kW"])
    if v["ratio_min"] >= v["ratio_max"]:
        raise InputError("ratio_max", "The highest ratio must be more than the lowest.")
    ratio = total / v["odu"] * 100
    ok_ratio = v["ratio_min"] <= ratio <= v["ratio_max"]
    rows.append(["Total", "", str(sum(int(row[2]) for row in rows)), f"{fmt(total / 1000, 2)} kW"])
    r.table("Indoor units", ["Indoor unit", "Capacity each", "Qty", "Capacity"], rows)
    r.step(f"Total indoor capacity = {fmt(total / 1000, 3)} kW; outdoor = {fmt(v['odu'] / 1000, 3)} kW")
    r.step(f"Connection ratio = {fmt(total / 1000, 3)} ÷ {fmt(v['odu'] / 1000, 3)} × 100 = {fmt(ratio, 1)} % "
           f"(allowed {fmt(v['ratio_min'])}–{fmt(v['ratio_max'])} %)")
    r.out("ratio", "Connection ratio", ratio, unit="%", digits=1, highlight=True,
          note="Within the allowed range" if ok_ratio else "OUTSIDE the allowed range")
    r.out("indoor_total", "Total indoor unit capacity", total, "capacity")
    checks = [["Connection ratio", f"{fmt(ratio, 1)} %", f"{fmt(v['ratio_min'])}–{fmt(v['ratio_max'])} %", "OK" if ok_ratio else "NOT OK"]]
    if not ok_ratio:
        r.warn(f"Connection ratio {fmt(ratio, 1)} % is outside the allowed {fmt(v['ratio_min'])}–{fmt(v['ratio_max'])} %: "
               "change the indoor units or the outdoor unit.")
    if ratio > 100:
        r.warn("Above 100 %, the indoor units can't all run at full capacity at the same time; this relies on diversity "
               "(not every room at its peak together). Check that this suits the building's use.")

    # Refrigerant charge
    pipe_rows, extra = [], 0.0
    for size, label in LIQUID_PIPES:
        key = pipe_key(size)
        length, gpm = v[f"len_{key}"], v[f"gpm_{key}"]
        if not length:
            continue
        if gpm is None:
            raise InputError(f"gpm_{key}", "Enter the charge per metre for this pipe size from the manual.")
        kg = length * gpm / 1000
        extra += kg
        pipe_rows.append([label, f"{fmt(length)} m", f"{fmt(gpm)} g/m", f"{fmt(kg, 3)} kg"])
        r.step(f"Liquid pipe {label}: {fmt(length)} m × {fmt(gpm)} g/m = {fmt(kg, 3)} kg")
    other = v["other_charge"] or 0.0
    if other:
        pipe_rows.append(["Other additions (manual)", "", "", f"{fmt(other, 3)} kg"])
    extra_total = extra + other
    total_charge = v["factory"] + extra_total
    pipe_rows.append(["Additional charge", "", "", f"{fmt(extra_total, 3)} kg"])
    pipe_rows.append(["Total system charge", "", "", f"{fmt(total_charge, 3)} kg"])
    r.table("Refrigerant charge", ["Item", "Length", "Charge per metre", "Charge"], pipe_rows)
    r.step(f"Total charge = factory {fmt(v['factory'], 3)} kg + additional {fmt(extra_total, 3)} kg = {fmt(total_charge, 3)} kg")
    r.out("extra", "Additional refrigerant to add", extra_total, "mass", highlight=True)
    r.out("total_charge", "Total system charge", total_charge, "mass", highlight=True)
    if not pipe_rows[:-2] and not other:
        r.warn("No liquid pipe lengths entered: the additional charge is 0.")

    # Room safety
    cls = dict((k, c) for k, _, c in REFRIGERANTS)[v["refrigerant"]]
    if cls:
        r.out("class", "Refrigerant safety class", cls)
        r.ref(SAFETY_REF)
    if v["room_area"] and v["limit"]:
        volume = v["room_area"] * v["room_height"]
        conc = total_charge / volume
        ok_room = conc <= v["limit"]
        r.step(f"Smallest room volume = {fmt(v['room_area'])} m² × {fmt(v['room_height'])} m = {fmt(volume)} m³")
        r.step(f"Concentration = {fmt(total_charge, 3)} kg ÷ {fmt(volume)} m³ = {fmt(conc, 3)} kg/m³ (limit {fmt(v['limit'], 3)} kg/m³)")
        r.out("concentration", "Concentration if all refrigerant leaks into the smallest room", conc, unit="kg/m³", digits=3,
              highlight=True, note="Within the limit" if ok_room else "ABOVE the limit")
        r.out("min_volume", "Smallest room volume this charge needs", total_charge / v["limit"], "volume")
        checks.append(["Room concentration", f"{fmt(conc, 3)} kg/m³", f"≤ {fmt(v['limit'], 3)} kg/m³", "OK" if ok_room else "NOT OK"])
        if not ok_room:
            r.warn("The refrigerant concentration in the smallest room is above the limit. Typical remedies (check the "
                   "manual and the standard): split the system so each has less gas, connect the room to a larger space with "
                   "a permanent opening, or add leak detection with ventilation/shut-off valves.")
        r.assume("Concentration check assumes all the system's refrigerant leaks into the smallest room and stays there "
                 "(the usual worst case in refrigerant safety standards).")
    else:
        r.warn("Room safety check not done: enter the smallest room's area and the concentration limit.")
    if cls in ("A2L", "A3"):
        r.warn(f"{v['refrigerant']} is flammable (class {cls}): the allowed charge also depends on room area and unit mounting "
               "height under IEC 60335-2-40. Follow the manufacturer's manual; this simple concentration check is not enough.")

    # Pipe limits
    for name, act, allowed in (("Longest pipe run", "pipe_actual", "pipe_allowed"),
                               ("Height difference", "height_actual", "height_allowed")):
        if v[act] is not None and v[allowed] is not None:
            ok = v[act] <= v[allowed]
            checks.append([name, f"{fmt(v[act])} m", f"≤ {fmt(v[allowed])} m", "OK" if ok else "NOT OK"])
            if not ok:
                r.warn(f"{name} {fmt(v[act])} m is more than the allowed {fmt(v[allowed])} m.")
    r.table("Checks", ["Check", "This system", "Limit (your input)", "Result"], checks)
    failed = [c[0] for c in checks if c[3] != "OK"]
    r.out("verdict", "Overall", "All entered checks pass" if not failed else "Check: " + ", ".join(failed), highlight=True)

    r.assume("Connection ratio limits, charge per metre and pipe limits are from the manufacturer's manual (your inputs).")
    r.warn("Refrigerant pipe sizes, branch (Refnet/joint) kits and the capacity loss for long pipes and height differences "
           "must be taken from the manufacturer's selection software or manual.")
    r.ref("Manufacturer's VRV/VRF installation manual (connection ratio, additional charge, pipe limits)")
    r.ref("EN 378-1 / ISO 5149-1 / IS 660: refrigerant quantity limits in occupied spaces")


vrf_system = Calculator(
    slug="vrf-system",
    name="VRV / VRF System Check",
    category="Installation",
    summary="Connection ratio, refrigerant charge over several pipe sizes, the smallest-room safety check and pipe limits for a VRV/VRF system.",
    purpose="Check a VRV/VRF system layout against the manufacturer's limits and the refrigerant safety limit before installation.",
    label="Manufacturer-Based Selection",
    modes=("quick",),
    fields=build_fields(),
    compute=compute_vrf,
    example={"odu": 45, "odu__unit": "kW", "ratio_min": 50, "ratio_max": 130,
             "idu1_name": "4-way cassette 5.6 kW", "idu1_cap": 5.6, "idu1_cap__unit": "kW", "idu1_qty": 4,
             "idu2_name": "Wall-mounted 3.6 kW", "idu2_cap": 3.6, "idu2_cap__unit": "kW", "idu2_qty": 3,
             "idu3_name": "Ducted 11.2 kW", "idu3_cap": 11.2, "idu3_cap__unit": "kW", "idu3_qty": 1,
             "refrigerant": "R410A", "factory": 11.8,
             "len_9_52": 60, "gpm_9_52": 54, "len_12_7": 25, "gpm_12_7": 110, "len_15_88": 10, "gpm_15_88": 170,
             "other_charge": 0, "room_area": 12, "room_height": 2.7, "limit": 0.44,
             "pipe_actual": 85, "pipe_allowed": 165, "height_actual": 12, "height_allowed": 50},
    keywords="vrv vrf variable refrigerant flow connection ratio refrigerant charge concentration daikin multi",
)
