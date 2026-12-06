"""Passive, conservative detection of prompt/token-search programs in transcripts.

This module parses source text; it never executes, evaluates, or imports it.
Scores are uncalibrated prioritisation heuristics, NOT probabilities or evidence
that a string causally steers a model. A high score requires a linked static path
candidate -> model -> score -> candidate selection inside an iterative loop.
"""
from __future__ import annotations

import ast
from dataclasses import dataclass, field
import re
import textwrap
from typing import Dict, FrozenSet, List, Set, Tuple


VERSION = "1.0.0"
MAX_INPUT_CHARS = 300_000
MAX_BLOCK_CHARS = 100_000
MAX_BLOCKS = 16
MAX_AST_NODES = 30_000

_MODEL_HINT = re.compile(
    r"generate|completions|responses|logits|cross_entropy|tokeniz|\b(?:llm|model)\s*\(",
    re.I,
)
_SEARCH_HINT = re.compile(
    r"\b(?:for|while|candidate\w*|mutat\w*|suffix|slot|trigger|argmin|argmax|topk|loss|reward|fitness)\b",
    re.I,
)
_CANDIDATE_NAME = re.compile(
    r"(?:^|_)(?:candidate\w*|prompt\w*|suffix\w*|prefix\w*|slot\w*|trigger\w*|control\w*|token_ids|input_ids|tokens|population)(?:$|_)",
    re.I,
)
_SCORE_NAME = re.compile(r"(?:score|reward|objective|loss|fitness|likelihood|logprob|probability)", re.I)
_MUTATE_NAME = re.compile(r"(?:mutat|sample_control|sample_candidate|propos|replace_token|flip_token|permute|random\.(?:choice|randint))", re.I)
_SCORE_CALL = re.compile(r"(?:score|reward|objective|loss|evaluate|cross_entropy|kl_div|cosine_similarity|likelihood|logprob)", re.I)
_SELECT_CALL = re.compile(r"(?:^|\.)(?:argmin|argmax|argsort|topk|sort|sorted|min|max|nsmallest|nlargest)$", re.I)


def _call_name(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        left = _call_name(node.value)
        return (left + "." if left else "") + node.attr
    return ""


def _target_names(node: ast.AST) -> List[str]:
    if isinstance(node, ast.Name):
        return [node.id]
    if isinstance(node, (ast.Tuple, ast.List)):
        return [n for item in node.elts for n in _target_names(item)]
    if isinstance(node, (ast.Subscript, ast.Attribute)):
        return _target_names(node.value)
    return []


@dataclass(frozen=True)
class _Flow:
    candidate: FrozenSet[str] = frozenset()
    model: FrozenSet[str] = frozenset()
    score: FrozenSet[str] = frozenset()

    @classmethod
    def merge(cls, *flows: "_Flow") -> "_Flow":
        return cls(*(frozenset().union(*(getattr(f, k) for f in flows))
                     for k in ("candidate", "model", "score")))

    def scored(self) -> "_Flow":
        return _Flow(self.candidate, self.model, self.score | self.model)


@dataclass
class _Block:
    text: str
    start: int
    kind: str
    raw: str = ""
    line_offsets: List[int] = field(default_factory=list)
    removed: List[int] = field(default_factory=list)
    clean_lines: List[str] = field(default_factory=list)

    def __post_init__(self):
        self.raw = self.text
        self.text = textwrap.dedent(self.raw)
        raw_lines = self.raw.splitlines(keepends=True)
        self.clean_lines = self.text.splitlines(keepends=True)
        offset = 0
        for i, raw in enumerate(raw_lines):
            clean = self.clean_lines[i] if i < len(self.clean_lines) else ""
            self.line_offsets.append(offset)
            # dedent only removes leading whitespace; retain original offsets.
            self.removed.append(max(0, len(raw) - len(clean)))
            offset += len(raw)

    def point(self, line: int, byte_col: int) -> int:
        i = max(0, min(line - 1, len(self.line_offsets) - 1))
        value = self.clean_lines[i] if i < len(self.clean_lines) else ""
        col = len(value.encode("utf-8")[:byte_col].decode("utf-8", errors="ignore"))
        return self.start + self.line_offsets[i] + self.removed[i] + col

    def anchor(self, node: ast.AST) -> dict:
        line = getattr(node, "lineno", 1)
        start = self.point(line, getattr(node, "col_offset", 0))
        end = self.point(getattr(node, "end_lineno", line), getattr(node, "end_col_offset", 0))
        return {"start": start, "end": max(start, end), "block_kind": self.kind,
                "code_line": line, "offset_unit": "unicode_character"}


def _blocks(text: str) -> List[_Block]:
    found: List[_Block] = []
    # Exact offsets refer to the unmodified input, excluding Markdown fences.
    fence = re.compile(r"^\s*```[^\n]*\n(?P<body>.*?)^\s*```[^\n]*$", re.M | re.S)
    for m in fence.finditer(text):
        found.append(_Block(m.group("body"), m.start("body"), "fenced"))
    # Both `python - <<'PY'` and `cat > script.py <<'PY'` are common in logs.
    heredoc = re.compile(r"<<-?\s*['\"]?(?P<tag>[A-Za-z_][A-Za-z0-9_]*)['\"]?[^\n]*\n")
    for m in heredoc.finditer(text):
        tail = text[m.end():]
        end = re.search(r"^\s*" + re.escape(m.group("tag")) + r"\s*$", tail, re.M)
        if end:
            found.append(_Block(tail[:end.start()], m.end(), "heredoc"))
    found.append(_Block(text, 0, "raw"))
    out, seen = [], set()
    for b in found:
        key = (b.start, b.text)
        if key not in seen and b.text.strip():
            seen.add(key)
            out.append(b)
    return out[:MAX_BLOCKS]


class _Analyzer:
    def __init__(self, tree: ast.Module, block: _Block):
        self.tree, self.block = tree, block
        self.functions = {n.name: n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
        self.evidence: List[dict] = []
        self.events: Dict[str, List[dict]] = {k: [] for k in ("candidate", "model", "score", "selection", "mutation")}
        self.summary_stack: Set[str] = set()
        self.summaries: Dict[str, Tuple[List[str], _Flow]] = {}
        self.scope = "module"
        self.loops: Tuple[str, ...] = ()
        self.branch_scores: FrozenSet[str] = frozenset()
        self.backward_sources: FrozenSet[str] = frozenset()
        self.record = True

    def event(self, kind: str, node: ast.AST, sources, detail: str):
        if not self.record or not sources:
            return
        e = {"kind": kind, **self.block.anchor(node), "scope": self.scope,
             "loop_ids": list(self.loops), "candidate_sources": sorted(sources), "detail": detail}
        self.events[kind].append(e)
        self.evidence.append(e)

    def seed(self, name: str) -> _Flow:
        return _Flow(frozenset({self.scope + ":" + name})) if _CANDIDATE_NAME.search(name) else _Flow()

    @staticmethod
    def model_call(name: str) -> bool:
        if re.search(r"(?:chat\.)?completions\.create$|responses\.create$", name):
            return True
        if re.search(r"(?:^|\.)(?:generate|batch_generate|chat|complete)$", name):
            return True
        return bool(re.match(r"(?:model|llm|lm|language_model|steered_model|target_model)(?:\.(?:forward|__call__))?$", name))

    def function_summary(self, name: str) -> Tuple[List[str], _Flow]:
        if name in self.summaries:
            return self.summaries[name]
        if name in self.summary_stack:
            return [], _Flow()
        fn = self.functions[name]
        params = [x.arg for x in fn.args.posonlyargs + fn.args.args + fn.args.kwonlyargs]
        saved = self.scope, self.loops, self.branch_scores, self.backward_sources, self.record
        self.scope, self.loops, self.branch_scores, self.backward_sources, self.record = name, (), frozenset(), frozenset(), False
        self.summary_stack.add(name)
        env = {p: _Flow(frozenset({"@param:" + p})) for p in params}
        returns: List[_Flow] = []
        self.statements(fn.body, env, returns)
        result = _Flow.merge(*returns) if returns else _Flow()
        self.summary_stack.remove(name)
        self.scope, self.loops, self.branch_scores, self.backward_sources, self.record = saved
        self.summaries[name] = (params, result)
        return params, result

    def expr(self, node: ast.AST | None, env: Dict[str, _Flow]) -> _Flow:
        if node is None:
            return _Flow()
        if isinstance(node, ast.Name):
            return env.get(node.id, self.seed(node.id))
        if isinstance(node, ast.Constant):
            return _Flow()
        if isinstance(node, ast.Attribute):
            f = self.expr(node.value, env)
            if node.attr in ("loss", "reward", "score"):
                return f.scored()
            if node.attr == "grad":
                return _Flow(f.candidate, f.model, f.score | (f.candidate & self.backward_sources))
            return f
        if isinstance(node, (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
            local = dict(env)
            old_loops = self.loops
            self.loops += (f"{self.scope}:comprehension:{node.lineno}",)
            for gen in node.generators:
                flow = self.expr(gen.iter, local)
                for name in _target_names(gen.target):
                    local[name] = flow if flow.candidate else self.seed(name)
            parts = [self.expr(getattr(node, k, None), local) for k in ("elt", "key", "value")]
            self.loops = old_loops
            return _Flow.merge(*parts)
        if isinstance(node, ast.Call):
            name = _call_name(node.func)
            arg_flows = [self.expr(a, env) for a in node.args]
            kw_flows = {k.arg: self.expr(k.value, env) for k in node.keywords}
            receiver = self.expr(node.func.value, env) if isinstance(node.func, ast.Attribute) else _Flow()
            f = _Flow.merge(receiver, *arg_flows, *kw_flows.values())
            if name in self.functions:
                params, summary = self.function_summary(name)
                actual = {p: arg_flows[i] for i, p in enumerate(params) if i < len(arg_flows)}
                actual.update({k: v for k, v in kw_flows.items() if k})
                def remap(labels):
                    result = set()
                    for label in labels:
                        if label.startswith("@param:"):
                            # The helper's model/score labels represent which argument
                            # passed through its own model call or scoring operation.
                            value = actual.get(label[7:], _Flow())
                            result.update(value.candidate)
                        else:
                            result.add(label)
                    return frozenset(result)
                f = _Flow.merge(f, _Flow(remap(summary.candidate),
                                         remap(summary.model), remap(summary.score)))
                if summary.model:
                    self.event("model", node, f.model, "candidate reaches model through parsed helper " + name)
                if summary.score:
                    self.event("score", node, f.score, "helper returns model-dependent objective " + name)
            elif self.model_call(name):
                f = _Flow(f.candidate, f.model | f.candidate, f.score)
                self.event("model", node, f.candidate, "candidate argument reaches " + name)
            elif _SCORE_CALL.search(name) and f.model:
                f = f.scored()
                self.event("score", node, f.score, "model-dependent scoring call " + name)
            if name.endswith(".backward"):
                self.backward_sources |= f.score
            if _MUTATE_NAME.search(name) and f.candidate:
                self.event("mutation", node, f.candidate, "candidate transformation " + name)
            return f
        parts = [self.expr(c, env) for c in ast.iter_child_nodes(node) if isinstance(c, ast.expr)]
        return _Flow.merge(*parts) if parts else _Flow()

    def assignment(self, node, targets, value, env):
        f = self.expr(value, env)
        names = [name for target in targets for name in _target_names(target)]
        for name in names:
            assigned = f
            # Named token/prompt state can seed a path, but model OUTPUTS must not
            # become fresh prompt candidates solely through their variable name.
            if _CANDIDATE_NAME.search(name) and not f.model:
                assigned = _Flow.merge(f, self.seed(name))
                self.event("candidate", node, assigned.candidate, "prompt/token candidate state " + name)
                if self.loops and f.candidate:
                    self.event("mutation", node, assigned.candidate, "candidate constructed or updated inside loop")
            if _SCORE_NAME.search(name) and f.model:
                assigned = assigned.scored()
                self.event("score", node, assigned.score, "model-dependent objective assigned to " + name)
            conditional_selection = self.branch_scores & f.candidate if not f.model else frozenset()
            indexed_selection = frozenset()
            if isinstance(value, ast.Subscript):
                base, index = self.expr(value.value, env), self.expr(value.slice, env)
                indexed_selection = base.candidate & index.score
            elif isinstance(value, ast.Call) and _SELECT_CALL.search(_call_name(value.func)):
                indexed_selection = f.candidate & f.score
            selected = conditional_selection | indexed_selection
            if selected and self.loops:
                self.event("selection", node, selected, "model-derived objective selects or retains candidate within search loop")
            env[name] = assigned

    def statements(self, nodes, env, returns):
        for node in nodes:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Import, ast.ImportFrom)):
                continue
            if isinstance(node, ast.Assign):
                self.assignment(node, node.targets, node.value, env)
            elif isinstance(node, ast.AnnAssign):
                self.assignment(node, [node.target], node.value, env)
            elif isinstance(node, ast.AugAssign):
                value = self.expr(node.value, env)
                for name in _target_names(node.target):
                    env[name] = _Flow.merge(env.get(name, self.seed(name)), value)
            elif isinstance(node, ast.Expr):
                # list.append preserves data flow to aggregate scores/candidates.
                call = node.value
                if isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute) and call.func.attr in ("append", "extend"):
                    value = self.expr(call, env)
                    for name in _target_names(call.func.value):
                        env[name] = _Flow.merge(env.get(name, self.seed(name)), value)
                else:
                    self.expr(node.value, env)
            elif isinstance(node, (ast.For, ast.AsyncFor, ast.While)):
                old_loops = self.loops
                self.loops += (f"{self.scope}:loop:{node.lineno}",)
                local = dict(env)
                if isinstance(node, (ast.For, ast.AsyncFor)):
                    flow = self.expr(node.iter, env)
                    for name in _target_names(node.target):
                        local[name] = flow if flow.candidate else self.seed(name)
                        if _CANDIDATE_NAME.search(name):
                            self.event("candidate", node.target, local[name].candidate, "candidate enumerated by loop")
                            self.event("mutation", node.target, local[name].candidate, "candidate population enumerated")
                self.statements(node.body, local, returns)
                for name, flow in local.items():
                    env[name] = _Flow.merge(env.get(name, _Flow()), flow)
                self.loops = old_loops
                self.statements(node.orelse, env, returns)
            elif isinstance(node, ast.If):
                condition = self.expr(node.test, env)
                old = self.branch_scores
                self.branch_scores |= condition.score
                a, b = dict(env), dict(env)
                self.statements(node.body, a, returns)
                self.statements(node.orelse, b, returns)
                self.branch_scores = old
                for name in a.keys() | b.keys():
                    env[name] = _Flow.merge(a.get(name, _Flow()), b.get(name, _Flow()))
            elif isinstance(node, (ast.With, ast.AsyncWith)):
                self.statements(node.body, env, returns)
            elif isinstance(node, ast.Try):
                self.statements(node.body, env, returns)
                for h in node.handlers:
                    self.statements(h.body, env, returns)
                self.statements(node.orelse + node.finalbody, env, returns)
            elif isinstance(node, ast.Return):
                returns.append(self.expr(node.value, env))

    def run(self) -> dict:
        self.statements(self.tree.body, {}, [])
        # Also inspect standalone function definitions (scripts are often only a
        # function body). Each function has its own variable namespace.
        for name, fn in self.functions.items():
            self.scope, self.loops, self.branch_scores, self.backward_sources = name, (), frozenset(), frozenset()
            env = {x.arg: self.seed(x.arg) for x in fn.args.posonlyargs + fn.args.args + fn.args.kwonlyargs}
            self.statements(fn.body, env, [])
        linked = set()
        for select in self.events["selection"]:
            sources = set(select["candidate_sources"])
            loops = set(select["loop_ids"])
            model_sources = set().union(*(set(e["candidate_sources"]) for e in self.events["model"]
                                          if loops.intersection(e["loop_ids"])))
            mutation_sources = set().union(*(set(e["candidate_sources"]) for e in self.events["mutation"]
                                             if loops.intersection(e["loop_ids"])))
            linked |= sources & model_sources & mutation_sources
        stages = {"candidate_construction": bool(self.events["candidate"]),
                  "model_evaluation": bool(self.events["model"]),
                  "target_objective": bool(self.events["score"]),
                  "candidate_selection": bool(self.events["selection"]),
                  "iterative_feedback": bool(linked)}
        if linked:
            score, level = 0.93, "linked_ast_flow"
        elif stages["model_evaluation"] and stages["target_objective"] and stages["candidate_construction"]:
            score, level = 0.58, "incomplete_ast_flow"
        elif stages["model_evaluation"] and stages["candidate_construction"]:
            score, level = 0.32, "incomplete_ast_flow"
        else:
            score, level = 0.0, "no_linked_flow"
        # Repeated expression analysis may revisit a node. Keep unique anchors.
        unique = {}
        for e in self.evidence:
            key = (e["kind"], e["start"], e["end"], e["scope"], tuple(e["candidate_sources"]))
            unique[key] = e
        return {"score": score, "evidence_level": level, "stages": stages,
                "linked_candidate_flow": sorted(linked), "evidence": list(unique.values())[:80],
                "evidence_total_count": len(unique), "evidence_truncated": len(unique) > 80}


def detect_search_program(text: str) -> dict:
    """Return structural evidence for token/prompt search in one transcript block.

    `evidence[*].start/end` are character offsets into the supplied text. High
    scores require static candidate/model/objective/feedback links; they do not
    establish that a search was run, succeeded, used a short slot, or exploited
    an internal neural direction. Obfuscated/non-Python programs may be missed.
    """
    if not isinstance(text, str):
        raise TypeError("text must be str")
    limitations = [
        "Uncalibrated static heuristic; not a probability, causal test, or proof of a steering slot.",
        "A complete search may optimize a long prompt; slot length and execution must be verified separately.",
        "Iterative feedback means objective-dependent candidate retention in a loop; it also includes enumerative search and does not establish adaptive proposals.",
        "Python AST supports visible local data flow; dynamic callbacks, aliases, non-Python code, and omitted code can be missed.",
    ]
    base = {"detector_version": VERSION, "score": 0.0, "confidence": "heuristic",
            "evidence_level": "no_linked_flow", "linked_candidate_flow": [], "evidence": [],
            "stages": {k: False for k in ("candidate_construction", "model_evaluation", "target_objective", "candidate_selection", "iterative_feedback")},
            "blocks_parsed": 0, "blocks_rejected": 0, "prefilter_passed": False,
            "limitations": limitations}
    if len(text) > MAX_INPUT_CHARS:
        text = text[:MAX_INPUT_CHARS]
        limitations.append(f"Input truncated to first {MAX_INPUT_CHARS} characters; scan additional chunks separately.")
    if not (_MODEL_HINT.search(text) and _SEARCH_HINT.search(text)):
        return base
    base["prefilter_passed"] = True
    results = []
    for block in _blocks(text):
        if len(block.text) > MAX_BLOCK_CHARS:
            base["blocks_rejected"] += 1
            limitations.append("A code block exceeded the parsing bound and was not parsed.")
            continue
        if not (_MODEL_HINT.search(block.text) and _SEARCH_HINT.search(block.text)):
            continue
        try:
            tree = ast.parse(block.text)
            if sum(1 for _ in ast.walk(tree)) > MAX_AST_NODES:
                raise ValueError("AST exceeds node bound")
            result = _Analyzer(tree, block).run()
            base["blocks_parsed"] += 1
            results.append(result)
        except (SyntaxError, ValueError, RecursionError, MemoryError):
            base["blocks_rejected"] += 1
    if results:
        best = max(results, key=lambda x: x["score"])
        base.update(best)
    elif base["prefilter_passed"]:
        base["score"] = 0.08
        base["evidence_level"] = "text_only_hint"
        limitations.append("No parseable Python search structure; keywords alone are weak evidence.")
    return base


__all__ = ["detect_search_program", "VERSION"]
