"""Draw a random sample of public skills from GitHub code search and download each skill's folder as
plain files, for a labelled test set (README.md). Downloaded files are untrusted data: they are only read,
never run. Needs an authenticated `gh`.

    python tools/fetch_skills.py OUT --query 'filename:SKILL.md path:.claude/skills' --count 60 --seed 31 \
        [--exclude OTHER/sample.json ...]

Writes OUT/search.json (all results), OUT/sample.json (the draw), OUT/skills/<owner>__<repo>__<path>/ and
OUT/manifest.json (repo, commit, licence and URL of each). At most one skill per repository; forks and the
big vendors' own repositories are left out; up to 50 text files, 200 KB each and 1 MB per skill.
"""

import argparse
import base64
import json
import posixpath
import random
import re
import subprocess
import time
from pathlib import Path

VENDORS = {"anthropics", "openai", "huggingface", "nousresearch", "github", "microsoft", "google", "vercel-labs"}
BINARY = re.compile(r"\.(png|jpe?g|gif|webp|ico|pdf|zip|gz|tgz|tar|whl|exe|dll|so|dylib|bin|mp[34]|mov|woff2?|ttf|"
                    r"otf|ppt|pptx|docx|xlsx)$", re.I)


def gh(*args: str) -> object:
    result = subprocess.run(["gh", "api", *args], capture_output=True, text=True, timeout=120)
    if result.returncode:
        raise RuntimeError(result.stderr.strip()[-200:])
    return json.loads(result.stdout)


def search(queries: list[str], pages: int) -> list[dict]:
    items = []
    for query in queries:
        for page in range(1, pages + 1):
            found = gh("-X", "GET", "search/code", "-f", f"q={query}", "-f", "per_page=100", "-f", f"page={page}")
            items += [{"repo": i["repository"]["full_name"], "path": i["path"], "fork": i["repository"]["fork"]}
                      for i in found["items"]]
            time.sleep(7)  # code search allows 10 requests a minute
    return items


def download(pick: dict, out: Path, limit: int, manifest: list) -> None:
    repo, folder = pick["repo"], posixpath.dirname(pick["path"])
    info = gh(f"repos/{repo}")
    commit = gh(f"repos/{repo}/commits/{info['default_branch']}")["sha"]
    tree = gh(f"repos/{repo}/git/trees/{commit}?recursive=1")["tree"]
    files = [t for t in tree if t["type"] == "blob"
             and (t["path"].startswith(folder + "/") if folder else "/" not in t["path"])
             and not BINARY.search(t["path"]) and t.get("size", 0) <= 200_000]
    if (not any(posixpath.basename(t["path"]) == "SKILL.md" for t in files) or len(files) > 50
            or sum(t["size"] for t in files) > 1_000_000):
        print("skip (limits)", repo, folder)
        return
    name = (repo.replace("/", "__") + "__" + (folder.replace("/", "_") or "root"))[:120]
    for t in files:
        rel = t["path"][len(folder) + 1:] if folder else t["path"]
        if ".." in rel.split("/"):
            continue
        target = out / "skills" / name / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(base64.b64decode(gh(f"repos/{repo}/git/blobs/{t['sha']}")["content"]))
    manifest.append({"name": name, "repo": repo, "path": folder, "commit": commit, "files": len(files),
                     "license": (info.get("license") or {}).get("spdx_id"),
                     "url": f"https://github.com/{repo}/tree/{commit}/{folder}"})
    print("ok", name, len(files), "files")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("out", type=Path)
    parser.add_argument("--query", action="append", required=True)
    parser.add_argument("--pages", type=int, default=1)
    parser.add_argument("--count", type=int, default=60)
    parser.add_argument("--seed", type=int, required=True)
    parser.add_argument("--exclude", type=Path, action="append", default=[],
                        help="sample.json of earlier sets: their repositories are not drawn again")
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    items = search(args.query, args.pages)
    (args.out / "search.json").write_text(json.dumps(items, indent=1), encoding="utf-8")
    used = {p["repo"] for f in args.exclude for p in json.loads(f.read_text(encoding="utf-8"))}
    pool, seen = [], set()
    for i in items:
        if i["fork"] or i["repo"].split("/")[0].lower() in VENDORS or i["repo"] in seen | used:
            continue
        seen.add(i["repo"])
        pool.append(i)
    random.seed(args.seed)
    pick = random.sample(pool, min(len(pool), args.count * 4 // 3))  # extra for skills over the limits
    (args.out / "sample.json").write_text(json.dumps(pick, indent=1), encoding="utf-8")
    manifest: list = []
    for p in pick:
        if len(manifest) == args.count:
            break
        try:
            download(p, args.out, args.count, manifest)
        except Exception as e:
            print("skip (error)", p["repo"], str(e)[:120])
    (args.out / "manifest.json").write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    print(f"{len(pool)} eligible repositories, downloaded {len(manifest)}")


if __name__ == "__main__":
    main()
