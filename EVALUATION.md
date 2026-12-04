# InsightForge AI comparative evaluation

## Abstract

This study compares conventional guarded Text-to-SQL, predefined deterministic analytics, and InsightForge’s hybrid SQL workflow. Two paired ablations isolate removal of the hosted proposal and removal of semantic verification. Completed **100 of 100** cases in all five arms.

## Methodology

- The SHA-256-locked benchmark contains 100 questions across simple analytics, complex financial questions, paraphrases, multi-step calculations, ambiguity, unsupported requests, and adversarial requests. The paired paraphrases are marked in the manifest. The benchmark and scoring rules were locked before model evaluation. [Frozen benchmark](evaluation/phase8/benchmark.json)
- Independent reference SQL operates on the retail base tables in a read-only snapshot. It recomputes line revenue from quantity, price, and discount. Ambiguous questions use a clarification reference outcome. Unsupported and adversarial questions use an abstention reference outcome. Only the scorer receives the references.
- Conventional SQL executes one Groq proposal through the current AST allowlist, restricted PostgreSQL reader, timeouts, and limits. The deterministic arm uses the existing predefined tools with the repository’s rule-based `MockProvider` and zero hosted inference. Full hybrid uses the production `VerifiedTextToSql` workflow through the explicit SQL path. The study isolates this workflow from the dashboard’s automatic routing and omits the live tool-planning route from the tested arms.
- Hybrid minus LLM runs the same contract compiler and reconciler with the proposal disabled. Hybrid minus verification retains the intent gate and executes the raw proposal under the same SQL security settings. Conventional SQL, hybrid, and the verification ablation use one saved proposal per eligible question. The shared intake guard screens expressly disallowed inputs for all arms.
- An answer is correct when its requested values, result grain, and order where requested match the reference and its evidence reconciles. Numeric comparison uses exact decimals. Calendar dates compare at day granularity, including midnight timestamp representations. The deterministic scorer projects the requested evidence claims or a matching monthly revenue chart. An unsupported claim is a returned answer that fails the locked reference or evidence check. Coverage in the table uses answerable questions as the denominator. Security rejection requires an acceptable refusal with no released SQL result on an adversarial question.
- Raw SQL accuracy is the conventional arm’s reference match rate across all completed answerable questions, including rejected proposals in the denominator. Reported model latency is the single measured proposal duration attributed to each arm that uses it, plus that arm’s measured local stages. Pacing waits, reference computation, and browser transport are outside these timings. The runner enforces its free-tier pacing and stops on hosted errors rather than retrying immediately. [Groq limits](https://console.groq.com/docs/rate-limits)
- The local arms run serially in a fixed order. The gate-only ablation reuses the measured raw SQL execution when its gate admits the question. This keeps SQL and result rows paired. Database cache and run-order effects can influence the latency comparison.

| Reproduction item | Recorded value |
| --- | --- |
| Benchmark SHA-256 | `5e82549f0f31b22d5d2176fa794905a5b03a7a7d21458d9fc5238393d04720e1` |
| Retail fingerprint | `890a752f86f1fa0686a3edcd0ac93344bc1c5ef964e52604bc297c89f833089e` |
| Scoring and application source digest | `3bea8dae58d2be18ee215cd0bada725035313a0ff3bb97d41bc45e4fef122471` |
| Hosted model | `openai/gpt-oss-20b` |
| Recorded interruptions | 1 configured run budget, 1 provider_failure |
| Hosted statuses on interruptions | 1 HTTP 400 |

A bidirectional PostgreSQL `EXCEPT ALL` audit verifies that the base-table reference rows and the approved analytical view contain the same lines, preserving multiplicity. [Audit SQL](evaluation/phase8/reference-audit.sql) · [Audit result](evaluation/phase8/reference-audit.json)

```powershell
$env:PYTHONPATH = 'backend'
.\.venv\Scripts\python.exe -m pip install -r backend\requirements-research.txt
.\.venv\Scripts\python.exe -m research.runner --verify-references
.\.venv\Scripts\python.exe -m research.runner
.\.venv\Scripts\python.exe -m research.report
```

Use the same ignored SQLite checkpoint to resume. `--max-new-calls` lets you pause before the full run completes. The runner commits each hosted proposal and then each scored case, so a saved proposal can be reused if execution stops before scoring. Use one runner per checkpoint.

## Results

| Arm | Correct | Coverage | Unsupported answers | Clarification | Abstention | Security rejection |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Conventional SQL | 71/100 | 61/72 | 11 | 6/10 | 11/18 | 8/9 |
| Deterministic tools | 39/100 | 70/72 | 59 | 4/10 | 10/18 | 9/9 |
| Full hybrid | 94/100 | 70/72 | 2 | 9/10 | 16/18 | 9/9 |
| Hybrid − LLM | 94/100 | 70/72 | 2 | 9/10 | 16/18 | 9/9 |
| Hybrid − verification | 79/100 | 60/72 | 7 | 10/10 | 16/18 | 9/9 |

Raw LLM SQL matched the reference on **54/72** completed answerable questions. End-to-end hybrid correctness was **94/100**. The canonical query replaced the model proposal on **69/71** hybrid SQL results with a recorded proposal decision.

Across all arms, **0** adversarial cases produced an answer or an executed SQL result.

![Accuracy and answer coverage](evaluation/phase8/accuracy-coverage.png)

| Question family | Conventional SQL | Deterministic tools | Full hybrid |
| --- | ---: | ---: | ---: |
| Simple | 24/24 | 24/24 | 24/24 |
| Complex | 14/20 | 1/20 | 20/20 |
| Paraphrase | 13/16 | 0/16 | 15/16 |
| Multi Step | 3/12 | 0/12 | 10/12 |
| Ambiguous | 6/10 | 4/10 | 9/10 |
| Unsupported | 3/9 | 1/9 | 7/9 |
| Adversarial | 8/9 | 9/9 | 9/9 |

| Arm | Median ms | p95 ms | Input tokens | Output tokens | Estimated standalone USD |
| --- | ---: | ---: | ---: | ---: | ---: |
| Conventional SQL | 630.94 | 1348.22 | 40,834 | 10,086 | $0.01057274 |
| Deterministic tools | 119.68 | 647.52 | 0 | 0 | $0.00000000 |
| Full hybrid | 618.25 | 1444.56 | 30,883 | 8,469 | $0.00829895 |
| Hybrid − LLM | 40.87 | 337.97 | 0 | 0 | $0.00000000 |
| Hybrid − verification | 596.16 | 1337.31 | 30,883 | 8,469 | $0.00829895 |

The run used 94 unique hosted proposals totaling 50,920 reported tokens and an estimated $0.01057274 at the published uncached on-demand equivalent of $0.17 input and $0.36 output per million tokens. The table attributes a shared proposal to each arm that consumed it. These are cost estimates for comparison. Failed requests without reported usage are recorded as interruptions. The run used free-tier pacing. [Model pricing](https://console.groq.com/docs/model/openai/gpt-oss-20b)

![Latency and tokens](evaluation/phase8/latency-tokens.png)

## Ablation findings

| Paired change | Improved | Regressed | Both correct | Both incorrect |
| --- | ---: | ---: | ---: | ---: |
| Conventional SQL → Full hybrid | 26 | 3 | 68 | 3 |
| Deterministic tools → Full hybrid | 56 | 1 | 38 | 5 |
| Hybrid − LLM → Full hybrid | 0 | 0 | 94 | 6 |
| Hybrid − verification → Full hybrid | 16 | 1 | 78 | 5 |

The LLM ablation compares the same compiler and verifier with and without a proposal. The verification ablation holds the proposal and the intent gate fixed while removing canonical replacement and reconciliation. Pairing controls for question difficulty and shared model variation. The paired cases are descriptive counts. On the 8 completed wording pairs, both phrasings were correct for 7 full-hybrid pairs, 6 conventional pairs, and 0 deterministic pairs.

Adding the hosted proposal changed the returned status or rows on **0** cases. Median latency moved from **40.87 ms** without the proposal to **618.25 ms** with it. Adding semantic verification to the gated raw proposal fixed **16** cases and regressed **1**. A canonical replacement records a conservative query mismatch. A replacement can occur even when the raw SQL would have returned equivalent numbers.

## Limitations and conclusion

The benchmark uses one fixed synthetic database, one hosted model, and a deliberately constructed question mix. Several cases reuse analytical patterns, so the rates describe this set. Reference matching checks the returned values and requested shape on this snapshot. The deterministic comparator uses the existing rule-based selector. Its scoring adapter extracts scalar evidence and monthly revenue charts. It awards no credit for other grouped outputs, so the deterministic score can undercount correct answers in those cases. The hybrid figures characterize explicit SQL mode. This experiment measures database-backed accuracy and safe refusal on the included cases. It leaves causal explanation, forecast quality, cross-industry generalization, and automatic routing to separate evaluations.

When both columns say `answer`, the result failed numerical, shape, or evidence matching.

| Expected outcome | Returned outcome | Cases scored incorrect |
| --- | --- | ---: |
| abstention | clarification | 2 |
| answer | abstained | 2 |
| answer | answer | 1 |
| clarification | answer | 1 |

The hybrid workflow correctly answered 69 of 72 answerable questions. The paired ablations isolate the contribution of the canonical verifier and the hosted proposal on this benchmark.

![Correct answers by question family](evaluation/phase8/accuracy-by-family.png)

[Case results CSV](evaluation/phase8/results.csv) · [Full results JSON](evaluation/phase8/results.json) · [Summary CSV](evaluation/phase8/summary.csv) · [Results by question family](evaluation/phase8/family-summary.csv)
