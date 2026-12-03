# Competitive research and implementation choices

Reviewed 2026-11-15. These are design adaptations, not copied implementations or
claims that Arena matches these projects' benchmark coverage.

| Project | Useful mechanism | Arena decision |
| --- | --- | --- |
| Harbor | Installed-agent adapters, separate verifier environments, trial artifacts, ATIF | Integrate the existing engine; keep model execution out of the reporting CLI. Pin 0.26.0, validate its actual SDK, and retain native evidence. |
| Terminal-Bench / DeepSWE / ClawBench / Artificial Analysis / BigCodeBench / Open LLM Leaderboard | Public coding-agent and LLM leaderboards (HF datasets + AA public embed), with harness/model identity and size metadata | Offline multi-source baseline catalog (`docs/baselines.md`) with published snapshots, size tiers, and Elo. Opt-in `fetch-baselines` for AA embed / ClawBench / BigCodeBench / OLL; never CI network. Arena stays the Keel-specific add-on. |
| SWE-bench | Grade final patches against protected repository tests; explicit broken/fixed controls | Test task verifiers with broken, repaired and adversarial submissions before trusting a model score. Use content hashes and fresh run directories; never reuse a cached score for a changed patch. |
| Inspect | Detailed evaluation logs, error policies, repeated epochs and clustered metrics | Keep infrastructure errors distinct, preserve unknown usage, and compare paired tasks. Repetitions are not independent tasks. Add task-clustered uncertainty before interpreting leaderboard differences. |
| HumanEval | Combinatorial pass@k over repeated samples | Report it on explicit shared eligible cohorts, with sampling assumptions visible. |
| Aider | End-to-end editing measured by actual unit-test outcomes | Measure completed edits and repair loops, not whether a tool call parses. Small tasks diagnose specific failures; they cannot establish general coding ability. |

## Deliberate differences

Arena's public repository ships tooling and original public task definitions.
Private users retain endpoints, logs, artifacts and training datasets locally.
There is no upload hook or training service. Public task solutions are unsuitable
as a blind holdout; fresh private task banks remain necessary.

A backend adapter and an importer form separate layers. The adapter runs a pinned
Keel binary inside a backend task environment. The importer verifies a complete
predeclared attempt matrix and explicit bindings before producing Arena results.
Never infer contestant identity or repetition numbers from directory-name suffixes.
A successful backend process without a valid protected reward is not a solve.

## Sources

- [Harbor custom agents](https://docs.harborframework.com/agents/custom-agents)
- [Harbor separate-verifier configuration](https://docs.harborframework.com/tasks/configuration#verifier)
- [Harbor ATIF](https://docs.harborframework.com/agents/atif)
- [Pinned Harbor source, Apache-2.0](https://github.com/harbor-framework/harbor/tree/ec6aeab7fe0eb51df52b4e72c524daf5ea9cc5f4)
- [SWE-bench harness and cache behavior](https://www.swebench.com/SWE-bench/reference/harness/)
- [Inspect logs and retry provenance](https://inspect.aisi.org.uk/eval-logs.html)
- [Inspect clustered metrics](https://inspect.aisi.org.uk/metrics.html)
- [HumanEval estimator](https://github.com/openai/human-eval/blob/master/human_eval/evaluation.py)
- [Aider end-to-end benchmark methodology](https://aider.chat/docs/benchmarks.html)
- [Terminal-Bench 2.1 on Hugging Face](https://huggingface.co/datasets/harborframework/terminal-bench-2.1)
- [DeepSWE on Hugging Face](https://huggingface.co/datasets/datacurve/deep-swe)
- [ClawBench leaderboard CSV](https://huggingface.co/datasets/NAIL-Group/ClawBench)

No third-party task corpora are vendored. Public baseline fixtures under
`examples/baselines/` must stay attribution-labeled and purpose-tagged.
Any future reuse must preserve the upstream license and attribution; techniques
are reimplemented for Arena's needs.

## Slow-prefill transport finding

A real local-model run through Harbor's allowlist sidecar repeatedly disconnected
about 15 seconds after request admission, before a completion. The sidecar uses
GOST's transparent HTTP handling. GOST documents a default 15-second deadline for
[upstream response headers](https://latest.gost.run/en/reference/handlers/http/),
matching the observed timing. Arena's initial nonstreaming request waited for a
whole completion before headers, making it vulnerable to this intermediary limit.

The replacement requests standard upstream SSE with usage events, preserves raw
bounded events, then assembles the completion for Keel and ATIF. A local regression
proxy with a short response-header deadline rejects the delayed nonstreaming case
and accepts immediate streaming headers with a delayed body. This addresses the
transport mechanism without relaxing the sandbox's network restrictions. A live
comparison must still verify the real route; the proxy regression is not itself
proof of model capability.
