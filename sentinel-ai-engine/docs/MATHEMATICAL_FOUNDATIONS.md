# Mathematical Foundations (All Symbols Defined)

Every formula used inside Sentinel AI Engine is listed below with all symbols explicitly defined. Positive class $y = 1$ denotes **phishing**; negative class $y = 0$ denotes **legitimate** (`target = 1 - raw_label`).

---

## 1. URL Feature Engineering Formulas

### 1.1 Shannon Entropy (`url_shannon_entropy`, `host_shannon_entropy`)
$$H(s) = -\sum_{c \in \Sigma(s)} p_c \log_2 p_c, \qquad p_c = \frac{\text{count}(c, s)}{|s|}$$
- $s$: analyzed character string (full URL, scheme/`www.`-stripped URL, or hostname).
- $|s|$: number of characters in $s$ (if $|s| = 0$, $H(s) = 0$).
- $\Sigma(s)$: set of distinct characters occurring in $s$.
- $p_c$: empirical probability of character $c$ in $s$.
- Units: bits per character (higher values indicate greater randomness / obfuscation).

### 1.2 Character Continuation Rate (`char_continuation_rate`)
$$\text{CCR}(s) = \frac{L_{\alpha}(s) + L_{d}(s) + L_{\text{sp}}(s)}{\max(|s|, 1)}$$
- $L_{\alpha}(s)$: length of the longest contiguous run of ASCII letters (`a–z`, `A–Z`).
- $L_{d}(s)$: length of the longest contiguous run of ASCII digits (`0–9`).
- $L_{\text{sp}}(s)$: length of the longest contiguous run of non-alphanumeric characters.
- $|s|$: length of analyzed URL string $s$. Range: $[0, 1]$.

### 1.3 Ratios
- $\text{digit\_ratio} = \frac{N_d}{\max(|s|, 1)}$, $\text{letter\_ratio} = \frac{N_\alpha}{\max(|s|, 1)}$, $\text{special\_char\_ratio} = \frac{|s| - N_d - N_\alpha}{\max(|s|, 1)}$, $\text{host\_digit\_ratio} = \frac{N_{d,\text{host}}}{\max(|h|, 1)}$
- $N_d, N_\alpha$: counts of ASCII digits and ASCII letters in $s$; $N_{d,\text{host}}$: digit count in hostname $h$; $|h|$: hostname length.

---

## 2. Feature Standardization (`StandardScaler`)

Fit strictly on the **training split** only:
$$x_{ij}^{\text{sc}} = \frac{x_{ij} - \mu_j}{\sigma_j}$$
- $x_{ij}$: raw value of feature $j$ for sample $i$.
- $\mu_j = \frac{1}{N_{\text{train}}} \sum_{i \in \text{train}} x_{ij}$: training-set mean of feature $j$.
- $\sigma_j = \sqrt{\frac{1}{N_{\text{train}}} \sum_{i \in \text{train}} (x_{ij} - \mu_j)^2}$: training-set standard deviation of feature $j$ (if $\sigma_j = 0$, scikit-learn maps scale to $1$).
- $x_{ij}^{\text{sc}}$: standardized feature value fed to Logistic Regression and `PhishingMLP`.

---

## 3. Baseline Models

### 3.1 Logistic Regression (with $L_2$ Regularization)
$$z_i = \mathbf{w}^\top \mathbf{x}_i^{\text{sc}} + b, \qquad \hat{p}_i = \sigma(z_i) = \frac{1}{1 + e^{-z_i}}$$
$$\mathcal{L}_{\text{LR}}(\mathbf{w}, b) = \sum_{i=1}^{N_{\text{train}}} \Big[-y_i \log \hat{p}_i - (1 - y_i)\log(1 - \hat{p}_i)\Big] + \frac{1}{2C}\|\mathbf{w}\|_2^2$$
- $\mathbf{x}_i^{\text{sc}} \in \mathbb{R}^d$: standardized feature vector for sample $i$ ($d \in \{38, 35, 9\}$).
- $\mathbf{w} \in \mathbb{R}^d$: learned weight vector; $b \in \mathbb{R}$: intercept (bias).
- $z_i \in \mathbb{R}$: log-odds (logit); $\sigma(\cdot)$: logistic sigmoid; $\hat{p}_i \in (0, 1)$: predicted phishing probability.
- $C = 1.0$: inverse $L_2$ regularization strength (larger $C$ = weaker penalty).
- $\|\mathbf{w}\|_2^2 = \sum_{j=1}^{d} w_j^2$: squared Euclidean norm of weights.

### 3.2 Random Forest (Gini Impurity)
At each tree node $m$ with class proportions $p_{m,0}$ (legitimate) and $p_{m,1}$ (phishing):
$$G(m) = 1 - \sum_{k \in \{0, 1\}} p_{m,k}^2 = 2 p_{m,0} p_{m,1}$$
Split impurity decrease when splitting node $m$ into left ($L$) and right ($R$) children:
$$\Delta G = G(m) - \frac{N_L}{N_m} G(L) - \frac{N_R}{N_m} G(R)$$
- $N_m, N_L, N_R$: sample counts at node $m$ and its children ($N_m = N_L + N_R$).
- Forest probability prediction: $\hat{p}_i = \frac{1}{T} \sum_{t=1}^{T} \hat{p}_{i}^{(t)}$, where $T = 300$ is the number of trees and $\hat{p}_{i}^{(t)}$ is the positive-class leaf fraction of tree $t$.

### 3.3 XGBoost (Gradient-Boosted Decision Trees)
Additive log-odds model after $T = 400$ trees with learning rate $\eta = 0.08$:
$$z_i^{(T)} = z_0 + \sum_{t=1}^{T} \eta \, f_t(\mathbf{x}_i), \qquad \hat{p}_i = \sigma\big(z_i^{(T)}\big)$$
Second-order regularized objective for tree $f_t$ with $K$ leaves and leaf weights $w_q$:
$$\mathcal{L}^{(t)} \approx \sum_{i=1}^{N} \left[ g_i f_t(\mathbf{x}_i) + \frac{1}{2} h_i f_t(\mathbf{x}_i)^2 \right] + \gamma K + \frac{\lambda}{2}\sum_{q=1}^{K} w_q^2$$
- $g_i = \frac{\partial \ell(z_i^{(t-1)}, y_i)}{\partial z_i^{(t-1)}} = \hat{p}_i^{(t-1)} - y_i$: first derivative (gradient) of logistic loss.
- $h_i = \frac{\partial^2 \ell(z_i^{(t-1)}, y_i)}{\partial (z_i^{(t-1)})^2} = \hat{p}_i^{(t-1)}(1 - \hat{p}_i^{(t-1)})$: second derivative (Hessian).
- $\lambda = 1.0$: $L_2$ leaf-weight penalty (`reg_lambda`); $\gamma = 0$: minimum split loss (`gamma`).
- Optimal leaf weight: $w_q^* = -\frac{G_q}{H_q + \lambda}$, where $G_q = \sum_{i \in I_q} g_i$ and $H_q = \sum_{i \in I_q} h_i$.
- Split gain: $\text{Gain} = \frac{1}{2}\left[\frac{G_L^2}{H_L+\lambda} + \frac{G_R^2}{H_R+\lambda} - \frac{(G_L+G_R)^2}{H_L+H_R+\lambda}\right] - \gamma$.

---

## 4. PyTorch Neural Network (`PhishingMLP`)

### 4.1 Forward Pass (Raw Logit Output)
$$\mathbf{h}^{(1)} = \operatorname{ReLU}\big(\mathbf{W}^{(1)} \mathbf{x}^{\text{sc}} + \mathbf{b}^{(1)}\big) \in \mathbb{R}^{128}$$
$$\mathbf{h}^{(2)} = \operatorname{ReLU}\big(\mathbf{W}^{(2)} \mathbf{h}^{(1)} + \mathbf{b}^{(2)}\big) \in \mathbb{R}^{64}$$
$$\mathbf{h}^{(3)} = \operatorname{ReLU}\big(\mathbf{W}^{(3)} \mathbf{h}^{(2)} + \mathbf{b}^{(3)}\big) \in \mathbb{R}^{32}$$
$$z = \mathbf{W}^{(4)} \mathbf{h}^{(3)} + b^{(4)} \in \mathbb{R}$$
- $\operatorname{ReLU}(u) = \max(0, u)$ applied elementwise.
- $\mathbf{W}^{(l)} \in \mathbb{R}^{d_l \times d_{l-1}}, \mathbf{b}^{(l)} \in \mathbb{R}^{d_l}$: learnable weight matrix and bias vector for layer $l$.
- Total parameters: $P = \sum_{l=1}^{4} (d_{l-1} d_l + d_l) \in \{15{,}361,\ 14{,}977,\ 11{,}649\}$ for $d_0 \in \{38, 35, 9\}$.
- Inference probability: $\hat{p} = \sigma(z) = \frac{1}{1 + e^{-z}}$ applied **only** outside `forward()`.

### 4.2 Numerically Stable Loss (`BCEWithLogitsLoss`)
$$\ell(z, y) = \max(z, 0) - z y + \log\big(1 + e^{-|z|}\big)$$
Algebraically identical to $-\big[y\log\sigma(z) + (1-y)\log(1-\sigma(z))\big]$, but avoids $e^{|z|}$ overflow and $\log(0)$ NaNs.

### 4.3 Optimizer (`AdamW`)
At step $t$ with gradient $\mathbf{g}_t = \nabla_{\boldsymbol{\theta}} \mathcal{L}_t$, learning rate $\alpha = 10^{-3}$, decay rates $\beta_1 = 0.9, \beta_2 = 0.999$, stability term $\epsilon = 10^{-8}$, and decoupled weight decay $\lambda_w = 10^{-4}$:
$$\mathbf{m}_t = \beta_1 \mathbf{m}_{t-1} + (1 - \beta_1)\mathbf{g}_t, \qquad \mathbf{v}_t = \beta_2 \mathbf{v}_{t-1} + (1 - \beta_2)\mathbf{g}_t^2$$
$$\hat{\mathbf{m}}_t = \frac{\mathbf{m}_t}{1 - \beta_1^t}, \qquad \hat{\mathbf{v}}_t = \frac{\mathbf{v}_t}{1 - \beta_2^t}$$
$$\boldsymbol{\theta}_t = \boldsymbol{\theta}_{t-1}(1 - \alpha \lambda_w) - \alpha \frac{\hat{\mathbf{m}}_t}{\sqrt{\hat{\mathbf{v}}_t} + \epsilon}$$

---

## 5. Local Explainability Formulas

- **Logistic Regression (`coef_x_standardized_input`):** $\phi_j = w_j x_j^{\text{sc}}$, satisfying $b + \sum_{j=1}^{d} \phi_j = z$.
- **PyTorch MLP (`gradient_x_standardized_input`):** $\phi_j = \frac{\partial z}{\partial x_j^{\text{sc}}} \cdot x_j^{\text{sc}}$ (first-order Taylor contribution around the standardized training mean $\mathbf{0}$).
- **XGBoost (`xgboost_treeshap`):** Exact TreeSHAP values $\phi_j$ satisfying $\phi_0 + \sum_{j=1}^{d} \phi_j = z^{(T)}$, where $\phi_0$ is the base expected margin.
- **Validation Permutation Importance:** $\text{PI}_j = \text{AP}(X_{\text{val}}) - \frac{1}{R}\sum_{r=1}^{R}\text{AP}\big(X_{\text{val}}^{(\pi_r(j))}\big)$, where $R = 3$ random permutations shuffle column $j$ only and $\text{AP}$ is validation PR-AUC.

---

## 6. Evaluation Metrics

Given threshold $\tau \in [0, 1]$ and binary predictions $\hat{y}_i = \mathbb{I}[\hat{p}_i \ge \tau]$:
- $\text{TP}$: true phishing ($y=1, \hat{y}=1$); $\text{TN}$: true legitimate ($y=0, \hat{y}=0$)
- $\text{FP}$: false alarm ($y=0, \hat{y}=1$); $\text{FN}$: missed phishing ($y=1, \hat{y}=0$)

| Metric | Formula |
|---|---|
| Accuracy | $\dfrac{\text{TP} + \text{TN}}{\text{TP} + \text{TN} + \text{FP} + \text{FN}}$ |
| Precision | $\dfrac{\text{TP}}{\text{TP} + \text{FP}}$ |
| Recall (TPR / Sensitivity) | $\dfrac{\text{TP}}{\text{TP} + \text{FN}}$ |
| $F_1$ Score | $\dfrac{2 \cdot \text{Precision} \cdot \text{Recall}}{\text{Precision} + \text{Recall}}$ |
| Specificity (TNR) | $\dfrac{\text{TN}}{\text{TN} + \text{FP}}$ |
| False Positive Rate (FPR) | $\dfrac{\text{FP}}{\text{FP} + \text{TN}} = 1 - \text{Specificity}$ |
| False Negative Rate (FNR) | $\dfrac{\text{FN}}{\text{FN} + \text{TP}} = 1 - \text{Recall}$ |
| ROC-AUC | $\int_0^1 \text{TPR}(\text{FPR})\, d(\text{FPR})$ (ranking probability a random phishing URL scores above a random legitimate URL) |
| PR-AUC (Average Precision) | $\sum_n (\text{Recall}_n - \text{Recall}_{n-1}) \cdot \text{Precision}_n$ across descending score thresholds $n$ |
