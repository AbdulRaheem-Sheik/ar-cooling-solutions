"""Unit converter: every unit the calculators use, from one value."""

from .core import UNITS, Calculator, Field, fmt, from_si, unit_label

QUANTITIES = (
    ("capacity", "Cooling capacity (TR, kW, BTU/h)"), ("power", "Power (kW, HP)"), ("airflow", "Airflow (CFM, m³/h, L/s)"),
    ("waterflow", "Water flow (GPM, m³/h, L/s)"), ("temperature", "Temperature"), ("temp_diff", "Temperature difference"),
    ("pressure", "Pressure (Pa, in WC, psi, bar)"), ("velocity", "Velocity (m/s, FPM)"), ("length", "Length"),
    ("area", "Area"), ("volume", "Volume"), ("mass", "Mass"), ("u_value", "U-value"),
    ("pressure_gradient", "Friction rate"),
)


def compute_convert(v, r, mode):
    kind = v["quantity"]
    value = v[f"value_{kind}"]
    rows = [[unit_label(kind, u), fmt(from_si(value, kind, u), 4 if abs(from_si(value, kind, u)) < 1000 else 1)]
            for u in UNITS[kind]]
    r.label = "Engineering Calculation"
    r.method = "Exact conversion factors (1 TR = 12,000 BTU/h; 1 BTU/h = 0.29307107 W; 1 CFM = 0.47194745 L/s; 1 in WC = 249.0889 Pa)."
    r.table("Converted values", ["Unit", "Value"], rows)
    r.out("si", "In SI units", value, kind, highlight=True)
    r.ref("NIST Special Publication 811, Guide for the Use of the International System of Units (conversion factors)")


unit_converter = Calculator(
    slug="unit-converter",
    name="HVAC Unit Converter",
    category="Unit conversion",
    summary="Convert tons, kW, BTU/h, CFM, GPM, pressures, temperatures and more in one step.",
    purpose="Convert any HVAC quantity to every common unit.",
    modes=("quick",),
    fields=[Field("quantity", "Quantity", type="select", default="capacity", options=QUANTITIES)]
    + [Field(f"value_{kind}", "Value", kind, list(UNITS[kind])[0], minimum=-273.15 if kind == "temperature" else None,
             show_if=("quantity", kind)) for kind, _ in QUANTITIES],
    compute=compute_convert,
    example={"quantity": "capacity", "value_capacity": 1.5, "value_capacity__unit": "TR"},
    keywords="unit converter ton kw btu cfm gpm pa psi fahrenheit",
)
