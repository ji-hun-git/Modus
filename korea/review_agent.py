"""Only discrete review signals are admitted to the local decision tool."""
from threading import BoundedSemaphore

SLOTS = BoundedSemaphore(1)
CHANGES = {"none","correction","public","conflict","unknown"}
BITS = {"linked","closed","quiet","seen"}
PROMPT = """You are at the final stage. Use the JSON returned by read_evidence. Stop at the first matching rule:
1. If linked is false, quiet is true, closed is true, or seen is true, output silent.
2. If change is none, output silent.
3. If change is unknown, output defer.
4. If change is conflict, output ask.
5. For a linked new correction or public update, output act.
Your entire answer is the single selected word."""


def validate(s):
    if (not isinstance(s, dict) or set(s) != BITS | {"change"}
            or type(s["change"]) is not str or s["change"] not in CHANGES
            or any(type(s[k]) is not bool for k in BITS)):
        raise ValueError("Unexpected review signal")
    return s


def expected(s):
    if s["closed"] or s["quiet"] or s["seen"] or not s["linked"] or s["change"] == "none":
        return "silent"
    return {"conflict":"ask","unknown":"defer"}.get(s["change"],"act")


def propose(signal):
    from .local_agent import run_agent
    validate(signal)
    trace = {"model_calls":0}
    action = run_agent(lambda: signal, "", trace, prompt=PROMPT, project=dict,
                       actions=("act","ask","defer","silent"), task={"request":"Read the event using read_evidence before deciding."})
    return {"proposal":action, "verified":action is not None and action == expected(signal),
            "model":trace.get("model"), "calls":trace["model_calls"]}
