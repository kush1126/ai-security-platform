# Dataset Documentation — PhiUSIIL Phishing URL Dataset

## 1. Source & Integrity

- **Dataset:** PhiUSIIL Phishing URL Dataset (UCI id 967, CC BY 4.0) by Arvind Prasad and Shalini Chandra.
- **Local path (read-only, never committed):** `C:\Users\maury\sentinel-data\PhiUSIIL_Phishing_URL_Dataset.csv` (`56,854,345` bytes).
- **Encoding quirk:** The first column header starts with a UTF-8 BOM (`\ufeffFILENAME`), so all loading uses `encoding="utf-8-sig"`.
- **Target rule:** `target = 1 - label` (phishing = `1`, legitimate = `0`).

| Check | Measured value |
|---|---:|
| Total rows | 235,795 |
| Total columns | 56 |
| Missing cells | 0 |
| Infinite numeric values | 0 |
| Empty or non-string URLs | 0 |
| Exact duplicate rows | 0 |
| Exact duplicate URLs | 425 (235,370 unique) |
| Case-insensitive duplicate URLs | 425 (235,370 unique) |
| Conflicting-label URLs (exact or lower) | 0 |
| Raw `label = 1` / `target = 0` (legitimate) | 134,850 (57.19%) |
| Raw `label = 0` / `target = 1` (phishing) | 100,945 (42.81%) |

*(Note: original UCI column typos `NoOfDegitsInURL`, `DegitRatioInURL`, and `SpacialCharRatioInURL` are preserved in `configs/default.yaml` for accurate exclusion/reference.)*

## 2. Column Disposition (56 Columns)

| Group | Count | Handling |
|---|---:|---|
| Metadata (`FILENAME`) | 1 | Excluded |
| Raw strings (`URL`, `Domain`, `TLD`) | 3 | Never fed raw to models; `URL` is input only to our offline feature extractor and registered-domain grouper |
| Leakage candidates (`URLSimilarityIndex`, `TLDLegitimateProb`, `URLCharProb`) | 3 | **Excluded** (audited below) |
| Precomputed CSV URL-lexical columns | 19 | Reference cross-check only; not fed directly to models |
| Webpage/fetch-derived columns | 29 | Excluded (require fetching or executing a webpage) |
| Target (`label`) | 1 | Mapped to `target = 1 - label` |

## 3. Domain-Aware Offline Split (`data/splits/domain_split_v1.csv`)

Registered domains (`eTLD+1`) were extracted **100% offline** using `tldextract` with `suffix_list_urls=(), fallback_to_snapshot=True` (IPv4/IPv6 literals grouped by canonical IP).

- **Method:** `StratifiedGroupKFold(n_splits=20, shuffle=True, random_state=42)` with `14 / 3 / 3` folds for `train / val / test`.
- **Unique registered domains:** `175,509` (`169,496` single-URL, `6,013` multi-URL, `120` mixed-label).
- **Exact domain overlaps:** `train ∩ val = 0`, `train ∩ test = 0`, `val ∩ test = 0`.
- **Exact duplicate URLs:** All `425` exact duplicate URLs share the same registered domain and therefore remain inside the same split.

| Split | Rows | Share | Unique domains | Legitimate (0) | Phishing (1) | Phishing rate |
|---|---:|---:|---:|---:|---:|---:|
| `train` | 164,697 | 69.85% | 123,299 | 94,397 | 70,300 | 42.68% |
| `val` | 35,163 | 14.91% | 27,375 | 20,229 | 14,934 | 42.47% |
| `test` | 35,935 | 15.24% | 24,835 | 20,224 | 15,711 | 43.72% |

### Multi-Tenant / Shared-Hosting Inspection

Because registered-domain grouping keeps all subdomains of a platform together, we checked aggregate row counts against a public allowlist of shared-hosting/shortener platforms (no raw dataset URLs printed):

- **Total rows matching allowlist:** `21,549` (`9.14%` of dataset).
- **Domains with `>= 100` rows:** `66` domains (`40,028` rows); top 10 domain sizes range from `900` to `5,754` (`10.69%` of rows).
- **Largest matched platforms:** `web.app` (`5,754`, all phishing), `firebaseapp.com` (`5,594`, all phishing), `ipfs.io` (`1,559`, all phishing), `workers.dev` (`1,438`, all phishing), `google.com` (`782`, all phishing), `godaddysites.com` (`781`, all phishing), `duckdns.org` (`643`: `642` phishing, `1` legitimate), `weebly.com` (`555`), `glitch.me` (`515`), `wixsite.com` (`455`), `github.io` (`407`).
- **Implication:** Keeping full `eTLD+1` groups is **conservative** — zero platform leakage across splits, while still holding realized split sizes within `±0.24%` of `70/15/15`.

## 4. Leakage Audit (Train Split Only — `164,697` Rows)

All feature, leakage, and shortcut statistics were measured on the **training split only** so the test split remained untouched.

| Column | Raw ROC-AUC | Separation AUC | Direction | Verdict |
|---|---:|---:|---|---|
| `URLSimilarityIndex` | 0.004054 | **0.995946** | Lower means phishing | **Exclude (confirmed leakage)** |
| `URLCharProb` | 0.240829 | 0.759171 | Lower means phishing | **Exclude** (reference-corpus origin) |
| `TLDLegitimateProb` | 0.417248 | 0.582752 | Lower means phishing | **Exclude** (reference-corpus origin) |

Key finding for `URLSimilarityIndex` on `train`:
- `URLSimilarityIndex == 100.0`: `94,397` legitimate, `570` phishing.
- `URLSimilarityIndex < 100.0`: **`0` legitimate**, `69,730` phishing.
- Every single legitimate URL in the training split has `URLSimilarityIndex == 100.0` (standard deviation `0.0`). Keeping it would produce artificially near-perfect metrics that do not reflect real-world phishing detection.

## 5. Collection-Shortcut & Structural Bias Audit (Train Split Only)

### Scheme (`http://` vs `https://`) and Leading `www.`

| Slice | Rows | Legitimate (0) | Phishing (1) | Phishing rate |
|---|---:|---:|---:|---:|
| `scheme = http` | 36,438 | **0** | 36,438 | **100.00%** |
| `scheme = https` | 128,259 | 94,397 | 33,862 | 26.40% |
| `has_www = False` | 40,385 | **18** | 40,367 | **99.96%** |
| `has_www = True` | 124,312 | 94,379 | 29,933 | 24.08% |
| `http` + no `www.` | 8,175 | **0** | 8,175 | **100.00%** |
| `http` + `www.` | 28,263 | **0** | 28,263 | **100.00%** |
| `https` + no `www.` | 32,210 | **18** | 32,192 | **99.94%** |
| `https` + `www.` | 96,049 | 94,379 | 1,670 | 1.74% |

Both `https://` and `www.` are **severe collection shortcuts** in PhiUSIIL: `99.98%` of legitimate training URLs (`94,379 / 94,397`) begin with `https://www.`, and `0` legitimate rows use `http://`.

### Critical Additional Discovery: Bare-Homepage Bias

Even **without** `https://` and `www.`, every single legitimate training URL (`94,397 / 94,397`) is a **bare homepage** with `std = 0.0` across these features:

- `path_length = 0`, `path_depth = 0`, `query_length = 0`, `query_param_count = 0`
- `slash_count = 2` (full mode) / `0` (scheme-stripped mode)
- `underscore_count = 0`, `at_symbol_count = 0`, `question_mark_count = 0`, `equals_count = 0`, `ampersand_count = 0`, `percent_encoding_count = 0`
- `has_double_slash_in_path = 0`, `has_fragment = 0`, `is_host_ip = 0`, `has_non_standard_port = 0`, `has_punycode = 0`, `has_non_ascii = 0`

**Impact on real-world use:** A model trained solely on PhiUSIIL can achieve very high in-distribution scores by flagging URLs with paths, queries, or missing `https://www.` as phishing. This would cause false positives on legitimate deep links (e.g., documentation pages or logged-in app routes). Phase 3 and Phase 4 will explicitly compare **full** vs **scheme-and-`www.`-stripped** models, and this dataset limitation must remain documented in the final model card and limitations doc.

## 6. Generated EDA Artifacts (Git-Ignored)

Running `python scripts/run_phase2_eda.py` regenerates:
- `data/splits/domain_split_v1.csv` (row index, split, target, SHA-256 prefix of domain group — zero raw URLs)
- `data/splits/split_summary.json`
- `artifacts/eda/phase2_report.json`
- `artifacts/eda/01_class_balance.png` through `06_domain_split_balance.png`
