"""Daily short-take re-recording for The Daily Five, publishing straight into this app.

Run from the repository root:  python3 tools/record_daily.py
Needs the free Gemini key in ~/.gemkey (or the GEMKEY environment variable).

1. Pulls the unfinished takes kept in takes/.
2. Queues every built-in book whose data/index.json voice entry is not rec "short",
   split into three lanes, one per free voice model (a book keeps its model and voice).
3. Runs the three passes one after another. After each pass it publishes every finished
   book (voices/<id>.mp4 and its data/index.json entry), saves the remaining takes,
   commits and pushes. Nothing finished is ever held only on this machine.
"""
import hashlib, json, os, shutil, subprocess, sys, datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
W = os.environ.get("WORK", os.path.expanduser("~/df_work"))
LANES = [("gemini-3.8-flash-tts", "qa"), ("gemini-3.8-flash-lite-tts", "qb"), ("gemini-2.5-flash-preview-tts", "qc")]

def sh(*a, **k):
    return subprocess.run(a, cwd=k.pop("cwd", ROOT), check=k.pop("check", True), text=True, capture_output=k.pop("cap", False), **k)

def md5(p):
    h = hashlib.md5()
    with open(p, "rb") as f:
        for c in iter(lambda: f.read(1 << 20), b""): h.update(c)
    return h.hexdigest()[:10]

def key():
    k = os.environ.get("GEMKEY") or open(os.path.expanduser("~/.gemkey")).read()
    return k.strip()

def queues():
    ix = json.load(open(os.path.join(ROOT, "data", "index.json")))
    models = {}
    mp = os.path.join(W, "R", "cache", "models.json")
    if os.path.exists(mp): models = json.load(open(mp))
    ids = sorted(i for i in ix["voices"] if i.startswith("w"))
    todo = [i for i in ids if ix["voices"][i].get("rec") != "short"]
    lanes = {m: [] for m, _ in LANES}
    free = []
    for i in todo:
        if i in models and models[i]["model"] in lanes: lanes[models[i]["model"]].insert(0, i)
        else: free.append(i)
    for n, i in enumerate(free): lanes[LANES[n % 3][0]].append(i)
    out = {}
    for m, name in LANES:
        books = []
        for i in lanes[m]:
            b = json.load(open(os.path.join(ROOT, "data", "books", i + ".json")))
            v = (models.get(i) or {}).get("voice") or ix["voices"][i].get("voice")
            b["_voice"] = v if v in ("Achernar", "Aoede") else "Aoede"
            books.append({k: b[k] for k in ("id", "title", "book", "author", "ch", "_voice")})
        p = os.path.join(W, name + ".json"); json.dump(books, open(p, "w")); out[m] = p
    return out, len(todo)

def publish(bid):
    """Copy a finished recording into the app. Keeps the entry's src so the artifact sync leaves it alone."""
    o = os.path.join(W, "out", bid)
    d = json.load(open(o + ".json"))
    dst = os.path.join(ROOT, "voices", bid + ".mp4"); shutil.copyfile(o + ".mp4", dst)
    ixp = os.path.join(ROOT, "data", "index.json"); ix = json.load(open(ixp))
    e = ix["voices"].get(bid, {})
    e.update({"audio": f"voices/{bid}.mp4?v={md5(dst)}", "marks": d["marks"], "dur": d["dur"], "st": d["st"],
              "voice": d["voice"], "rec": "short"})
    ix["voices"][bid] = e
    ix["updated"] = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    json.dump(ix, open(ixp, "w"), indent=1)

def save(msg):
    """Publish nothing new here; save takes plus any published voices in one commit and push."""
    sh("git", "add", "-A", "voices", "data/index.json")
    sh("sh", "tools/take_cache.sh", "push", os.path.join(W, "R"))  # commits takes (and the staged voices) and pushes
    st = sh("git", "status", "--porcelain", "voices", "data/index.json", cap=True).stdout.strip()
    if st:  # take_cache found no take changes, so commit the voices on their own
        G = ["git", "-c", "user.name=Claude", "-c", "user.email=noreply@anthropic.com"]
        sh(*G, "add", "-A", "voices", "data/index.json")
        sh(*G, "commit", "-qm", msg + "\n\nCo-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>\n"
           "Claude-Session: https://claude.ai/code/session_01M3Z9EXxWEE7teD9H1GGRvN")
        for _ in range(3):
            if sh("git", "pull", "-q", "--rebase", "--autostash", "origin", "main", check=False).returncode == 0 and \
               sh("git", "push", "-q", "origin", "HEAD:main", check=False).returncode == 0: break

def main():
    os.makedirs(W, exist_ok=True)
    sh("sh", "tools/take_cache.sh", "pull", os.path.join(W, "R"))
    qs, left = queues(); print("books still to re-record:", left, flush=True)
    done_p = os.path.join(W, "done.txt"); open(done_p, "w").close()  # fresh each day: the queue already leaves out finished books
    k = key(); finished = []
    for m, name in LANES:
        r = sh(sys.executable, os.path.join(ROOT, "tools", "narrate_job.py"), qs[m], done_p, os.path.join(W, "out"), k,
               cwd=W, check=False, cap=True, env=dict(os.environ, CACHE=os.path.join(W, "R", "cache"), MAXREQ="10", MODEL=m))
        lines = [l for l in (r.stdout + r.stderr).splitlines() if l.split(" ")[0] in ("DONE", "PARTIAL", "FAILED", "DAILY_LIMIT", "USED", "SKIP_MODEL")]
        print(name, m, "|", " / ".join(l[:90] for l in lines), flush=True)
        new = [l.split()[1] for l in lines if l.startswith("DONE ")]
        for b in new:
            publish(b); finished.append(b)
            open(done_p, "a").write(b + "\n")
        save("Publish re-recorded books: " + ", ".join(new) if new else "Keep unfinished narration takes")
    print("FINISHED", " ".join(finished) if finished else "none", flush=True)

if __name__ == "__main__":
    main()
