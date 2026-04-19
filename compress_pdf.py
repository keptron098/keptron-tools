#!/usr/bin/env python
"""
Shrink a PDF by re-encoding embedded images as JPEG at a lower quality/DPI.
Preserves text layer and vector content — only raster images are touched.

Usage:
  python compress_pdf.py INPUT.pdf OUTPUT.pdf [--quality 60] [--max-dim 1600]

Defaults (quality=60, max-dim=1600) typically reduce image-heavy brochures by
5-10x with visually acceptable quality for email attachments.
"""
import argparse
import io
import os
import sys

import pymupdf
from PIL import Image


def recompress_images(doc: pymupdf.Document, quality: int, max_dim: int) -> int:
    """Replace every embedded image whose longest side > max_dim, re-encode
    as JPEG at `quality`. Returns number of images replaced."""
    replaced = 0
    for page_index in range(doc.page_count):
        page = doc[page_index]
        for img_info in page.get_images(full=True):
            xref = img_info[0]
            try:
                pix = pymupdf.Pixmap(doc, xref)
            except Exception:
                continue
            if pix.n - pix.alpha >= 4:  # CMYK -> convert to RGB first
                pix = pymupdf.Pixmap(pymupdf.csRGB, pix)

            img_bytes = pix.tobytes("png")
            try:
                pil = Image.open(io.BytesIO(img_bytes))
            except Exception:
                continue
            if pil.mode in ("RGBA", "LA", "P"):
                pil = pil.convert("RGB")

            w, h = pil.size
            if max(w, h) > max_dim:
                scale = max_dim / float(max(w, h))
                pil = pil.resize((int(w * scale), int(h * scale)), Image.LANCZOS)

            buf = io.BytesIO()
            pil.save(buf, format="JPEG", quality=quality, optimize=True, progressive=True)
            new_bytes = buf.getvalue()

            # Don't replace if the new image is actually larger
            old_stream_len = len(doc.xref_stream_raw(xref) or b"")
            if old_stream_len and len(new_bytes) >= old_stream_len:
                continue

            try:
                doc.update_stream(xref, new_bytes)
                # Mark as DCT (JPEG) with no extra filter
                doc.xref_set_key(xref, "Filter", "/DCTDecode")
                doc.xref_set_key(xref, "Width", str(pil.size[0]))
                doc.xref_set_key(xref, "Height", str(pil.size[1]))
                doc.xref_set_key(xref, "BitsPerComponent", "8")
                doc.xref_set_key(xref, "ColorSpace", "/DeviceRGB")
                replaced += 1
            except Exception as e:
                print(f"  xref {xref}: update failed ({e}) — skipping", file=sys.stderr)
    return replaced


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("input")
    ap.add_argument("output")
    ap.add_argument("--quality", type=int, default=60, help="JPEG quality 1-95 (default: 60)")
    ap.add_argument("--max-dim", type=int, default=1600, help="Max pixels on longest side (default: 1600)")
    args = ap.parse_args()

    in_size = os.path.getsize(args.input)
    print(f"Input:  {args.input}  ({in_size/1024/1024:.2f} MB)")

    doc = pymupdf.open(args.input)
    replaced = recompress_images(doc, quality=args.quality, max_dim=args.max_dim)
    print(f"Re-encoded {replaced} images (quality={args.quality}, max_dim={args.max_dim}).")

    doc.save(args.output, garbage=4, deflate=True, clean=True)
    out_size = os.path.getsize(args.output)
    print(f"Output: {args.output}  ({out_size/1024/1024:.2f} MB)  "
          f"= {100*out_size/in_size:.1f}% of original")


if __name__ == "__main__":
    main()
