import argparse
import csv
import json
import os
import re
import smtplib
import ssl
import time
import urllib.error
import urllib.request
from urllib.parse import urljoin, urlparse
from dataclasses import dataclass
from datetime import datetime
from email.message import EmailMessage
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.mime.image import MIMEImage
from email.mime.application import MIMEApplication
from html import unescape
from typing import Dict, Iterable, List, Optional, Set, Tuple
import mimetypes
import base64


@dataclass
class Config:
    gmail_user: str
    gmail_app_password: str
    from_name: str
    brand_name: str
    brand_offer: str
    cta_text: str
    subject_template: str
    reply_to: Optional[str]
    max_per_minute: int
    delay_seconds: int
    dry_run: bool
    use_ai: bool
    ai_api_key: Optional[str]
    ai_model: str
    ai_temperature: float
    ai_max_tokens: int
    ai_prompt_template: str
    ai_generate_full_email: bool
    ai_full_email_prompt: str
    ai_provider: str
    local_ai_base_url: str
    site_enabled: bool
    site_fetch_timeout: int
    site_max_kb: int
    site_cache_path: str
    site_user_agent: str
    site_max_pages: int
    site_link_keywords: List[str]
    footer_image_path: Optional[str]
    pdf_attachment_path: Optional[str]
    sender_name: str
    sender_mobile: str
    sender_title: str
    sender_address: str
    brand_website: str


DEFAULT_SUBJECT = "A quick note on power reliability for {company_name}"
PDF_ATTACHMENT_DISPLAY_NAME = "Keptron-Company-Profile.pdf"
DEFAULT_AI_PROMPT = (
    "Company: {company_name}\n"
    "Description: {description}\n"
    "Website summary: {site_summary}\n"
    "Brand: {brand_name}\n"
    "Offering: {brand_offer}\n\n"
    "Write 1-2 short sentences that feel personal and relevant. "
    "Use only explicit public information from the website summary. "
    "Do not speculate about internal operations unless explicitly stated. "
    "Avoid legal/registration details and do not use placeholders."
)
DEFAULT_AI_FULL_EMAIL_PROMPT = (
    "You are Vishnu, Sales Manager at Keptron Electronics, writing to {company_name}.\n\n"
    "Company Details:\n"
    "- Name: {company_name}\n"
    "- Description: {description}\n"
    "- Website Summary: {site_summary}\n\n"
    "Your Brand (Keptron Electronics):\n"
    "- Offering: {brand_offer}\n"
    "- Positioning: Indian manufacturer of Online UPS (0.5 kVA to 100 kVA), Offline UPS (500 VA to 3 kVA), "
    "inverters (300 VA to 50 kVA), and solar energy solutions. Founded 1988. ERTL / ETDC certified. "
    "Direct manufacturer — faster response and customised solutions, not a reseller.\n"
    "- Trusted clientele (use sparingly, only if naturally relevant): Ministry of Defence, Indian Railways, "
    "Indian Navy, Indian Air Force, IIT Bombay, BSNL, Punjab National Bank, IndianOil, India Post, "
    "National Informatics Centre, Bharat Electronics, National Physical Laboratory, TERI, Ircon International.\n"
    "- Specialisation: Online UPS for critical applications — hospitals, diagnostic labs, laboratories, "
    "factories, data/communications equipment. Protects against power cuts, voltage fluctuations, surges, "
    "and electrical disturbances. Easy serviceability and prompt technical support.\n\n"
    "Instructions:\n"
    "1. Write a complete personalized cold email with a unique subject line.\n"
    "2. The subject should be short and non-salesy (e.g. 'Quick question on power backup at {company_name}').\n"
    "3. Open the body with 'Hi {company_name} team,' (use the exact company name).\n"
    "4. In the body:\n"
    "   - Reference ONE specific detail from their website summary or description (their services, equipment, specialisation, or scale).\n"
    "   - Make a concrete connection between that detail and power-reliability needs (sensitive equipment, uptime-critical operations, sudden shutdowns damaging hardware, data loss during outages, safety during surgeries/diagnostics, etc.).\n"
    "   - Mention Keptron briefly — that we are a direct manufacturer since 1988, making Online UPS / inverters / solar solutions, with clients including defence, railways, and banking sector organisations.\n"
    "   - End with a soft ask for a short call or an email reply to share specs/pricing/demo. Mention that a company profile is attached if the attachment is available.\n"
    "5. Keep the body under 130 words. Professional, direct, not pushy.\n"
    "6. Do NOT include any signature, contact details, or closing — the template handles that.\n"
    "7. Use only explicit information from the website summary/description and the brand positioning above.\n"
    "8. Do not fabricate client names, locations, awards, or certifications beyond what is listed above.\n"
    "9. Avoid legal/registration details (CIN, RoC, paid-up capital).\n"
    "10. Do not oversell — one short, specific paragraph is better than generic claims.\n\n"
    "Return JSON with keys 'subject' and 'body'. "
    "The body should be the complete email text without signature. "
    "Escape newlines as \\n."
)


def load_config(path: str) -> Config:
    config_dir = os.path.dirname(os.path.abspath(path))

    with open(path, "r", encoding="utf-8") as f:
        raw = json.load(f)

    def get_str(key: str, default: Optional[str] = None) -> Optional[str]:
        val = raw.get(key, default)
        if val is None:
            return None
        return str(val).strip()

    def get_path(key: str, default: Optional[str] = None) -> Optional[str]:
        """Resolve a path relative to the config file's directory."""
        val = get_str(key, default)
        if not val:
            return val
        if os.path.isabs(val):
            return val
        return os.path.join(config_dir, val)

    gmail_user = get_str("gmail_user", "")
    gmail_app_password = get_str("gmail_app_password", "")
    from_name = get_str("from_name", "Keptron Electronics")
    brand_name = get_str("brand_name", "Keptron Electronics")
    brand_offer = get_str(
        "brand_offer",
        "Online UPS (0.5 kVA to 100 kVA), Offline UPS (500 VA to 3 kVA), "
        "inverters (300 VA to 50 kVA), and solar energy solutions — manufactured in India since 1988",
    )
    cta_text = get_str(
        "cta_text",
        "If power continuity matters for your operations, I'd be glad to share specs, "
        "sizing help, and a short demo. A 10-minute call is usually enough to see if we fit.",
    )
    subject_template = get_str("subject_template", DEFAULT_SUBJECT)
    reply_to = get_str("reply_to")
    max_per_minute = int(raw.get("max_per_minute", 30))
    delay_seconds = int(raw.get("delay_seconds", 0))
    dry_run = bool(raw.get("dry_run", False))
    use_ai = bool(raw.get("use_ai", False))
    ai_api_key = get_str("ai_api_key")
    ai_model = get_str("ai_model", "gpt-4o-mini") or "gpt-4o-mini"
    ai_temperature = float(raw.get("ai_temperature", 0.5))
    ai_max_tokens = int(raw.get("ai_max_tokens", 120))
    ai_prompt_template = get_str("ai_prompt_template", DEFAULT_AI_PROMPT) or DEFAULT_AI_PROMPT
    ai_generate_full_email = bool(raw.get("ai_generate_full_email", False))
    ai_full_email_prompt = get_str(
        "ai_full_email_prompt", DEFAULT_AI_FULL_EMAIL_PROMPT
    ) or DEFAULT_AI_FULL_EMAIL_PROMPT
    ai_provider = get_str("ai_provider", "openai") or "openai"
    local_ai_base_url = get_str("local_ai_base_url", "http://127.0.0.1:11434") or "http://127.0.0.1:11434"
    site_enabled = bool(raw.get("site_enabled", True))
    site_fetch_timeout = int(raw.get("site_fetch_timeout", 10))
    site_max_kb = int(raw.get("site_max_kb", 15))
    site_cache_path = get_str("site_cache_path", "site_cache.json") or "site_cache.json"
    site_user_agent = get_str(
        "site_user_agent",
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/123.0 Safari/537.36",
    ) or "Mozilla/5.0"
    site_max_pages = int(raw.get("site_max_pages", 3))
    site_link_keywords_raw = raw.get(
        "site_link_keywords",
        ["about", "company", "services", "products", "team", "culture", "careers"],
    )
    if isinstance(site_link_keywords_raw, str):
        site_link_keywords = [
            item.strip().lower()
            for item in site_link_keywords_raw.split(",")
            if item.strip()
        ]
    elif isinstance(site_link_keywords_raw, list):
        site_link_keywords = [
            str(item).strip().lower()
            for item in site_link_keywords_raw
            if str(item).strip()
        ]
    else:
        site_link_keywords = ["about", "company", "services", "products"]

    footer_image_path = get_path("footer_image_path", None)
    pdf_attachment_path = get_path("pdf_attachment_path", None)
    sender_name = get_str("sender_name", "Vishnu")
    sender_mobile = get_str("sender_mobile", "9987400719")
    sender_title = get_str("sender_title", "Sales Manager")
    sender_address = get_str("sender_address", "Mumbai, Maharashtra, India")
    brand_website = get_str("brand_website", "https://keptron.com/") or ""

    if not gmail_user or not gmail_app_password:
        raise ValueError("Config must include gmail_user and gmail_app_password.")
    if use_ai and ai_provider == "openai" and not ai_api_key:
        raise ValueError("AI mode requires ai_api_key in the config for OpenAI.")

    return Config(
        gmail_user=gmail_user,
        gmail_app_password=gmail_app_password,
        from_name=from_name,
        brand_name=brand_name,
        brand_offer=brand_offer,
        cta_text=cta_text,
        subject_template=subject_template,
        reply_to=reply_to,
        max_per_minute=max_per_minute,
        delay_seconds=delay_seconds,
        dry_run=dry_run,
        use_ai=use_ai,
        ai_api_key=ai_api_key,
        ai_model=ai_model,
        ai_temperature=ai_temperature,
        ai_max_tokens=ai_max_tokens,
        ai_prompt_template=ai_prompt_template,
        ai_generate_full_email=ai_generate_full_email,
        ai_full_email_prompt=ai_full_email_prompt,
        ai_provider=ai_provider,
        local_ai_base_url=local_ai_base_url,
        site_enabled=site_enabled,
        site_fetch_timeout=site_fetch_timeout,
        site_max_kb=site_max_kb,
        site_cache_path=site_cache_path,
        site_user_agent=site_user_agent,
        site_max_pages=site_max_pages,
        site_link_keywords=site_link_keywords,
        footer_image_path=footer_image_path,
        pdf_attachment_path=pdf_attachment_path,
        sender_name=sender_name,
        sender_mobile=sender_mobile,
        sender_title=sender_title,
        sender_address=sender_address,
        brand_website=brand_website,
    )


def normalize_email(email: str) -> str:
    return email.strip().lower()


def split_sentences(text: str) -> List[str]:
    parts = re.split(r"(?<=[.!?])\s+", text.strip())
    return [p.strip() for p in parts if p.strip()]


def pick_relevant_sentence(description: str) -> str:
    if not description:
        return ""
    sentences = split_sentences(description)
    if not sentences:
        return ""
    blacklist = [
        "CIN",
        "incorporated",
        "registered",
        "authorized share capital",
        "paid up capital",
        "AGM",
        "MCA",
        "Directors of",
        "registration number",
        "Registered address",
        "Current status",
    ]
    for s in sentences:
        if not any(token.lower() in s.lower() for token in blacklist):
            return s
    return sentences[0]


def build_custom_line_default(company_name: str, description: str) -> str:
    sentence = pick_relevant_sentence(description)
    if sentence:
        return f"I noticed {company_name} is {sentence.rstrip('.')}. "
    return f"I noticed {company_name} is growing and wanted to reach out. "


def openai_chat_completion(
    api_key: str,
    model: str,
    system_prompt: str,
    user_prompt: str,
    temperature: float,
    max_tokens: int,
) -> str:
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        "https://api.openai.com/v1/chat/completions",
        data=data,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            body = resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        error_body = exc.read().decode("utf-8", errors="ignore")
        raise ValueError(f"OpenAI API error: {exc.code} {error_body}") from exc

    parsed = json.loads(body)
    content = parsed["choices"][0]["message"]["content"]
    return str(content).strip()


def ollama_chat_completion(
    base_url: str,
    model: str,
    system_prompt: str,
    user_prompt: str,
    temperature: float,
    max_tokens: int,
) -> str:
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "stream": False,
        "options": {"temperature": temperature, "num_predict": max_tokens},
    }
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        f"{base_url.rstrip('/')}/api/chat",
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            body = resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        error_body = exc.read().decode("utf-8", errors="ignore")
        raise ValueError(f"Ollama API error: {exc.code} {error_body}") from exc
    parsed = json.loads(body)
    content = parsed["message"]["content"]
    return str(content).strip()


def chat_completion(
    cfg: Config,
    system_prompt: str,
    user_prompt: str,
) -> str:
    if cfg.ai_provider == "ollama":
        return ollama_chat_completion(
            base_url=cfg.local_ai_base_url,
            model=cfg.ai_model,
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            temperature=cfg.ai_temperature,
            max_tokens=cfg.ai_max_tokens,
        )
    return openai_chat_completion(
        api_key=cfg.ai_api_key or "",
        model=cfg.ai_model,
        system_prompt=system_prompt,
        user_prompt=user_prompt,
        temperature=cfg.ai_temperature,
        max_tokens=cfg.ai_max_tokens,
    )


def build_custom_line_ai(
    cfg: Config, company_name: str, description: str, site_summary: str
) -> str:
    prompt = cfg.ai_prompt_template.format(
        company_name=company_name,
        description=description or "No description provided.",
        site_summary=site_summary or "No website summary available.",
        brand_name=cfg.brand_name,
        brand_offer=cfg.brand_offer,
    )
    system_prompt = (
        "You write short, polite B2B intro lines for a cold email. "
        "Return only the 1-2 sentence result."
    )
    text = chat_completion(
        cfg=cfg,
        system_prompt=system_prompt,
        user_prompt=prompt,
    )
    text = re.sub(r"\s+", " ", text).strip()
    if not text.endswith("."):
        text += "."
    return f"{text} "


def build_custom_line(
    cfg: Config, company_name: str, description: str, site_summary: str
) -> str:
    if cfg.use_ai:
        return build_custom_line_ai(cfg, company_name, description, site_summary)
    return build_custom_line_default(company_name, description)


def parse_ai_json(text: str) -> Dict[str, str]:
    text = text.strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        relaxed = parse_relaxed_subject_body(text)
        if relaxed:
            return relaxed
        parsed_jsonish = parse_jsonish_subject_body(text)
        if parsed_jsonish:
            return parsed_jsonish
        match = re.search(r"\{.*\}", text, flags=re.DOTALL)
        if match:
            try:
                return json.loads(match.group(0))
            except json.JSONDecodeError:
                pass
        parsed = parse_subject_body_from_text(text)
        if parsed:
            return parsed
        raise ValueError("AI response is not valid JSON.")


def parse_relaxed_subject_body(text: str) -> Dict[str, str]:
    subject_match = re.search(r'"subject"\s*:\s*"([^"]*)"', text, flags=re.DOTALL)
    body_match = re.search(r'"body"\s*:\s*"(.*)$', text, flags=re.DOTALL)
    if not (subject_match and body_match):
        return {}
    subject = subject_match.group(1).strip()
    body_raw = body_match.group(1).strip()
    body_raw = re.sub(r'"\s*\}?\s*$', "", body_raw)
    body_raw = body_raw.replace("\\n", "\n")
    body = body_raw.strip()
    if not subject or not body:
        return {}
    return {"subject": subject, "body": body}


def parse_jsonish_subject_body(text: str) -> Dict[str, str]:
    subject_match = re.search(
        r'"subject"\s*:\s*"((?:\\.|[^"])*)"', text, flags=re.DOTALL
    )
    body_match = re.search(
        r'"body"\s*:\s*"((?:\\.|[^"])*)"', text, flags=re.DOTALL
    )
    if not (subject_match and body_match):
        return {}
    subject_raw = subject_match.group(1)
    body_raw = body_match.group(1)
    try:
        subject = json.loads(f'"{subject_raw}"')
        body = json.loads(f'"{body_raw}"')
    except json.JSONDecodeError:
        return {}
    return {"subject": str(subject).strip(), "body": str(body).strip()}


def parse_subject_body_from_text(text: str) -> Dict[str, str]:
    subject_match = re.search(r"^Subject:\s*(.+)$", text, flags=re.MULTILINE)
    body_match = re.search(r"^Body:\s*(.+)$", text, flags=re.MULTILINE | re.DOTALL)
    if subject_match and body_match:
        subject = subject_match.group(1).strip()
        body = body_match.group(1).strip()
        return {"subject": subject, "body": body}
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if len(lines) >= 2 and len(lines[0]) <= 120:
        if lines[0].startswith("{") or '"subject"' in lines[0]:
            return {}
        subject = lines[0]
        body = "\n".join(lines[1:]).strip()
        return {"subject": subject, "body": body}
    return {}


def build_full_email_ai(
    cfg: Config,
    company_name: str,
    description: str,
    site_summary: str,
    cta_text: str,
) -> Tuple[str, str]:
    prompt = cfg.ai_full_email_prompt.format(
        company_name=company_name,
        description=description or "No description provided.",
        site_summary=site_summary or "No website summary available.",
        brand_name=cfg.brand_name,
        brand_offer=cfg.brand_offer,
        cta_text=cta_text,
    )
    system_prompt = (
        "You are an expert B2B email copywriter. "
        "You represent the brand and are emailing the company. "
        "Never claim to be from the recipient company. "
        "Return only valid JSON on a single line."
    )
    text = chat_completion(
        cfg=cfg,
        system_prompt=system_prompt,
        user_prompt=prompt,
    )
    payload = parse_ai_json(text)
    subject = str(payload.get("subject", "")).strip()
    body = str(payload.get("body", "")).strip()
    if subject == "{" and '"subject"' in text:
        payload = parse_ai_json(text)
        subject = str(payload.get("subject", "")).strip()
        body = str(payload.get("body", "")).strip()
    if "\\n" in body:
        body = body.replace("\\n", "\n")
    if not subject or not body:
        raise ValueError("AI JSON must include non-empty subject and body.")
    return subject, body

def render_template(
    template_text: str,
    company_name: str,
    custom_line: str,
    cta: str,
    from_name: str,
    brand_name: str,
    brand_offer: str,
) -> str:
    return (
        template_text.replace("{company_name}", company_name)
        .replace("{custom_line}", custom_line)
        .replace("{cta}", cta)
        .replace("{from_name}", from_name)
        .replace("{brand_name}", brand_name)
        .replace("{brand_offer}", brand_offer)
    )


def load_template(path: str) -> str:
    with open(path, "r", encoding="utf-8") as f:
        return f.read()


def resolve_path(path: str) -> str:
    if os.path.isabs(path):
        return path
    return os.path.join(os.getcwd(), path)


def load_site_cache(path: str) -> Dict[str, str]:
    if not os.path.exists(path):
        return {}
    with open(path, "r", encoding="utf-8") as f:
        try:
            data = json.load(f)
        except json.JSONDecodeError:
            return {}
    if not isinstance(data, dict):
        return {}
    return {str(k): str(v) for k, v in data.items()}


def save_site_cache(path: str, cache: Dict[str, str]) -> None:
    with open(path, "w", encoding="utf-8") as f:
        json.dump(cache, f, ensure_ascii=True, indent=2)


def normalize_whitespace(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def clean_html_fragment(html_fragment: str) -> str:
    cleaned = re.sub(r"<[^>]+>", " ", html_fragment)
    cleaned = unescape(cleaned)
    return normalize_whitespace(cleaned)


def extract_meta_description(html_text: str) -> str:
    patterns = [
        r'<meta[^>]+name=["\']description["\'][^>]+content=["\'](.*?)["\']',
        r'<meta[^>]+content=["\'](.*?)["\'][^>]+name=["\']description["\']',
    ]
    for pattern in patterns:
        match = re.search(pattern, html_text, flags=re.IGNORECASE | re.DOTALL)
        if match:
            return clean_html_fragment(match.group(1))
    return ""


def extract_tag_text(html_text: str, tag: str) -> str:
    match = re.search(
        rf"<{tag}[^>]*>(.*?)</{tag}>", html_text, flags=re.IGNORECASE | re.DOTALL
    )
    if match:
        return clean_html_fragment(match.group(1))
    return ""


def extract_paragraphs(html_text: str, max_paragraphs: int = 3) -> str:
    matches = re.findall(r"<p[^>]*>(.*?)</p>", html_text, flags=re.IGNORECASE | re.DOTALL)
    cleaned = []
    for fragment in matches:
        text = clean_html_fragment(fragment)
        if text:
            cleaned.append(text)
        if len(cleaned) >= max_paragraphs:
            break
    return " ".join(cleaned)


def summarize_site_text(html_text: str, max_chars: int = 1200) -> str:
    title = extract_tag_text(html_text, "title")
    meta = extract_meta_description(html_text)
    h1 = extract_tag_text(html_text, "h1")
    snippet = extract_paragraphs(html_text, max_paragraphs=3)
    parts = []
    if title:
        parts.append(f"Title: {title}")
    if meta:
        parts.append(f"Meta: {meta}")
    if h1 and h1 != title:
        parts.append(f"H1: {h1}")
    if snippet:
        parts.append(f"Snippet: {snippet}")
    summary = "\n".join(parts).strip()
    if len(summary) > max_chars:
        summary = summary[: max_chars - 3].rstrip() + "..."
    return summary


def fetch_company_site(
    url: str, timeout: int, max_kb: int, user_agent: str
) -> str:
    if not url:
        return ""
    if not url.startswith(("http://", "https://")):
        return ""
    req = urllib.request.Request(
        url,
        headers={"User-Agent": user_agent},
        method="GET",
    )
    max_bytes = max_kb * 1024
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read(max_bytes + 1)
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError):
        return ""
    try:
        return raw.decode("utf-8", errors="ignore")
    except UnicodeDecodeError:
        return raw.decode("latin-1", errors="ignore")


def is_same_domain(base_url: str, candidate_url: str) -> bool:
    try:
        base_host = urlparse(base_url).netloc.lower()
        candidate_host = urlparse(candidate_url).netloc.lower()
    except ValueError:
        return False
    return base_host == candidate_host


def extract_links(html_text: str, base_url: str) -> List[Tuple[str, str]]:
    links = []
    for match in re.findall(
        r'<a[^>]+href=["\'](.*?)["\'][^>]*>(.*?)</a>',
        html_text,
        flags=re.IGNORECASE | re.DOTALL,
    ):
        href, anchor = match
        resolved = urljoin(base_url, href)
        anchor_text = clean_html_fragment(anchor)
        links.append((resolved, anchor_text))
    return links


def pick_relevant_links(
    base_url: str, html_text: str, keywords: List[str], limit: int
) -> List[str]:
    links = extract_links(html_text, base_url)
    picked = []
    for link, anchor_text in links:
        if not link.startswith(("http://", "https://")):
            continue
        if not is_same_domain(base_url, link):
            continue
        haystack = f"{link.lower()} {anchor_text.lower()}"
        if any(keyword in haystack for keyword in keywords):
            if link not in picked:
                picked.append(link)
        if len(picked) >= limit:
            break
    return picked


def fetch_site_summary(cfg: Config, url: str) -> str:
    if not url:
        return ""
    html_text = fetch_company_site(
        url=url,
        timeout=cfg.site_fetch_timeout,
        max_kb=cfg.site_max_kb,
        user_agent=cfg.site_user_agent,
    )
    if not html_text:
        return ""
    summaries = [summarize_site_text(html_text)]
    if cfg.site_max_pages > 1:
        extra_links = pick_relevant_links(
            base_url=url,
            html_text=html_text,
            keywords=cfg.site_link_keywords,
            limit=cfg.site_max_pages - 1,
        )
        for link in extra_links:
            extra_html = fetch_company_site(
                url=link,
                timeout=cfg.site_fetch_timeout,
                max_kb=cfg.site_max_kb,
                user_agent=cfg.site_user_agent,
            )
            if extra_html:
                summaries.append(summarize_site_text(extra_html))
    return "\n\n".join([s for s in summaries if s]).strip()

def load_sent_log(path: str) -> Set[str]:
    if not os.path.exists(path):
        return set()
    sent: Set[str] = set()
    with open(path, "r", encoding="utf-8", newline="") as f:
        reader = csv.reader(f)
        first_row = next(reader, None)
        if not first_row:
            return sent

        header = [col.strip().lower() for col in first_row]
        has_header = "email" in header
        email_idx = header.index("email") if has_header else 2

        if not has_header:
            if len(first_row) > email_idx and first_row[email_idx]:
                sent.add(normalize_email(first_row[email_idx]))

        for row in reader:
            if len(row) <= email_idx:
                continue
            email = row[email_idx]
            if email:
                sent.add(normalize_email(email))
    return sent


def append_sent_log(path: str, row: Dict[str, str]) -> None:
    file_exists = os.path.exists(path)
    with open(path, "a", encoding="utf-8", newline="") as f:
        fieldnames = [
            "timestamp",
            "name",
            "email",
            "cin",
            "url",
            "subject",
        ]
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        if not file_exists or os.path.getsize(path) == 0:
            writer.writeheader()
        writer.writerow(row)


def read_companies(csv_path: str) -> Iterable[Dict[str, str]]:
    with open(csv_path, "r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            yield row


def build_message(
    cfg: Config,
    to_email: str,
    subject: str,
    body: str,
) -> MIMEMultipart:
    msg = MIMEMultipart("related")
    msg["From"] = f"{cfg.from_name} <{cfg.gmail_user}>"
    msg["To"] = to_email
    msg["Subject"] = subject
    msg_id_domain = (cfg.gmail_user.split("@", 1)[-1] or "localhost") if cfg.gmail_user else "localhost"
    msg["Message-ID"] = f"<{datetime.now().strftime('%Y%m%d%H%M%S%f')}.{to_email.replace('@','.')}@{msg_id_domain}>"
    if cfg.reply_to:
        msg["Reply-To"] = cfg.reply_to

    # Required by Gmail bulk sender policy (Feb 2024) — one-click unsubscribe
    unsubscribe_mailto = f"<mailto:{cfg.gmail_user}?subject=Unsubscribe%20{to_email}>"
    msg["List-Unsubscribe"] = unsubscribe_mailto
    msg["List-Unsubscribe-Post"] = "List-Unsubscribe=One-Click"

    website = (cfg.brand_website or "").strip()
    website_html = (
        f'<a href="{website}" style="color: #1e3a8a; text-decoration: none;">{website}</a>'
        if website else ""
    )

    footer_image_html = ""
    if cfg.footer_image_path and os.path.exists(cfg.footer_image_path):
        footer_image_html = (
            '<div style="margin-top: 20px; padding-top: 20px; border-top: 2px solid #1e3a8a; width: 100%;">'
            f'<img src="cid:footer_image" style="width: 100%; height: auto; display: block; max-width: none;" alt="{cfg.brand_name}"/>'
            '</div>'
        )

    html_body = f"""<html>
<head></head>
<body style="font-family: Arial, sans-serif; font-size: 14px; color: #333; margin: 0; padding: 0;">
<div style="padding: 20px;">
<pre style="font-family: Arial, sans-serif; white-space: pre-wrap; word-wrap: break-word; margin: 0 0 20px 0;">{body}

Regards,
{cfg.sender_name}
M: {cfg.sender_mobile}
{cfg.sender_title}
{cfg.brand_name}
{cfg.sender_address}
{website_html}</pre>
</div>
<div style="margin-top: 16px; padding-top: 12px; border-top: 1px solid #e0e0e0; font-size: 11px; color: #999; font-family: Arial, sans-serif;">
  You received this email because we believe {cfg.brand_name} can add value to your business.
  To stop receiving emails, <a href="mailto:{cfg.gmail_user}?subject=Unsubscribe" style="color:#999;">click here to unsubscribe</a>.
</div>
{footer_image_html}
</body>
</html>"""

    plain_body = f"""{body}

Regards,
{cfg.sender_name}
M: {cfg.sender_mobile}
{cfg.sender_title}
{cfg.brand_name}
{cfg.sender_address}
{website}

---
You received this email because we believe {cfg.brand_name} can add value to your business.
To unsubscribe, reply with "Unsubscribe" in the subject line."""

    # Create alternative container
    msg_alternative = MIMEMultipart("alternative")
    msg.attach(msg_alternative)

    # Attach plain text version
    msg_alternative.attach(MIMEText(plain_body, "plain"))
    
    # Attach HTML version
    msg_alternative.attach(MIMEText(html_body, "html"))

    # Attach footer image inline
    if cfg.footer_image_path and not os.path.exists(cfg.footer_image_path):
        print(f"⚠️  Footer image not found: {cfg.footer_image_path}")
    if cfg.footer_image_path and os.path.exists(cfg.footer_image_path):
        try:
            with open(cfg.footer_image_path, "rb") as img_file:
                img_data = img_file.read()
                img = MIMEImage(img_data)
                img.add_header("Content-ID", "<footer_image>")
                img.add_header("Content-Disposition", "inline", filename="footer.png")
                msg.attach(img)
        except Exception as e:
            print(f"Warning: Could not attach footer image: {e}")

    # Attach PDF if exists
    if cfg.pdf_attachment_path and os.path.exists(cfg.pdf_attachment_path):
        try:
            with open(cfg.pdf_attachment_path, "rb") as pdf_file:
                pdf_data = pdf_file.read()
                pdf = MIMEApplication(pdf_data, _subtype="pdf")
                pdf.add_header(
                    "Content-Disposition",
                    "attachment",
                    filename=PDF_ATTACHMENT_DISPLAY_NAME
                )
                msg.attach(pdf)
        except Exception as e:
            print(f"Warning: Could not attach PDF: {e}")

    return msg


def rate_limiter(max_per_minute: int) -> Iterable[None]:
    if max_per_minute <= 0:
        while True:
            yield None
    interval = 60.0 / max_per_minute
    next_time = time.time()
    while True:
        now = time.time()
        if now < next_time:
            time.sleep(next_time - now)
        next_time = max(next_time + interval, time.time())
        yield None


def connect_gmail_smtp(cfg: Config) -> smtplib.SMTP_SSL:
    # 300s accommodates large PDF attachments on slower uplinks.
    context = ssl.create_default_context()
    smtp = smtplib.SMTP_SSL("smtp.gmail.com", 465, context=context, timeout=300)
    smtp.login(cfg.gmail_user, cfg.gmail_app_password)
    return smtp


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Send personalized Keptron Electronics emails from a CSV."
    )
    parser.add_argument("--csv", default="data/keptron_mumbai_final.csv")
    parser.add_argument("--config", default="keptron_email_config.json")
    parser.add_argument("--template", default="keptron_email_template.txt")
    parser.add_argument("--log", default="sent_log.csv")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--dry-run-from", default=None)
    parser.add_argument("--dry-run-to", default=None)
    parser.add_argument("--test-send-from", default=None)
    parser.add_argument("--test-send-to", default=None)
    parser.add_argument("--max-per-minute", type=int, default=None)
    parser.add_argument("--max-total", type=int, default=500)
    parser.add_argument("--delay-seconds", type=int, default=0)
    parser.add_argument("--preview-output", default="preview_emails.txt")
    args = parser.parse_args()

    csv_path = resolve_path(args.csv)
    config_path = resolve_path(args.config)
    template_path = resolve_path(args.template)
    log_path = resolve_path(args.log)
    preview_output_path = resolve_path(args.preview_output)

    cfg = load_config(config_path)
    if args.dry_run:
        cfg.dry_run = True
    if args.max_per_minute is not None:
        cfg.max_per_minute = args.max_per_minute

    template_text = load_template(template_path)
    sent = load_sent_log(log_path)
    site_cache_path = resolve_path(cfg.site_cache_path)
    site_cache = load_site_cache(site_cache_path)

    cta = cfg.cta_text

    limiter = rate_limiter(cfg.max_per_minute)
    preview_lines: List[str] = []
    sent_count = 0
    skipped = 0

    if cfg.dry_run:
        preview_lines.append("DRY RUN ONLY - NO EMAILS SENT\n")

    if not cfg.dry_run:
        smtp = connect_gmail_smtp(cfg)
    else:
        smtp = None

    try:
        for row in read_companies(csv_path):
            email = (row.get("email") or "").strip()
            if not email:
                skipped += 1
                continue
            email_norm = normalize_email(email)
            if email_norm in sent:
                skipped += 1
                continue

            company_name = (row.get("name") or "your company").strip()
            description = (row.get("description") or "").strip()
            url = (row.get("url") or "").strip()
            site_summary = ""
            if cfg.site_enabled and url:
                cached = site_cache.get(url)
                if cached is not None:
                    site_summary = cached
                else:
                    site_summary = fetch_site_summary(cfg, url)
                    site_cache[url] = site_summary
                    save_site_cache(site_cache_path, site_cache)
            if cfg.use_ai and cfg.ai_generate_full_email:
                subject, body = build_full_email_ai(
                    cfg=cfg,
                    company_name=company_name,
                    description=description,
                    site_summary=site_summary,
                    cta_text=cta,
                )
            else:
                custom_line = build_custom_line(
                    cfg, company_name, description, site_summary
                )
                subject = cfg.subject_template.format(company_name=company_name)
                body = render_template(
                    template_text=template_text,
                    company_name=company_name,
                    custom_line=custom_line,
                    cta=cta,
                    from_name=cfg.from_name,
                    brand_name=cfg.brand_name,
                    brand_offer=cfg.brand_offer,
                )

            if cfg.dry_run:
                to_email = args.dry_run_to.strip() if args.dry_run_to else email
                from_override = args.dry_run_from.strip() if args.dry_run_from else None
            else:
                to_email = args.test_send_to.strip() if args.test_send_to else email
                from_override = (
                    args.test_send_from.strip() if args.test_send_from else None
                )
            if from_override:
                original_user = cfg.gmail_user
                cfg.gmail_user = from_override
            msg = build_message(cfg, to_email, subject, body)
            if from_override:
                cfg.gmail_user = original_user

            if cfg.dry_run:
                preview_lines.append(f"From: {msg['From']}")
                preview_lines.append(f"To: {to_email}")
                preview_lines.append(f"Subject: {subject}")
                preview_lines.append(body)
                preview_lines.append(f"\nRegards,")
                preview_lines.append(f"{cfg.sender_name}")
                preview_lines.append(f"M: {cfg.sender_mobile}")
                preview_lines.append(f"{cfg.sender_title}")
                preview_lines.append(f"{cfg.brand_name}")
                preview_lines.append(f"{cfg.sender_address}")
                preview_lines.append(f"{cfg.brand_website}")
                preview_lines.append(f"\n[Footer image: {cfg.footer_image_path}]")
                if cfg.pdf_attachment_path:
                    preview_lines.append(f"[PDF Attachment: {PDF_ATTACHMENT_DISPLAY_NAME}]")
                preview_lines.append("\n---\n")
            else:
                next(limiter)
                if smtp is None:
                    raise RuntimeError("SMTP connection is not initialized.")
                try:
                    smtp.send_message(msg)
                except (smtplib.SMTPServerDisconnected, smtplib.SMTPSenderRefused) as exc:
                    retryable = isinstance(exc, smtplib.SMTPServerDisconnected)
                    if isinstance(exc, smtplib.SMTPSenderRefused):
                        retryable = getattr(exc, "smtp_code", None) == 421
                    if not retryable:
                        raise
                    try:
                        smtp.quit()
                    except smtplib.SMTPException:
                        pass
                    smtp = connect_gmail_smtp(cfg)
                    smtp.send_message(msg)
                except smtplib.SMTPDataError as exc:
                    code = getattr(exc, "smtp_code", None)
                    # Gmail daily sending limit exceeded (550 5.4.5)
                    if code == 550:
                        print(
                            f"\n⚠️  Gmail daily sending limit reached after {sent_count} email(s).\n"
                            f"   The {sent_count} email(s) sent this session have been saved to the log.\n"
                            f"   Re-run this script tomorrow — already-sent addresses will be skipped automatically."
                        )
                        break
                    raise
                append_sent_log(
                    log_path,
                    {
                        "timestamp": datetime.now().isoformat(),
                        "name": company_name,
                        "email": email,
                        "cin": (row.get("cin") or "").strip(),
                        "url": (row.get("url") or "").strip(),
                        "subject": subject,
                    },
                )
                effective_delay = args.delay_seconds if args.delay_seconds > 0 else cfg.delay_seconds
                if effective_delay > 0:
                    time.sleep(effective_delay)

            sent.add(email_norm)
            sent_count += 1
            if args.max_total is not None and sent_count >= args.max_total:
                break
    finally:
        if smtp is not None:
            try:
                smtp.quit()
            except smtplib.SMTPException:
                pass

    if cfg.dry_run:
        with open(preview_output_path, "w", encoding="utf-8") as f:
            f.write("\n".join(preview_lines))


if __name__ == "__main__":
    main()
