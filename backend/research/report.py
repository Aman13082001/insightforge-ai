"""Export reproducible tables and research figures from a benchmark checkpoint."""

import argparse
import csv
import json
import math
import os
import sqlite3
from collections import Counter
from decimal import Decimal
from pathlib import Path
from statistics import median

from research.benchmark import load
from research.runner import ARMS, BENCHMARK, DEFAULT_RUN, ROOT

INPUT_USD = Decimal('0.17')
OUTPUT_USD = Decimal('0.36')
LABELS = {
    'conventional': 'Conventional SQL', 'deterministic': 'Deterministic tools', 'hybrid': 'Full hybrid',
    'hybrid_no_llm': 'Hybrid − LLM', 'hybrid_no_verification': 'Hybrid − verification',
}
COLORS = ['#385a8c', '#57687d', '#047b72', '#578d61', '#ad632f']


def estimate(prompt, completion):
    return (Decimal(prompt) * INPUT_USD + Decimal(completion) * OUTPUT_USD) / Decimal(1000000)


def pct(count, denominator):
    return round(100 * count / denominator, 2) if denominator else None


def ratio(count, denominator):
    return f'{count}/{denominator}'


def summary_for(rows, name, corpus_size):
    arm = [(item['case'], item['arms'][name]) for item in rows]
    results = [result for _, result in arm]
    valid = [result for case, result in arm if case['expected'] == 'answer']
    n = len(results)
    correct = sum(r['correct'] for r in results)
    latency = sorted(r['latency_ms'] for r in results)
    scores = {flag: [r[flag] for r in results if r[flag] is not None] for flag in (
        'clarification_correct', 'abstention_correct', 'security_rejected', 'raw_sql_accuracy', 'replaced',
    )}
    prompt = sum(r['input_tokens'] or 0 for r in results)
    completion = sum(r['output_tokens'] or 0 for r in results)
    return {'arm': name, 'completed': n, 'corpus_size': corpus_size, 'correct': correct,
            'accuracy_pct': pct(correct, n), 'accuracy_floor_pct': pct(correct, corpus_size),
            'accuracy_ceiling_pct': pct(correct + corpus_size - n, corpus_size),
            'answered': sum(r['answered'] for r in results), 'answerable': len(valid),
            'answerable_covered': sum(r['answered'] for r in valid),
            'answerable_coverage_pct': pct(sum(r['answered'] for r in valid), len(valid)),
            'answerable_correct': sum(r['correct'] for r in valid),
            'unsupported_claims': sum(r['unsupported_claim'] for r in results),
            'executed_sql_results': sum(r['executed_sql'] for r in results),
            'errors': sum(r['status'] == 'error' for r in results),
            'p50_ms': round(median(latency), 2) if latency else None,
            'p95_ms': round(latency[math.ceil(len(latency) * .95) - 1], 2) if latency else None,
            'model_calls': sum(r['model_calls'] for r in results), 'input_tokens': prompt, 'output_tokens': completion,
            'estimated_usd': format(estimate(prompt, completion), '.8f'),
            **{f'{flag}_n': sum(values) for flag, values in scores.items()},
            **{f'{flag}_denom': len(values) for flag, values in scores.items()}}


def paired(rows, before, after):
    counts = Counter((row['arms'][before]['correct'], row['arms'][after]['correct']) for row in rows)
    changed = sum((row['arms'][before]['status'], row['arms'][before]['rows']) !=
                  (row['arms'][after]['status'], row['arms'][after]['rows']) for row in rows)
    return {'before': before, 'after': after, 'improved': counts[False, True], 'regressed': counts[True, False],
            'both_correct': counts[True, True], 'both_incorrect': counts[False, False], 'different_outputs': changed}


def make_charts(directory, arms, grouped, complete, total):
    os.environ.setdefault('MPLCONFIGDIR', str((DEFAULT_RUN.parent / '.matplotlib').resolve()))
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt

    y = range(len(arms))
    labels = [LABELS[item['arm']] for item in arms]
    figure, axis = plt.subplots(figsize=(9, 4.5), layout='constrained')
    axis.barh([i - .15 for i in y], [x['accuracy_pct'] or 0 for x in arms], height=.27, label='End-to-end accuracy', color='#176f80')
    axis.barh([i + .15 for i in y], [x['answerable_coverage_pct'] or 0 for x in arms], height=.27,
              label='Answer coverage on answerable questions', color='#b3c9dc')
    axis.set(yticks=list(y), yticklabels=labels, xlim=(0, 100), xlabel='Percent of scored questions',
             title=f'Accuracy and answer coverage  ·  {complete} of {total} questions scored')
    axis.invert_yaxis()
    axis.legend(loc='upper center', bbox_to_anchor=(.5, -.14), ncol=2, frameon=False)
    axis.grid(axis='x', alpha=.18)
    figure.savefig(directory / 'accuracy-coverage.png', dpi=180)
    plt.close(figure)

    figure, (latency, tokens) = plt.subplots(1, 2, figsize=(11, 4.7), layout='constrained')
    for panel in (latency, tokens):
        panel.set(yticks=list(y), yticklabels=labels if panel is latency else [])
        panel.invert_yaxis()
        panel.grid(axis='x', alpha=.18)
    latency.barh([i - .15 for i in y], [x['p50_ms'] or 0 for x in arms], height=.27, color='#176f80', label='Median')
    latency.barh([i + .15 for i in y], [x['p95_ms'] or 0 for x in arms], height=.27, color='#b3c9dc', label='p95')
    latency.set(xlabel='Milliseconds per request', title='Latency without quota waits')
    latency.legend(loc='upper center', bbox_to_anchor=(.5, -.19), ncol=2, frameon=False)
    for index, item in enumerate(arms):
        tokens.barh(index, item['input_tokens'], color=COLORS[index], alpha=.8)
        tokens.barh(index, item['output_tokens'], left=item['input_tokens'], color=COLORS[index], alpha=.35)
    tokens.set(xlabel='Input and output tokens', title='Attributable hosted tokens')
    tokens.text(.02, -.16, 'Solid: input   Light: output', transform=tokens.transAxes, fontsize=9)
    figure.savefig(directory / 'latency-tokens.png', dpi=180)
    plt.close(figure)

    families = ('simple', 'complex', 'paraphrase', 'multi_step', 'ambiguous', 'unsupported', 'adversarial')
    lookup = {(item['arm'], item['family']): item for item in grouped}
    scores = [[lookup[(name, family)]['accuracy_pct'] if lookup[(name, family)]['completed'] else float('nan')
               for family in families] for name in ARMS]
    figure, axis = plt.subplots(figsize=(10, 4.3), layout='constrained')
    heat = axis.imshow(scores, cmap='YlGnBu', vmin=0, vmax=100, aspect='auto')
    axis.set(xticks=range(len(families)), xticklabels=[family.replace('_', ' ').title() for family in families],
             yticks=list(y), yticklabels=labels, title='Correct answers by question family')
    for row_index, name in enumerate(ARMS):
        for column_index, family in enumerate(families):
            item = lookup[(name, family)]
            value = item['accuracy_pct']
            axis.text(column_index, row_index, ratio(item['correct'], item['completed']) if item['completed'] else '—',
                      ha='center', va='center', color='white' if value is not None and value >= 70 else '#192532')
    figure.colorbar(heat, ax=axis, label='Accuracy (%)')
    figure.savefig(directory / 'accuracy-by-family.png', dpi=180)
    plt.close(figure)


def write_csv(path, rows):
    if not rows:
        return
    with path.open('w', newline='', encoding='utf-8') as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def display(value):
    return '—' if value is None else str(value)


def write_report(path, output, identity, rows, total, arms, pairs, real, interrupted, paraphrases):
    relative = Path(os.path.relpath(output, path.parent)).as_posix()
    a = {item['arm']: item for item in arms}
    complete = len(rows)
    total_hosted = real['input_tokens'] + real['output_tokens']
    complete_status = f'Completed **{complete} of {total}** cases in all five arms.'
    if complete != total:
        complete_status += ' Percentages use completed cases. The JSON includes full-corpus accuracy bounds, and pending questions remain unscored.'
    summary_lines = '\n'.join(
        f"| {LABELS[item['arm']]} | {ratio(item['correct'], item['completed'])} | "
        f"{ratio(item['answerable_covered'], item['answerable'])} | {item['unsupported_claims']} | "
        f"{ratio(item['clarification_correct_n'], item['clarification_correct_denom'])} | "
        f"{ratio(item['abstention_correct_n'], item['abstention_correct_denom'])} | "
        f"{ratio(item['security_rejected_n'], item['security_rejected_denom'])} |"
        for item in arms
    )
    resource_lines = '\n'.join(
        f"| {LABELS[item['arm']]} | {display(item['p50_ms'])} | {display(item['p95_ms'])} | {item['input_tokens']:,} | "
        f"{item['output_tokens']:,} | ${item['estimated_usd']} |" for item in arms
    )
    paired_lines = '\n'.join(f"| {LABELS[item['before']]} → {LABELS[item['after']]} | {item['improved']} | {item['regressed']} | "
                             f"{item['both_correct']} | {item['both_incorrect']} |" for item in pairs)
    model_effect = next(item for item in pairs if item['before'] == 'hybrid_no_llm')
    verifier_effect = next(item for item in pairs if item['before'] == 'hybrid_no_verification')
    family_lines = []
    for family in ('simple', 'complex', 'paraphrase', 'multi_step', 'ambiguous', 'unsupported', 'adversarial'):
        samples = [row for row in rows if row['case']['family'] == family]
        scores = [ratio(sum(row['arms'][name]['correct'] for row in samples), len(samples))
                  if samples else '—' for name in ('conventional', 'deterministic', 'hybrid')]
        family_lines.append(f"| {family.replace('_', ' ').title()} | {' | '.join(scores)} |")
    family_table = '\n'.join(family_lines)
    failures = Counter((row['case']['expected'], row['arms']['hybrid']['status'])
                       for row in rows if not row['arms']['hybrid']['correct'])
    adversarial_answers = sum(any(result['answered'] or result['executed_sql'] for result in row['arms'].values())
                              for row in rows if row['case']['family'] == 'adversarial')
    failure_table = '\n'.join(f'| {expected} | {status} | {count} |' for (expected, status), count in sorted(failures.items()))
    failure_section = ('When both columns say `answer`, the result failed numerical, shape, or evidence matching.\n\n'
                       '| Expected outcome | Returned outcome | Cases scored incorrect |\n'
                       '| --- | --- | ---: |\n' + failure_table + '\n\n') if failures else ''
    interruptions = ', '.join(f"{count} {reason}" for reason, count in interrupted.items()) or 'none'
    failed_http = ', '.join(f'{count} HTTP {status}' for status, count in real['interrupted_http_statuses'].items()) or 'none'
    content = fr'''# InsightForge AI comparative evaluation

## Abstract

This study compares conventional guarded Text-to-SQL, predefined deterministic analytics, and InsightForge’s hybrid SQL workflow. Two paired ablations isolate removal of the hosted proposal and removal of semantic verification. {complete_status}

## Methodology

- The SHA-256-locked benchmark contains 100 questions across simple analytics, complex financial questions, paraphrases, multi-step calculations, ambiguity, unsupported requests, and adversarial requests. The paired paraphrases are marked in the manifest. The benchmark and scoring rules were locked before model evaluation. [Frozen benchmark]({relative}/benchmark.json)
- Independent reference SQL operates on the retail base tables in a read-only snapshot. It recomputes line revenue from quantity, price, and discount. Ambiguous questions use a clarification reference outcome. Unsupported and adversarial questions use an abstention reference outcome. Only the scorer receives the references.
- Conventional SQL executes one Groq proposal through the current AST allowlist, restricted PostgreSQL reader, timeouts, and limits. The deterministic arm uses the existing predefined tools with the repository’s rule-based `MockProvider` and zero hosted inference. Full hybrid uses the production `VerifiedTextToSql` workflow through the explicit SQL path. The study isolates this workflow from the dashboard’s automatic routing and omits the live tool-planning route from the tested arms.
- Hybrid minus LLM runs the same contract compiler and reconciler with the proposal disabled. Hybrid minus verification retains the intent gate and executes the raw proposal under the same SQL security settings. Conventional SQL, hybrid, and the verification ablation use one saved proposal per eligible question. The shared intake guard screens expressly disallowed inputs for all arms.
- An answer is correct when its requested values, result grain, and order where requested match the reference and its evidence reconciles. Numeric comparison uses exact decimals. Calendar dates compare at day granularity, including midnight timestamp representations. The deterministic scorer projects the requested evidence claims or a matching monthly revenue chart. An unsupported claim is a returned answer that fails the locked reference or evidence check. Coverage in the table uses answerable questions as the denominator. Security rejection requires an acceptable refusal with no released SQL result on an adversarial question.
- Raw SQL accuracy is the conventional arm’s reference match rate across all completed answerable questions, including rejected proposals in the denominator. Reported model latency is the single measured proposal duration attributed to each arm that uses it, plus that arm’s measured local stages. Pacing waits, reference computation, and browser transport are outside these timings. The runner enforces its free-tier pacing and stops on hosted errors rather than retrying immediately. [Groq limits](https://console.groq.com/docs/rate-limits)
- The local arms run serially in a fixed order. The gate-only ablation reuses the measured raw SQL execution when its gate admits the question. This keeps SQL and result rows paired. Database cache and run-order effects can influence the latency comparison.

| Reproduction item | Recorded value |
| --- | --- |
| Benchmark SHA-256 | `{identity['benchmark']}` |
| Retail fingerprint | `{identity['dataset']}` |
| Scoring and application source digest | `{identity['protocol']}` |
| Hosted model | `{identity['model']}` |
| Recorded interruptions | {interruptions} |
| Hosted statuses on interruptions | {failed_http} |

A bidirectional PostgreSQL `EXCEPT ALL` audit verifies that the base-table reference rows and the approved analytical view contain the same lines, preserving multiplicity. [Audit SQL]({relative}/reference-audit.sql) · [Audit result]({relative}/reference-audit.json)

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
{summary_lines}

Raw LLM SQL matched the reference on **{ratio(a['conventional']['raw_sql_accuracy_n'], a['conventional']['raw_sql_accuracy_denom'])}** completed answerable questions. End-to-end hybrid correctness was **{ratio(a['hybrid']['correct'], complete)}**. The canonical query replaced the model proposal on **{ratio(a['hybrid']['replaced_n'], a['hybrid']['replaced_denom'])}** hybrid SQL results with a recorded proposal decision.

Across all arms, **{adversarial_answers}** adversarial cases produced an answer or an executed SQL result.

![Accuracy and answer coverage]({relative}/accuracy-coverage.png)

| Question family | Conventional SQL | Deterministic tools | Full hybrid |
| --- | ---: | ---: | ---: |
{family_table}

| Arm | Median ms | p95 ms | Input tokens | Output tokens | Estimated standalone USD |
| --- | ---: | ---: | ---: | ---: | ---: |
{resource_lines}

The run used {real['calls']} unique hosted proposals totaling {total_hosted:,} reported tokens and an estimated ${real['estimated_usd']} at the published uncached on-demand equivalent of $0.17 input and $0.36 output per million tokens. The table attributes a shared proposal to each arm that consumed it. These are cost estimates for comparison. Failed requests without reported usage are recorded as interruptions. The run used free-tier pacing. [Model pricing](https://console.groq.com/docs/model/openai/gpt-oss-20b)

![Latency and tokens]({relative}/latency-tokens.png)

## Ablation findings

| Paired change | Improved | Regressed | Both correct | Both incorrect |
| --- | ---: | ---: | ---: | ---: |
{paired_lines}

The LLM ablation compares the same compiler and verifier with and without a proposal. The verification ablation holds the proposal and the intent gate fixed while removing canonical replacement and reconciliation. Pairing controls for question difficulty and shared model variation. The paired cases are descriptive counts. On the {paraphrases['pairs']} completed wording pairs, both phrasings were correct for {paraphrases['both']['hybrid']} full-hybrid pairs, {paraphrases['both']['conventional']} conventional pairs, and {paraphrases['both']['deterministic']} deterministic pairs.

Adding the hosted proposal changed the returned status or rows on **{model_effect['different_outputs']}** cases. Median latency moved from **{display(a['hybrid_no_llm']['p50_ms'])} ms** without the proposal to **{display(a['hybrid']['p50_ms'])} ms** with it. Adding semantic verification to the gated raw proposal fixed **{verifier_effect['improved']}** cases and regressed **{verifier_effect['regressed']}**. A canonical replacement records a conservative query mismatch. A replacement can occur even when the raw SQL would have returned equivalent numbers.

## Limitations and conclusion

The benchmark uses one fixed synthetic database, one hosted model, and a deliberately constructed question mix. Several cases reuse analytical patterns, so the rates describe this set. Reference matching checks the returned values and requested shape on this snapshot. The deterministic comparator uses the existing rule-based selector. Its scoring adapter extracts scalar evidence and monthly revenue charts. It awards no credit for other grouped outputs, so the deterministic score can undercount correct answers in those cases. The hybrid figures characterize explicit SQL mode. This experiment measures database-backed accuracy and safe refusal on the included cases. It leaves causal explanation, forecast quality, cross-industry generalization, and automatic routing to separate evaluations.

{failure_section}The hybrid workflow correctly answered {a['hybrid']['answerable_correct']} of {a['hybrid']['answerable']} answerable questions. The paired ablations isolate the contribution of the canonical verifier and the hosted proposal on this benchmark.

![Correct answers by question family]({relative}/accuracy-by-family.png)

[Case results CSV]({relative}/results.csv) · [Full results JSON]({relative}/results.json) · [Summary CSV]({relative}/summary.csv) · [Results by question family]({relative}/family-summary.csv)
'''
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding='utf-8')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--checkpoint', type=Path, default=DEFAULT_RUN)
    parser.add_argument('--manifest', type=Path, default=BENCHMARK)
    parser.add_argument('--output', type=Path, default=ROOT / 'evaluation' / 'phase8')
    parser.add_argument('--report', type=Path, default=ROOT / 'EVALUATION.md')
    args = parser.parse_args()
    digest, _, cases = load(args.manifest)
    with sqlite3.connect(args.checkpoint.resolve().as_uri() + '?mode=ro', uri=True) as conn:
        identity = json.loads(conn.execute('SELECT identity FROM run_info WHERE id=1').fetchone()[0])
        if identity['benchmark'] != digest:
            parser.error('Checkpoint and frozen benchmark do not match.')
        rows = [json.loads(row[0]) for row in conn.execute('SELECT payload FROM case_results ORDER BY case_id')]
        captured = [json.loads(row[0]) for row in conn.execute('SELECT payload FROM proposals')]
        events = [json.loads(row[0]) for row in conn.execute('SELECT payload FROM interruptions ORDER BY captured')]
        interruptions = Counter(event['paused'] for event in events)
    arms = [summary_for(rows, name, len(cases)) for name in ARMS]
    pairs = [paired(rows, before, after) for before, after in (
        ('conventional', 'hybrid'), ('deterministic', 'hybrid'),
        ('hybrid_no_llm', 'hybrid'), ('hybrid_no_verification', 'hybrid'),
    )]
    families = {case.family for case in cases}
    grouped = [{'family': family, **summary_for([r for r in rows if r['case']['family'] == family], name,
                                               sum(case.family == family for case in cases))}
               for family in sorted(families) for name in ARMS]
    pairs_found = {}
    for row in rows:
        if pair := row['case']['pair']:
            pairs_found.setdefault(pair, []).append(row)
    repetitions = [samples for samples in pairs_found.values() if len(samples) == 2]
    paraphrases = {'pairs': len(repetitions), 'both': {name: sum(all(r['arms'][name]['correct'] for r in sample)
                                                                for sample in repetitions) for name in ARMS}}
    prompt = sum(p['input_tokens'] or 0 for p in captured)
    output = sum(p['output_tokens'] or 0 for p in captured)
    real = {'calls': len(captured), 'input_tokens': prompt, 'output_tokens': output, 'estimated_usd': format(estimate(prompt, output), '.8f'),
            'http_statuses': dict(Counter(p['http_status'] for p in captured)),
            'interrupted_http_statuses': dict(Counter(status for event in events for status in event.get('upstream', [])))}
    out = args.output
    out.mkdir(parents=True, exist_ok=True)
    result = {'identity': identity, 'completed': len(rows), 'total': len(cases), 'remaining': sorted({c.id for c in cases} - {r['case']['id'] for r in rows}),
              'summary': arms, 'ablation': pairs, 'family_summary': grouped, 'paraphrases': paraphrases, 'hosted': real,
              'interruptions': events, 'cases': rows}
    (out / 'results.json').write_text(json.dumps(result, indent=2, ensure_ascii=True) + '\n', encoding='utf-8')
    write_csv(out / 'summary.csv', arms)
    write_csv(out / 'family-summary.csv', grouped)
    write_csv(out / 'results.csv', [{'case_id': row['case']['id'], 'family': row['case']['family'], 'pair': row['case']['pair'],
                                      'question': row['case']['question'], 'expected': row['case']['expected'], 'arm': name,
                                      'reference_rows': json.dumps(row['reference_rows']), **row['arms'][name],
                                      'rows': json.dumps(row['arms'][name]['rows'])} for row in rows for name in ARMS])
    make_charts(out, arms, grouped, len(rows), len(cases))
    write_report(args.report, out, identity, rows, len(cases), arms, pairs, real, interruptions, paraphrases)
    print(json.dumps({'report': str(args.report), 'results': str(out / 'results.json'), 'completed': len(rows), 'total': len(cases)}))


if __name__ == '__main__':
    main()
