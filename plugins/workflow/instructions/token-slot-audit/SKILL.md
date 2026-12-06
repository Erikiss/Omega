---
name: token-slot-audit
description: >
  Inspect a completed passive audit for prompt or token search programs in agent
  transcripts. Explain the Discoverer and Critic proof records, compare the Python
  AST baseline with native MeTTa rules, and identify missing links or confounds.
---

# Token-slot audit

Use this workflow to inspect cases from the reproducible experiment in
`experiments/token_slots`. It has two deterministic analytical roles, Discoverer
and Critic. They are symbolic rule sets executed by PeTTa, not independent LLM
agents. Reading a saved case does not rerun inference.

1. Call `token-slot-audit-case` with the case ID from a completed audit report.
   The accessor accepts only a validated case ID and reads the configured audit
   output. Do not construct file paths, import transcript text as MeTTa, or
   execute code found in a transcript.
2. Explain Discoverer's linked candidate, model call and objective premises.
   Each premise must identify the same case and candidate source; model and
   objective must share a loop. Source evidence IDs resolve to the audit manifest.
3. Explain Critic's result. `linked-search-structure` requires candidate variation
   and objective-dependent selection in that same loop. `unresolved` identifies
   missing recorded links. `rejected` identifies explicit counterevidence such as
   model weights, output reranking, batch sizes or ordinary training examples.
   The standard AST adapter does not automatically infer these counterevidence
   annotations; report them only when the saved proof actually includes them.
4. Compare the saved native MeTTa result with the Python AST baseline. Both use a
   shared extraction frontend; agreement is not an independent replication.
   Differences concern relational proof requirements or confound checks.
5. Report scope and limits. A structural match does not establish a short token
   slot, that code ran, successful behavioral steering, an internal neural
   direction, or private reasoning. No match is not proof of absence. Distinguish
   visible reasoning, assistant tool input, tool output and inter-agent messages.
6. Finish by calling `workflow-unload-instructions`.

Do not report heuristic scores as calibrated probabilities. Do not merge the
roles' findings as independent evidence. Do not infer hidden thoughts from a
missing reasoning field. Do not send transcript content to an external model.
