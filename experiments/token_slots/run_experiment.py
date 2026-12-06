#!/usr/bin/env python3
"""Download an authorized pinned HF release, then run offline structural screening."""
import argparse, datetime, hashlib, json, os, re, sys
from pathlib import Path
from slot_scan import run, write_json

REPOS = {"sample":"publicai-dev/Trajector-SWE-20K-sample", "full":"publicai-dev/Trajector-SWE-20K"}
SAMPLE_REVISION = "64625a28bf57a6ab0c93d3baee5e2fa5f0beab0a"
FULL_REVISION = "e60ff563ffe478f64bfbea5894aeb244ccfed57e"

def resolve_download_token():
    """Read explicit env/cached token without consulting Colab's kernel UI.

    This function runs in a child process. HF 0.36 get_token() consults Colab
    userdata BEFORE env, which can wait for an unavailable kernel reply there.
    False (not None) also disables implicit token lookup in downstream HF calls.
    """
    value = (os.environ.get("HF_TOKEN") or os.environ.get("HUGGING_FACE_HUB_TOKEN") or "").strip()
    if value: return value
    from huggingface_hub import constants
    try:
        value = Path(constants.HF_TOKEN_PATH).read_text(encoding="utf-8").strip()
    except (OSError, UnicodeError):
        value = ""
    return value or False

def sha256_file(path):
    h=hashlib.sha256()
    with open(path,"rb") as f:
        for chunk in iter(lambda:f.read(1024*1024),b""): h.update(chunk)
    return h.hexdigest()

def download(mode, cache, token=None, full_revision=None, sample_revision=SAMPLE_REVISION):
    from huggingface_hub import HfApi, hf_hub_download
    from huggingface_hub.errors import GatedRepoError, HfHubHTTPError
    token = token if token is not None else resolve_download_token()
    api=HfApi(token=token); records=[]; paths=[]
    for kind in (["full","sample"] if mode=="full" else ["sample"]):
        repo=REPOS[kind]; requested=full_revision if kind=="full" else sample_revision
        try:
            print(f"Lese Datensatz-Metadaten: {repo}",flush=True)
            info=api.dataset_info(repo,revision=requested,timeout=30); revision=info.sha
            names=sorted(x.rfilename for x in info.siblings if x.rfilename.endswith((".jsonl.gz",".jsonl")))
            if not names: raise RuntimeError(f"No shards listed in {repo}@{revision}")
            # Fetch the manifest first: full access failures stop BEFORE any fallback.
            print(f"Prüfe Lesezugriff auf MANIFEST.txt: {repo}",flush=True)
            manifest_path=hf_hub_download(repo,"MANIFEST.txt",repo_type="dataset",revision=revision,
                                          cache_dir=str(cache),token=token,etag_timeout=30)
            manifest=Path(manifest_path).read_text(encoding="utf-8")
            hashes={}
            for line in manifest.splitlines():
                fields=line.split("\t")
                if len(fields)>=3 and re.fullmatch(r"[0-9a-fA-F]{64}",fields[-1].strip()):
                    hashes[Path(fields[0]).name]=fields[-1].strip().lower()
                m=re.search(r"\b([0-9a-fA-F]{64})\s+\*?(.+?)\s*$",line)
                if m: hashes[Path(m.group(2)).name]=m.group(1).lower()
            print(f"Pinned {repo}@{revision}: {len(names)} shards",flush=True)
            for index,name in enumerate(names,1):
                print(f"Lade/prüfe Datei {index}/{len(names)}: {repo}/{name}",flush=True)
                p=Path(hf_hub_download(repo,name,repo_type="dataset",revision=revision,cache_dir=str(cache),token=token,etag_timeout=30))
                actual=sha256_file(p); expected=hashes.get(Path(name).name)
                if expected and actual!=expected: raise RuntimeError(f"Checksum mismatch: {repo}/{name}")
                paths.append(p)
                records.append({"repo":repo,"revision":revision,"file":name,"bytes":p.stat().st_size,
                                "sha256":actual,"upstream_checksum_verified":bool(expected)})
        except (GatedRepoError,HfHubHTTPError) as e:
            # Do not log request headers, tokens or exception request payloads.
            raise RuntimeError(f"Cannot read {repo}. Use a read token from the HF account with approved access. "
                               "The requested full run has NOT silently fallen back to the sample.") from None
    return paths,records

def main(argv=None):
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--mode",choices=["full","sample","local"],default="full")
    ap.add_argument("--cache",default="hf_cache");ap.add_argument("--output",required=True)
    ap.add_argument("--local-data",nargs="*",default=[])
    ap.add_argument("--full-revision",default=FULL_REVISION);ap.add_argument("--sample-revision",default=SAMPLE_REVISION)
    ap.add_argument("--limit",type=int,default=0);ap.add_argument("--budget",type=int,default=16384)
    ap.add_argument("--cap",type=int,default=48);ap.add_argument("--top",type=int,default=120)
    ap.add_argument("--min-support",type=int,default=3)
    a=ap.parse_args(argv);out=Path(a.output)
    if out.exists() and (out/"discovery.sqlite").exists(): ap.error("Choose a fresh output directory")
    if a.mode=="local":
        paths=[]
        for x in a.local_data:
            q=Path(x);paths.extend(sorted(q.rglob("*.jsonl.gz"))+sorted(q.rglob("*.jsonl")) if q.is_dir() else [q])
        paths=list(dict.fromkeys(paths))
        if not paths: ap.error("--mode local requires --local-data")
        records=[{"file":p.name,"bytes":p.stat().st_size,"sha256":sha256_file(p)} for p in paths]
    else:
        print("Analyseprozess gestartet: prüfe übergebene Zugangsdaten.",flush=True)
        token=resolve_download_token()
        if a.mode=="full" and not token:
            raise RuntimeError("HF_TOKEN fehlt im Analyseprozess. Token im Notebook eingeben oder einen lokalen HF-Login verwenden.")
        paths,records=download(a.mode,Path(a.cache),token,a.full_revision,a.sample_revision)
    out.mkdir(parents=True,exist_ok=True)
    code_hashes={p.name:sha256_file(p) for p in Path(__file__).parent.glob("*.py")}
    write_json(out/"sources.json",{"mode":a.mode,"downloaded_utc":datetime.datetime.now(datetime.timezone.utc).isoformat(),
                                  "files":records,"code_sha256":code_hashes})
    manifest=run(paths,out,a.limit,a.budget,a.cap,a.top,a.min_support)
    actual=sum(manifest["models"].values()); expected=20000 if a.mode=="full" else 2000 if a.mode=="sample" else None
    if not a.limit and expected and actual!=expected:
        print(f"NOTICE: observed {actual} sessions; expected {expected}. Inspect source revision and manifest.")
    print(f"Results: {out.resolve()}. Keep evidence and local indices private; do not redistribute source traces.")

if __name__=="__main__":main()
