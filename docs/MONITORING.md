# Monitoring methods

Detection settings are stored on each model, and each run keeps a copy of the settings it used.
Defaults are in brackets.

## Data drift

Each production feature is compared with the reference dataset.

| Feature | Significance test | Effect size and limit | Why |
| --- | --- | --- | --- |
| Numeric, more than 10 distinct values | Kolmogorov-Smirnov | PSI on 10 reference quantiles [0.2] | Compares whole distributions without assuming a shape |
| Numeric, up to 10 distinct values | Chi-square | PSI on the values [0.2] | KS assumes continuous data and is conservative with many ties |
| Categorical | Chi-square, rare categories pooled | Jensen-Shannon distance, base 2 [0.15] | Bounded, and stable when a category disappears. PSI is not |
| Two categories | Fisher's exact | As above | Exact for small counts |
| Missing values | Fisher's exact | Change in missing share [0.05] | Finds broken inputs even when the remaining values look normal |

P-values are adjusted across features with the Benjamini-Hochberg method [alpha 0.05]. At least 50
non-missing values are required on each side.

| Verdict | Significant | Large enough | Counts as drift |
| --- | --- | --- | --- |
| Drift | Yes | Yes | Yes |
| Missing values changed | Yes, for missingness | Yes, for missingness | Yes |
| Real but small | Yes | No | No |
| Large but uncertain | No | Yes | No |
| Stable | No | No | No |

Dataset drift is the share of evaluated features that drifted.

**Prediction drift** applies the same comparison to the model's output and confidence. Reference
predictions come from the stored model file, or from a `prediction` column in the reference data.
Without either, it is reported as unavailable.

## Performance

Metrics use only predictions with ground truth, and at least 50 of them. Below that, the result says
why there is no score.

- **Classification:** accuracy, precision, recall, F1, confusion matrix and per-class results. ROC
  AUC and the precision-recall curve also need confidences or class probabilities. With a positive
  class, precision, recall and F1 describe that class. Otherwise they are macro averages.
- **Regression:** MAE, MSE, RMSE, R² and residuals (actual minus predicted).

The baseline is the same metric on the reference dataset. Degradation is the relative worsening of
the primary metric. It raises an alert only when it passes the rule's threshold **and** the
baseline lies outside the 95% bootstrap interval, from 300 resamples with a fixed seed.

For a two-class model, `confidence` must be the probability of the *predicted* class. The
positive-class score is derived from it.

## Anomalies

| Rule | Flags a prediction when |
| --- | --- |
| Out of range | A value is outside both the reference range and the Tukey fences [3 × IQR] |
| Unknown category | A category is not in the reference data |
| Unexpected missing value | A feature is missing but never is in the reference data |
| Unusual prediction | The output is outside the reference range, or is an unknown class |
| Low confidence | Confidence is below a limit you set [off] |
| Isolation Forest | The row scores beyond the 99.5th percentile of reference rows |

Isolation Forest flags name the features responsible. Each feature is reset to its typical value in
turn, and the ones that lower the score most are listed. A run stores the 500 anomalies with the
most reasons and counts all of them.

## Explanations

SHAP values come from the stored model file, with `TreeExplainer` or `LinearExplainer`. One-hot
columns are added back into their original feature, which is exact because SHAP values are additive.
If the values do not add up to the model's real output, the explanation is refused.

Explanations describe how the model uses its inputs. They do not show what causes the outcome.

## Alert rules

| Rule | Threshold means | Default | Severity |
| --- | --- | --- | --- |
| Performance degradation | Relative worsening of the primary metric | 0.10 | Critical |
| Data drift | Share of features that drifted | 0.30 | Warning |
| Prediction drift | Effect size of the output change | 0.20 | Warning |
| Anomaly frequency | Share of anomalous predictions | 0.05 | Warning |
| Missing production data | Hours without a prediction | 48 | Critical |
| Ingestion failures | Rejected requests or events in 24 hours | 5 | Warning |

The first four are checked by each run. The worker checks the last two every minute. A version has
at most one live alert per rule, and repeats increase its count. Missing-data alerts resolve
themselves when predictions return. All others are resolved by a person.

A run's status is the highest severity among its violated rules. Turning a rule off removes it from
the status, while the measurement is still stored.
