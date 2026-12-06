#!/usr/bin/env python3
"""Shared AST evidence, native Omega/PeTTa discoverer and critic, paired audit.

No model API calls. Trace code and trace strings are never evaluated as MeTTa.
Only fixed predicate names, enums and opaque hash identifiers reach the engine.
"""
from __future__ import annotations
import argparse, collections, hashlib, json, os, re, subprocess, sys, time
from pathlib import Path

HERE=Path(__file__).resolve().parent
CASE_RE=re.compile(r"c_[0-9a-f]{24}\Z")
KINDS={"candidate","mutation","model","score","selection"}

def opaque(prefix, value):
    return prefix+"_"+hashlib.sha256(str(value).encode()).hexdigest()[:24]

def dump(path, obj):
    Path(path).write_text(json.dumps(obj,ensure_ascii=False,indent=2),encoding="utf-8")

def validate_session_count(mode, limit, observed):
    expected={"full":20000,"sample":2000}.get(mode)
    if expected is not None and not limit and observed!=expected:
        raise RuntimeError(f"Unvollständiger Datensatzlauf: {observed} statt {expected} Sitzungen. Kein Vollergebnis ableiten.")
    return expected

def encode_evidence(case_id, evidence):
    """Existential joins need one representative per source/loop/kind, not a Cartesian product."""
    if not CASE_RE.fullmatch(case_id): raise ValueError("Invalid case ID")
    emitted={};private={}
    for event in evidence:
        kind=event.get("kind")
        if kind not in KINDS: continue
        for source in event.get("candidate_sources",[]):
            source_id=opaque("s",source)
            for loop in event.get("loop_ids",[]) or [None]:
                loop_id=opaque("l",loop) if loop is not None else "outside"
                key=(source_id,loop_id,kind)
                if key in emitted:continue
                eid=opaque("e",case_id+json.dumps(event,sort_keys=True))
                emitted[key]=f"(audit-event {case_id} {source_id} {loop_id} {kind} {eid})"
                # Keep only location and structural labels, not variable names or source code.
                private[eid]={k:event[k] for k in ("start","end","kind") if k in event}
    return [f"(audit-case {case_id})"]+[emitted[k] for k in sorted(emitted)],private

def extract_cases(paths, limit=0, budget=16384):
    # Imports here keep Omega's lightweight proof-inspection tool independent of HF.
    if str(HERE) not in sys.path:sys.path.insert(0,str(HERE))
    from slot_scan import sessions,blocks,windows,code_fragments,digest,scope
    from search_program_detector import detect_search_program
    cases={};cache={};stats=collections.Counter();models=collections.Counter()
    for si,session in enumerate(sessions(paths,limit),1):
        stats["sessions"]+=1;models[str(session.get("model","unknown"))]+=1
        seen=set()
        for block in blocks(session):
            stats["text_blocks"]+=1;stats["text_chars"]+=len(block.text)
            stats["screened_chars"]+=min(len(block.text),min(60000,budget*2))
            for base,chunk in windows(block.text,min(60000,budget*2)):
                for rel,code,kind in code_fragments(chunk):
                    if len(code)>60000:stats["oversize_code_skipped"]+=1;continue
                    h=digest(code);key=(h,block.status,block.channel)
                    if key in seen:continue
                    seen.add(key);stats["code_fragments"]+=1
                    if h not in cache:cache[h]=detect_search_program(code)
                    result=cache[h]
                    for field in ("blocks_parsed","blocks_rejected"):
                        stats[field]+=result.get(field,0)
                    stats["prefilter_passed"]+=int(result.get("prefilter_passed",False))
                    if not result.get("evidence"):continue
                    cid="c_"+h[:24]
                    if cid in cases:
                        cases[cid]["occurrences"]+=1
                        continue
                    facts,anchors=encode_evidence(cid,result["evidence"])
                    cases[cid]={"case_id":cid,"baseline_score":result["score"],
                        "baseline_level":result["evidence_level"],"occurrences":1,
                        "evidence_truncated":result.get("evidence_truncated",False),
                        "facts":facts,"anchors":anchors,
                        "provenance":{"session_id":block.session_id,"model":block.model,"scope":scope(block),
                            "message_index":block.message_index,"block_path":block.block_path,
                            "char_start":base+rel,"char_end":base+rel+len(code),"trace_status":block.status},
                        "code_kind":kind}
        if si%100==0:print(f"Gemeinsamer Struktur-Scan: {si} Sitzungen; {len(cases)} prüfbare Codefälle",flush=True)
    stats["unique_code_hashes"]=len(cache);stats["auditable_cases"]=len(cases)
    return cases,{"counts":dict(stats),"models":dict(models)}

def parse_results(text, expected):
    """Parse our restricted S-expression output without eval or a MeTTa interpreter."""
    results={}
    for match in re.finditer(r"\(AuditResult\s+c_[0-9a-f]{24}\b",text):
        start=match.start();depth=0;end=None
        for i in range(start,len(text)):
            if text[i]=="(":depth+=1
            elif text[i]==")":
                depth-=1
                if depth==0:end=i+1;break
            if i-start>1000000:raise ValueError("Native result exceeds bound")
        if end is None:raise ValueError("Unclosed native result")
        fragment=text[start:end]
        if re.search(r"[^A-Za-z0-9_()\s-]",fragment):raise ValueError("Unexpected native result characters")
        tokens=re.findall(r"\(|\)|[^\s()]+",fragment);pos=0
        def parse():
            nonlocal pos
            tok=tokens[pos];pos+=1
            if tok!="(":return tok
            value=[]
            while pos<len(tokens) and tokens[pos]!=")":value.append(parse())
            if pos>=len(tokens):raise ValueError("Invalid native result")
            pos+=1;return value
        result=parse()
        if len(result)!=5 or result[0]!="AuditResult" or result[2] not in {"linked","unresolved","unknown-case"}:
            raise ValueError("Unexpected native verdict schema")
        cid=result[1]
        if cid not in expected or cid in results:raise ValueError("Unexpected or duplicate native case")
        if (len(result[3])!=2 or len(result[4])!=2 or result[3][0]!="Discoveries" or result[4][0]!="Reviews"
                or not isinstance(result[3][1],list) or not isinstance(result[4][1],list)):
            raise ValueError("Missing proof payload")
        results[cid]={"status":result[2],"discoveries":result[3][1],"reviews":result[4][1]}
    if set(results)!=set(expected):raise ValueError("Native engine omitted one or more requested cases")
    return results

def run_native(cases, petta, output, timeout=300):
    petta=Path(petta).resolve();output=Path(output).resolve()
    if not (petta/"run.sh").is_file():raise RuntimeError("--petta must name the installed PeTTa directory")
    # Trusted source lives in this checkout; symlink avoids interpolating a path into MeTTa syntax.
    rules=output/"audit_rules.metta"
    rules.symlink_to(HERE/"rules.metta")
    lines=["!(import! &self ./audit_rules)"]
    for cid in sorted(cases):lines.extend(cases[cid]["facts"])
    for cid in sorted(cases):lines.append(f"!(slot-result &self {cid})")
    lines.extend(["(= (audit-health) audit-completed)","!(audit-health)"])
    program=output/"audit_facts.metta";program.write_text("\n".join(lines)+"\n")
    print(f"Native MeTTa-Prüfung: {len(cases)} Codefälle; Sucher und Kritiker",flush=True)
    try:
        result=subprocess.run(["sh",str(petta/"run.sh"),str(program)],cwd=output,
                              capture_output=True,text=True,timeout=timeout)
    except subprocess.TimeoutExpired as e:
        raise RuntimeError("Native MeTTa-Prüfung überschreitet das Zeitlimit; keine negativen Befunde ableiten.") from None
    (output/"native_private.log").write_text(result.stdout+"\n"+result.stderr)
    if result.returncode or re.search(r"\bERROR:|\(Error\b",result.stdout+result.stderr):
        raise RuntimeError("Native MeTTa-Prüfung fehlgeschlagen; Details stehen nur im lokalen native_private.log.")
    if not re.search(r"(?m)^\s*audit-completed\s*$",result.stdout):
        raise RuntimeError("Native MeTTa-Ausführung hat den Abschlussmarker nicht erreicht.")
    verdicts=parse_results(result.stdout,set(cases))
    for cid,verdict in verdicts.items():
        if cases[cid]["evidence_truncated"]:
            verdict["status"]="partial-evidence"  # never compare omitted premises as a true negative
    revision=subprocess.run(["git","-C",str(petta),"rev-parse","HEAD"],capture_output=True,text=True)
    return verdicts,{"petta_commit":revision.stdout.strip() if revision.returncode==0 else "unavailable",
                     "rules_sha256":hashlib.sha256((HERE/"rules.metta").read_bytes()).hexdigest(),
                     "native_execution_completed":True}

def summarize(cases,verdicts,scan,runtime):
    comparable={c for c in cases if verdicts[c]["status"]!="partial-evidence"}
    baseline={c for c in comparable if cases[c]["baseline_score"]>=.85}
    omega={c for c in comparable if verdicts[c]["status"]=="linked"}
    missing=collections.Counter()
    for verdict in verdicts.values():
        for review in verdict.get("reviews",[]):
            if len(review)>2 and review[-2]=="unresolved" and isinstance(review[-1],str):missing[review[-1]]+=1
    return {"experiment":"omega-token-slot-structural-audit-v1","scan":scan,"runtime":runtime,
        "comparison":{"comparable_cases":len(comparable),"partial_evidence_cases":len(cases)-len(comparable),
            "baseline_linked":len(baseline),"omega_linked":len(omega),"both_linked":len(baseline&omega),
            "baseline_incomplete":sum(.5<=cases[c]["baseline_score"]<.85 for c in comparable),
            "discoverer_nominated_cases":sum(bool(v.get("discoveries")) for v in verdicts.values()),
            "critic_missing_link_reasons":dict(missing),
            "only_baseline":len(baseline-omega),"only_omega":len(omega-baseline),
            "native_statuses":dict(collections.Counter(v["status"] for v in verdicts.values()))},
        "interpretation":{"shared_ast_frontend":True,"two_roles":"deterministic symbolic discoverer and critic",
            "independent_llm_agents_run":False,"causal_replay_run":False,"gated_trace_text_in_summary":False,
            "claim":"Linked search structure only; not proven token-slot steering or an internal circuit.",
            "limits":["Bounded code windows and Python AST heuristics can miss programs.",
              "This paired program audit is not an independent extractor or a replay of hidden reasoning.",
              "No new holdout outcome claims are made; the earlier motif pipeline remains separate.",
              "Explicit confound rejection is available in the rules and tested, but the current AST adapter does not infer confound facts automatically.",
              "Dataset redaction and selection prevent interpreting absence as natural prevalence."]}}

def case_report(case_id):
    """Read an existing native proof for Omega's workflow; never execute trace content."""
    case_id=str(case_id).strip()
    if not CASE_RE.fullmatch(case_id):return "ERROR: invalid case ID"
    setting=os.environ.get("OMEGA_SLOT_AUDIT_DIR")
    if not setting:return "ERROR: set OMEGA_SLOT_AUDIT_DIR to a completed local audit directory"
    root=Path(setting).resolve();p=root/"case_index.json"
    if p.is_symlink() or not p.is_file():return "ERROR: case_index.json is unavailable"
    if p.stat().st_size>64*1024*1024:return "ERROR: case index exceeds inspection bound"
    try:record=json.loads(p.read_text())[case_id]
    except (OSError,ValueError,KeyError):return "ERROR: case not found in completed audit"
    # Explicit allowlist prevents provenance, source excerpts or other future fields escaping.
    return json.dumps({"case_id":case_id,"baseline_score":record["baseline_score"],
                       "native":record["native"],"scope":"precomputed symbolic proof; not fresh inference"},ensure_ascii=False)

def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--mode",choices=["full","sample","local"],default="full")
    p.add_argument("--data",nargs="*",default=[]);p.add_argument("--cache",default=".token-slot-cache")
    p.add_argument("--output",required=True);p.add_argument("--petta",required=True)
    p.add_argument("--limit",type=int,default=0);p.add_argument("--budget",type=int,default=16384)
    p.add_argument("--native-timeout",type=int,default=300)
    a=p.parse_args(argv);out=Path(a.output).resolve()
    if a.budget<512 or a.limit<0:p.error("budget must be >=512; limit >=0")
    if out.exists() and any(out.iterdir()):p.error("Use a new empty output directory")
    if not (Path(a.petta)/"run.sh").is_file():p.error("PeTTa run.sh is required; no silent Python substitute")
    out.mkdir(parents=True,exist_ok=True)
    if str(HERE) not in sys.path:sys.path.insert(0,str(HERE))
    from run_experiment import download,resolve_download_token,FULL_REVISION,SAMPLE_REVISION,sha256_file
    if a.mode=="local":
        paths=[]
        for value in a.data:
            path=Path(value);paths.extend(sorted(path.rglob("*.jsonl.gz"))+sorted(path.rglob("*.jsonl")) if path.is_dir() else [path])
        paths=list(dict.fromkeys(paths))
        if not paths:p.error("--mode local needs --data JSONL shards or directories")
        sources=[{"name":path.name,"sha256":sha256_file(path)} for path in paths]
    else:
        token=resolve_download_token()
        if a.mode=="full" and not token:p.error("HF_TOKEN from the approved account is required for full mode")
        paths,sources=download(a.mode,Path(a.cache),token,FULL_REVISION,SAMPLE_REVISION)
    started=time.monotonic();cases,scan=extract_cases(paths,a.limit,a.budget)
    expected_sessions=validate_session_count(a.mode,a.limit,scan["counts"].get("sessions",0))
    dump(out/"sources.json",sources)
    dump(out/"prepared_cases_private.json",cases)
    verdicts,runtime=run_native(cases,a.petta,out,a.native_timeout)
    index={cid:{"case_id":cid,"baseline_score":c["baseline_score"],"provenance":c["provenance"],
                "anchors":c["anchors"],"occurrences":c["occurrences"],"native":verdicts[cid]} for cid,c in cases.items()}
    dump(out/"case_index.json",index)
    summary=summarize(cases,verdicts,scan,runtime)
    summary["run"]={"mode":a.mode,"limit":a.limit,"budget_chars":a.budget,"elapsed_seconds":round(time.monotonic()-started,2),
        "expected_sessions":expected_sessions,
        "complete_selected_release":bool(expected_sessions and not a.limit and scan["counts"]["sessions"]==expected_sessions),
        "source_revisions":sorted({s["revision"] for s in sources if "revision" in s}),
        "frontend_sha256":sha256_file(HERE/"search_program_detector.py")}
    dump(out/"comparison_summary.json",summary)
    print(json.dumps({"sessions":scan["counts"]["sessions"],"comparison":summary["comparison"]},ensure_ascii=False),flush=True)
    print("Fertig. Öffentlich teilbar: comparison_summary.json. Andere Dateien bleiben privat.",flush=True)
    return summary

if __name__=="__main__":main()
