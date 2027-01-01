import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "data"
# Synthetic variants let market search use a brand and a model, even for generic accessories.
PRODUCTS = [
    ("boAt", "earbuds", "Airdopes", 1199),
    ("Logitech", "mouse", "M", 549),
    ("Milton", "bottle", "Thermosteel", 599),
    ("Wildcraft", "backpack", "Trail", 1399),
    ("Noise", "smartwatch", "ColorFit", 2199),
    ("Philips", "trimmer", "BT", 1299),
    ("Ambrane", "power bank", "Stylo", 999),
    ("JBL", "speaker", "Go", 2499),
    ("Portronics", "keyboard", "Key", 899),
    ("Bajaj", "kettle", "Majesty", 1099),
    ("Prestige", "pressure cooker", "Deluxe", 1699),
    ("Cello", "lunch box", "Fresh", 399),
    ("Puma", "running shoes", "Flex", 1999),
    ("Fastrack", "watch", "Reflex", 1599),
    ("Mi", "charger", "Boost", 699),
    ("SanDisk", "pen drive", "Ultra", 449),
    ("Havells", "iron", "Glide", 899),
    ("Zebronics", "headphones", "Thunder", 799),
    ("Wipro", "desk lamp", "Garnet", 649),
    ("Samsung", "monitor", "View", 8999),
]
# Each record is an independently citable policy clause.
POLICY = {
    "returns": [
        ("return window", "Return unused items within 7 calendar days of delivery."),
        ("return packaging", "Returns require original packaging, accessories and invoice."),
        ("damaged item", "Report transit damage with photos within 48 hours of delivery."),
        ("return pickup", "The store arranges free pickup for approved returns."),
        (
            "refund timing",
            "Refunds go to the original payment method within 5 business days after inspection.",
        ),
        (
            "opened earbuds",
            "Opened earbuds are excluded from change-of-mind returns for hygiene reasons.",
        ),
    ],
    "warranty": [
        ("warranty duration", "Electronics carry a 12-month warranty from the invoice date."),
        ("warranty exclusions", "Liquid damage, misuse and unauthorised repairs void the warranty."),
        ("warranty claim", "Submit the invoice and serial number to request warranty service."),
        ("warranty coverage", "The electronics warranty covers manufacturing defects only."),
        ("warranty freight", "The store covers shipping for an accepted warranty claim."),
    ],
    "gst": [
        ("GST invoice", "Enter a valid GSTIN and business name before checkout for a GST invoice."),
        ("GST changes", "GST details cannot be changed after invoice generation."),
        ("tax included", "All catalog prices include applicable GST."),
        ("invoice download", "Download the tax invoice from order history after dispatch."),
        ("GST billing address", "The billing address must match the GST registration."),
    ],
    "shipping": [
        ("shipping zones", "Shipping is limited to serviceable Indian PIN codes."),
        ("metro shipping", "Metro deliveries typically take 2 to 4 business days."),
        ("remote shipping", "Remote areas may require 5 to 9 business days."),
        ("shipping fee", "Standard delivery is free for all serviceable orders."),
        ("shipping tracking", "A tracking number is issued after dispatch."),
        ("shipping PIN", "A six-digit serviceable PIN is required before checkout."),
    ],
    "ap2": [
        ("cart cap", "The cart total must not exceed INR 10000 including GST."),
        ("quantity limit", "A cart may contain at most 10 units of any SKU."),
        ("approval", "Explicit human approval of the exact cart is required before checkout."),
        ("edit cart", "Changing a cart invalidates approval and requires a fresh mandate."),
        ("velocity limit", "A session may initiate at most 3 checkouts per rolling hour."),
        ("payment status", "Creating a payment link does not establish payment."),
    ],
}


def generate():
    (ROOT / "policies").mkdir(parents=True, exist_ok=True)
    rows = []
    for brand, category, model, price in PRODUCTS:
        for i, colour in enumerate(
            ["Black", "Blue", "Grey", "Green", "Red", "White", "Silver", "Teal", "Gold", "Navy"]
        ):
            rows.append(
                dict(
                    sku=f"IN{len(rows) + 1:04}",
                    category=category,
                    name=f"{brand} {model}{100 + i} {category} {colour}",
                    price_inr=price + 75 * i,
                    stock=(14 - i if i != 8 else 0),
                )
            )
    (ROOT / "catalog_200.json").write_text(json.dumps(rows, indent=2), encoding="utf8")
    for topic, clauses in POLICY.items():
        docs = [
            dict(id=f"{topic}-{i + 1}", topic=topic, label=label, text=text)
            for i, (label, text) in enumerate(clauses)
        ]
        (ROOT / "policies" / f"{topic}.json").write_text(json.dumps(docs, indent=2), encoding="utf8")


if __name__ == "__main__":
    generate()
