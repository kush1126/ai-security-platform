"""Deterministic, offline URL-only feature extraction.

This module is the single feature extractor shared by training, evaluation,
and inference so there is no training/serving skew. It never visits, resolves,
or fetches any URL and configures tldextract to use its bundled offline
Public Suffix List snapshot only.
"""

from __future__ import annotations

import ipaddress
import math
import re
from collections import Counter
from dataclasses import dataclass
from functools import lru_cache
from typing import Iterable
from urllib.parse import parse_qsl, urlsplit

import pandas as pd
import tldextract

FEATURE_SCHEMA_VERSION = "1.0.0"

_SCHEME_RE = re.compile(r"^([a-zA-Z][a-zA-Z0-9+.-]*)://")
_PERCENT_ESCAPE_RE = re.compile(r"%[0-9a-fA-F]{2}")

SUSPICIOUS_KEYWORDS: tuple[str, ...] = (
    "login",
    "signin",
    "verify",
    "update",
    "secure",
    "account",
    "bank",
    "paypal",
    "wallet",
    "crypto",
    "password",
    "confirm",
)

SHORTCUT_FLAG_FEATURES: tuple[str, ...] = (
    "is_https",
    "is_http",
    "has_www",
)

CORE_URL_FEATURES: tuple[str, ...] = (
    "url_length",
    "host_length",
    "path_length",
    "query_length",
    "tld_length",
    "subdomain_count",
    "path_depth",
    "query_param_count",
    "is_host_ip",
    "has_non_standard_port",
    "has_punycode",
    "has_non_ascii",
    "digit_count",
    "digit_ratio",
    "letter_count",
    "letter_ratio",
    "special_char_count",
    "special_char_ratio",
    "dot_count",
    "hyphen_count",
    "hyphen_count_host",
    "underscore_count",
    "slash_count",
    "at_symbol_count",
    "question_mark_count",
    "equals_count",
    "ampersand_count",
    "percent_encoding_count",
    "has_double_slash_in_path",
    "has_fragment",
    "host_digit_ratio",
    "url_shannon_entropy",
    "host_shannon_entropy",
    "char_continuation_rate",
    "suspicious_keyword_count",
)

FEATURE_NAMES_FULL: tuple[str, ...] = SHORTCUT_FLAG_FEATURES + CORE_URL_FEATURES
FEATURE_NAMES_NO_SHORTCUT: tuple[str, ...] = CORE_URL_FEATURES


@dataclass(frozen=True)
class ParsedURL:
    """Safe offline decomposition of a URL string."""

    raw_url: str
    analyzed_url: str
    scheme: str
    has_explicit_scheme: bool
    has_www: bool
    hostname: str
    path: str
    query: str
    fragment: str
    has_non_standard_port: bool
    is_host_ip: bool
    canonical_ip: str | None


def get_feature_names(include_scheme_and_www: bool = True) -> list[str]:
    """Return the canonical ordered feature name list for the chosen mode."""
    names = FEATURE_NAMES_FULL if include_scheme_and_www else FEATURE_NAMES_NO_SHORTCUT
    return list(names)


@lru_cache(maxsize=1)
def _get_offline_extractor() -> tldextract.TLDExtract:
    """Return a singleton tldextract instance that never makes network calls."""
    return tldextract.TLDExtract(
        suffix_list_urls=(),
        fallback_to_snapshot=True,
        cache_dir=None,
    )


@lru_cache(maxsize=262_144)
def _extract_domain_parts(hostname: str) -> tuple[str, str, str, str]:
    """Return (subdomain, domain, suffix, top_domain) offline for a lowercase host."""
    if not hostname:
        return ("", "", "", "")
    ext = _get_offline_extractor()(hostname)
    return (
        ext.subdomain.lower(),
        ext.domain.lower(),
        ext.suffix.lower(),
        ext.top_domain_under_public_suffix.lower(),
    )


def _parse_ip(hostname: str) -> str | None:
    """Return compressed IP literal string if hostname is IPv4 or IPv6, else None."""
    if not hostname:
        return None
    candidate = hostname.strip("[]")
    try:
        return str(ipaddress.ip_address(candidate))
    except ValueError:
        return None


def _strip_leading_www_from_authority(remainder: str) -> tuple[str, bool]:
    """Strip a single leading case-insensitive 'www.' prefix from URL authority."""
    if remainder.lower().startswith("www.") and len(remainder) > 4:
        next_char = remainder[4]
        if next_char not in ("/", "?", "#", ":"):
            return remainder[4:], True
    return remainder, False


def parse_url_offline(url: str, strip_scheme_and_www: bool = False) -> ParsedURL:
    """Parse a URL string strictly offline without failing on malformed input."""
    if not isinstance(url, str):
        raise ValueError(f"URL must be a string, got {type(url).__name__}")
    raw = url.strip()
    if not raw:
        raise ValueError("URL must be a non-empty string")

    match = _SCHEME_RE.match(raw)
    has_explicit_scheme = match is not None
    original_scheme = match.group(1).lower() if match else ""
    without_scheme = raw[match.end() :] if match else raw

    # Use a dummy scheme internally only when missing so urlsplit parses host correctly.
    parse_target = raw if has_explicit_scheme else f"http://{without_scheme}"
    try:
        split = urlsplit(parse_target)
        raw_hostname = (split.hostname or "").lower()
        path = split.path or ""
        query = split.query or ""
        fragment = split.fragment or ""
        port = split.port
        has_non_standard_port = port is not None and port not in (80, 443)
    except ValueError:
        # Handle malformed brackets or invalid ports gracefully without raising.
        authority_end = len(without_scheme)
        for delim in ("/", "?", "#"):
            idx = without_scheme.find(delim)
            if idx != -1 and idx < authority_end:
                authority_end = idx
        authority = without_scheme[:authority_end]
        tail = without_scheme[authority_end:]
        host_part = authority.rsplit("@", 1)[-1]
        if host_part.startswith("["):
            raw_hostname = host_part.split("]", 1)[0].lstrip("[").lower()
            has_non_standard_port = "]:" in host_part
        elif ":" in host_part:
            raw_hostname = host_part.split(":", 1)[0].lower()
            has_non_standard_port = True
        else:
            raw_hostname = host_part.lower()
            has_non_standard_port = False
        frag_split = tail.split("#", 1)
        fragment = frag_split[1] if len(frag_split) > 1 else ""
        query_split = frag_split[0].split("?", 1)
        path = query_split[0]
        query = query_split[1] if len(query_split) > 1 else ""

    canonical_ip = _parse_ip(raw_hostname)
    is_host_ip = canonical_ip is not None
    if is_host_ip or not raw_hostname.startswith("www."):
        has_www = False
    else:
        sub_check, _dom_check, _suf_check, _top_check = _extract_domain_parts(raw_hostname)
        has_www = sub_check == "www" or sub_check.startswith("www.")

    analyzed_url = raw
    hostname = raw_hostname
    if strip_scheme_and_www:
        # Strip scheme first, then leading 'www.' (skip userinfo if present) so
        # no length, ratio, count, subdomain, or entropy feature leaks them.
        if "@" in without_scheme:
            authority_end = len(without_scheme)
            for delim in ("/", "?", "#"):
                idx = without_scheme.find(delim)
                if idx != -1 and idx < authority_end:
                    authority_end = idx
            at_idx = without_scheme[:authority_end].rfind("@")
            prefix = without_scheme[: at_idx + 1]
            after_at = without_scheme[at_idx + 1 :]
            if has_www:
                after_at, _ = _strip_leading_www_from_authority(after_at)
            analyzed_url = prefix + after_at
        else:
            analyzed_url = without_scheme
            if has_www:
                analyzed_url, _ = _strip_leading_www_from_authority(analyzed_url)
        if has_www:
            hostname = raw_hostname[4:]

    return ParsedURL(
        raw_url=raw,
        analyzed_url=analyzed_url,
        scheme=original_scheme,
        has_explicit_scheme=has_explicit_scheme,
        has_www=has_www,
        hostname=hostname,
        path=path,
        query=query,
        fragment=fragment,
        has_non_standard_port=has_non_standard_port,
        is_host_ip=is_host_ip,
        canonical_ip=canonical_ip,
    )


def _shannon_entropy(text: str) -> float:
    """Compute Shannon entropy H = -sum(p_i * log2(p_i)) in bits per character."""
    n = len(text)
    if n == 0:
        return 0.0
    counts = Counter(text)
    return float(-sum((c / n) * math.log2(c / n) for c in counts.values()))


def _char_continuation_rate(text: str) -> float:
    """Sum of longest contiguous ASCII alpha, digit, and special runs / len(text)."""
    n = len(text)
    if n == 0:
        return 0.0
    max_alpha = max_digit = max_special = 0
    cur_alpha = cur_digit = cur_special = 0
    for ch in text:
        if ("a" <= ch <= "z") or ("A" <= ch <= "Z"):
            cur_alpha += 1
            cur_digit = 0
            cur_special = 0
            if cur_alpha > max_alpha:
                max_alpha = cur_alpha
        elif "0" <= ch <= "9":
            cur_digit += 1
            cur_alpha = 0
            cur_special = 0
            if cur_digit > max_digit:
                max_digit = cur_digit
        else:
            cur_special += 1
            cur_alpha = 0
            cur_digit = 0
            if cur_special > max_special:
                max_special = cur_special
    return float((max_alpha + max_digit + max_special) / n)


def extract_url_features(url: str, include_scheme_and_www: bool = True) -> dict[str, float]:
    """Compute URL-only lexical and structural features for one URL string.

    When include_scheme_and_www is False, the leading scheme (e.g. 'https://')
    and leading 'www.' hostname prefix are stripped BEFORE computing all
    features, and the 3 prefix flags (is_https, is_http, has_www) are omitted.
    """
    parsed = parse_url_offline(url, strip_scheme_and_www=not include_scheme_and_www)
    text = parsed.analyzed_url
    host = parsed.hostname
    url_len = len(text)
    host_len = len(host)
    url_denom = max(url_len, 1)
    host_denom = max(host_len, 1)

    if parsed.is_host_ip:
        subdomain = ""
        suffix = ""
    else:
        subdomain, _domain, suffix, _top = _extract_domain_parts(host)

    subdomain_count = len([lbl for lbl in subdomain.split(".") if lbl]) if subdomain else 0
    path_depth = len([seg for seg in parsed.path.split("/") if seg])
    query_param_count = len(parse_qsl(parsed.query, keep_blank_values=True)) if parsed.query else 0

    digit_count = sum(1 for ch in text if "0" <= ch <= "9")
    letter_count = sum(1 for ch in text if ("a" <= ch <= "z") or ("A" <= ch <= "Z"))
    special_char_count = url_len - digit_count - letter_count
    host_digit_count = sum(1 for ch in host if "0" <= ch <= "9")

    kw_haystack = f"{host}{parsed.path}?{parsed.query}".lower()
    suspicious_keyword_count = sum(1 for kw in SUSPICIOUS_KEYWORDS if kw in kw_haystack)

    feats: dict[str, float] = {}
    if include_scheme_and_www:
        feats["is_https"] = 1.0 if parsed.scheme == "https" else 0.0
        feats["is_http"] = 1.0 if parsed.scheme == "http" else 0.0
        feats["has_www"] = 1.0 if parsed.has_www else 0.0

    feats.update(
        {
            "url_length": float(url_len),
            "host_length": float(host_len),
            "path_length": float(len(parsed.path)),
            "query_length": float(len(parsed.query)),
            "tld_length": float(len(suffix)),
            "subdomain_count": float(subdomain_count),
            "path_depth": float(path_depth),
            "query_param_count": float(query_param_count),
            "is_host_ip": 1.0 if parsed.is_host_ip else 0.0,
            "has_non_standard_port": 1.0 if parsed.has_non_standard_port else 0.0,
            "has_punycode": 1.0 if "xn--" in host else 0.0,
            "has_non_ascii": 1.0 if any(ord(ch) > 127 for ch in text) else 0.0,
            "digit_count": float(digit_count),
            "digit_ratio": float(digit_count / url_denom),
            "letter_count": float(letter_count),
            "letter_ratio": float(letter_count / url_denom),
            "special_char_count": float(special_char_count),
            "special_char_ratio": float(special_char_count / url_denom),
            "dot_count": float(text.count(".")),
            "hyphen_count": float(text.count("-")),
            "hyphen_count_host": float(host.count("-")),
            "underscore_count": float(text.count("_")),
            "slash_count": float(text.count("/")),
            "at_symbol_count": float(text.count("@")),
            "question_mark_count": float(text.count("?")),
            "equals_count": float(text.count("=")),
            "ampersand_count": float(text.count("&")),
            "percent_encoding_count": float(len(_PERCENT_ESCAPE_RE.findall(text))),
            "has_double_slash_in_path": 1.0 if "//" in parsed.path else 0.0,
            "has_fragment": 1.0 if parsed.fragment else 0.0,
            "host_digit_ratio": float(host_digit_count / host_denom),
            "url_shannon_entropy": _shannon_entropy(text),
            "host_shannon_entropy": _shannon_entropy(host),
            "char_continuation_rate": _char_continuation_rate(text),
            "suspicious_keyword_count": float(suspicious_keyword_count),
        }
    )
    return feats


def extract_url_features_batch(
    urls: Iterable[str],
    include_scheme_and_www: bool = True,
) -> pd.DataFrame:
    """Extract ordered URL-only feature matrix for an iterable of URL strings."""
    columns = get_feature_names(include_scheme_and_www=include_scheme_and_www)
    rows = [
        extract_url_features(url, include_scheme_and_www=include_scheme_and_www)
        for url in urls
    ]
    return pd.DataFrame(rows, columns=columns, dtype="float64")
