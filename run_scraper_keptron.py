#!/usr/bin/env python
"""
Keptron Zaubacorp Scraper — Mumbai companies in 9 target industries.

Zaubacorp has no direct industry filter, only broad NIC sections (A-Q).
Strategy per NIC section (processed smallest first so data arrives fast):
  1. Walk all Mumbai listing pages for NIC-X.
  2. Match company names (derived from URL slug) against keyword lists.
  3. Fetch detail pages (JSON-LD) for matches only.
  4. Append to partial CSV + per-industry CSVs after every batch.

Section order: N (138 pages) -> F (642) -> D (1,477) -> K (2,657).
Fully resumable: matched_urls.json + keptron_mumbai_partial.csv on disk.

Modes:
  (default)       Listings + details + CSV writes per NIC, interleaved.
  --count-only    Walk listings only. No detail fetches.
"""
import argparse
import csv
import json
import os
import re
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Dict, List, Optional, Set, Tuple

import curl_cffi
from bs4 import BeautifulSoup


@dataclass
class Industry:
    key: str
    label: str
    nic_section: str
    keywords: List[str]


INDUSTRIES: List[Industry] = [
    Industry("architects",      "Architects",                      "K", ["ARCHITECT"]),
    Industry("builders",        "Builders",                        "F", ["BUILDER", "CONSTRUCTION"]),
    Industry("designers",       "Designer Firms",                  "K", ["DESIGN", "DESIGNER", "INTERIOR"]),
    Industry("lift_mfr",        "Lift/Elevator Manufacturers",     "D", ["LIFT", "ELEVATOR"]),
    Industry("medical_mfr",     "Medical Equipment Manufacturers", "D", ["MEDICAL", "SURGICAL", "HEALTHCARE"]),
    Industry("clinics",         "Clinics/Hospitals",               "N", ["CLINIC", "HOSPITAL", "NURSING"]),
    Industry("diagnostic_labs", "Diagnostic Labs",                 "N", ["DIAGNOSTIC", "PATHOLOGY", "LABORATORY", "IMAGING"]),
    Industry("elec_contractor", "Electrical Contractors",          "F", ["ELECTRICAL", "ELECTRIC"]),
    Industry("elec_consultant", "Electrical Consultants",          "K", ["ELECTRICAL", "ELECTRIC"]),
    Industry("panel_builders",  "Panel Builders",                  "D", ["PANEL", "SWITCHGEAR", "SWITCHBOARD"]),
]

# Process smallest NIC first so partial CSV populates quickly.
NIC_ORDER = ["N", "F", "D", "K"]

EXCLUDE_PATH_SEGMENTS = [
    "/companies-list", "/company-list", "/age-", "/city-", "/p-",
    "/state-", "/page-", "/directors", "/search", "/signin", "/signup",
    "/blog", "/nic-", "/roc-", "/companytype-", "/listed-",
    "/paidupcapital-", "/status-", "/balancesheetdate-", "/contact-us",
    "/faq", "/terms", "/privacy-policy",
]

CIN_RE = re.compile(r"^(.+?)-([ULF]\d{5}[A-Z]{2}\d{4}[A-Z]{3}\d{6})$")

CSV_FIELDS = [
    "name", "legal_name", "cin", "address", "email", "founding_date",
    "alternate_names", "url", "description", "industry_tags", "city", "scraped_at",
]


def nic_groups() -> Dict[str, List[Industry]]:
    groups: Dict[str, List[Industry]] = {}
    for ind in INDUSTRIES:
        groups.setdefault(ind.nic_section, []).append(ind)
    return groups


def match_industries(company_name: str, industries: List[Industry]) -> List[str]:
    # Strip separators so truncation-hyphens like "LABORAT-ORIES" still match "LABORATORY".
    haystack = re.sub(r"[^A-Z0-9]", "", company_name.upper())
    return [ind.key for ind in industries if any(kw in haystack for kw in ind.keywords)]


def extract_listing_rows(html: str) -> List[Tuple[str, str]]:
    """Return [(company_name, full_url), ...]. Name is derived from the URL slug
    since the table's anchor text is the CIN, not the company name."""
    soup = BeautifulSoup(html, "html.parser")
    rows: List[Tuple[str, str]] = []
    for tr in soup.find_all("tr"):
        for a in tr.find_all("a", href=True):
            href = a["href"]
            if href.startswith("https://www.zaubacorp.com/"):
                full_url = href
            elif href.startswith("/") and len(href) > 15:
                full_url = f"https://www.zaubacorp.com{href}"
            else:
                continue
            lower = full_url.lower()
            if any(seg in lower for seg in EXCLUDE_PATH_SEGMENTS):
                continue
            path = full_url.split("zaubacorp.com/", 1)[-1]
            m = CIN_RE.match(path)
            if not m:
                continue
            name = m.group(1).replace("-", " ")
            rows.append((name, full_url))
            break
    return rows


def get_total_pages(html: str) -> int:
    soup = BeautifulSoup(html, "html.parser")
    h1 = soup.find("h1")
    if not h1:
        return 0
    m = re.search(r"Page\s*\d+\s*of\s*([\d,]+)", h1.get_text())
    return int(m.group(1).replace(",", "")) if m else 0


def fetch_listing(nic: str, city: str, page: int, retries: int = 3) -> Optional[str]:
    if page == 1:
        url = f"https://www.zaubacorp.com/companies-list/nic-{nic}/city-{city}-company.html"
    else:
        url = f"https://www.zaubacorp.com/companies-list/nic-{nic}/city-{city}/p-{page}-company.html"
    for attempt in range(retries):
        try:
            r = curl_cffi.get(url, impersonate="chrome110", timeout=30)
            if r.status_code == 200:
                return r.text
            print(f"HTTP{r.status_code}", end=" ", flush=True)
        except Exception as e:
            print(f"err({type(e).__name__})", end=" ", flush=True)
        time.sleep(3 * (attempt + 1))
    return None


def scrape_company_detail(url: str) -> Optional[Dict]:
    try:
        r = curl_cffi.get(url, impersonate="chrome110", timeout=30)
        if r.status_code != 200:
            return None
        soup = BeautifulSoup(r.text, "html.parser")
        tag = soup.find("script", {"type": "application/ld+json"})
        if not tag:
            return None
        data = json.loads(tag.text)
        ident = data.get("identifier")
        cin = ident.get("value") if isinstance(ident, dict) else ident
        alt = data.get("alternateName")
        alt_str = ", ".join(alt) if isinstance(alt, list) else alt
        address = data.get("address")
        if isinstance(address, dict):
            address = ", ".join(str(v) for v in address.values() if v)
        return {
            "name": data.get("name"),
            "legal_name": data.get("legalName"),
            "cin": cin,
            "address": address,
            "email": data.get("email"),
            "founding_date": data.get("foundingDate"),
            "alternate_names": alt_str,
            "url": data.get("url") or url,
            "description": data.get("description"),
            "scraped_at": datetime.now().isoformat(),
        }
    except Exception:
        return None


def save_matched(matched: Dict[str, List[Dict]], out_dir: str) -> None:
    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, "matched_urls.json"), "w", encoding="utf-8") as f:
        json.dump(matched, f, indent=2, ensure_ascii=False)


def load_matched(out_dir: str) -> Dict[str, List[Dict]]:
    path = os.path.join(out_dir, "matched_urls.json")
    if not os.path.exists(path):
        return {ind.key: [] for ind in INDUSTRIES}
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    # ensure all keys present
    for ind in INDUSTRIES:
        data.setdefault(ind.key, [])
    return data


def write_csv(path: str, records: List[Dict]) -> None:
    """Write via a tempfile + atomic replace. If the destination is locked
    (commonly: Excel has the file open on Windows), log a warning and skip
    this write rather than crashing — the next rolling write will catch up."""
    if not records:
        return
    tmp = path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=CSV_FIELDS, extrasaction="ignore")
            w.writeheader()
            for r in records:
                w.writerow(r)
        os.replace(tmp, path)
    except PermissionError:
        print(f"    [write locked — close {os.path.basename(path)} in Excel; skipping this write]")
        try:
            os.remove(tmp)
        except OSError:
            pass


def read_partial(path: str) -> Tuple[List[Dict], Set[str]]:
    records: List[Dict] = []
    urls: Set[str] = set()
    if not os.path.exists(path):
        return records, urls
    with open(path, "r", encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            records.append(row)
            if row.get("url"):
                urls.add(row["url"])
    return records, urls


def write_per_industry_csvs(records: List[Dict], out_dir: str) -> None:
    for ind in INDUSTRIES:
        rows = [r for r in records if ind.key in (r.get("industry_tags") or "").split(",")]
        if rows:
            write_csv(os.path.join(out_dir, f"keptron_mumbai_{ind.key}.csv"), rows)


def walk_nic_listings(
    nic: str,
    city: str,
    page_delay: float,
    seen_urls: Set[str],
    matched: Dict[str, List[Dict]],
    url_to_industries: Dict[str, Set[str]],
    out_dir: str,
    save_every_pages: int = 25,
) -> List[str]:
    """Walk all Mumbai listing pages for this NIC section.
    Updates `matched`, `seen_urls`, `url_to_industries` in place.
    Returns the list of newly-matched URLs (for detail fetching)."""
    inds = nic_groups().get(nic, [])
    if not inds:
        return []

    labels = ", ".join(i.key for i in inds)
    print(f"\n{'=' * 70}")
    print(f"NIC-{nic} x {city}   filters: {labels}")
    print("=" * 70)

    html = fetch_listing(nic, city, 1)
    if html is None:
        print("  FAILED to fetch page 1 — skipping section")
        return []
    total_pages = get_total_pages(html)
    print(f"  Total pages: {total_pages}")

    new_urls: List[str] = []
    for page in range(1, total_pages + 1):
        if page > 1:
            html = fetch_listing(nic, city, page)
            if html is None:
                print(f"  [p.{page}] FAIL (skip)")
                continue
        rows = extract_listing_rows(html)
        page_hits = 0
        for name, url in rows:
            if url in seen_urls:
                continue
            hits = match_industries(name, inds)
            if hits:
                for key in hits:
                    matched[key].append({"name": name, "url": url})
                    url_to_industries.setdefault(url, set()).add(key)
                seen_urls.add(url)
                new_urls.append(url)
                page_hits += 1
        if page % 20 == 0 or page == total_pages:
            total = sum(len(v) for v in matched.values())
            print(f"  [p.{page}/{total_pages}] page_hits={page_hits} section_new={len(new_urls)} running_total={total}")
        if page % save_every_pages == 0:
            save_matched(matched, out_dir)
        time.sleep(page_delay)

    save_matched(matched, out_dir)
    print(f"  NIC-{nic} listings DONE. Matched {len(new_urls)} new companies.")
    return new_urls


def fetch_and_append_details(
    urls: List[str],
    city: str,
    detail_delay: float,
    url_to_industries: Dict[str, Set[str]],
    all_records: List[Dict],
    done_urls: Set[str],
    out_dir: str,
    save_every: int = 10,
) -> None:
    """Fetch detail pages for `urls`, append to `all_records`, write rolling CSVs."""
    if not urls:
        return
    partial_path = os.path.join(out_dir, "keptron_mumbai_partial.csv")
    todo = [u for u in urls if u not in done_urls]
    print(f"  Fetching {len(todo)} detail pages...")
    for idx, url in enumerate(todo, 1):
        short = url[-68:] if len(url) > 68 else url
        print(f"    [{idx}/{len(todo)}] {short}", end=" ", flush=True)
        data = scrape_company_detail(url)
        if data:
            data["industry_tags"] = ",".join(sorted(url_to_industries.get(url, [])))
            data["city"] = city
            all_records.append(data)
            print("OK")
        else:
            print("FAIL")
        done_urls.add(url)
        if idx % save_every == 0 or idx == len(todo):
            write_csv(partial_path, all_records)
            write_per_industry_csvs(all_records, out_dir)
        time.sleep(detail_delay)
    print(f"  Saved {len(all_records)} total records so far.")


def print_summary(matched: Dict[str, List[Dict]], all_records: List[Dict]) -> None:
    print("\n" + "=" * 70)
    print("SUMMARY")
    print("=" * 70)
    print(f"  {'industry':<40s} {'matched':>8s} {'details':>8s}")
    for ind in INDUSTRIES:
        matched_n = len(matched.get(ind.key, []))
        detail_n = sum(1 for r in all_records if ind.key in (r.get("industry_tags") or "").split(","))
        print(f"  {ind.label:<40s} {matched_n:>8d} {detail_n:>8d}")
    unique_urls = {r["url"] for rows in matched.values() for r in rows}
    print(f"  {'TOTAL unique matched URLs':<40s} {len(unique_urls):>8d} {len(all_records):>8d}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Keptron Zaubacorp scraper (Mumbai + target industries)")
    parser.add_argument("--city", default="MUMBAI")
    parser.add_argument("--out", default="data")
    parser.add_argument("--count-only", action="store_true",
                        help="Walk listings only. No detail fetches.")
    parser.add_argument("--page-delay", type=float, default=2.0)
    parser.add_argument("--detail-delay", type=float, default=3.0)
    parser.add_argument("--only-nic", default=None,
                        help="Comma-separated NIC sections to process (e.g. 'N,F'). Default: all.")
    args = parser.parse_args()

    os.makedirs(args.out, exist_ok=True)
    partial_path = os.path.join(args.out, "keptron_mumbai_partial.csv")

    matched = load_matched(args.out)
    all_records, done_urls = read_partial(partial_path)
    if done_urls:
        print(f"Resuming: {len(done_urls)} records already in {partial_path}")

    seen_urls: Set[str] = set(done_urls)
    url_to_industries: Dict[str, Set[str]] = {}
    for key, rows in matched.items():
        for r in rows:
            url_to_industries.setdefault(r["url"], set()).add(key)
            seen_urls.add(r["url"])

    nics = NIC_ORDER if not args.only_nic else [s.strip().upper() for s in args.only_nic.split(",")]

    for nic in nics:
        if nic not in nic_groups():
            print(f"Skipping NIC-{nic} (no industries configured)")
            continue
        new_urls = walk_nic_listings(
            nic=nic,
            city=args.city,
            page_delay=args.page_delay,
            seen_urls=seen_urls,
            matched=matched,
            url_to_industries=url_to_industries,
            out_dir=args.out,
        )
        if not args.count_only:
            fetch_and_append_details(
                urls=new_urls,
                city=args.city,
                detail_delay=args.detail_delay,
                url_to_industries=url_to_industries,
                all_records=all_records,
                done_urls=done_urls,
                out_dir=args.out,
            )

    # Final writes
    if all_records:
        final_path = os.path.join(args.out, "keptron_mumbai_final.csv")
        write_csv(final_path, all_records)
        write_per_industry_csvs(all_records, args.out)
        print(f"\nSaved {len(all_records)} total companies to {final_path}")

    print_summary(matched, all_records)


if __name__ == "__main__":
    main()
