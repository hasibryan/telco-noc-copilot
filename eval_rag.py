"""How often does search find the right runbook? Compares four methods.

    python eval_rag.py

Don't edit a question because a method gets it wrong. Add new ones instead.
"""
import chromadb

from rag import hybrid_rank, keyword_rank, sync, vector_rank

QUESTIONS = [
    ("mains fail then battery low, site silent", "RB-01"),
    ("grid outage, backup ran out", "RB-01"),
    ("when should I send a generator?", "RB-01"),
    ("ETH_LINK_DOWN on parent, HEARTBEAT_LOST on site, no power alarm", "RB-02"),
    ("backhaul broken between two sites", "RB-02"),
    ("many sites lost at once behind one hub, batteries fine", "RB-02"),
    ("how do I locate the break in the cable?", "RB-02"),
    ("PRB 100%, throughput dropped from 27 to 6 Mbps, no alarms", "RB-03"),
    ("slow internet in the evening during a concert", "RB-03"),
    ("too many users on one sector", "RB-03"),
    ("UL interference -100 dBm, usual -113, drop rate up, PRB normal", "RB-04"),
    ("calls keep dropping but traffic is normal", "RB-04"),
    ("illegal repeater near the site", "RB-04"),
    ("HIGH_TEMP alarm active for three hours", "RB-05"),
    ("cabinet overheating, fan broken", "RB-05"),
    ("cell on air with zero users and no alarm", "RB-06"),
    ("cell looks healthy but nobody connects to it", "RB-06"),
    ("traffic vanished on one sector, neighbours busier than usual", "RB-06"),
]
# Written after the results above were known, but before hybrid search was first run.
FRESH = [
    ("electricity went out and the UPS is nearly empty", "RB-01"),
    ("rectifier output after commercial supply returned", "RB-01"),
    ("optical line severed by road works", "RB-02"),
    ("port to child site down for an hour, child not answering", "RB-02"),
    ("video buffering at the stadium", "RB-03"),
    ("utilisation near maximum every weekday evening", "RB-03"),
    ("noise floor raised on uplink, load unchanged", "RB-04"),
    ("someone is jamming our receiver", "RB-04"),
    ("air conditioner failed in the shelter", "RB-05"),
    ("equipment too hot", "RB-05"),
    ("sector stopped taking traffic but shows no fault", "RB-06"),
    ("cell might be barred after a parameter change", "RB-06"),
]
OFF_TOPIC = ["how do I reset my email password", "customer wants a refund for roaming charges",
             "best restaurant in Dhaka"]


def sections(text):
    """Split a runbook at its **bold** headings. Each piece keeps the title, because
    'Send a generator' alone doesn't say which fault it belongs to."""
    title, *blocks = text.strip().split("\n\n")
    pieces = []
    for block in blocks:
        if block.startswith("**") or not pieces:
            pieces.append(block)
        else:
            pieces[-1] += "\n\n" + block
    return [f"{title.lstrip('# ')}\n{piece}" for piece in pieces]


def main():
    client = chromadb.EphemeralClient(settings=chromadb.Settings(anonymized_telemetry=False))
    whole, *_ = sync(client, "whole")
    split, *_ = sync(client, "sections", split=sections)
    methods = {"keywords": keyword_rank,
               "vectors, whole runbooks": lambda q: vector_rank(whole, q),
               "vectors, by section": lambda q: vector_rank(split, q),
               "hybrid (used by agent)": lambda q: hybrid_rank(whole, q)}
    for title, questions in (("first set", QUESTIONS), ("fresh set", FRESH)):
        print(f"\n{title + f', {len(questions)} questions':28}{'top 1':>8}{'top 2':>8}")
        for name, method in methods.items():
            places = [[rb for rb, _ in method(q)].index(want) + 1 if want in dict(method(q)) else 99
                      for q, want in questions]
            print(f"{name:28}{sum(p == 1 for p in places):8}{sum(p <= 2 for p in places):8}")
            for (q, want), p in zip(questions, places):
                if p > 2:
                    print(f"    not in top 2: {want} for '{q}'")
    print("\nclosest distance (0 = same meaning)")
    for label, questions in (("on topic ", [q for q, _ in QUESTIONS + FRESH]), ("off topic", OFF_TOPIC)):
        nearest = sorted(vector_rank(whole, q)[0][1] for q in questions)
        print(f"  {label}: {nearest[0]:.2f} to {nearest[-1]:.2f}")


if __name__ == "__main__":
    main()
