#!/usr/bin/env python
"""Build a wide footer banner from the square Keptron logo.
Output matches SNS footer aspect (~10:1) so the email template renders it
edge-to-edge like the SNS version did."""
from PIL import Image

SRC = "keptron_footer.png"         # square logo (312 x 252, RGBA)
DST = "keptron_footer_banner.png"  # wide banner output
BANNER_W = 1200
BANNER_H = 122  # matches SNS-style thin banner (~9.76:1 aspect)
# Background sampled from the user's designed footer source image (#E6EEF7).
BG_COLOR = (230, 238, 247)
LOGO_HEIGHT_RATIO = 0.85   # fill more of the thin banner height


def main() -> None:
    logo = Image.open(SRC).convert("RGBA")
    banner = Image.new("RGB", (BANNER_W, BANNER_H), BG_COLOR)

    target_h = int(BANNER_H * LOGO_HEIGHT_RATIO)
    scale = target_h / logo.height
    new_size = (int(logo.width * scale), target_h)
    logo_resized = logo.resize(new_size, Image.LANCZOS)

    x = (BANNER_W - new_size[0]) // 2
    y = (BANNER_H - new_size[1]) // 2
    banner.paste(logo_resized, (x, y), mask=logo_resized.split()[3])

    banner.save(DST, format="PNG", optimize=True)
    print(f"Wrote {DST}  {banner.size}  aspect={BANNER_W/BANNER_H:.2f}:1  "
          f"logo={new_size}  bg=#{BG_COLOR[0]:02X}{BG_COLOR[1]:02X}{BG_COLOR[2]:02X}")


if __name__ == "__main__":
    main()
