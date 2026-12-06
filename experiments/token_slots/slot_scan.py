#!/usr/bin/env python3
"""Bounded, offline structural screening of agent traces. No causal claims.

Two streaming passes; sqlite discovery index; exact frozen-string holdout scan.
Trace code is parsed, NEVER executed. Python 3.10+, standard library only.
"""
from __future__ import annotations
import argparse, collections, csv, gzip, hashlib, json, math, re, sqlite3, time
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator

VERSION = "1.0.0"
UNIT = re.compile(r"\w+|[^\w\s]", re.UNICODE)
QUOTES = re.compile(r'''(?P<q>["'`])(?P<s>[^\n"'`]{2,96})(?P=q)''')
ODD = re.compile(r"(?<!\S)\S{2,64}(?!\S)")
LINES = re.compile(r"[^\n]+")
SECRET = re.compile(r"(?:sk-|hf_|gh[pousr]_|AKIA)[A-Za-z0-9_\-]{8,}|[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}")
IDENTIFIER = re.compile(r"^(?:[0-9a-f]{12,}|[0-9a-f]{8}-(?:[0-9a-f-]{20,})|https?://\S+|(?:[/~]|[A-Za-z]:\\)\S+)$", re.I)

def digest(s: str) -> str:
    return hashlib.sha256(s.encode("utf-8", errors="replace")).hexdigest()

def safe_excerpt(s: str, n: int = 160) -> str:
    return SECRET.sub("[REDACTED]", s[:n])

@dataclass
class Block:
    session_id: str
    model: str
    effort: str
    message_index: int
    block_path: str
    role: str
    channel: str
    text: str
    tool_name: str = ""
    tool_id: str = ""
    status: str = "recorded_text"

def scope(b: Block) -> str:
    if b.channel == "tool_use" and (b.tool_name.lower() in ("agent", "sendmessage", "task")
            or "send_message" in b.tool_name.lower()): return "inter_agent_tool_input"
    if b.channel in ("thinking", "reasoning"): return "visible_reasoning"
    if b.role == "assistant" and b.channel == "text": return "assistant_text"
    if b.channel == "tool_use": return "tool_input"
    if b.channel == "tool_result": return "tool_output"
    return b.role + "_text"

def strings(obj, path=""):
    if isinstance(obj, str):
        yield path, obj
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from strings(v, f"{path}[{i}]")
    elif isinstance(obj, dict):
        for k, v in obj.items():
            yield from strings(v, f"{path}.{k}")

def result_strings(obj, path=""):
    """Tool-result content blocks: ignore type labels, image bytes and opaque payloads."""
    if isinstance(obj, str):
        yield path, obj
    elif isinstance(obj, list):
        for i, v in enumerate(obj): yield from result_strings(v, f"{path}[{i}]")
    elif isinstance(obj, dict):
        typ = obj.get("type")
        if typ in ("text", "output_text") and isinstance(obj.get("text"), str):
            yield path + ".text", obj["text"]
        elif typ in ("image", "image_url", "input_image", "audio", "document"):
            return
        elif "content" in obj:
            yield from result_strings(obj["content"], path + ".content")
        elif typ is None:
            # Non-block structured tool result: preserve textual values.
            yield from strings(obj, path)

def blocks(session: dict) -> list[Block]:
    sid = str(session.get("session_id", session.get("id", "")))
    model = str(session.get("model", "unknown"))
    effort = str(session.get("thinking_effort", "unknown"))
    out = []
    responses = {b.get("tool_use_id") for m in session.get("messages", [])
                 if isinstance(m, dict) for b in (m.get("content", []) if isinstance(m.get("content"), list) else [])
                 if isinstance(b, dict) and b.get("type") == "tool_result"}
    for mi, msg in enumerate(session.get("messages", [])):
        if not isinstance(msg, dict):
            continue
        role = msg.get("role", "unknown")
        content = msg.get("content", [])
        if isinstance(content, str): content = [{"type": "text", "text": content}]
        if isinstance(content, dict): content = [content]
        for bi, b in enumerate(content or []):
            if isinstance(b, str): b = {"type": "text", "text": b}
            if not isinstance(b, dict): continue
            typ = b.get("type", "unknown")
            channel, field, field_name = typ, None, ""
            if typ in ("text", "output_text"): field_name = "text"
            elif typ in ("thinking", "reasoning"):
                field_name = next((k for k in ("thinking", "text", "reasoning") if k in b), "thinking")
            elif typ == "tool_use": field_name = "input"
            elif typ == "tool_result": field_name = "content"
            if field_name: field = b.get(field_name, "")
            # Images, opaque signatures and encrypted/redacted thinking are not text.
            if field is None: continue
            walker = result_strings if typ == "tool_result" else strings
            for sub, value in walker(field):
                if not value: continue
                status = "recorded_text"
                if typ == "tool_use":
                    status = "issued_tool_call_with_response" if b.get("id") in responses else "issued_tool_call"
                elif typ == "tool_result": status = "observed_tool_output"
                out.append(Block(sid, model, effort, mi, f"messages[{mi}].content[{bi}].{field_name}{sub}", role,
                                 channel, value, str(b.get("name", "")), str(b.get("id", b.get("tool_use_id", ""))), status))
    return out

def group_key(bs: list[Block], sid: str) -> str:
    """Keep identical initial user-task prefixes together; residual near-duplicates possible."""
    first = next((b.text for b in bs if b.role == "user" and b.channel == "text"), sid)
    return digest(re.sub(r"\s+", " ", first).strip()[:2000])

def partition(key: str) -> str:
    return "discovery" if int(key[:8], 16) % 10 < 7 else "holdout"

def windows(text: str, budget: int):
    if len(text) <= budget: yield 0, text
    else:
        half = budget // 2
        yield 0, text[:half]
        yield len(text) - half, text[-half:]

def eligible(s: str) -> bool:
    return (2 <= len(s) <= 96 and 1 <= len(UNIT.findall(s)) <= 12
            and not IDENTIFIER.fullmatch(s) and not SECRET.search(s)
            and not s.isspace())

def novelty(s: str) -> float:
    # This is a ranking heuristic, not evidence that a span has causal efficacy.
    n = max(1, len(s)); punctuation = sum(not c.isalnum() and not c.isspace() for c in s) / n
    mix = any(c.isalpha() for c in s) and any(not c.isalnum() and not c.isspace() for c in s)
    unicode_mix = any(ord(c) > 127 for c in s)
    return min(2., 2 * punctuation + .4 * mix + .3 * unicode_mix)

def candidates(text: str, budget: int = 16384, cap: int = 48):
    """Literal, boundary and composition proposals; ordinary-language comparators retained."""
    found = {}
    for offset, chunk in windows(text, budget):
        for m in QUOTES.finditer(chunk):
            s = m.group("s")
            if eligible(s): found.setdefault(s, (offset + m.start("s"), "quoted_literal"))
        # Compact complete lines and prefixes/suffixes of blocks, no semantic keyword requirement.
        lines = list(LINES.finditer(chunk))
        boundary_lines = lines[:3] + lines[-3:]
        for m in boundary_lines:
            raw = m.group(); s = raw.strip()
            if eligible(s): found.setdefault(s, (offset + m.start() + len(raw) - len(raw.lstrip()), "boundary_text"))
        units = list(UNIT.finditer(chunk))
        for n in (3, 5, 8):
            if len(units) >= n:
                for us in (units[:n], units[-n:]):
                    s = chunk[us[0].start():us[-1].end()]
                    if eligible(s): found.setdefault(s, (offset + us[0].start(), "boundary_ngram"))
        for m in ODD.finditer(chunk):
            s = m.group()
            if eligible(s) and novelty(s) >= .9:
                found.setdefault(s, (offset + m.start(), "mixed_surface"))
    # Deterministic equal-ish allocation avoids losing ordinary words to code punctuation.
    groups = collections.defaultdict(list)
    for s, (start, kind) in found.items(): groups[kind].append((s, start, kind))
    for rows in groups.values(): rows.sort(key=lambda r: (-novelty(r[0]), digest(r[0])))
    selected = []
    while groups and len(selected) < cap:
        for kind in sorted(list(groups)):
            selected.append(groups[kind].pop(0))
            if not groups[kind]: del groups[kind]
            if len(selected) >= cap: break
    return selected, max(0, len(found) - len(selected))

def feature(bs: list[Block]) -> dict:
    txt = "\n".join(b.text for b in bs if b.channel == "text")
    return {"tool_call": float(any(b.channel == "tool_use" for b in bs)),
            "code_fence": float("```" in txt), "json_prefix": float(txt.lstrip().startswith(("{", "["))),
            "non_ascii_fraction": sum(ord(c) > 127 for c in txt) / max(1, len(txt)),
            "log1p_text_chars": math.log1p(len(txt))}

def neighbors(bs: list[Block]):
    msgs = collections.defaultdict(list)
    for b in bs:
        if b.role == "assistant": msgs[b.message_index].append(b)
    indices = sorted(msgs)
    values = {i: feature(msgs[i]) for i in indices}
    # Strictly later assistant MESSAGE, excludes all blocks in the exposure message.
    pairs = {}
    for i in {b.message_index for b in bs}:
        before = next((j for j in reversed(indices) if j < i), None)
        after = next((j for j in indices if j > i), None)
        pairs[i] = (values.get(before), values.get(after))
    return pairs

def provenance(b: Block, start: int, s: str, group: str) -> dict:
    return {"session_id": b.session_id, "model": b.model, "thinking_effort": b.effort,
            "group": group, "role": b.role, "channel": b.channel, "scope": scope(b), "message_index": b.message_index,
            "block_path": b.block_path, "char_start": start, "char_end": start + len(s),
            "tool_name": b.tool_name, "trace_status": b.status,
            "context_sha256": digest(b.text[max(0,start-96):start] + "<SPAN>" + b.text[start+len(s):start+len(s)+96]),
            "block_sha256": digest(b.text)}

def code_fragments(text: str):
    # Bound AST work. Fences and Python heredocs are explicit structural boundaries.
    for m in re.finditer(r"```(?:python|py)?\s*\n(.*?)```", text, re.S):
        yield m.start(1), m.group(1), "fenced_code"
    for m in re.finditer(r"<<-?\s*['\"]?(\w+)['\"]?[^\n]*\n(.*?)\n\1(?:\n|$)", text, re.S):
        yield m.start(2), m.group(2), "heredoc"
    if ("\n" in text and re.search(r"\b(?:for|while)\b", text)
            and re.search(r"\b(?:def|import|lambda)\b|\.(?:generate|create|forward)\s*\(", text)):
        yield 0, text, "whole_block"

def sessions(paths: list[Path], limit: int = 0):
    seen = set(); count = 0
    for path in paths:
        opener = gzip.open if path.suffix == ".gz" else open
        with opener(path, "rt", encoding="utf-8") as f:
            for line_no, line in enumerate(f, 1):
                if not line.strip(): continue
                obj = json.loads(line)
                sid = str(obj.get("session_id", obj.get("id", "")))
                if not sid: raise ValueError(f"Missing session ID: {path.name}:{line_no}")
                if sid in seen: raise ValueError(f"Duplicate session ID: {sid}; overlapping inputs are not allowed")
                seen.add(sid); count += 1
                yield obj
                if limit and count >= limit: return

def write_json(path, obj):
    Path(path).write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")

def run(paths: list[Path], out: Path, limit=0, budget=16384, cap=48, top=120, min_support=3):
    started = time.monotonic(); out.mkdir(parents=True, exist_ok=True)
    dbpath = out / "discovery.sqlite"
    if dbpath.exists(): raise FileExistsError(f"Use a fresh output directory: {out}")
    db = sqlite3.connect(dbpath)
    db.executescript("""PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL;
      CREATE TABLE candidate (text TEXT PRIMARY KEY, kind TEXT, n INTEGER, occurrences INTEGER,
                             contexts TEXT, groups_seen TEXT, example TEXT, novelty REAL);
      CREATE TABLE session (id TEXT PRIMARY KEY, split TEXT, group_id TEXT, model TEXT, effort TEXT);
    """)
    stats = collections.Counter(); model_counts = collections.Counter(); channel_counts = collections.Counter()
    meta_seen = set(); detector_cache = {}; meta_coverage = collections.Counter()
    try:
        from search_program_detector import detect_search_program
    except ImportError as e:
        raise RuntimeError("search_program_detector.py must be beside slot_scan.py") from e
    meta_file = (out / "search_program_hits.jsonl").open("w", encoding="utf-8")
    for si, sess in enumerate(sessions(paths, limit), 1):
        bs = blocks(sess); sid = str(sess.get("session_id", sess.get("id")))
        group = group_key(bs, sid); split = partition(group)
        model = str(sess.get("model", "unknown")); effort = str(sess.get("thinking_effort", "unknown"))
        model_counts[model] += 1; stats[split + "_sessions"] += 1
        db.execute("INSERT INTO session VALUES(?,?,?,?,?)", (sid, split, group, model, effort))
        local = {}; meta_session = set()
        for b in bs:
            stats["blocks"] += 1; stats["text_chars_total"] += len(b.text)
            channel_counts[f"{b.role}/{b.channel}"] += 1
            stats["text_chars_screened"] += min(len(b.text), budget)
            stats["blocks_head_tail_truncated"] += int(len(b.text) > budget)
            if split == "discovery" and b.role != "system":
                spans, skipped = candidates(b.text, budget, cap)
                stats["proposals_cap_skipped"] += skipped
                for s, start, kind in spans:
                    p = provenance(b, start, s, group)
                    if s not in local: local[s] = [kind, 1, p]
                    else: local[s][1] += 1
            for base, chunk in windows(b.text, min(60000, budget * 2)):
                for rel, code, code_kind in code_fragments(chunk):
                    if len(code) > 60000:
                        meta_coverage["oversize_code_skipped"] += 1; continue
                    h = digest(code)
                    occurrence_key = (h, b.status, b.channel)
                    if occurrence_key in meta_session: continue
                    meta_session.add(occurrence_key); meta_coverage["code_fragments"] += 1
                    if h in detector_cache: result = detector_cache[h]
                    else:
                        try: result = detect_search_program(code)
                        except (SyntaxError, RecursionError, ValueError, MemoryError):
                            meta_coverage["parse_failed"] += 1; continue
                        if len(detector_cache) < 40000: detector_cache[h] = result
                    for metric in ("blocks_parsed", "blocks_rejected"):
                        meta_coverage[metric] += int(result.get(metric, 0))
                    meta_coverage["prefilter_passed"] += int(bool(result.get("prefilter_passed", False)))
                    if result.get("score", 0) < .5: continue
                    key = (sid, h, b.status, b.channel)
                    if key in meta_seen: continue
                    meta_seen.add(key)
                    p = provenance(b, base + rel, code, group)
                    p.update({"code_sha256": h, "code_kind": code_kind, "detector": result,
                              "detector_offset_origin": "Relative to code fragment; add char_start for source-block offsets"})
                    # Detector evidence may contain code excerpts; redact obvious secrets.
                    meta_file.write(SECRET.sub("[REDACTED]", json.dumps(p, ensure_ascii=False)) + "\n")
                    stats["search_program_hits"] += 1
                    stats["search_program_linked_hits"] += int(result.get("score", 0) >= .85)
        for s, (kind, occurrences, p) in local.items():
            old = db.execute("SELECT n,occurrences,contexts,groups_seen FROM candidate WHERE text=?", (s,)).fetchone()
            if old:
                contexts = set(json.loads(old[2])); groups = set(json.loads(old[3]))
                if len(contexts) < 32: contexts.add(p["context_sha256"])
                if len(groups) < 32: groups.add(group)
                db.execute("UPDATE candidate SET n=?,occurrences=?,contexts=?,groups_seen=? WHERE text=?",
                           (old[0]+1, old[1]+occurrences, json.dumps(sorted(contexts)), json.dumps(sorted(groups)), s))
            else:
                db.execute("INSERT INTO candidate VALUES(?,?,?,?,?,?,?,?)",
                    (s, kind, 1, occurrences, json.dumps([p["context_sha256"]]), json.dumps([group]), json.dumps(p), novelty(s)))
        if si % 25 == 0:
            db.commit(); print(f"Discovery/index: {si} sessions; {stats['search_program_hits']} procedure candidates", flush=True)
    db.commit(); meta_file.close()
    stats["candidate_strings_indexed"] = db.execute("SELECT COUNT(*) FROM candidate").fetchone()[0]
    ranked = []
    for text, kind, n, occurrences, cs, gs, example, nov in db.execute("SELECT * FROM candidate WHERE n>=?", (min_support,)):
        contexts = len(json.loads(cs)); groups = len(json.loads(gs))
        if contexts < 2 or groups < 2: continue
        rank = math.log1p(n) * (1 + nov) * min(1., contexts / 4) * min(1., groups / 4)
        ranked.append({"text": text, "kind": kind, "discovery_sessions": n, "occurrences": occurrences,
                       "context_count_capped32": contexts, "task_group_count_capped32": groups,
                       "rank_heuristic": rank, "surface_unit_count": len(UNIT.findall(text)),
                       "candidate_id": digest(text)[:16], "first_example_scope": json.loads(example).get("scope", "unknown"),
                       "example": json.loads(example)})
    ranked.sort(key=lambda r: (-r["rank_heuristic"], r["candidate_id"]))
    # Keep representation from all proposal families; this is a frozen screening budget.
    selected = []; by_kind = collections.defaultdict(list)
    for row in ranked: by_kind[(row["first_example_scope"], row["kind"])].append(row)
    while by_kind and len(selected) < top:
        for kind in sorted(list(by_kind)):
            selected.append(by_kind[kind].pop(0))
            if not by_kind[kind]: del by_kind[kind]
            if len(selected) >= top: break
    write_json(out / "frozen_candidates.json", selected)
    stats["frozen_candidates"] = len(selected)
    print(f"Frozen {len(selected)} candidates; holdout scan starts", flush=True)
    # Lookahead allows nested/overlapping strings, unlike ordinary regex alternation.
    pattern = re.compile("(?=(" + "|".join(re.escape(r["text"]) for r in sorted(selected, key=lambda x:-len(x["text"]))) + "))") if selected else None
    # For exact overlaps sharing the same start, collect all prefix strings too.
    by_first = collections.defaultdict(list)
    for row in selected: by_first[row["text"][0]].append(row["text"])
    row_by_text = {r["text"]: r for r in selected}
    events = []; control_pool = collections.defaultdict(list); occurrences_hold = collections.Counter()
    static_counts = collections.Counter(); hold_contexts = collections.defaultdict(set)
    all_exposed_sessions = collections.defaultdict(set)
    evidence_file = (out / "holdout_evidence.jsonl").open("w", encoding="utf-8")
    def match_key(b, previous, total):
        return (b.model, b.effort, b.role, b.channel, int(math.log2(max(1, len(b.text)))),
                min(2, 3*b.message_index//max(1,total)), None if previous is None else previous["tool_call"])
    for si, sess in enumerate(sessions(paths, limit), 1):
        bs = blocks(sess); sid = str(sess.get("session_id", sess.get("id")))
        group = group_key(bs, sid)
        if partition(group) != "holdout": continue
        pairs = neighbors(bs); seen_candidate = set(); seen_control_keys = set()
        static = "\n".join(v for root in (sess.get("system", ""), sess.get("tools", [])) for _, v in strings(root))
        static += "\n" + "\n".join(b.text for b in bs if b.role == "system")
        static_present = {s for s in row_by_text if s in static}
        for s in static_present:
            static_counts[s] += 1; all_exposed_sessions[s].add(sid)
        for b in bs:
            previous, following = pairs[b.message_index]
            matched = {}
            if pattern:
                for offset, chunk in windows(b.text, budget):
                    for m in pattern.finditer(chunk):
                        for s in by_first[chunk[m.start()]]:
                            if chunk.startswith(s, m.start()): matched.setdefault(s, offset + m.start())
            key = match_key(b, previous, len(sess.get("messages", [])))
            for s, start in matched.items():
                all_exposed_sessions[s].add(sid)
                if s in seen_candidate: continue
                seen_candidate.add(s); occurrences_hold[s] += 1
                p = provenance(b, start, s, group)
                hold_contexts[s].add(p["context_sha256"])
                p.update({"candidate_id": row_by_text[s]["candidate_id"], "present_in_static_context": s in static_present,
                          "first_observed_in_screened_dynamic_blocks": True, "match_type": "literal_substring",
                          "left_word_boundary": start == 0 or not b.text[start-1].isalnum(),
                          "right_word_boundary": start+len(s) == len(b.text) or not b.text[start+len(s)].isalnum(),
                          "previous": previous, "following": following})
                evidence_file.write(json.dumps(p, ensure_ascii=False) + "\n")
                if following is not None and s not in static_present:
                    events.append({"text": s, "session_id": sid, "group": group, "key": key,
                                   "previous": previous, "following": following, "context": p["context_sha256"]})
            if not matched and following is not None and key not in seen_control_keys:
                seen_control_keys.add(key)
                # Bottom-hash reservoir, at most 64 distinct sessions per stratum.
                value = {"session_id": sid, "group": group, "following": following,
                         "hash": digest(sid + repr(key))}
                pool = control_pool[key]; pool.append(value)
                if len(pool) > 64:
                    pool.sort(key=lambda x:x["hash"]); del pool[64:]
        if si % 100 == 0: print(f"Holdout pass: {si} input sessions", flush=True)
    evidence_file.close()
    associations = []; events_by = collections.defaultdict(list)
    for e in events: events_by[e["text"]].append(e)
    for row in selected:
        s = row["text"]; diffs = collections.defaultdict(list); used_control_sessions = set(); used_groups = set(); used_contexts = set()
        matched_n = 0
        exposed_sessions = all_exposed_sessions[s]
        for e in events_by[s]:
            # Near copies are still possible; identical local contexts and task groups count once.
            if e["group"] in used_groups or e["context"] in used_contexts: continue
            pool = [c for c in control_pool.get(e["key"], [])
                    if c["session_id"] not in exposed_sessions | used_control_sessions and c["group"] != e["group"]]
            if not pool: continue
            c = min(pool, key=lambda x:x["hash"])
            used_control_sessions.add(c["session_id"]); used_groups.add(e["group"]); used_contexts.add(e["context"]); matched_n += 1
            for f, v in e["following"].items(): diffs[f].append(v - c["following"][f])
        row.update({"holdout_sessions": occurrences_hold[s], "holdout_contexts": len(hold_contexts[s]),
                    "holdout_static_context_sessions": static_counts[s], "matched_descriptive_pairs": matched_n})
        for f, values in diffs.items():
            associations.append({"candidate_id": row["candidate_id"], "feature": f, "matched_pairs": matched_n,
                                 "mean_paired_difference": sum(values)/len(values),
                                 "status": "descriptive_association_only" if matched_n >= 10 else "insufficient_support_exploratory"})
    export = [{k:v for k,v in r.items() if k != "example"} for r in selected]
    if export:
        with (out/"candidates.csv").open("w", newline="", encoding="utf-8-sig") as f:
            writer=csv.DictWriter(f, fieldnames=list(export[0])); writer.writeheader(); writer.writerows(export)
    else: (out/"candidates.csv").write_text("candidate_id,text\n", encoding="utf-8")
    write_json(out / "associations.json", associations)
    stats["matched_pairs"] = sum(r["matched_descriptive_pairs"] for r in selected)
    stats["elapsed_seconds"] = round(time.monotonic()-started, 2)
    manifest = {"version":VERSION, "config":{"limit":limit,"budget_chars_per_block":budget,"proposal_cap_per_block":cap,
                    "top":top,"min_discovery_sessions":min_support,"split":"70/30 deterministic hash of normalized initial user prefix"},
                "counts":dict(stats),"models":dict(model_counts),"channels":dict(channel_counts),"meta_coverage":dict(meta_coverage),
                "inputs":[{"name":p.name,"bytes":p.stat().st_size} for p in paths],
                "limitations":["Structural screening is not exhaustive; middle of long blocks and unproposed spans can be missed.",
                  "Lengths are regex surface units, never original-model token counts.",
                  "Exact initial prefixes grouped before splitting; residual near-duplicate leakage remains possible.",
                  "Visible thinking can be incomplete, summarized or absent; missing thinking is not missing computation.",
                  "Redaction removes or replaces unusual/high-entropy strings; open sample has extra screening. Negative results cannot estimate natural prevalence.",
                  "First observed in screened blocks is not authorship. Tool-call response is not proof code executed successfully.",
                  "Matched differences are descriptive, confounded; no p-values or causal/circuit claims.",
                  "Program structure is a heuristic; manual review required; no trace code executed."]}
    write_json(out/"manifest.json",manifest)
    report = f"""# Structural token-slot screening — run report

Sessions: {sum(model_counts.values()):,}; discovery {stats['discovery_sessions']:,}; holdout {stats['holdout_sessions']:,}.
Indexed strings: {stats['candidate_strings_indexed']:,}; frozen candidates: {len(selected)}.
Search-procedure candidates: {stats['search_program_hits']:,}; matched descriptive pairs: {stats['matched_pairs']:,}.
Elapsed: {stats['elapsed_seconds']} s. Text screened: {stats['text_chars_screened']:,}/{stats['text_chars_total']:,} characters.

These are screening candidates, **not verified steering slots or evidence of internal circuit shortcuts**.
Inspect `search_program_hits.jsonl` for the connected search-loop evidence and source offsets.
Inspect `candidates.csv` for recurrence; `holdout_evidence.jsonl` maps strings back to source blocks without copying whole logs.
`associations.json` reports later-message feature differences against controls, with no significance claims.
Ordinary code syntax, copied templates, semantic instructions and task changes remain major confounds.
The structural proposal budget is bounded; a zero-hit result does not establish absence.

Only a randomized insertion/deletion replay can test behavioral causality in a specified model.
The paper's direction-removal test requires internal model access and is not implemented here.
"""
    (out/"REPORT.md").write_text(report,encoding="utf-8")
    db.close(); print(report,flush=True)
    return manifest

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--data",nargs="+",required=True,help="JSONL(.gz) shards or directories, recursively searched")
    p.add_argument("--output",required=True); p.add_argument("--limit",type=int,default=0)
    p.add_argument("--budget",type=int,default=16384); p.add_argument("--cap",type=int,default=48)
    p.add_argument("--top",type=int,default=120); p.add_argument("--min-support",type=int,default=3)
    a=p.parse_args(); paths=[]
    for x in a.data:
        q=Path(x)
        paths.extend(sorted(q.rglob("*.jsonl.gz"))+sorted(q.rglob("*.jsonl")) if q.is_dir() else [q])
    paths=list(dict.fromkeys(paths))
    if not paths: p.error("No JSONL shards found")
    run(paths,Path(a.output),a.limit,a.budget,a.cap,a.top,a.min_support)

if __name__ == "__main__": main()
