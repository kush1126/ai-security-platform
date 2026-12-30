"""Dataset validation, offline URL feature extraction, and domain-aware splitting."""

from sentinel_ai.data.features import (
    FEATURE_NAMES_FULL,
    FEATURE_NAMES_NO_SHORTCUT,
    FEATURE_SCHEMA_VERSION,
    SUSPICIOUS_KEYWORDS,
    extract_url_features,
    extract_url_features_batch,
    get_feature_names,
    parse_url_offline,
)
from sentinel_ai.data.splitting import (
    create_domain_aware_split,
    extract_registered_domain,
    extract_registered_domains_batch,
    hash_domain_group,
    summarize_domain_groups,
)
from sentinel_ai.data.validation import (
    build_target_series,
    load_raw_dataset,
    validate_dataset,
)

__all__ = [
    "FEATURE_NAMES_FULL",
    "FEATURE_NAMES_NO_SHORTCUT",
    "FEATURE_SCHEMA_VERSION",
    "SUSPICIOUS_KEYWORDS",
    "build_target_series",
    "create_domain_aware_split",
    "extract_registered_domain",
    "extract_registered_domains_batch",
    "extract_url_features",
    "extract_url_features_batch",
    "get_feature_names",
    "hash_domain_group",
    "load_raw_dataset",
    "parse_url_offline",
    "summarize_domain_groups",
    "validate_dataset",
]
