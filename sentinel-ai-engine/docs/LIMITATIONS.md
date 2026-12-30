# Honest Limitations & Future Hardening Roadmap

## 1. Verified Dataset & Model Limitations

1. **PhiUSIIL `https://` and `www.` collection shortcut:** On the training split, `100.00%` of `http://` URLs (`36,438 / 36,438`) and `99.96%` of non-`www` URLs (`40,367 / 40,385`) are phishing. Our default `stripped` mode removes these prefixes **before** extraction, dropping validation F1 honestly from `0.9969 → 0.8123` (MLP) / `0.8131` (XGBoost).
2. **Bare-homepage legitimate bias (severe):** `100%` of legitimate training rows (`94,397 / 94,397`) have `path_length = 0`, `query_length = 0`, `path_depth = 0`, and zero special path/query delimiters. Consequently, legitimate deep links (demonstrated in Phase 5 with synthetic `https://example.com/docs/getting-started`) are flagged `p ≈ 1.0000` by **all 4 models**.
3. **Elevated FPR on legitimate non-`www` subdomains:** On `stripped` `test`, both XGBoost and PyTorch MLP exhibit **`58.98%` FPR** (`348 / 590`) on legitimate URLs with non-`www` subdomains.
4. **High FNR on bare-domain phishing:** On `stripped` `test`, bare-homepage phishing URLs (`bare_no_path`, `n = 4,624`) suffer `57.40%` FNR (XGBoost) and `60.25%` FNR (MLP).
5. **Conservative multi-tenant grouping variance:** Grouping by `eTLD+1` keeps large shared-hosting platforms (`web.app`: `5,754`, `firebaseapp.com`: `5,594`, `ipfs.io`: `1,559`, `workers.dev`: `1,438`) intact inside a single split, preventing leakage but introducing modest fold-level variance (`val` PR-AUC `0.9039` vs. `test` `0.9398`).
6. **Static URL-only blind spots:** Lexical features cannot detect compromised legitimate websites, newly registered benign-looking domains, shorteners hiding malicious destinations, open redirects on trusted hosts, or client-side JS phishing kits.
7. **Gradient × input is first-order local:** For `PhishingMLP`, `gradient_x_standardized_input` is exact first-order sensitivity around the training mean, not an exact game-theoretic Shapley decomposition like XGBoost's native TreeSHAP.
8. **No concept-drift adaptation:** Trained on a single static snapshot (PhiUSIIL); phishing URL patterns evolve continuously.

## 2. Engineering & Verification Notes

- **Frontend visual check:** `npm run build` succeeded cleanly (`2.50s`, zero errors), but automated Chrome visual inspection was skipped because Chrome DevTools remote debugging was not enabled on this machine.
- **Recharts version notice:** `npm install` installed `recharts@2.15.4` (deprecation warning recommending v3 migration in the future).
- **Local-only artifacts:** Trained weights and data caches are git-ignored; cloning on a fresh machine requires running `run_phase2_eda.py` → `run_phase3_baselines.py` → `run_phase4_nn.py` to regenerate them locally.
- **Authentication / rate limiting:** Not implemented here — explicitly out of scope for Kush's standalone AI module (owned by Security/Backend once integrated).

## 3. Recommended Next Steps (Post-Project / Production Hardening)

1. Augment legitimate training data with real deep-path and subdomain URLs (e.g., curated Tranco/CommonCrawl paths) and re-evaluate `stripped` models to eliminate the bare-homepage bias.
2. Add temporal validation (train on older campaigns, test on newer feeds such as OpenPhish/PhishTank snapshots).
3. Add character-level CNN / Transformer encoder over URL strings (comparing against lexical MLP/XGBoost).
4. Evaluate probability calibration (temperature scaling / isotonic regression on `val`) before combining AI scores with Ashu's backend policy rules or Nihar's telemetry signals.
5. Add multi-tenant subdomain splitting sensitivity study for high-volume PaaS hosts (`web.app`, `firebaseapp.com`).
