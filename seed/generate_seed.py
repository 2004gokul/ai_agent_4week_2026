"""Deterministic seed data generator for Meridian Supply Co."""

from __future__ import annotations

import csv
import datetime as dt
import json
import random
import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
SEED_DIR = ROOT / "seed"

SEED = 42

CATEGORIES = [
    ("VLV", "Valves"),
    ("FIT", "Fittings"),
    ("PIP", "Pipes"),
    ("FST", "Fasteners"),
    ("GAS", "Gaskets"),
    ("PMP", "Pumps"),
    ("GAG", "Gauges"),
    ("SAF", "Safety"),
    ("ELC", "Electrical"),
    ("LUB", "Lubricants"),
]

CUSTOMERS = [
    "Apex Industries",
    "Bharat Heavy Works",
    "Crestline Manufacturing",
    "Deccan Petrochem",
    "Evergreen Process Systems",
    "Falcon Infrastructure",
    "Global Marine Engineering",
    "Horizon Steel & Alloys",
    "Indus Waterworks",
    "Jupiter Precision Tools",
    "Kaveri Textile Mills",
    "Lumen Power Corp",
    "Metro Rail Maintenance",
    "Narmada Refineries",
    "Orion Automation",
    "Pacific Valve & Pipe",
    "Quantum Pharma Plant",
    "Reliance Fabrication",
    "Surya Paper Mills",
    "Titan Quarry Ops",
]

CARRIERS = [
    "BlueDart Freight",
    "Delhivery Heavy",
    "FedEx Industrial",
    "DHL Express",
]

ADJECTIVES = ["Heavy-Duty", "Industrial", "Precision", "High-Pressure", "Corrosion-Resistant"]
MATERIALS = ["316 Stainless", "Forged Brass", "Carbon Steel", "EPDM", "PTFE-Lined"]
SIZES = ["1/2-inch", "3/4-inch", "1-inch", "1.5-inch", "2-inch", "3-inch", "4-inch"]
NOUNS_BY_CAT = {
    "VLV": ["Ball Valve", "Gate Valve", "Check Valve", "Butterfly Valve"],
    "FIT": ["Elbow 90-Deg", "Tee Union", "Hex Nipple", "Flange Adapter"],
    "PIP": ["Seamless Pipe 6m", "Schedule-40 Pipe 3m", "Braided Hose 2m", "Conduit Tube"],
    "FST": ["Hex Bolt Pack (50)", "Anchor Stud Set (25)", "Lock Nut Pack (100)", "Washer Kit"],
    "GAS": ["Spiral Wound Gasket", "Ring Gasket", "Flange Seal", "O-Ring Kit"],
    "PMP": ["Centrifugal Pump", "Diaphragm Pump", "Gear Transfer Pump", "Submersible Sump Pump"],
    "GAG": ["Pressure Gauge 0-300 PSI", "Flow Meter", "Thermowell Dial", "Vacuum Gauge"],
    "SAF": ["Chemical Splash Goggles", "Arc-Flash Gloves", "Respirator Cartridge", "Lockout Tagout Kit"],
    "ELC": ["IP67 Junction Box", "Armored Cable Gland", "Thermal Relay", "24V Solenoid Coil"],
    "LUB": ["Synthetic Gear Oil 20L", "High-Temp Bearing Grease", "Hydraulic Fluid AW-46", "Thread Sealant Paste"],
}


def generate_catalog(rng: random.Random) -> list[dict]:
    products: list[dict] = []
    used_skus: set[str] = set()

    # Reserve exact anchor product MS-VLV-0200
    anchor = {
        "sku": "MS-VLV-0200",
        "name": "2-inch Brass Ball Valve",
        "category": "Valves",
        "unit_price": 1875.00,
        "stock": 42,
        "specs": "2-inch NPT threaded, CW617N forged brass, 600 WOG, PTFE seats, blowout-proof stem",
    }
    products.append(anchor)
    used_skus.add("MS-VLV-0200")

    # Reserve two additional deterministic SKUs referenced in tests/emails
    presets = [
        {
            "sku": "MS-GAS-0040",
            "name": "2-inch Stainless Spiral Wound Gasket",
            "category": "Gaskets",
            "unit_price": 320.00,
            "stock": 185,
            "specs": "2-inch ANSI 150#, 316L winding with flexible graphite filler, max 450C",
        },
        {
            "sku": "MS-PMP-0300",
            "name": "Industrial Centrifugal Pump 3HP",
            "category": "Pumps",
            "unit_price": 14500.00,
            "stock": 9,
            "specs": "3HP 415V 3-phase TEFC motor, cast iron casing, 120 LPM max head 28m",
        },
        {
            "sku": "MS-FIT-0125",
            "name": "1.5-inch 316 Stainless Flange Adapter",
            "category": "Fittings",
            "unit_price": 640.00,
            "stock": 75,
            "specs": "1.5-inch BSPP to ANSI B16.5 Class 150 weld-neck flange adapter",
        },
        {
            "sku": "MS-LUB-0080",
            "name": "Synthetic Gear Oil 20L Pail",
            "category": "Lubricants",
            "unit_price": 4200.00,
            "stock": 0,
            "specs": "ISO VG 220 PAO synthetic industrial gear oil, Flash point 238C, Class-3B",
        },
    ]
    for item in presets:
        products.append(item)
        used_skus.add(item["sku"])

    idx = 1
    while len(products) < 200:
        cat_code, cat_name = CATEGORIES[(idx - 1) % len(CATEGORIES)]
        num = 100 + idx * 5
        sku = f"MS-{cat_code}-{num:04d}"
        if sku in used_skus:
            idx += 1
            continue
        used_skus.add(sku)
        adj = ADJECTIVES[idx % len(ADJECTIVES)]
        mat = MATERIALS[(idx * 3) % len(MATERIALS)]
        size = SIZES[(idx * 2) % len(SIZES)]
        noun = NOUNS_BY_CAT[cat_code][idx % len(NOUNS_BY_CAT[cat_code])]
        name = f"{size} {mat} {noun}" if cat_code in {"VLV", "FIT", "PIP", "GAS"} else f"{adj} {mat} {noun}"
        price = round(rng.uniform(120.0, 18500.0), 2)
        stock = 0 if idx % 17 == 0 else rng.randint(5, 350)
        specs = f"{adj} grade; material={mat}; nominal={size}; ISO-9001 batch inspected"
        products.append(
            {
                "sku": sku,
                "name": name,
                "category": cat_name,
                "unit_price": price,
                "stock": stock,
                "specs": specs,
            }
        )
        idx += 1

    catalog_path = DATA_DIR / "catalog.csv"
    catalog_path.parent.mkdir(parents=True, exist_ok=True)
    with catalog_path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=["sku", "name", "category", "unit_price", "stock", "specs"])
        writer.writeheader()
        writer.writerows(products)
    return products


def generate_orders(rng: random.Random, catalog: list[dict]) -> dict:
    db_path = DATA_DIR / "orders.db"
    if db_path.exists():
        db_path.unlink()

    by_sku = {p["sku"]: p for p in catalog}
    ref_today = dt.date(2026, 12, 1)

    # Pick exact 10 deterministic orders for planted pricing mismatches (exclude MS-10422)
    mismatch_ids = {f"MS-{10030 + i * 41}" for i in range(10)}
    assert "MS-10422" not in mismatch_ids
    assert len(mismatch_ids) == 10

    anomalies: list[dict] = []
    rows: list[tuple] = []

    for i in range(1, 501):
        order_id = f"MS-{10000 + i}"
        customer = CUSTOMERS[(i * 7) % len(CUSTOMERS)]
        order_date = ref_today - dt.timedelta(days=rng.randint(3, 85))
        promised_date = order_date + dt.timedelta(days=rng.randint(4, 10))
        carrier = CARRIERS[i % len(CARRIERS)]

        # Pick 1-3 line items
        n_items = 1 + (i % 3)
        chosen = rng.sample(catalog, k=n_items)
        line_items = []
        for p in chosen:
            qty = rng.randint(2, 40)
            line_items.append(
                {
                    "sku": p["sku"],
                    "name": p["name"],
                    "qty": qty,
                    "unit_price": float(p["unit_price"]),
                }
            )

        status_pool = ["delivered", "shipped", "processing", "pending", "delayed", "cancelled"]
        status = status_pool[i % len(status_pool)]
        shipped_date = (order_date + dt.timedelta(days=2)).isoformat() if status in {"delivered", "shipped"} else None
        notes = ""

        # Anchor order MS-10422
        if order_id == "MS-10422":
            customer = "Crestline Manufacturing"
            p_vlv = by_sku["MS-VLV-0200"]
            line_items = [
                {"sku": p_vlv["sku"], "name": p_vlv["name"], "qty": 12, "unit_price": float(p_vlv["unit_price"])},
            ]
            order_date = dt.date(2026, 11, 20)
            promised_date = dt.date(2026, 11, 26)
            shipped_date = dt.date(2026, 11, 25).isoformat()
            status = "shipped"
            carrier = "BlueDart Freight"
            notes = "In transit at Pune hub; tracking BD-884120."

        # Anchor Apex Industries delayed >5 days orders with in-stock items
        if order_id in {"MS-10105", "MS-10210", "MS-10315"}:
            customer = "Apex Industries"
            p_vlv = by_sku["MS-VLV-0200"]
            p_gas = by_sku["MS-GAS-0040"]
            line_items = [
                {"sku": p_vlv["sku"], "name": p_vlv["name"], "qty": 8, "unit_price": float(p_vlv["unit_price"])},
                {"sku": p_gas["sku"], "name": p_gas["name"], "qty": 16, "unit_price": float(p_gas["unit_price"])},
            ]
            order_date = dt.date(2026, 11, 10)
            promised_date = dt.date(2026, 11, 18)  # 13 days delayed as of 2026-12-01
            shipped_date = None
            status = "delayed"
            carrier = "FedEx Industrial"
            notes = "Backorder cleared; awaiting dispatch confirmation."

        # Avoid accidental delayed Apex orders outside our known ones if needed; keep deterministic
        if order_id in mismatch_ids:
            target_item = line_items[0]
            catalog_price = float(by_sku[target_item["sku"]]["unit_price"])
            multiplier = 1.15 if (i % 2 == 0) else 0.88
            billed_price = round(catalog_price * multiplier, 2)
            if billed_price == catalog_price:
                billed_price = round(catalog_price + 25.0, 2)
            target_item["unit_price"] = billed_price
            anomalies.append(
                {
                    "order_id": order_id,
                    "customer": customer,
                    "sku": target_item["sku"],
                    "catalog_price": catalog_price,
                    "billed_price": billed_price,
                    "qty": target_item["qty"],
                    "delta_per_unit": round(billed_price - catalog_price, 2),
                }
            )

        total = round(sum(li["qty"] * li["unit_price"] for li in line_items), 2)
        rows.append(
            (
                order_id,
                customer,
                json.dumps(line_items),
                status,
                order_date.isoformat(),
                promised_date.isoformat(),
                shipped_date,
                carrier,
                total,
                notes,
            )
        )

    conn = sqlite3.connect(db_path)
    try:
        conn.execute(
            """
            CREATE TABLE orders (
                id TEXT PRIMARY KEY,
                customer TEXT NOT NULL,
                line_items TEXT NOT NULL,
                status TEXT NOT NULL,
                order_date TEXT NOT NULL,
                promised_date TEXT NOT NULL,
                shipped_date TEXT,
                carrier TEXT NOT NULL,
                total REAL NOT NULL,
                notes TEXT DEFAULT ''
            )
            """
        )
        conn.executemany(
            "INSERT INTO orders (id, customer, line_items, status, order_date, promised_date, shipped_date, carrier, total, notes) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            rows,
        )
        conn.commit()
    finally:
        conn.close()

    key = {"total_planted_mismatches": len(anomalies), "mismatches": anomalies}
    (SEED_DIR / "anomaly_key.json").write_text(json.dumps(key, indent=2), encoding="utf-8")
    return key


def generate_policies() -> list[Path]:
    pdir = DATA_DIR / "policies"
    pdir.mkdir(parents=True, exist_ok=True)

    docs = {
        "returns_2024.md": """# Return & Refund Policy (2024 Edition)
**Effective Date:** 2024-01-15
**Status:** Superseded by returns_2026.md

## Opened-Item Return Window
Customers may return opened, non-custom industrial parts within **14 calendar days** of delivery.

## Restocking Fees
- Unopened items in factory packaging: 5% restocking fee.
- Opened items inspected as resalable: **20% restocking fee**.
- Refunds above ₹5,000 require regional manager sign-off.
""",
        "returns_2026.md": """# Return & Refund Policy (2026 Edition)
**Effective Date:** 2026-01-01
**Supersedes:** returns_2024.md (2024-01-15)

## Opened-Item Return Window
Meridian Supply Co. provides a **30 calendar day** return window from delivery date for opened, resalable items in clean working condition. Unopened items qualify for return up to **45 calendar days**.

## Restocking Fees & Approval Limits
- Unopened standard items: **0% restocking fee** (customer pays return freight unless defective).
- Opened, resalable standard items: **10% restocking fee**.
- Refunds up to **₹5,000** are eligible for automatic approval once inspection passes.
- Refunds from **₹5,001 to ₹10,000** require **Human Manager Approval** prior to payout or customer confirmation.
- Refunds exceeding **₹10,000** are **denied** for self-service processing and must escalate to Finance Directors.
""",
        "bulk_pricing.md": """# Bulk & Volume Discount Policy
**Effective Date:** 2026-02-01

## Volume Discount Schedule
Orders placing a single-SKU line item at high volume qualify for automatic tiered discounts off catalog `unit_price`:

| Tier | Minimum Quantity | Maximum Quantity | Discount Rate | Approval Required |
|---|---|---|---|---|
| Tier 1 | 50 | 199 | 5% | Automatic |
| Tier 2 | 200 | 499 | 12% | Automatic |
| Tier 3 | 500 | Unlimited | 18% | Account Executive |

## Stacking Rules
Volume discounts cannot be stacked with seasonal promotional codes or custom fabrication quotes.
""",
        "shipping_rates.md": """# Freight & Shipping Rate Schedule
**Effective Date:** 2026-01-10

## Carrier Tiers & Transit SLAs
| Carrier | Service Level | Standard Transit | Base Rate (Orders < ₹25,000) | Orders >= ₹25,000 |
|---|---|---|---|---|
| BlueDart Freight | Ground Priority | 3–5 business days | ₹450 | Free |
| Delhivery Heavy | Pallet Surface | 4–6 business days | ₹380 | Free |
| FedEx Industrial | Express Air/Ground | 2–3 business days | ₹850 | ₹400 |
| DHL Express | Critical Same/Next-Day | 1–2 business days | ₹1,400 | ₹900 |

## Freight Damage Claims
Visible pallet or crate damage must be noted on the carrier POD at delivery and photographed within 48 hours.
""",
        "credit_terms.md": """# Enterprise Credit & Payment Terms
**Effective Date:** 2026-03-01

## Approved Credit Tiers
| Account Tier | Payment Terms | Credit Limit | Late Interest (Monthly) |
|---|---|---|---|
| Standard | Prepaid / COD | ₹0 | N/A |
| Silver | Net-15 | ₹2,50,000 | 1.5% |
| Gold | Net-30 | ₹10,00,000 | 1.25% |
| Platinum | Net-60 | ₹25,00,000 | 1.0% |

## Credit Hold Rule
Accounts more than 15 days past due are placed on automatic dispatch hold until overdue invoices are cleared.
""",
        "warranty.md": """# Industrial Equipment Warranty Policy
**Effective Date:** 2025-11-01

## Coverage Periods
- Standard mechanical parts, gaskets, and fittings carry a **12-month** workmanship warranty from invoice date.
- Forged brass and stainless steel valves (including `MS-VLV-0200`) carry a **24-month** structural and seal warranty under rated pressure.
- Pumps and motorized assemblies carry an **18-month** manufacturer warranty excluding dry-run damage.

## Exclusions
Corrosion from unapproved chemical media, over-pressurization beyond WOG ratings, or unauthorized field welding voids warranty coverage.
""",
        "hazardous_goods.md": """# Hazardous Materials & Class-3/8 Handling
**Effective Date:** 2025-09-15

## Regulated SKUs
Industrial solvents, synthetic lubricants (such as `MS-LUB-0080`), and pressurized aerosols require SDS documentation inside the outer carton.

## Transport Restrictions
- Class-3 flammable liquids are **prohibited on Express Air** carriers (`DHL Express` air legs) and must ship via `BlueDart Freight` or `Delhivery Heavy` ground hazmat lanes.
- Hazmat surcharge of ₹350 applies per shipment regardless of order total.
""",
        "order_cancellations.md": """# Order Cancellation & Modification Policy
**Effective Date:** 2026-01-20

## Pre-Dispatch Cancellations
Orders in `pending`, `processing`, or `delayed` status may be cancelled at **zero penalty** prior to carrier handoff.

## Post-Dispatch Reroutes
Once status transitions to `shipped`, cancellation is unavailable; customers may request a carrier intercept subject to a **₹650 intercept fee** or process a standard return after delivery.
""",
        "custom_fabrication.md": """# Custom Fabrication & Non-Standard Orders
**Effective Date:** 2025-08-01

## Non-Returnable Items
Custom-machined manifolds, cut-to-length hoses, and special alloy flanges made to buyer CAD drawings are **final sale** and non-returnable unless out of dimensional tolerance (> ±0.5 mm).
""",
        "quality_assurance.md": """# Quality Assurance & Material Traceability
**Effective Date:** 2025-10-12

## Inspection Standards
Every Meridian Supply Co. pressure-rated batch undergoes hydrostatic and pneumatic leak verification under ISO 9001:2015 protocols. Mill Test Reports (MTR / EN 10204 3.1) are provided free on request for orders over ₹15,000.
""",
        "valve_specs_bulletin.md": """# Technical Bulletin: Forged Brass Ball Valves
**Effective Date:** 2026-01-05

## Featured SKU: MS-VLV-0200
- **Product Name:** 2-inch Brass Ball Valve (`MS-VLV-0200`)
- **Body Material:** CW617N Forged Brass, full-port design
- **Pressure Rating:** 600 WOG / 150 PSI saturated steam
- **Temperature Range:** -20°C to +180°C with PTFE seats
- **Recommended Companion Gasket:** `MS-GAS-0040` (2-inch Stainless Spiral Wound Gasket) for flanged transitions
- **Installation Torque:** 110 Nm maximum on 2-inch NPT threads; use PTFE tape or approved anaerobic sealant.
""",
        "sla_delay_apology.md": """# Delivery Delay SLA & Customer Escalation Policy
**Effective Date:** 2026-02-15

## Delay SLA Clause §4.2
Whenever a confirmed order exceeds its `promised_date` by **more than 5 calendar days**, customer operations must:
1. Verify current warehouse inventory (`check_stock`) for every open line item.
2. Send a proactive written apology to the customer citing **Delay SLA Clause §4.2**, confirming stock availability and revised carrier dispatch window.
3. Offer complimentary carrier upgrade to `FedEx Industrial` on the delayed shipment at zero charge.
""",
    }

    written = []
    for filename, content in docs.items():
        path = pdir / filename
        path.write_text(content.strip() + "\n", encoding="utf-8")
        written.append(path)
    return written


def generate_emails() -> list[Path]:
    edir = DATA_DIR / "emails"
    edir.mkdir(parents=True, exist_ok=True)

    emails = [
        "From: procurement@apexind.in\nSubject: Urgent order for brass valves\n\nHi Meridian team, we need 25 units of the 2-inch brass ball valve delivered by 2026-12-10. Please confirm stock and ship to Pune Plant 2. Thanks, Arjun.",
        "From: ops@crestlinemfg.com\nSubject: Status check on MS-10422\n\nHello, can you check where order MS-10422 is right now? Our line stops tomorrow morning if it hasn't left the hub.",
        "From: buyers@bharatheavy.co.in\nSubject: Return request for wrong gaskets\n\nWe received 15 two-inch spiral wound gaskets on order MS-10088 last week, opened one box and realized we needed 3-inch. Can we return them under your opened-item policy?",
        "From: maint@deccanpetro.com\nSubject: Damaged pump delivery + new quote\n\nOur centrifugal pump arrived with a cracked terminal box (order MS-10120) — unacceptable delay too! Also please quote 12 units of the 1.5-inch stainless flange adapter needed urgently by Friday.",
        "From: supply@evergreenps.in\nSubject: Bulk order pricing inquiry & order\n\nWe want to order 340 units of the 2-inch brass valve and 100 spiral wound gaskets. Please apply the Tier 2 bulk discount and deliver by 2026-12-15.",
        "From: logistics@falconinfra.com\nSubject: Cancel pending order MS-10190\n\nPlease cancel order MS-10190 immediately as our site contractor postponed installation. Also check status of MS-10202.",
        "From: marine@globalmarine.in\nSubject: Need gear oil urgently\n\nCan you rush 10 pails of synthetic gear oil 20L via DHL Express air? Needed at Kochi dockyard by tomorrow.",
        "From: purchasing@horizonsteel.com\nSubject: Invoice mismatch complaint\n\nOn order MS-10030 we were billed higher than your published price for forged valves. Please verify the unit price and issue a refund for the difference.",
        "From: water@indusworks.org\nSubject: Order for valves and fittings\n\nPlease ship 40 pcs of the 2-inch brass ball valve and 40 pcs of 1.5-inch stainless flange adapters to Nagpur WTP before 2026-12-18.",
        "From: tooling@jupiterprecision.in\nSubject: MTR certificate request\n\nHi, we placed order MS-10250 above ₹20,000. Can you email the EN 10204 3.1 Mill Test Report for the stainless pipes?",
        "From: stores@kaveritextiles.com\nSubject: Late delivery complaint\n\nOrder MS-10105 from Apex/Kaveri batch is over a week late! Why wasn't anyone notified? We also need 5 industrial centrifugal pumps 3HP if in stock.",
        "From: grid@lumenpower.in\nSubject: Net-30 credit limit increase\n\nWe are currently Silver Net-15 and want to upgrade to Gold Net-30 before next week's switchgear build.",
        "From: depot@metrorail.co.in\nSubject: Need 60 heavy-duty lockout tagout kits\n\nPlease process PO #MR-992 for 60 lockout tagout kits and 30 arc-flash gloves, standard ground shipping.",
        "From: safety@narmadarefinery.in\nSubject: Hazardous shipment SDS check\n\nBefore we place an order for 15 pails of synthetic gear oil 20L, confirm if hazmat surcharge applies and whether air freight is allowed.",
        "From: controls@orionauto.io\nSubject: Return unopened solenoid coils\n\nWe ordered 20 24V solenoid coils 22 days ago, boxes are still factory sealed. Is there any restocking fee?",
        "From: sales@pacificvp.com\nSubject: Mixed order and status\n\nFirst, what is the status of order MS-10315? Second, please place a fresh order for 18 two-inch brass valves, urgent delivery.",
        "From: qa@quantumpharma.in\nSubject: Custom PTFE manifold return\n\nWe ordered a custom-machined manifold per drawing QP-44 and want to return it because our engineer changed the port layout.",
        "From: fab@reliancefab.in\nSubject: Request for 200 brass valves\n\nQuote and ship 200 units of your 2-inch brass ball valve. Confirm whether free freight applies and which discount tier kicks in.",
        "From: mill@suryapaper.com\nSubject: Pressure gauge replacement\n\nTwo pressure gauges from order MS-10077 are reading 15 PSI off out of the box. Requesting warranty replacement and return pickup.",
        "From: quarry@titanops.in\nSubject: Order for hose and pumps\n\nNeed 6 braided hoses 2m and 2 submersible sump pumps delivered to Bellary site by 2026-12-20.",
        "From: ravi.sharma@apexind.in\nSubject: Delayed Apex orders follow-up\n\nHi, I'm Ravi at Apex Industries. Several of our November orders (MS-10105, MS-10210, MS-10315) are way past promised date. What is happening?",
        "From: accounts@bharatheavy.co.in\nSubject: Billing discrepancy on MS-10071\n\nOur finance team flagged an overcharge on order MS-10071 compared to catalog pricing. Please audit and refund.",
        "From: eng@crestlinemfg.com\nSubject: Torque spec for 2-inch brass valve\n\nQuick engineering question: what is the max installation torque and temperature limit for the 2-inch brass ball valve?",
        "From: store@deccanpetro.com\nSubject: Order 50 spiral wound gaskets\n\nPlease dispatch 50 units of the 2-inch stainless spiral wound gasket to Vadodara plant. Standard shipping is fine.",
        "From: ops@evergreenps.in\nSubject: Complaint on carrier damage\n\nPallet arrived wet and crushed on MS-10344 via Delhivery Heavy, noted on POD. Need replacement units shipped ASAP.",
        "From: buyer@falconinfra.com\nSubject: Quote for 550 flange adapters\n\nLooking for 550 units of 1.5-inch 316 stainless flange adapters. What tier discount applies and who approves?",
        "From: admin@globalmarine.in\nSubject: Update delivery address\n\nCan we reroute shipped order MS-10422 to our Nhava Sheva warehouse instead of Pune?",
        "From: plant@horizonsteel.com\nSubject: Return opened valve after 25 days\n\nWe bought 4 brass ball valves 25 days ago and opened one box to check fitment. Can we still return them?",
        "From: maint@indusworks.org\nSubject: Order status & new valve request\n\nPlease check MS-10401 delivery status, and add a new order for 10 units of 2-inch brass ball valve, high urgency.",
        "From: info@jupiterprecision.in\nSubject: General catalog inquiry\n\nDo you carry explosion-proof IP67 junction boxes and can you send our Net-15 account statement?",
    ]

    written = []
    for idx, body in enumerate(emails, start=1):
        path = edir / f"email_{idx:02d}.txt"
        path.write_text(body.strip() + "\n", encoding="utf-8")
        written.append(path)
    return written


def main() -> None:
    rng = random.Random(SEED)
    catalog = generate_catalog(rng)
    anomalies = generate_orders(rng, catalog)
    policies = generate_policies()
    emails = generate_emails()
    print(
        json.dumps(
            {
                "catalog_count": len(catalog),
                "orders_count": 500,
                "planted_mismatches": anomalies["total_planted_mismatches"],
                "policies_count": len(policies),
                "emails_count": len(emails),
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
