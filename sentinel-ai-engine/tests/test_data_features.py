"""Unit tests for deterministic offline URL-only feature extraction."""

from __future__ import annotations

import math

import numpy as np
import pytest

from sentinel_ai.data import (
    FEATURE_NAMES_FULL,
    FEATURE_NAMES_NO_SHORTCUT,
    extract_url_features,
    extract_url_features_batch,
    get_feature_names,
    parse_url_offline,
)


def test_feature_name_order_and_modes() -> None:
    full_names = get_feature_names(include_scheme_and_www=True)
    stripped_names = get_feature_names(include_scheme_and_www=False)
    assert full_names == list(FEATURE_NAMES_FULL)
    assert stripped_names == list(FEATURE_NAMES_NO_SHORTCUT)
    assert len(full_names) == len(stripped_names) + 3
    for flag in ("is_https", "is_http", "has_www"):
        assert flag in full_names
        assert flag not in stripped_names


def test_stripped_mode_removes_scheme_and_www_from_all_features() -> None:
    # All four synthetic URLs represent the exact same host+path without scheme/www.
    variants = [
        "https://www.example.com/login?id=42",
        "http://www.example.com/login?id=42",
        "https://example.com/login?id=42",
        "example.com/login?id=42",
    ]
    extracted = [
        extract_url_features(u, include_scheme_and_www=False) for u in variants
    ]
    ref = extracted[0]
    for other in extracted[1:]:
        assert other.keys() == ref.keys()
        for key in ref:
            assert math.isclose(other[key], ref[key], rel_tol=0.0, abs_tol=1e-12), (
                f"Feature '{key}' leaked scheme/www: {other[key]} != {ref[key]}"
            )


def test_full_mode_captures_scheme_and_www_flags() -> None:
    f_https_www = extract_url_features("https://www.example.com/a", include_scheme_and_www=True)
    assert f_https_www["is_https"] == 1.0
    assert f_https_www["is_http"] == 0.0
    assert f_https_www["has_www"] == 1.0
    assert f_https_www["subdomain_count"] == 1.0

    f_http = extract_url_features("http://sub.example.co.uk/a/b?x=1&y=2", include_scheme_and_www=True)
    assert f_http["is_https"] == 0.0
    assert f_http["is_http"] == 1.0
    assert f_http["has_www"] == 0.0
    assert f_http["tld_length"] == len("co.uk")
    assert f_http["subdomain_count"] == 1.0
    assert f_http["path_depth"] == 2.0
    assert f_http["query_param_count"] == 2.0


def test_www_as_registered_domain_is_not_stripped() -> None:
    parsed = parse_url_offline("https://www.com/path", strip_scheme_and_www=True)
    assert parsed.has_www is False
    assert parsed.hostname == "www.com"
    assert parsed.analyzed_url == "www.com/path"


def test_userinfo_and_www_stripping() -> None:
    f1 = extract_url_features("https://user@www.example.com/verify", include_scheme_and_www=False)
    f2 = extract_url_features("http://user@example.com/verify", include_scheme_and_www=False)
    assert f1 == f2


def test_ip_port_punycode_and_obfuscation_signals() -> None:
    ip_feats = extract_url_features("http://192.0.2.1:8080/login%20now//redirect#top")
    assert ip_feats["is_host_ip"] == 1.0
    assert ip_feats["subdomain_count"] == 0.0
    assert ip_feats["has_non_standard_port"] == 1.0
    assert ip_feats["percent_encoding_count"] == 1.0
    assert ip_feats["has_double_slash_in_path"] == 1.0
    assert ip_feats["has_fragment"] == 1.0
    assert ip_feats["suspicious_keyword_count"] >= 1.0

    ipv6_feats = extract_url_features("https://[2001:db8::1]:443/home")
    assert ipv6_feats["is_host_ip"] == 1.0
    assert ipv6_feats["has_non_standard_port"] == 0.0

    puny_feats = extract_url_features("https://xn--exmple-cua.test/account")
    assert puny_feats["has_punycode"] == 1.0


def test_malformed_url_does_not_crash_and_returns_finite_values() -> None:
    weird_urls = [
        "http://[::1/bad",
        "http://example.com:notaport/login",
        "example.com:8080/path",
        "https://user:pass@example.com/path?a=1",
    ]
    df = extract_url_features_batch(weird_urls, include_scheme_and_www=True)
    assert list(df.columns) == list(FEATURE_NAMES_FULL)
    assert df.shape == (len(weird_urls), len(FEATURE_NAMES_FULL))
    assert np.isfinite(df.to_numpy()).all()


def test_empty_or_non_string_url_raises() -> None:
    with pytest.raises(ValueError):
        extract_url_features("   ")
    with pytest.raises(ValueError):
        extract_url_features(None)  # type: ignore[arg-type]


def test_single_and_batch_outputs_match_exactly() -> None:
    urls = [
        "https://www.example.com/",
        "http://sub.example.org/secure/update?token=abc123",
    ]
    batch = extract_url_features_batch(urls, include_scheme_and_www=False)
    for i, url in enumerate(urls):
        single = extract_url_features(url, include_scheme_and_www=False)
        for col in FEATURE_NAMES_NO_SHORTCUT:
            assert batch.loc[i, col] == single[col]
