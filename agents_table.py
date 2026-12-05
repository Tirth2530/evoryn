"""Print the markdown table of every EVORYN agent (name, skill, address) for the README / submission.

    python agents_table.py >> AGENTS.md
Addresses are derived from EVORYN_SEED_PREFIX, so run this with the same .env you deploy with.
"""
from uagents_core.identity import Identity

from evoryn import config, store
from evoryn.agents.infra import INFRA
from evoryn.agents.specialists import SPECIALISTS

rows = [("EVORYN", "evoryn", "Front door in ASI:One")]
rows += [(s.name, s.skill, s.tagline) for s in INFRA + SPECIALISTS]
print("| Agent | Skill | Address | Job |\n|---|---|---|---|")
for name, skill, job in rows:
    addr = Identity.from_seed(f"{config.SEED_PREFIX}:{skill}", 0).address
    print(f"| {name} | `{skill}` | `{addr}` | {job} |")
gen = [a for a in store.agents() if a["generated"]]
if gen:
    print("\n**Built by Genesis**\n\n| Agent | Skill | Address |\n|---|---|---|")
    for a in gen:
        print(f"| {a['name']} | `{a['skill']}` | `{a['address']}` |")
