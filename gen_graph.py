# © 2026 Sabino Gervasio · os.getenv("GMAIL_USER", "your@email.com") · ${GUMROAD_USERNAME}.gumroad.com
# Data: 2026-04-28 | Progetto: radiOOracle / SportsOracle_Ultra
# Tutti i diritti riservati — All rights reserved.
import os
import sys, re, json
sys.stdout.reconfigure(encoding="utf-8")
from pathlib import Path

vault = Path("os.getenv("USER_HOME", str(Path.home())) + "/Documents/Obsidian Vault")
pattern = re.compile(r'\[\[([^\]\|]+)(?:\|[^\]]+)?\]\]')

nodes = {}
edges = []
node_id = {}

def get_id(name):
    clean = name.strip().replace("\\", "/")
    if clean not in node_id:
        node_id[clean] = len(node_id)
    return node_id[clean]

SKIP = ("Claude Memory/feedback", "Claude Memory/project", "Claude Memory/modules")

for f in sorted(vault.rglob("*.md")):
    rel = f.relative_to(vault).as_posix()
    if any(rel.startswith(s) for s in SKIP):
        continue
    name = f.stem
    fid = get_id(rel)

    if "Amazon KDP" in rel:       cat = "kdp"
    elif "Knowledge Base" in rel: cat = "kb"
    elif "LLM Wiki" in rel:       cat = "wiki"
    elif "Social/" in rel:        cat = "social"
    elif "Gumroad/" in rel:       cat = "gumroad"
    elif "Progetti/" in rel:      cat = "progetti"
    elif "Daily Briefing" in rel or "News " in rel: cat = "news"
    elif "Claude Memory" in rel:  cat = "memory"
    elif rel in ("00 - Dashboard.md", "01 - Pipeline.md"): cat = "hub"
    else: cat = "other"

    nodes[fid] = {"id": fid, "label": name[:35], "cat": cat, "path": rel}

    try:
        text = f.read_text(encoding="utf-8", errors="ignore")
        for link in pattern.findall(text):
            link = link.strip()
            target_id = None
            exact = vault / (link + ".md")
            if exact.exists():
                target_id = get_id((link + ".md"))
            else:
                for ff in vault.rglob("*.md"):
                    frel = ff.relative_to(vault).as_posix()
                    if ff.stem == link or frel.replace(".md", "") == link:
                        target_id = get_id(frel)
                        break
            if target_id is not None and target_id != fid:
                edges.append({"from": fid, "to": target_id})
    except Exception:
        pass

for e in edges:
    for k in ("from", "to"):
        if e[k] not in nodes:
            nodes[e[k]] = {"id": e[k], "label": "?", "cat": "other", "path": ""}

print(f"Nodes: {len(nodes)} | Edges: {len(edges)}")
out = {"nodes": list(nodes.values()), "edges": edges}
Path("os.getenv("ORACLE_DIR", str(Path.home() / "SportsOracle_Ultra"))/variables/vault_graph.json").write_text(
    json.dumps(out), encoding="utf-8"
)
print("Saved vault_graph.json")
