"""Tour 09: embed a Vanta policy in a Python host.

From the repository root:  make embed && python3 examples/tour/09_embed_policy.py

The source is compiled once, verified by the native VVM, then invoked many
times. Each call gets fresh state and its own step/memory budget, and only
scalar values (int, float, bool, str, None) cross the boundary.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from vanta.embed import EmbedError, Limits, Program  # noqa: E402

POLICY = """
fn rateLimit(plan: String, requestsThisMinute: Int) -> Bool {
    let limits: SortedMap[String, Int] = sortedMap(["free", "pro", "team"], [10, 100, 1000]);
    match sortedMapFind(limits, plan) {
        Some(cap) { return requestsThisMinute < cap; }
        None { return false; }
    }
}

fn riskScore(amount: Int, newDevice: Bool, countryMismatch: Bool) -> Int {
    var score = 0;
    if amount > 1000 { score = score + 40; }
    if newDevice { score = score + 25; }
    if countryMismatch { score = score + 35; }
    return score;
}

fn spin(n: Int) -> Int {
    var i = 0;
    while i < n { i = i + 1; }
    return i;
}

fn main() {}
"""

with Program.compile(POLICY) as policy:
    for plan, used in (("free", 3), ("free", 10), ("pro", 99), ("enterprise", 1)):
        allowed = policy.invoke("rateLimit", plan, used, limits=Limits(steps=10_000)).value
        print(f"rateLimit({plan!r}, {used}) -> {allowed}")

    print("riskScore ->", policy.invoke("riskScore", 2500, True, False).value)

    # A runaway or hostile computation is stopped by its budget, not by the host.
    try:
        policy.invoke("spin", 10_000_000, limits=Limits(steps=1_000))
    except EmbedError as exc:
        print("spin stopped:", exc)
