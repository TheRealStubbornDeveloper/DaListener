"""Regenerate the checked-in desktop, browser and PWA branding assets."""

from pathlib import Path

from dalistener.dashboard.branding import LABELS, brand_image


root = Path(__file__).resolve().parents[1]
public = root / "frontend" / "public"
icons = public / "icons"
icons.mkdir(parents=True, exist_ok=True)
base = brand_image(256)
sizes = [(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]
for destination in (root / "dalistener" / "assets" / "DaListener.ico", public / "favicon.ico"):
    base.save(destination, sizes=sizes)
for size in (192, 512):
    brand_image(size).save(icons / f"app-{size}.png")
for state in LABELS:
    brand_image(64, state).save(icons / f"{state}.png")
