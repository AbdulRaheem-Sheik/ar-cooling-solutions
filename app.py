import hashlib
import hmac
import html
import json
import logging
import os
import re
import secrets
import sqlite3
import threading
import time
from datetime import date, datetime, timedelta
from pathlib import Path

from dotenv import load_dotenv
from flask import Flask, Response, abort, redirect, render_template, request, send_file, send_from_directory, session, url_for
from flask_wtf.csrf import CSRFError, CSRFProtect


BASE_DIR = Path(__file__).resolve().parent
# Settings and secrets come from the environment; locally they live in .env (never committed).
load_dotenv(BASE_DIR / ".env")

# Content (products, services, spare parts, compressor models, home page items) lives in a
# SQLite database (store.py), first filled from the JSON files in data/.
import store  # noqa: E402  (after load_dotenv, so AR_DATABASE_PATH from .env applies)
import enquiries  # noqa: E402  (saved customer enquiries and their team notifications)
import hvac  # noqa: E402  (HVAC calculators: every formula runs on the server, see hvac/core.py)
import social_posts  # noqa: E402  (social posts created on the server by the posting task)

# Log lines (e.g. "Enquiry AR-... saved") go to the server's journal. They never contain
# customers' details: see enquiries.py.
logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")

# Public address of the site (sitemap, share links and the Page row in enquiry emails).
SITE_URL = os.environ.get("AR_SITE_URL", "https://arcooling.in").rstrip("/")
# Enquiries: both forms post to /enquiry/submit/ on this server (enquiry_submit below). The
# enquiry is checked, saved in the enquiries database, and only then emailed to the right team
# (enquiries.py). Which inbox each team uses is set on the server (AR_ENQUIRY_INBOX_*); any
# team without its own inbox uses the general one.

# Admin edits the content database. It is not part of the static site, so it only works
# where the Flask app itself runs. It has no built-in default login: it stays disabled
# until both values are set in .env (or the host's environment settings).
ADMIN_USERNAME = os.environ.get("AR_ADMIN_USERNAME", "").strip()
ADMIN_PASSWORD = os.environ.get("AR_ADMIN_PASSWORD", "")
ADMIN_MIN_PASSWORD_LENGTH = 12
ADMIN_ENABLED = bool(ADMIN_USERNAME) and len(ADMIN_PASSWORD) >= ADMIN_MIN_PASSWORD_LENGTH

def get_product_types():
    return store.all_records("products")


def get_product(slug):
    for product in get_product_types():
        if product.get("slug") == slug:
            return product
    return None


def get_spare_categories():
    return store.all_records("spares")


def get_services():
    return store.all_records("services")


def get_service(slug):
    for service in get_services():
        if service.get("slug") == slug:
            return service
    return None


def get_featured_spare():
    return store.get_record("site", "featured-spare")


# Home page content: counters, reviews and FAQs (data/home/*.json).
# Entries marked "sample": true are stand-ins for real content. They show in the local
# preview (with a "Sample" badge) but never in the static build that goes live.
SHOW_SAMPLE_CONTENT = os.environ.get("AR_STATIC_BUILD") != "1"


def load_home_items(name):
    items = store.get_record("home", name)["items"]
    return [item for item in items if SHOW_SAMPLE_CONTENT or not item.get("sample")]


def slugify(text):
    return "-".join("".join(c if c.isalnum() else " " for c in text.lower()).split())


def get_compressor_brands():
    """Brands with their series and models. Each model gets its brand, series, slug and
    display name filled in, so templates and routes can use any model on its own."""
    brands = store.all_records("compressors")
    for brand in brands:
        for series in brand["series"]:
            for model in series["models"]:
                # Models with a maker's code get name/slug from it; generic ones set their own.
                if "model" in model:
                    model.setdefault("name", f"{brand['brand']} {model['model']}")
                    model.setdefault("slug", f"{brand['slug']}-{model['model'].lower()}")
                model["brand"], model["series"] = brand, series
                model["capacity"] = format_capacity(model.get("capacity_btuh"))
    return brands


def get_compressor_models():
    return [model for brand in get_compressor_brands() for series in brand["series"] for model in series["models"]]


def get_compressor_model(slug):
    return next((model for model in get_compressor_models() if model["slug"] == slug), None)


def format_capacity(btuh):
    """'~6.75 TR' from BTU/h (1 TR = 12,000 BTU/h), or '' when unknown."""
    if not btuh:
        return ""
    return f"~{btuh / 12000:.2f}".rstrip("0").rstrip(".") + " TR"


def compressor_specs(model):
    """(label, value) rows for a compressor model page. A model's own "specs" list
    (label/value pairs) overrides or adds to the rows built from its series."""
    series, btuh = model["series"], model.get("capacity_btuh")
    specs = {
        "Brand": series.get("brands") or model["brand"]["brand"],
        "Series": series["name"],
        "Model": model.get("model") or "Matched to your unit",
        "Compressor type": series["type"],
        "Refrigerant": series["refrigerant"],
        "Nominal capacity": f"{btuh:,} BTU/h · {model['capacity']} · ~{btuh * 0.000293071:.1f} kW" if btuh else "Depends on refrigerant and operating conditions",
        "Application": series["application"],
        "Power supply": series.get("power_supply") or "On request",   # a list shows one per line
    }
    specs.update({spec["label"]: spec["value"] for spec in model.get("specs", [])})
    return list(specs.items())


# Collections the admin can edit.
EDITABLE_COLLECTIONS = ("products", "spares", "services", "compressors")


def resolve_record_name(collection, item_name):
    """The database name of an editable record, from its name or slug (None if not found)."""
    if collection not in EDITABLE_COLLECTIONS:
        return None
    return store.find_name(collection, item_name)


BUSINESS = {
    "name": "AR Cooling Solutions",
    "phone_display": "+91 88013 81405",
    "phone_e164": "+918801381405",
    # Second number, shown with the first in the contact section.
    "phone2_display": "+91 88010 31846",
    "phone2_e164": "+918801031846",
    "whatsapp_number": "918801381405",
    # A promised call-back time shown after an enquiry, e.g. "within 2 working hours". Leave
    # empty until the business has agreed one it can always keep: then no time is promised.
    "callback_window": "",
    "email": "enquiry@arcooling.in",
    # Opening hours, shown across the site. Keep opening_days / opens / closes in step
    # (they are given to Google in the home page's structured data).
    "hours": "Mon – Sat, 9am – 7pm",
    "opening_days": ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"],
    "opens": "09:00",
    "closes": "19:00",
    # Social profiles, shown as buttons on the right edge of every page. Empty = hidden.
    "linkedin_url": "https://www.linkedin.com/company/arcooling/",
    "x_url": "https://x.com/arcooling_in",
    "facebook_url": "https://www.facebook.com/profile.php?id=61555687123321",
    "instagram_url": "https://www.instagram.com/arcooling_in/",
    "city": "Hyderabad",
    # The Google map in the contact section shows the shop's Google Maps listing: its exact
    # name there, its pin ("latitude,longitude"), the zoom (higher = closer; 17 shows the
    # street) and the listing's own link for "Open in Google Maps".
    "map_query": "AR Cooling Solutions - AC Spare Parts & Services",
    "map_center": "17.4904683,78.4507238",
    "map_zoom": 17,
    "map_url": "https://www.google.com/maps?cid=7070758302627232181",
}
SPARE_ENQUIRY_CATEGORIES = (
    "Copper coils",
    "Compressors",
    "Capacitors",
    "Fan motors",
    "PCBs",
    "Remote controls",
    "Filters",
    "Refrigerant gases",
    "Valves",
    "Filter driers & accumulators",
    "Coils",
    "Controllers",
)
PRODUCT_FAMILIES = (
    {
        "id": "room-products",
        "name": "Room air conditioning",
        "short_name": "Room systems",
        "icon": "home",
        "description": "Independent systems for bedrooms, living spaces, shops and other individual rooms.",
    },
    {
        "id": "light-commercial-products",
        "name": "Light commercial systems",
        "short_name": "Light commercial",
        "icon": "fan",
        "description": "Flexible ceiling, concealed and packaged systems for offices, retail, hospitality and larger rooms.",
    },
    {
        "id": "central-products",
        "name": "Central, multi-zone and critical cooling",
        "short_name": "Central HVAC",
        "icon": "building",
        "description": "Scalable plant, zoned and precision systems for buildings, facilities and continuous cooling loads.",
    },
)
SERVICE_GROUPS = (
    {
        "id": "installation-setup",
        "name": "Installation & setup",
        "icon": "install",
        "description": "New installations, concealed piping before interiors, and safe relocation of existing units.",
    },
    {
        "id": "repairs",
        "name": "Repairs & troubleshooting",
        "icon": "wrench",
        "description": "Root-cause diagnosis and repair: cooling faults, gas leaks, compressors and control boards.",
    },
    {
        "id": "cleaning-maintenance",
        "name": "Cleaning & maintenance",
        "icon": "calendar",
        "description": "AMC plans, deep cleaning and duct cleaning that keep systems efficient and air clean.",
    },
    {
        "id": "commercial",
        "name": "Commercial projects",
        "icon": "building",
        "description": "Design, supply, installation and upkeep of HVAC systems for businesses and facilities.",
    },
)
BRAND_LOGOS = {
    "Blue Star": "blue_star.png",
    "Carrier": "carrier.png",
    "Copeland": "copeland.png",
    "Daikin": "daikin.png",
    "Danfoss": "danfosss.png",
    "O General": "general.png",
    "Godrej": "godrej.png",
    "Haier": "haier.png",
    "Hitachi": "hitachi.png",
    "LG": "lg.png",
    "Lloyd": "llyod.png",
    "Mandev": "mandev.png",
    "Mitsubishi Electric": "mistubushi_electric.png",
    "Mitsubishi Heavy Industries": "mistubushi_heavy.png",
    "Panasonic": "panasonic.png",
    "Rajco": "rajco.png",
    "Samsung": "samsung.png",
    "Toshiba": "toshiba.png",
    "Totaline": "totaline.png",
    "Trane": "trane.png",
    "V-Guard": "vguard.png",
    "Voltas": "voltas.png",
}
CLIENT_LOGOS = {
    "Aizant": "aizant.png",
    "Aureole Pharma-Tech": "aurelo.png",
    "Azad Engineering": "azad.png",
    "Biophore": "biophore.png",
    "Charge Infra": "charge_infra.png",
    "Granules": "granules.png",
    "Hetero": "hetero.png",
    "Kreative Organics": "kreative.png",
    "LuLu": "lulu.png",
    "Mack Pharmatech": "mack.png",
    "Maithri": "maithri.png",
    "MEIL": "meil.png",
    "Metrochem API": "metrochem.png",
    "Resolute": "quad.png",
    "Urban Kisaan": "urban_kisaan.png",
    "Wow! Momo": "wow_momo.png",
}


def get_product_categories():
    return tuple(product["name"] for product in get_product_types())


def get_service_categories():
    return tuple(service["name"] for service in get_services())


def get_enquiry_type(category):
    if category in SPARE_ENQUIRY_CATEGORIES:
        return "spare"
    if category in get_service_categories():
        return "service"
    if category in get_product_categories():
        return "product"
    return "general"   # "Other" and anything unrecognised


def get_enquiry_items():
    """What each Enquire link can point at, for the form's "You're enquiring about" card.

    The static enquiry page reads its query string in the browser, so this lookup is
    embedded in the page as JSON. Keys match the link parameters: product=, service=, part=.
    """
    items = {}
    for product in get_product_types():
        items[f"product:{product['slug']}"] = {
            "name": product["name"], "image": item_image(product), "icon": product.get("icon") or "snow",
            "url": url_for("product_detail", slug=product["slug"]),
            "meta": " · ".join(filter(None, (product.get("capacity"), product.get("use_case")))),
            "kind": "product",
        }
    for service in get_services():
        items[f"service:{service['slug']}"] = {
            "name": service["name"], "image": item_image(service), "icon": service.get("icon") or "wrench",
            "url": url_for("service_detail", slug=service["slug"]),
            "meta": service.get("duration", ""), "kind": "service",
        }
    for category in get_spare_categories():
        for part in category.get("parts", []):
            items[f"part:{part['name']}"] = {
                "name": part["name"], "image": item_image(part), "icon": category.get("icon") or "spark",
                "url": spare_part_url(category, part),
                "meta": category["name"], "kind": "part",
            }
    for model in get_compressor_models():
        items[f"part:{model['name']}"] = {
            "name": model["name"], "image": item_image(model), "icon": "compressor",
            "url": url_for("compressor_detail", slug=model["slug"]),
            "meta": " · ".join(filter(None, (model["series"]["name"], model["capacity"]))), "kind": "part",
        }
    return items


TEMPLATE_DIR = BASE_DIR / "templates"
STATIC_DIR = BASE_DIR / "static"

app = Flask(
    __name__,
    template_folder=str(TEMPLATE_DIR),
    static_folder=str(STATIC_DIR),
)


def load_secret_key():
    """The key that signs the local admin login cookie.

    It must come from the environment (.env), never the code, which is public on GitHub.
    The static build generates a throwaway key, since the live site has no logins.
    """
    key = os.environ.get("SECRET_KEY", "")
    if len(key) < 32:
        raise RuntimeError(
            "SECRET_KEY is missing or shorter than 32 characters. Generate one with\n"
            '    python -c "import secrets; print(secrets.token_hex(32))"\n'
            "and set it in .env (local) or in your host's environment settings."
        )
    return key


app.config.update(
    SECRET_KEY=load_secret_key(),
    SESSION_COOKIE_HTTPONLY=True,        # page scripts can't read the cookie
    SESSION_COOKIE_SAMESITE="Lax",       # not sent with form posts from other sites
    # Form tokens last as long as the browser session, so a form left open isn't rejected.
    WTF_CSRF_TIME_LIMIT=None,
)

# On the server, Caddy handles HTTPS and passes requests on to the app (deploy/oracle/).
# AR_BEHIND_PROXY=1 makes the app trust Caddy's "the visitor used https" headers, and only
# send the admin login cookie over HTTPS. Leave it unset when running on your own PC.
if os.environ.get("AR_BEHIND_PROXY") == "1":
    from werkzeug.middleware.proxy_fix import ProxyFix

    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)
    app.config["SESSION_COOKIE_SECURE"] = True

# Every admin POST form must carry a token from our own pages (blocks forged cross-site submissions).
csrf = CSRFProtect(app)

CSRF_RETRY_MESSAGE = "Your session expired before the form was sent. Please check the details and submit again."

_static_versions = {}


@app.url_defaults
def add_static_version(endpoint, values):
    """Add ?v=<content hash> to every static file URL, so browsers fetch a changed
    stylesheet, script or image right after a deploy instead of a cached copy."""
    if endpoint != "static" or "filename" not in values:
        return
    path = STATIC_DIR / values["filename"]
    if not path.is_file():
        return
    stamp = path.stat().st_mtime_ns
    cached = _static_versions.get(path)
    if not cached or cached[0] != stamp:
        cached = (stamp, hashlib.sha256(path.read_bytes()).hexdigest()[:10])
        _static_versions[path] = cached
    values["v"] = cached[1]


SNOW_EFFECT = True   # gentle falling snow in the background of every page; False turns it off

# Item photos without an "image" in the data file: drop static/images/<slug>.webp in and
# the card shows it. Until then the card keeps its icon placeholder.
OG_BANNER = "images/og-banner.jpg"   # 1200x630 share image, made by tools/make_og_banner.py


@app.template_global()
def faq_schema(faqs):
    """FAQPage structured data (schema.org) for Google, from question/answer pairs."""
    return {
        "@context": "https://schema.org",
        "@type": "FAQPage",
        "mainEntity": [
            {"@type": "Question", "name": faq["question"], "acceptedAnswer": {"@type": "Answer", "text": faq["answer"]}}
            for faq in faqs
        ],
    }


@app.template_global()
def item_image(item):
    """Photo URL for a product, service or part: its own "image", else /static/images/<slug>.webp
    when that file exists, else "" (the icon placeholder is shown)."""
    if item.get("image"):
        return item["image"]
    filename = f"images/{item.get('slug') or slugify(item['name'])}.webp"
    if (STATIC_DIR / filename).is_file():
        return url_for("static", filename=filename)
    return ""


def get_social_profiles():
    """(network, label, url) for each social profile that has a URL, in display order."""
    networks = [("linkedin", "LinkedIn"), ("x", "X"), ("facebook", "Facebook"), ("instagram", "Instagram")]
    return [(key, label, BUSINESS[f"{key}_url"]) for key, label in networks if BUSINESS.get(f"{key}_url")]


def get_nav_menus():
    """Dropdowns in the main menu, by nav key: (group name, group link, [(item name, item link)])."""
    products, services = get_product_types(), get_services()
    return {
        "products": [
            (family["short_name"], f"/products/#{family['id']}",
             [(p["name"], f"/products/{p['slug']}/") for p in products if p.get("family") == family["id"]])
            for family in PRODUCT_FAMILIES
        ],
        "services": [
            (group["name"], f"/services/#{group['id']}", items)
            for group in SERVICE_GROUPS
            if (items := [(s["name"], f"/services/{s['slug']}/") for s in services if s.get("group") == group["id"]])
        ],
        # Spare parts have no pages of their own, so the menu lists the categories.
        "parts": [
            ("Categories", "/parts/", [(c["name"], f"/parts/#{c['slug']}") for c in get_spare_categories()]),
            ("Compressor models", "/parts/compressors/",
             [(b["brand"], f"/parts/compressors/#{b['slug']}") for b in get_compressor_brands()]),
        ],
        "about": [
            ("Company", "/about/", [("About us", "/about/"), ("Our clients", "/clients/")]),
            ("Tools", "/hvac-calculators/",
             [("HVAC calculators", "/hvac-calculators/")]
             + [(c.name.replace(" Calculator", ""), f"/hvac-calculators/{c.slug}/")
                for c in (hvac.BY_SLUG[slug] for slug in ("room-heat-load", "ac-tonnage", "unit-converter"))]),
        ],
    }


@app.context_processor
def inject_site_settings():
    """Logos (shown above the footer on every page) and site-wide settings."""
    return {
        "brand_logos": BRAND_LOGOS,
        "client_logos": CLIENT_LOGOS,
        "site_url": SITE_URL,
        "snow_effect": SNOW_EFFECT,
        "og_banner": OG_BANNER,
        "social_profiles": get_social_profiles(),
        "nav_menus": get_nav_menus(),
        # Where both enquiry forms post (see static/js/contact.js and enquiry.js).
        "enquiry_submit_url": url_for("enquiry_submit"),
    }


@app.template_global()
def product_enquiry_url(product, variant=None):
    """Enquiry form link prefilled with a product (and optionally one capacity option)."""
    summary = product["name"]
    if variant:
        summary += f" – {variant['capacity']}"
        if variant.get("suits"):
            summary += f" ({variant['suits']})"
    elif product.get("capacity"):
        summary += f" – capacity range {product['capacity']}"
    details = [summary]
    if product.get("use_case"):
        details.append(f"Application: {product['use_case']}")
    details.append("Quantity: 1")
    return url_for(
        "product_enquiry",
        product=product["slug"],
        category=product["name"],
        product_description="\n".join(details),
        comments=f"Please share price, availability and installation details for {product['name']}.",
    )


@app.template_global()
def service_enquiry_url(service, option=None):
    """Enquiry form link prefilled with a service (and optionally one service option)."""
    summary = f"{service['name']} service"
    if option:
        summary += f" – {option['name']}"
    details = [summary, "AC brand / type: ", "Number of units: 1"]
    return url_for(
        "product_enquiry",
        service=service["slug"],
        category=service["name"],
        product_description="\n".join(details),
        comments="Please contact me to schedule a visit.",
    )


@app.template_global()
def spare_enquiry_url(category, part=None):
    """Enquiry form link prefilled with a spare-part category (and optionally one part)."""
    item_name = part["name"] if part else category["name"]
    details = [f"{item_name} ({category['name']})", "AC brand / model: ", "Quantity: 1"]
    params = {
        "category": category["enquiry_category"],
        "product_description": "\n".join(details),
        "comments": "Please confirm compatibility, price and availability.",
    }
    if part:
        params["part"] = part["name"]
    return url_for("product_enquiry", **params)


# Spare-part categories whose parts have a page of their own: category slug -> endpoint.
SPARE_DETAIL_ENDPOINTS = {"gases": "gas_detail", "copper-coils": "copper_detail"}
app.add_template_global(SPARE_DETAIL_ENDPOINTS, "spare_detail_endpoints")


@app.template_global()
def spare_part_url(category, part):
    """A part's own page if it has one, otherwise its category on the spare parts page."""
    endpoint = SPARE_DETAIL_ENDPOINTS.get(category["slug"])
    if endpoint and part.get("slug"):
        return url_for(endpoint, slug=part["slug"])
    if part.get("slug") and part.get("specs"):
        if category["slug"] == "compressors":  # shares /parts/compressors/ with the model pages
            return url_for("compressor_detail", slug=part["slug"])
        return url_for("part_detail", category_slug=category["slug"], slug=part["slug"])
    return url_for("spare_parts") + f"#{category['slug']}"


def get_spec_parts():
    """(category, part) for every spare part with its own specification page (part_detail.html)."""
    return [(c, p) for c in get_spare_categories() if c["slug"] not in SPARE_DETAIL_ENDPOINTS
            for p in c["parts"] if p.get("slug") and p.get("specs")]


def render_part_detail(category, item):
    return render_template("part_detail.html", business=BUSINESS, category=category, item=item)


def get_spare_category(slug):
    return next((c for c in get_spare_categories() if c["slug"] == slug), None)


def admin_required(view):
    def wrapped(*args, **kwargs):
        if not session.get("admin_logged_in"):
            return redirect(url_for("admin_login"))
        return view(*args, **kwargs)

    wrapped.__name__ = view.__name__
    return wrapped


@app.get("/")
def home():
    return render_template(
        "index.html",
        business=BUSINESS,
        services=get_services(),
        products=get_product_types(),
        stats=load_home_items("stats"),
        testimonials=load_home_items("testimonials"),
        faqs=load_home_items("faqs"),
    )


@app.get("/services/")
def services():
    return render_template(
        "services.html",
        business=BUSINESS,
        services=get_services(),
        groups=SERVICE_GROUPS,
    )


@app.get("/services/<slug>/")
def service_detail(slug):
    service = get_service(slug)
    if service is None:
        abort(404)
    all_services = get_services()
    related = [s for s in all_services if s.get("group") == service.get("group") and s["slug"] != slug]
    related += [s for s in all_services if s not in related and s["slug"] != slug]
    related = related[:3]
    return render_template(
        "service_detail.html",
        business=BUSINESS,
        service=service,
        related=related,
    )


@app.get("/about/")
def about():
    return render_template("about.html", business=BUSINESS)


@app.get("/clients/")
def clients():
    return render_template("clients.html", business=BUSINESS)


@app.get("/parts/")
def spare_parts():
    return render_template(
        "spare_parts.html",
        business=BUSINESS,
        categories=get_spare_categories(),
        featured_spare=get_featured_spare(),
        compressor_brands=get_compressor_brands(),
    )


def get_compressor_category():
    return get_spare_category("compressors")


@app.get("/parts/compressors/")
def compressors():
    return render_template(
        "compressors.html",
        business=BUSINESS,
        category=get_compressor_category(),
        brands=get_compressor_brands(),
    )


@app.get("/parts/compressors/<slug>/")
def compressor_detail(slug):
    model = get_compressor_model(slug)
    if model is None:
        # compressor types (rotary, scroll, ...) have spec pages at the same level as the models
        category = get_compressor_category()
        item = next((p for p in category["parts"] if p.get("slug") == slug and p.get("specs")), None)
        if item is None:
            abort(404)
        return render_part_detail(category, item)
    return render_template(
        "compressor_detail.html",
        business=BUSINESS,
        category=get_compressor_category(),
        model=model,
        specs=compressor_specs(model),
    )


@app.get("/parts/copper-coils/<slug>/")
def copper_detail(slug):
    category = get_spare_category("copper-coils")
    item = next((p for p in category["parts"] if p.get("slug") == slug), None)
    if item is None:
        abort(404)
    if not item.get("size_chart"):  # accessories without a size guide use the general spec page
        return render_part_detail(category, item)
    return render_template("copper_detail.html", business=BUSINESS, category=category, item=item)


@app.get("/parts/gases/<slug>/")
def gas_detail(slug):
    category = get_spare_category("gases")
    gas = next((g for g in category["parts"] if g.get("slug") == slug), None)
    if gas is None:
        abort(404)
    return render_template("gas_detail.html", business=BUSINESS, category=category, gas=gas)


@app.get("/parts/<category_slug>/<slug>/")
def part_detail(category_slug, slug):
    category = get_spare_category(category_slug)
    if category is None or category_slug in SPARE_DETAIL_ENDPOINTS:
        abort(404)
    item = next((p for p in category["parts"] if p.get("slug") == slug and p.get("specs")), None)
    if item is None:
        abort(404)
    return render_part_detail(category, item)


@app.get("/products/")
def products():
    return render_template(
        "products.html",
        business=BUSINESS,
        products=get_product_types(),
        families=PRODUCT_FAMILIES,
    )


@app.get("/products/<slug>/")
def product_detail(slug):
    product = get_product(slug)
    if product is None:
        abort(404)
    family = next((f for f in PRODUCT_FAMILIES if f["id"] == product.get("family")), None)
    related = [
        p for p in get_product_types()
        if p.get("family") == product.get("family") and p["slug"] != slug
    ]
    return render_template(
        "product_detail.html",
        business=BUSINESS,
        product=product,
        family=family,
        related=related,
    )


# Admin addresses also work with a trailing slash (/admin/, /admin/login/), as typed or
# autocompleted; public pages keep one address each, which search engines prefer.
@app.get("/admin", strict_slashes=False)
@admin_required
def admin_dashboard():
    product_entries = get_product_types()
    spare_entries = get_spare_categories()
    return render_template(
        "admin_dashboard.html",
        business=BUSINESS,
        products=product_entries,
        spares=spare_entries,
        compressor_brands=get_compressor_brands(),
        services=get_services(),
        enquiry_counts=enquiries.counts(),
        social_count=social_counts(),
    )


def social_counts():
    """How many social posts are kept in git and on the server, for the dashboard."""
    sources = [p["source"] for p in get_all_social_posts()]
    return {"git": sources.count("git"), "server": sources.count("server")}


@app.get("/admin/enquiries", strict_slashes=False)
@admin_required
def admin_enquiries():
    status = request.args.get("status")
    if status not in {"failed", "pending", "sent"}:
        status = None
    return render_template(
        "admin_enquiries.html",
        business=BUSINESS,
        rows=enquiries.recent(300, status),
        status=status,
        counts=enquiries.counts(),
        queue_label=enquiries.queue_label,
        notify_backend=enquiries.backend(),
        email_rows=enquiries.email_rows,
        message=session.pop("enquiry_admin_message", None),
    )


@app.post("/admin/enquiries/<reference>/retry")
@admin_required
def admin_enquiry_retry(reference):
    if REFERENCE_PATTERN.fullmatch(reference) and enquiries.get(reference):
        sent = enquiries.notify(reference)
        session["enquiry_admin_message"] = (f"{reference}: email sent." if sent
                                            else f"{reference}: the email failed again. See the error below.")
    return redirect(url_for("admin_enquiries", status=request.args.get("status")))


@app.post("/admin/enquiries/retry-failed")
@admin_required
def admin_enquiries_retry_failed():
    sent, failed = enquiries.retry_failed()
    session["enquiry_admin_message"] = f"Sent {sent} waiting email(s); {failed} still failing."
    return redirect(url_for("admin_enquiries"))


# Social posts: one list of the posts in git and those sent by the posting task. Server posts
# can be deleted here; git posts are view-only (removing one stays a git change).

def find_social_post(post_id):
    """A post from the merged list (the git one if an id is in both), or None."""
    return next((p for p in get_all_social_posts() if p["id"] == post_id and not p.get("shadowed")), None)


@app.get("/admin/social", strict_slashes=False)
@admin_required
def admin_social():
    return render_template("admin_social.html", business=BUSINESS, posts=get_all_social_posts(),
                           message=session.pop("social_admin_message", None))


@app.get("/admin/social/<post_id>")
@admin_required
def admin_social_post(post_id):
    post = find_social_post(post_id)
    if post is None:
        return redirect(url_for("admin_social"))
    return render_template("admin_social_post.html", business=BUSINESS, post=post,
                           share_url=f"{SITE_URL}/go/{post_id}/", message=session.pop("social_admin_message", None))


@app.post("/admin/social/<post_id>/delete")
@admin_required
def admin_social_delete(post_id):
    post = find_social_post(post_id)
    if post is None:
        return redirect(url_for("admin_social"))
    if post["source"] != "server":
        session["social_admin_message"] = f"{post_id} is stored in git and is view-only here."
        return redirect(url_for("admin_social_post", post_id=post_id))
    if request.form.get("confirm") != "yes":
        session["social_admin_message"] = "Not deleted: tick the box to confirm first."
        return redirect(url_for("admin_social_post", post_id=post_id))
    social_posts.delete(post_id)
    session["social_admin_message"] = f"{post_id} deleted. Links already shared for this post no longer work."
    return redirect(url_for("admin_social"))


ADMIN_DISABLED_MESSAGE = (
    "Admin login is not set up. Set AR_ADMIN_USERNAME and AR_ADMIN_PASSWORD "
    f"(at least {ADMIN_MIN_PASSWORD_LENGTH} characters) in the server environment."
)


@app.get("/admin/login", strict_slashes=False)
def admin_login():
    error = None if ADMIN_ENABLED else ADMIN_DISABLED_MESSAGE
    return render_template("admin_login.html", business=BUSINESS, error=error)


@app.post("/admin/login")
def admin_login_submit():
    if not ADMIN_ENABLED:
        return render_template("admin_login.html", business=BUSINESS, error=ADMIN_DISABLED_MESSAGE), 503

    username = request.form.get("username", "").strip()
    password = request.form.get("password", "")

    # compare_digest takes the same time whether or not the start of the value matches.
    username_ok = secrets.compare_digest(username.encode(), ADMIN_USERNAME.encode())
    password_ok = secrets.compare_digest(password.encode(), ADMIN_PASSWORD.encode())
    if username_ok and password_ok:
        session.clear()
        session["admin_logged_in"] = True
        return redirect(url_for("admin_dashboard"))

    return render_template(
        "admin_login.html",
        business=BUSINESS,
        error="Invalid username or password.",
    ), 401


@app.post("/admin/logout")
def admin_logout():
    # POST (with a form token) so other sites can't log you out with a link.
    session.pop("admin_logged_in", None)
    return redirect(url_for("admin_login"))


@app.get("/admin/<collection>/<item_name>/edit")
@admin_required
def admin_edit(collection, item_name):
    name = resolve_record_name(collection, item_name)
    if name is None:
        return redirect(url_for("admin_dashboard"))

    record = store.get_record(collection, name)
    json_text = json.dumps(record, indent=2, ensure_ascii=False)
    return render_template(
        "admin_edit.html",
        business=BUSINESS,
        collection=collection,
        item_name=name,
        json_text=json_text,
    )


@app.post("/admin/<collection>/<item_name>/edit")
@admin_required
def admin_save(collection, item_name):
    name = resolve_record_name(collection, item_name)
    if name is None:
        return redirect(url_for("admin_dashboard"))

    raw_json = request.form.get("json_data", "")
    try:
        parsed = json.loads(raw_json)
    except json.JSONDecodeError:
        parsed = None
    if not isinstance(parsed, dict):   # every record is a JSON object; anything else would break the pages
        return render_template(
            "admin_edit.html",
            business=BUSINESS,
            collection=collection,
            item_name=name,
            json_text=raw_json,
            error="Invalid JSON. Please correct the content and try again.",
        )

    store.save_record(collection, name, parsed)   # the previous version is kept in the edit history
    return redirect(url_for("admin_dashboard"))


@app.get("/enquiry/")
def product_enquiry():
    """The enquiry form. The browser fills it in from the link's query string (so the page
    can be cached and built statically) and posts it to enquiry_submit."""
    product_categories = get_product_categories()
    service_categories = get_service_categories()
    return render_template(
        "product_enquiry.html",
        business=BUSINESS,
        product_categories=product_categories,
        service_categories=service_categories,
        spare_categories=SPARE_ENQUIRY_CATEGORIES,
        category_types={c: get_enquiry_type(c) for c in product_categories + service_categories + SPARE_ENQUIRY_CATEGORIES},
        enquiry_items=get_enquiry_items(),
        visit_days=VISIT_DAYS,
        visit_times=VISIT_TIMES,
    )


@app.get("/enquiry/thank-you/")
def enquiry_thanks():
    # ?ref= shows the reference after a no-JavaScript submission; only a real reference
    # pattern is shown, never other text from the address.
    reference = request.args.get("ref", "")
    if not REFERENCE_PATTERN.fullmatch(reference):
        reference = ""
    return render_template("enquiry_thanks.html", business=BUSINESS, reference=reference)


# ---- Receiving enquiries ------------------------------------------------------------------
# Both forms post here. The order matters: check -> save -> answer the customer -> email the
# team. The customer only hears "received" once the enquiry is saved; if the team's email then
# fails, the enquiry stays in the database marked "failed" for a retry from /admin/enquiries.

REFERENCE_PATTERN = re.compile(r"AR-\d{6}-\d{4}")
SUBMISSION_ID_PATTERN = re.compile(r"[A-Za-z0-9_-]{16,64}")
PHONE_PATTERN = re.compile(r"[0-9+()\- ]{7,24}")
EMAIL_PATTERN = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")

# Quick enquiry ("Looking for"): (enquiry type, team). A new system can be a home or a
# commercial job; the service & installation team takes it and passes commercial work on.
QUICK_TOPICS = {
    "Service": ("service", "service"),
    "Product": ("product", "service"),
    "Spare part": ("spare", "parts"),
    "AMC": ("service", "commercial"),
    "Other": ("general", "general"),
}
# Product families sold as commercial / central systems (see PRODUCT_FAMILIES).
COMMERCIAL_PRODUCT_FAMILIES = {"light-commercial-products", "central-products"}
# Services handled by the commercial HVAC & AMC team: AMCs, and the "commercial" group.
COMMERCIAL_SERVICE_SLUGS = {"maintenance"}
COMMERCIAL_SERVICE_GROUPS = {"commercial"}

VISIT_DAYS = ("No preference", "Today", "Tomorrow", "Pick a date")
VISIT_TIMES = ("Any time", "Morning (9am–12pm)", "Afternoon (12pm–4pm)", "Evening (4pm–7pm)")

FIELD_LIMITS = {"name": 120, "phone": 24, "email_address": 254, "company": 150, "area": 120,
                "details": 1000, "comments": 1000, "message": 1000}


def service_queue(service):
    if service.get("slug") in COMMERCIAL_SERVICE_SLUGS or service.get("group") in COMMERCIAL_SERVICE_GROUPS:
        return "commercial"
    return "service"


def product_queue(product):
    return "commercial" if product.get("family") in COMMERCIAL_PRODUCT_FAMILIES else "service"


def route_full_enquiry(item_key, category):
    """(enquiry type, team, what it's about) for the enquiry form, from the item its link
    pointed at (product:, service:, part:) or, without one, the chosen category."""
    if item_key:
        kind, _, name = item_key.partition(":")
        if kind == "product" and (product := get_product(name)):
            return "product", product_queue(product), product["name"]
        if kind == "service" and (service := get_service(name)):
            return "service", service_queue(service), service["name"]
        if kind == "part":
            return "spare", "parts", name
    enquiry_type = get_enquiry_type(category)
    if enquiry_type == "spare":
        return "spare", "parts", category
    if enquiry_type == "service":
        service = next(s for s in get_services() if s["name"] == category)
        return "service", service_queue(service), category
    if enquiry_type == "product":
        product = next(p for p in get_product_types() if p["name"] == category)
        return "product", product_queue(product), category
    return "general", "general", "General enquiry"


def visit_time_text(day, time_of_day, picked):
    """One readable line for the team, e.g. "Tomorrow (Wed 9 Dec), Morning (9am–12pm)".
    Today/Tomorrow get the real date because the team may read it the next day."""
    if day == "No preference" and time_of_day == "Any time":
        return ""
    today = datetime.now(enquiries.IST).date()
    if day == "Today":
        day_text = f"Today ({today:%a} {today.day} {today:%b})"
    elif day == "Tomorrow":
        tomorrow = today + timedelta(days=1)
        day_text = f"Tomorrow ({tomorrow:%a} {tomorrow.day} {tomorrow:%b})"
    elif day == "Pick a date" and picked:
        day_text = f"{picked:%a} {picked.day} {picked:%b %Y}"
    else:
        day_text = "Any day"
    return f"{day_text}, {'any time' if time_of_day == 'Any time' else time_of_day}"


# Trimmed text without control characters; shared with the social post checks.
clean_text = social_posts.clean_text


def check_enquiry(data):
    """Check a submitted enquiry the same way the browser does (it can be bypassed).
    Returns (enquiry, errors): errors maps a form field name to a plain-English message."""
    errors = {}

    def text(name, required=False, multiline=False, message=None):
        value, too_long = clean_text(data.get(name), FIELD_LIMITS[name], multiline)
        if required and not value:
            errors[name] = message or "Please fill this in."
        elif too_long:
            errors[name] = f"Please keep this under {FIELD_LIMITS[name]} characters."
        return value

    form = "quick" if data.get("form") == "quick" else "full"
    name = text("name", required=True, message="Please enter your name.")
    phone = text("phone", required=True, message="Please enter your mobile number.")
    if phone and "phone" not in errors:
        digits = sum(ch.isdigit() for ch in phone)
        if not PHONE_PATTERN.fullmatch(phone) or not 7 <= digits <= 15:
            errors["phone"] = "Please enter a valid mobile number (digits, spaces and + ( ) - only)."
    email = text("email_address")
    if email and "email_address" not in errors and not EMAIL_PATTERN.fullmatch(email):
        errors["email_address"] = "Please enter a valid email address, or leave it empty."

    enquiry = {"form": form, "name": name, "phone": phone, "email": email}

    if form == "quick":
        topic = str(data.get("topic") or "")
        message = text("message", required=True, multiline=True, message="Please tell us what you need.")
        if topic not in QUICK_TOPICS:
            errors["topic"] = "Please choose what you're looking for."
            topic = "Other"
        enquiry_type, queue = QUICK_TOPICS[topic]
        enquiry.update(enquiry_type=enquiry_type, queue=queue, category=topic, details=message,
                       enquiring_about=f"Quick enquiry: {topic}")
    else:
        categories = set(get_product_categories()) | set(get_service_categories()) | set(SPARE_ENQUIRY_CATEGORIES) | {"Other"}
        category = str(data.get("category") or "")
        if category not in categories:
            errors["category"] = "Please choose an enquiry category."
            category = "Other"
        item_key = str(data.get("item") or "")
        if item_key and item_key not in get_enquiry_items():
            item_key = ""   # an old or edited link: keep the enquiry, just without the item card
        day = str(data.get("visit_day") or "No preference")
        time_of_day = str(data.get("visit_time") or "Any time")
        if day not in VISIT_DAYS:
            day = "No preference"
        if time_of_day not in VISIT_TIMES:
            time_of_day = "Any time"
        picked = None
        if day == "Pick a date":
            today = datetime.now(enquiries.IST).date()
            try:
                picked = date.fromisoformat(str(data.get("visit_date") or ""))
            except ValueError:
                errors["visit_date"] = "Choose a date, or pick another day option."
            else:
                if not today <= picked <= today + timedelta(days=30):
                    errors["visit_date"] = "Choose a date within the next 30 days."
        enquiry_type, queue, about = route_full_enquiry(item_key, category)
        enquiry.update(
            enquiry_type=enquiry_type, queue=queue, enquiring_about=about, item_key=item_key, category=category,
            details=text("details", multiline=True), comments=text("comments", multiline=True),
            area=text("area"), company=text("company"),
            visit_time=visit_time_text(day, time_of_day, picked),
        )

    source = str(data.get("source_page") or "")
    enquiry["source_page"] = source[:300] if source.startswith("/") and not source.startswith("//") else ""
    return enquiry, errors


class RateLimiter:
    """At most `limit` enquiries per visitor address in `window` seconds, held in memory only
    (nothing about visitors is stored). Stops a script flooding the inbox; a real customer
    never gets near it."""

    def __init__(self, limit, window):
        self.limit, self.window = limit, window
        self.hits = {}
        self.lock = threading.Lock()

    def allow(self, key):
        now = time.monotonic()
        with self.lock:
            recent = [t for t in self.hits.get(key, ()) if now - t < self.window]
            if len(self.hits) > 5000:   # forget old visitors so memory stays small
                self.hits = {k: v for k, v in self.hits.items() if v and now - v[-1] < self.window}
            allowed = len(recent) < self.limit
            if allowed:
                recent.append(now)
            self.hits[key] = recent
            return allowed

    def blocked(self, key):
        """True when `key` is already at the limit. Records nothing, so a counter of failures
        can be checked before the attempt is even looked at."""
        now = time.monotonic()
        with self.lock:
            return sum(1 for t in self.hits.get(key, ()) if now - t < self.window) >= self.limit


# Generous, because many phones on one mobile network can share an internet address.
enquiry_rate_limit = RateLimiter(limit=30, window=600)

ENQUIRY_FAILED_MESSAGE = ("Sorry, we couldn't save your enquiry just now. Your details are still in the form: "
                          "please try again in a minute, or call or WhatsApp us.")


def same_site_request():
    """Refuse posts made from other websites' pages (spam). Browsers send Origin with a POST;
    a request without one (an old browser, or no JavaScript) is allowed."""
    origin = request.headers.get("Origin")
    if not origin or origin == "null":
        return origin != "null"
    return origin.rstrip("/") in {SITE_URL, request.host_url.rstrip("/")}


@app.post("/enquiry/submit/")
@csrf.exempt   # public form on cached pages: protected by the same-site check, rate limit and spam trap
def enquiry_submit():
    wants_json = request.is_json
    data = (request.get_json(silent=True) if wants_json else request.form) or {}

    def answer(status, **body):
        if wants_json:
            return {"ok": status < 300, **body}, status
        if status < 300:
            return redirect(url_for("enquiry_thanks", ref=body.get("reference", "")), 303)
        return render_template("enquiry_problem.html", business=BUSINESS, errors=body.get("errors") or {},
                               message=body.get("message")), status

    if not same_site_request():
        return answer(403, message="This form can only be sent from the arcooling.in website.")
    # Spam trap: a hidden box people never see. Bots that fill it get a normal-looking answer
    # and nothing is saved or emailed.
    if str(data.get("_honey") or "").strip():
        return answer(200, reference="", duplicate=False)
    if not enquiry_rate_limit.allow(request.remote_addr or "unknown"):
        return answer(429, message="Too many enquiries from this connection. Please wait a few minutes, or call or WhatsApp us.")

    enquiry, errors = check_enquiry(data)
    if errors:
        return answer(400, errors=errors, message="Please check the highlighted details.")

    submission_id = str(data.get("submission_id") or "")
    if not SUBMISSION_ID_PATTERN.fullmatch(submission_id):
        submission_id = None
    try:
        row, created = enquiries.save(enquiry, submission_id)
    except sqlite3.Error:
        logging.getLogger("ar_cooling.enquiries").exception("Enquiry could not be saved")
        return answer(503, message=ENQUIRY_FAILED_MESSAGE)
    if created:
        enquiries.notify(row["reference"])   # never raises; a failure is recorded for retry
    return answer(201 if created else 200, reference=row["reference"], duplicate=not created,
                  enquiry_type=row["enquiry_type"])


PRIVACY_UPDATED = "8 December 2026"   # change when the privacy policy text changes


@app.get("/privacy/")
def privacy():
    return render_template("privacy.html", business=BUSINESS, privacy_updated=PRIVACY_UPDATED)


# Social media posts. Each post gets a small share page at /go/<id>/: X, Facebook and LinkedIn
# read its tags to show the post's picture as a link card, and a visitor who clicks the card
# is sent straight on to the post's page on the site.
# Posts come from two places, shown together as one list:
#   - git: data/social/posts.json, pictures in static/images/social/ (the older posts; they
#     keep exactly the pages and picture addresses already shared)
#   - server: sent by the daily posting task to /api/social/posts and kept outside the code
#     folder (social_posts.py), so a new post is live at once without a git commit.
SOCIAL_POSTS_FILE = BASE_DIR / "data" / "social" / "posts.json"


def get_social_posts():
    """The posts in git only (the static build and the live check rely on exactly these)."""
    if not SOCIAL_POSTS_FILE.is_file():
        return []
    return json.loads(SOCIAL_POSTS_FILE.read_text(encoding="utf-8"))


def social_post_image_exists(post):
    return (STATIC_DIR / "images" / "social" / post["image"]).is_file()


def server_post_paths(post):
    """A server post with the public addresses of its two pictures (under /media/, because
    /static/ is the code folder, which every update resets)."""
    return {**post, "source": "server",
            "image_path": f"/media/social/{post['id']}.jpg",
            "square_path": f"/media/social/square/{post['id']}.jpg"}


def get_all_social_posts():
    """Git and server posts together, newest first. A server post whose id is also in git is
    marked "shadowed": the git post is the one /go/<id>/ shows."""
    git_posts = [{**p, "source": "git",
                  "image_path": f"/static/images/social/{p['image']}",
                  "square_path": f"/static/images/social/square/{p['image']}"} for p in get_social_posts()]
    git_ids = {p["id"] for p in git_posts}
    server = [{**server_post_paths(p), "shadowed": p["id"] in git_ids} for p in social_posts.all_posts()]
    return sorted(git_posts + server, key=lambda p: p["id"], reverse=True)


def render_share_page(post):
    """The share page for one social post, as HTML."""
    share_url = f"{SITE_URL}/go/{post['id']}/"
    # Git posts have no image_path, so their page stays exactly as it was when first shared.
    image_url = SITE_URL + (post.get("image_path") or f"/static/images/social/{post['image']}")
    title, description, target = (html.escape(post[k], quote=True) for k in ("title", "description", "target"))
    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{title} | AR Cooling Solutions</title>
  <meta name="description" content="{description}">
  <meta name="robots" content="noindex, follow">
  <link rel="canonical" href="{SITE_URL}{target}">
  <meta property="og:type" content="website">
  <meta property="og:site_name" content="AR Cooling Solutions">
  <meta property="og:url" content="{share_url}">
  <meta property="og:title" content="{title}">
  <meta property="og:description" content="{description}">
  <meta property="og:image" content="{image_url}">
  <meta property="og:image:width" content="1200">
  <meta property="og:image:height" content="630">
  <meta name="twitter:card" content="summary_large_image">
  <meta name="twitter:title" content="{title}">
  <meta name="twitter:description" content="{description}">
  <meta name="twitter:image" content="{image_url}">
  <script>location.replace("{target}");</script>
</head>
<body style="font-family:system-ui,sans-serif;text-align:center;padding:3rem 1rem">
  <p><a href="{target}">Continue to AR Cooling Solutions</a></p>
</body>
</html>
"""


@app.get("/go/<post_id>/")
def share_page(post_id):
    post = next((p for p in get_social_posts() if p.get("id") == post_id), None)
    if post is not None:
        if not social_post_image_exists(post):
            abort(404)
        return render_share_page(post)
    server_post = social_posts.get(post_id)   # None for anything that is not a valid id
    if server_post is None or social_posts.picture_path(post_id, "card") is None:
        abort(404)
    return render_share_page(server_post_paths(server_post))


def send_social_picture(post_id, kind):
    path = social_posts.picture_path(post_id, kind)   # None once a post is deleted
    if path is None:
        abort(404)
    response = send_file(path, mimetype="image/jpeg", max_age=31536000)
    # A picture never changes once saved (a changed post gets a new id), so networks and
    # browsers may keep it for a year; nosniff stops browsers treating it as anything else.
    response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


@app.get("/media/social/<post_id>.jpg")
def social_card(post_id):
    return send_social_picture(post_id, "card")


@app.get("/media/social/square/<post_id>.jpg")
def social_square(post_id):
    return send_social_picture(post_id, "square")


# ---- Social posts API (for the daily posting task) -----------------------------------------
# The task cannot push to git, so it sends each post here over HTTPS. The only key is a long
# secret token (AR_SOCIAL_API_TOKEN in /etc/ar-cooling.env and in the task's secret settings),
# sent as "Authorization: Bearer <token>". Without a token on the server, the API is off.
# The token is never logged, echoed or put in a page.

SOCIAL_TOKEN_MIN_LENGTH = 32
# 10 wrong tokens per address in 15 minutes, then that address is refused until the window
# passes (checked before the token is compared, so a blocked address cannot keep guessing).
social_auth_failures = RateLimiter(limit=10, window=900)


def social_api_token():
    """The server's token, read on every request; "" (API off) when unset or too short."""
    token = os.environ.get("AR_SOCIAL_API_TOKEN", "").strip()
    return token if len(token) >= SOCIAL_TOKEN_MIN_LENGTH else ""


def social_api_answer(status, **body):
    response = app.response_class(json.dumps({"ok": status < 300, **body}), status=status,
                                  mimetype="application/json")
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Cache-Control"] = "no-store"
    return response


def social_api_auth():
    """None when the request carries the right token, otherwise the refusal to send back."""
    expected = social_api_token()
    if not expected:
        return social_api_answer(403, message="Posting from outside is switched off on this server.")
    address = request.remote_addr or "unknown"
    if social_auth_failures.blocked(address):
        return social_api_answer(429, message="Too many wrong tokens from this connection. Try again in 15 minutes.")
    scheme, _, sent = request.headers.get("Authorization", "").partition(" ")
    # Hashing first makes both sides the same length, so the time taken reveals neither the
    # token's content nor its length.
    same = hmac.compare_digest(hashlib.sha256(sent.strip().encode()).digest(),
                               hashlib.sha256(expected.encode()).digest())
    if scheme.lower() != "bearer" or not same:
        social_auth_failures.allow(address)   # counts the failure
        # So a guessing attempt shows in the journal. Address and time only: what was sent
        # may be a mistyped real token, so it is never logged. At most 10 lines per address
        # per 15 minutes, because blocked addresses are turned away above without a line.
        logging.getLogger("ar_cooling.social").warning(
            "Social API: wrong token from %s at %s", address,
            datetime.now().astimezone().isoformat(timespec="seconds"))
        response = social_api_answer(401, message="A valid token is needed (Authorization: Bearer ...).")
        response.headers["WWW-Authenticate"] = "Bearer"
        return response
    return None


def social_taken_ids():
    return {p["id"] for p in get_social_posts()} | social_posts.ids() | social_posts.deleted()


def read_picture(field, expected_size, label):
    """(bytes, error) for one uploaded picture. Reads at most 1 MB + 1 byte, whatever was sent."""
    upload = request.files.get(field)
    if upload is None:
        return None, f"The {label} picture is missing."
    data = upload.stream.read(social_posts.MAX_PICTURE_BYTES + 1)
    if len(data) > social_posts.MAX_PICTURE_BYTES:
        return None, f"The {label} picture is over 1 MB."
    if social_posts.jpeg_size(data) != expected_size:
        return None, f"The {label} picture must be a {expected_size[0]}x{expected_size[1]} JPEG."
    return data, None


@app.post("/api/social/posts")
@csrf.exempt   # no cookies are used: the token is the authorisation
def social_api_create():
    if (refused := social_api_auth()) is not None:
        return refused
    # Size is checked before anything is read (Waitress also enforces it in serve.py).
    if request.content_length is None:
        return social_api_answer(411, message="The request must say how long it is (Content-Length).")
    if request.content_length > social_posts.MAX_REQUEST_BYTES:
        return social_api_answer(413, message="The request is over 3 MB.")
    try:
        data = json.loads(request.form.get("post") or "")
    except ValueError:
        data = None
    if not isinstance(data, dict):
        return social_api_answer(400, message='Send the post\'s details as JSON in a form field called "post".')

    checked = social_posts.check_post(data, set(sitemap_paths()), social_taken_ids())
    if checked.duplicate:
        return social_api_answer(409, message=checked.errors["id"], errors={"id": checked.errors["id"]})
    errors = dict(checked.errors)
    card, errors["card"] = read_picture("card", social_posts.CARD_SIZE, "share card")
    square, errors["square"] = read_picture("square", social_posts.SQUARE_SIZE, "square")
    errors = {field: message for field, message in errors.items() if message}
    if errors:
        return social_api_answer(400, message="The post was not saved. Please fix: " + ", ".join(errors) + ".",
                                 errors=errors)
    try:
        social_posts.create(checked.post, card, square)
    except social_posts.DuplicateId:
        return social_api_answer(409, message="This id was used a moment ago. Use a new id.", errors={"id": "duplicate"})
    post_id = checked.post["id"]
    return social_api_answer(201, id=post_id, share_url=f"{SITE_URL}/go/{post_id}/",
                             card_url=f"{SITE_URL}/media/social/{post_id}.jpg",
                             square_url=f"{SITE_URL}/media/social/square/{post_id}.jpg",
                             ignored=checked.ignored)


@app.get("/api/social/posts")
def social_api_list():
    if (refused := social_api_auth()) is not None:
        return refused
    posts = [{key: p.get(key) for key in ("id", "date", "kind", "target", "title", "source")}
             | {"share_url": f"{SITE_URL}/go/{p['id']}/"} for p in get_all_social_posts()]
    # Deleted ids can never be used again, so the task needs them too.
    return social_api_answer(200, posts=posts, deleted_ids=sorted(social_posts.deleted(), reverse=True))


@app.delete("/api/social/posts/<post_id>")
@csrf.exempt   # no cookies are used: the token is the authorisation
def social_api_delete(post_id):
    if (refused := social_api_auth()) is not None:
        return refused
    if any(p.get("id") == post_id for p in get_social_posts()):
        return social_api_answer(403, message="This post is in git and can only be removed by a git change.")
    if not social_posts.delete(post_id):
        return social_api_answer(404, message="There is no post with this id on the server.")
    return social_api_answer(200, id=post_id, message="Deleted. Links already shared for this post no longer work.")


# Pages that render but should not be offered to search engines.
NOT_IN_SITEMAP = {"/enquiry/thank-you/"}


def public_page_paths():
    """Every public page; a new kind of page must be added here, which puts it in the static
    build, the site check and the sitemap at once.
    Uses url_for, so call it inside a request (a live request already is one)."""
    paths = [url_for(endpoint) for endpoint in
             ("home", "products", "services", "spare_parts", "clients", "about", "product_enquiry", "enquiry_thanks", "privacy",
              "hvac_calculators")]
    paths += [url_for("hvac_calculator", slug=c.slug) for c in hvac.CALCULATORS]
    paths += [url_for("product_detail", slug=p["slug"]) for p in get_product_types()]
    paths += [url_for("service_detail", slug=s["slug"]) for s in get_services()]
    paths.append(url_for("compressors"))
    paths += [url_for("compressor_detail", slug=m["slug"]) for m in get_compressor_models()]
    paths += [url_for("gas_detail", slug=g["slug"]) for g in get_spare_category("gases")["parts"]]
    paths += [url_for("copper_detail", slug=c["slug"])
              for c in get_spare_category("copper-coils")["parts"] if c.get("slug")]
    paths += [spare_part_url(c, p) for c, p in get_spec_parts()]
    # Two records with the same slug must not list the same address twice.
    return list(dict.fromkeys(paths))


def sitemap_paths():
    return [path for path in public_page_paths() if path not in NOT_IN_SITEMAP]


def render_sitemap():
    """sitemap.xml for search engines, built from the current content on every request,
    so pages added or renamed in admin are listed straight away.
    lastmod is today's date, as the GitHub Pages build always did."""
    today = date.today().isoformat()
    # Escaped so a slug typed in admin with "&" or "<" cannot break the XML.
    urls = "".join(
        f"  <url><loc>{html.escape(SITE_URL + path, quote=False)}</loc><lastmod>{today}</lastmod></url>\n"
        for path in sitemap_paths()
    )
    return ('<?xml version="1.0" encoding="UTF-8"?>\n'
            '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n' + urls + "</urlset>\n")


def render_robots_txt():
    """robots.txt: everything may be crawled except admin (the login is still the real lock)."""
    return f"User-agent: *\nAllow: /\nDisallow: /admin\n\nSitemap: {SITE_URL}/sitemap.xml\n"


@app.get("/sitemap.xml")
def sitemap():
    return Response(render_sitemap(), mimetype="application/xml")


@app.get("/robots.txt")
def robots_txt():
    return Response(render_robots_txt(), mimetype="text/plain")


@app.get("/favicon.ico")
def favicon():
    # Some browsers and tools ask for /favicon.ico without reading the page's <link> tags.
    # The type is fixed so it does not depend on the server's own list of file types.
    return send_from_directory(STATIC_DIR, "favicon.ico", mimetype="image/vnd.microsoft.icon", max_age=86400)


# ---- HVAC calculators ----------------------------------------------------------------------
# All the maths is in hvac/. A calculator page is a form; it is calculated on the server two
# ways that give the same answer: the page itself with the inputs in the address (works
# without JavaScript and makes results shareable), and /api/hvac/calculate/<slug>, which
# static/js/hvac.js calls so the result appears without reloading. Both use the same
# results template, so nothing about a result is written twice.

HVAC_MODES = ("quick", "engineering")
calculator_rate_limit = RateLimiter(limit=120, window=60)


def hvac_catalogue():
    """Our AC types with a capacity range in TR (e.g. "1.5 – 4 TR", "10 – 500+ TR"), for the
    tonnage calculator's "AC types in our range" table."""
    items = []
    for product in get_product_types():
        capacity = str(product.get("capacity") or "").strip()
        match = re.fullmatch(r"([\d.]+)\s*[–-]\s*([\d.]+)(\+?)\s*TR", capacity)
        if match:
            items.append({"name": product["name"], "capacity": capacity, "url": f"/products/{product['slug']}/",
                          "min": float(match[1]), "max": float("inf") if match[3] else float(match[2])})
    return items


def get_calculator(slug):
    calc = hvac.BY_SLUG.get(slug)
    if not calc:
        abort(404)
    return calc


def calculate(calc, raw):
    """Run a calculator; returns (result, errors, mode, system)."""
    hvac.reference.set_catalogue(hvac_catalogue())
    mode = raw.get("_mode") if raw.get("_mode") in calc.modes else calc.modes[0]
    system = "imperial" if raw.get("_system") == "imperial" else "si"
    result, errors = hvac.run(calc, raw, mode, system)
    return result, errors, mode, system


def hvac_field_data(calc):
    """What hvac.js needs to show and hide fields, and the Imperial unit of each kind. No
    formulas or conversion factors: every number is worked out on the server."""
    return {"fields": {f.name: {"modes": list(f.modes), "show_if": list(f.show_if) if f.show_if else None}
                       for f in calc.fields},
            "imperial": hvac.core.IMPERIAL_FIRST}


@app.get("/hvac-calculators/")
def hvac_calculators():
    return render_template("hvac_index.html", business=BUSINESS, groups=hvac.grouped(), total=len(hvac.CALCULATORS))


@app.get("/hvac-calculators/<slug>/")
def hvac_calculator(slug):
    calc = get_calculator(slug)
    raw = request.args.to_dict()
    result, errors, mode, system = (None, {}, raw.get("_mode", calc.modes[0]), raw.get("_system", "si"))
    if raw.get("_calc"):
        result, errors, mode, system = calculate(calc, raw)
    elif raw.get("_example"):
        raw = {k: str(v) for k, v in calc.example.items()}
    related = [c for c in hvac.CALCULATORS if c.category == calc.category and c is not calc]
    mode = mode if mode in calc.modes else calc.modes[0]
    return render_template("hvac_calculator.html", business=BUSINESS, calc=calc, raw=raw, result=result, errors=errors,
                           mode=mode, system=system, related=related, units=hvac.UNITS,
                           active=hvac.active_fields(calc, raw, mode), field_data=hvac_field_data(calc))


@app.post("/api/hvac/calculate/<slug>")
@csrf.exempt   # a calculation reads inputs and saves nothing; protected by the rate limit
def hvac_api(slug):
    calc = hvac.BY_SLUG.get(slug)
    if not calc:
        return {"ok": False, "message": "Unknown calculator."}, 404
    if not calculator_rate_limit.allow(request.remote_addr or "unknown"):
        return {"ok": False, "message": "Too many calculations from this connection. Please wait a minute."}, 429
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or len(data) > 200:
        return {"ok": False, "message": "Please send the inputs as JSON."}, 400
    raw = {str(k)[:60]: ("" if v is None else str(v)[:200]) for k, v in data.items()}
    result, errors, mode, system = calculate(calc, raw)
    if errors:
        return {"ok": False, "errors": errors, "message": "Please check the highlighted inputs."}, 400
    html_block = render_template("_hvac_result.html", calc=calc, result=result, business=BUSINESS)
    return {"ok": True, "result": result, "html": html_block}


@app.errorhandler(404)
def page_not_found(error):
    return render_template("404.html", business=BUSINESS), 404


@app.errorhandler(CSRFError)
def handle_csrf_error(error):
    """An admin form arrived without a valid token: show it again without losing what was typed."""
    if request.endpoint == "admin_save" and session.get("admin_logged_in"):
        return render_template(
            "admin_edit.html",
            business=BUSINESS,
            collection=request.view_args["collection"],
            item_name=request.view_args["item_name"],
            json_text=request.form.get("json_data", ""),
            error=CSRF_RETRY_MESSAGE,
        ), 400
    if request.endpoint in ("admin_login_submit", "admin_save", "admin_logout"):
        return render_template("admin_login.html", business=BUSINESS, error=CSRF_RETRY_MESSAGE), 400
    return CSRF_RETRY_MESSAGE, 400


if __name__ == "__main__":
    # Local preview and admin editing. The live site runs serve.py on the Oracle server.
    # Debug mode (auto-reload, error console) is on only when AR_DEBUG=1 in your local .env.
    app.run(debug=os.environ.get("AR_DEBUG", "0") == "1")