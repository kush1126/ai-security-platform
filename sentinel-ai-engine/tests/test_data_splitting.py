"""Unit tests for dataset validation and offline domain-aware splitting."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from sentinel_ai.data import (
    build_target_series,
    create_domain_aware_split,
    extract_registered_domain,
    extract_registered_domains_batch,
    load_raw_dataset,
    validate_dataset,
)


def test_registered_domain_offline_extraction() -> None:
    assert extract_registered_domain("https://www.example.com/a/b") == "example.com"
    assert extract_registered_domain("http://login.sub.example.co.uk/verify") == "example.co.uk"
    assert extract_registered_domain("example.org/path") == "example.org"
    assert extract_registered_domain("http://192.0.2.10:8080/login") == "192.0.2.10"
    assert extract_registered_domain("https://[2001:db8::1]/x") == "2001:db8::1"


def test_domain_aware_split_has_zero_overlap_and_is_reproducible() -> None:
    # 100 synthetic registered domains, 3 URLs each, balanced labels.
    urls: list[str] = []
    targets: list[int] = []
    for i in range(100):
        label = i % 2
        for sub in ("www", "app", "static"):
            urls.append(f"https://{sub}.domain{i}.example/page")
            targets.append(label)

    domains = extract_registered_domains_batch(urls)
    y = np.array(targets, dtype=np.int64)

    split_a, summary_a = create_domain_aware_split(y, domains, seed=42)
    split_b, summary_b = create_domain_aware_split(y, domains, seed=42)

    assert np.array_equal(split_a, split_b)
    assert summary_a == summary_b
    assert summary_a["domain_overlaps"] == {"train_val": 0, "train_test": 0, "val_test": 0}
    assert set(np.unique(split_a)) == {"train", "val", "test"}

    # Every synthetic domain stays inside a single split.
    df = pd.DataFrame({"domain": domains, "split": split_a})
    assert (df.groupby("domain")["split"].nunique() == 1).all()


def test_split_rejects_mismatched_fold_sum() -> None:
    with pytest.raises(ValueError):
        create_domain_aware_split(
            np.array([0, 1]),
            ["a.example", "b.example"],
            n_splits=10,
            train_folds=7,
            val_folds=2,
            test_folds=2,
        )


def test_load_raw_dataset_strips_utf8_bom_and_inverts_label(tmp_path) -> None:
    csv_file = tmp_path / "synthetic.csv"
    csv_file.write_text(
        "\ufeffFILENAME,URL,label\n"
        "f1.txt,https://a.example,1\n"
        "f2.txt,http://b.example,0\n",
        encoding="utf-8",
    )
    df = load_raw_dataset(csv_file, encoding="utf-8-sig")
    assert list(df.columns) == ["FILENAME", "URL", "label"]

    target = build_target_series(df, raw_label_column="label", invert_label=True)
    assert target.tolist() == [0, 1]

    report = validate_dataset(df, expected_columns=3, url_column="URL", raw_label_column="label")
    assert report["status"] == "passed"
    assert report["bom_columns_present"] == []
    assert report["target_counts"] == {"legitimate_0": 1, "phishing_1": 1}


def test_validation_detects_conflicting_duplicate_urls() -> None:
    df = pd.DataFrame(
        {
            "FILENAME": ["a", "b", "c"],
            "URL": ["https://dup.example", "https://dup.example", "https://ok.example"],
            "label": [1, 0, 1],
        }
    )
    report = validate_dataset(df, expected_columns=3)
    assert report["exact_duplicate_urls"] == 1
    assert report["conflicting_label_urls_exact"] == 1
