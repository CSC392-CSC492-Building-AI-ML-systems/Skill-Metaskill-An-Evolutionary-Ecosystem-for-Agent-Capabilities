"""Labelling aid: for each skill under a skills/ folder, its description and the text that could be one user's or
organization's own value, strongest shapes first: `python tools/summary.py OUT/skills`. It is only a starting point;
label from the skill itself where anything is unclear (README.md)."""
import os, re, sys
root = sys.argv[1]
PAT = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+|\b[a-z0-9-]+\.(?:atlassian\.net|slack\.com|freshdesk\.com|zendesk\.com|sharepoint\.com|okta\.com|myshopify\.com|herokuapp\.com|azurewebsites\.net)\b|\b[a-z0-9.-]+\.(?:internal|corp|lan|intranet)\b|(?<![\w&#/(])#[a-z][a-z0-9_-]{2,}\b|(?:/Users/|/home/|C:\\\\Users\\\\)[\w.-]+|\b(?:s3|gs)://[^\s'\"`]+|\b(?:Europe|America|Asia|Australia|Africa|Pacific)/[A-Z][A-Za-z_]+|\b(?:USD|EUR|GBP|CHF|NOK|SEK|JPY|CNY|INR|CAD|AUD|BRL|SGD)\b|\b(?:project key|board|workspace|our team|our company|we use|cloud ?id|tenant|account id|our [a-z]+ (?:org|instance|server|cluster))\b[^\n]{0,60}", re.I)
SKIP = re.compile(r"example|your|<|acme|user@|test@|noreply", re.I)
for skill in sorted(os.listdir(root)):
    base = os.path.join(root, skill); desc = ""; hits = {}
    for dp, _, fs in os.walk(base):
        for f in fs:
            p = os.path.join(dp, f); rel = os.path.relpath(p, base)
            try: t = open(p, encoding="utf-8").read()
            except Exception: continue
            if rel == "SKILL.md":
                m = re.search(r"description:\s*(.+)", t); desc = (m.group(1) if m else t[:200]).strip()[:240]
            for m in PAT.finditer(t):
                v = m.group(0).strip()
                if SKIP.search(v) or re.match(r"#[0-9a-f]{3,8}\b", v, re.I): continue
                hits.setdefault(v[:80], rel)
    print(f"## {skill}\n   desc: {desc}")
    strong = re.compile(r"atlassian|slack\.com|@|/Users/|/home/|C:|s3:|gs:|\.internal|\.corp|\.lan", re.I)
    for v, rel in sorted(hits.items(), key=lambda kv: not strong.search(kv[0]))[:25]: print(f"   - {v}   [{rel}]")
