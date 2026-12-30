# Feature Engineering — URL-Only Extractor (`v1.0.0`)

## 1. Design Principles

- **Single shared implementation:** `src/sentinel_ai/data/features.py` is used identically for training, evaluation, and inference (zero training/serving skew).
- **Zero network access:** Uses Python stdlib (`urllib.parse.urlsplit`, `ipaddress`, `re`, `math`) plus `tldextract` with `suffix_list_urls=(), fallback_to_snapshot=True`.
- **Two ablation modes:**
  - `include_scheme_and_www=True` (**full**, `38` features): preserves `is_https`, `is_http`, `has_www` and analyzes the raw URL string.
  - `include_scheme_and_www=False` (**stripped**, `35` features): strips the leading scheme (`scheme://`) and leading subdomain `www.` prefix **before** computing every length, count, ratio, subdomain, and entropy feature — not merely dropping the 3 flags. (A legitimate domain named `www.com` is not stripped.)
- **Verified offline extraction quality (Phase 2 run):** `0` NaN or Inf values across all `235,795` rows; `15.3s` (full) and `16.2s` (stripped). Stripping removed an average of **`10.7979` characters** per training URL.

## 2. Feature List & Train-Split Univariate Signal

Computed on the **training split only** (`164,697` rows) in `stripped` mode (35 features) plus the 3 prefix flags (full mode only). `Separation AUC = max(ROC-AUC, 1 - ROC-AUC)`.

### Prefix / Shortcut Flags (`full` mode only — 3 features)

| # | Feature | Definition | Train sep. AUC | Direction |
|---:|---|---|---:|---|
| 1 | `is_https` | `1` if explicit scheme is `https`, else `0` | 0.7592 | Lower means phishing |
| 2 | `is_http` | `1` if explicit scheme is `http`, else `0` | 0.7592 | Higher means phishing |
| 3 | `has_www` | `1` if host has leading `www.` subdomain, else `0` | 0.7870 | Lower means phishing |

*(Note: `is_https` and `is_http` are exact negatives in PhiUSIIL because every row uses `http` or `https`.)*

### Core URL-Only Features (`stripped` and `full` modes — 35 features)

Top features by train-split separation AUC in **stripped** mode:

| Feature | Definition | Train sep. AUC | Legit mean | Phish mean |
|---|---|---:|---:|---:|
| `special_char_count` | Non-alphanumeric characters in analyzed URL | 0.8294 | 1.2432 | 4.1733 |
| `char_continuation_rate` | (longest alpha run + longest digit run + longest special run) / length | 0.8028 | 0.7383 | 0.5135 |
| `letter_ratio` | ASCII letters / URL length | 0.7992 | 0.9073 | 0.8009 |
| `url_shannon_entropy` | $-\sum p_i \log_2 p_i$ over characters of analyzed URL | 0.7899 | 3.3038 | 3.8335 |
| `path_length` | Length of URL path component | 0.7898 | 0.0000 | 8.1321 |
| `slash_count` | Number of `/` characters in analyzed URL | 0.7898 | 0.0000 | 0.9663 |
| `url_length` | Length of analyzed URL string | 0.7818 | 15.2224 | 37.0554 |
| `subdomain_count` | Count of dot-separated subdomain labels (IPs → `0`) | 0.7599 | 0.0298 | 0.7193 |
| `dot_count` | Number of `.` characters in analyzed URL | 0.7469 | 1.1608 | 1.9636 |
| `letter_count` | ASCII letter count in analyzed URL | 0.7302 | 13.9302 | 28.5932 |
| `digit_count` | ASCII digit count in analyzed URL | 0.7247 | 0.0491 | 4.2889 |
| `digit_ratio` | ASCII digits / URL length | 0.7210 | 0.0040 | 0.0826 |
| `host_length` | Length of hostname | 0.7000 | 15.2224 | 23.3272 |
| `special_char_ratio` | Non-alphanumeric chars / URL length | 0.6990 | 0.0887 | 0.1165 |
| `host_shannon_entropy` | Shannon entropy over characters of hostname | 0.6936 | 3.3038 | 3.5894 |
| `host_digit_ratio` | Digits in hostname / hostname length | 0.6670 | 0.0040 | 0.0731 |
| `hyphen_count` | Count of `-` in analyzed URL | 0.6507 | 0.0824 | 0.7209 |
| `hyphen_count_host` | Count of `-` in hostname | 0.6291 | 0.0824 | 0.5835 |
| `path_depth` | Number of non-empty `/` path segments | 0.6256 | 0.0000 | 0.5441 |
| `tld_length` | Length of offline public suffix (e.g., `co.uk` → `5`) | 0.5505 | 3.1991 | 2.9473 |
| `suspicious_keyword_count` | Distinct hits from transparent 12-word list in host+path+query | 0.5332 | 0.0035 | 0.0837 |
| `question_mark_count` | Count of `?` | 0.5310 | 0.0000 | 0.0688 |
| `query_length` | Length of query string | 0.5308 | 0.0000 | 5.2184 |
| `query_param_count` | Number of parsed query key-value pairs | 0.5307 | 0.0000 | 0.1434 |
| `equals_count` | Count of `=` | 0.5284 | 0.0000 | 0.1488 |
| `underscore_count` | Count of `_` | 0.5175 | 0.0000 | 0.0757 |
| `ampersand_count` | Count of `&` | 0.5147 | 0.0000 | 0.0857 |
| `at_symbol_count` | Count of `@` (credential-masking indicator) | 0.5071 | 0.0000 | 0.0145 |
| `percent_encoding_count` | Count of `%XX` hex escape sequences | 0.5046 | 0.0000 | 0.0527 |
| `has_fragment` | `1` if `#fragment` present | 0.5040 | 0.0000 | 0.0081 |
| `is_host_ip` | `1` if hostname is an IPv4 or IPv6 literal | 0.5028 | 0.0000 | 0.0056 |
| `has_double_slash_in_path` | `1` if `//` appears inside path | 0.5016 | 0.0000 | 0.0033 |
| `has_punycode` | `1` if `xn--` appears in hostname | 0.5008 | 0.0000 | 0.0015 |
| `has_non_standard_port` | `1` if explicit port present and not `80`/`443`, or invalid | 0.5001 | 0.0000 | 0.0002 |
| `has_non_ascii` | `1` if any char code `> 127` | 0.5000 | 0.0000 | 0.0000 |

`SUSPICIOUS_KEYWORDS`: `login`, `signin`, `verify`, `update`, `secure`, `account`, `bank`, `paypal`, `wallet`, `crypto`, `password`, `confirm`.

## 3. Cross-Check Against CSV Reference Columns (Train Split)

This check is strictly to understand parsing differences — CSV columns are **never** fed to models:

| Pair (ours vs CSV) | Pearson `r` | Exact match | Mean abs diff | Interpretation |
|---|---:|---:|---:|---|
| `url_length` vs `URLLength` | 0.9999 | 0.2044 | 0.7958 | Consistent ~0–1 char offset (trailing slash/length convention) |
| `is_https` vs `IsHTTPS` | 0.9943 | 0.9980 | 0.0020 | Near-identical |
| `digit_count` vs `NoOfDegitsInURL` | 1.0000 | 0.9952 | 0.0048 | Near-identical |
| `letter_count` vs `NoOfLettersInURL` | 0.9981 | 0.0000 | 7.7957 | ~8-letter offset (`https` + `www` excluded by UCI's count) |
| `subdomain_count` vs `NoOfSubDomain` | 0.8541 | 0.9107 | 0.0945 | Multi-part public suffix & `www.` handling differences |
| `tld_length` vs `TLDLength` | 0.1769 | 0.9106 | 0.3357 | Offline PSL captures multi-part TLDs (`co.uk`) vs naive split |
| `char_continuation_rate` vs `CharContinuationRate` | 0.6646 | 0.0005 | 0.3899 | Different formula definition than UCI's; ours is documented above |
| `is_host_ip` vs `IsDomainIP` | 0.9975 | 1.0000 | 0.0000 | Matches across virtually all rows |
| `question_mark_count` vs `NoOfQMarkInURL` | 0.9997 | 1.0000 | 0.0000 | Matches across virtually all rows |
| `equals_count` vs `NoOfEqualsInURL` | 0.9994 | 0.9991 | 0.0009 | Near-identical |
| `ampersand_count` vs `NoOfAmpersandInURL` | 0.2532 | 0.9860 | 0.0447 | Agree on 98.6% of rows; outliers drive low Pearson `r` |

## 4. Schema Guarantees for Phases 3–8

- `FEATURE_SCHEMA_VERSION = "1.0.0"`.
- Every trained model artifact will save: `feature_names` (exact order), `include_scheme_and_www`, and `feature_schema_version`.
- Inference will validate incoming feature keys/order against the saved schema before predicting.
- Notice `is_https` and `is_http` are collinear (`r = -1.0`) in `full` mode — Logistic Regression regularization handles this cleanly, and tree/NN models handle it naturally; exact comparison with `stripped` mode happens in Phase 3 & Phase 4.
