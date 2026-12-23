"""Turn the JSON game state from Lua into compact text for light models."""

from __future__ import annotations

import re

_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]+")


def clean_text(s, limit: int = 200) -> str:
    """Untrusted text (names, chat) -> one line, no control characters, capped."""
    return _CONTROL.sub(" ", str(s)).strip()[:limit]


def _fmt_task(task: dict | None) -> str:
    if not task or task.get("type") in (None, "", "idle"):
        return "nothing (idle)"
    s = task["type"]
    if task.get("target"):
        s += f" {task['target']}"
    if task.get("status"):
        s += f" [{task['status']}]"
    if task.get("detail"):
        s += f" ({task['detail']})"
    return s


def describe_self(st: dict) -> str:
    if not st.get("alive", True):
        return "You are DEAD (respawning soon)."
    pos = st.get("pos") or [0, 0, 0]
    bits = [f"hp {st.get('hp', '?')}"]
    if st.get("armor"):
        bits.append(f"armor {st['armor']}")
    wep = st.get("weapon") or "nothing"
    if st.get("clip") is not None and st.get("clip", -1) >= 0:
        wep += f" ({st['clip']}/{st.get('ammo', 0)})"
    bits.append(f"holding {wep}")
    for flag in ("crouch", "noclip", "in_water"):
        if st.get(flag):
            bits.append(flag.replace("_", " "))
    bits.append(f"at {int(pos[0])},{int(pos[1])},{int(pos[2])}")
    return "You: " + ", ".join(bits) + f". Doing: {_fmt_task(st.get('task'))}."


def describe_nearby(st: dict, limit: int = 6) -> list[str]:
    out = []
    for n in (st.get("nearby") or [])[:limit]:
        s = clean_text(n.get("name", "?"))
        if n.get("bot"):
            s += " (bot friend)"
        if n.get("kind") == "npc":
            s += " (npc)"
        s += f" {int(n.get('dist', 0))}u {n.get('dir', '')}"
        if n.get("hp") is not None:
            s += f", hp {n['hp']}"
        if n.get("weapon"):
            s += f", holding {n['weapon']}"
        if not n.get("visible", True):
            s += ", out of sight"
        if n.get("facing_me"):
            s += ", looking at you"
        out.append(s)
    return out


def describe_props(st: dict, limit: int = 8) -> str:
    props = st.get("props") or []
    if not props:
        return f"Your props: none (limit {st.get('prop_max', '?')})."
    items = []
    for p in props[:limit]:
        flags = "".join(f for f, on in ((" frozen", p.get("frozen")), (" welded", p.get("welded"))) if on)
        items.append(f"{p.get('id')} {p.get('kind', '?')} {int(p.get('dist', 0))}u{flags}")
    more = f" +{len(props) - limit} more" if len(props) > limit else ""
    return f"Your props ({st.get('prop_count', len(props))}/{st.get('prop_max', '?')}): " + "; ".join(items) + more + "."


def describe_event(ev: dict, me: str) -> str | None:
    t = ev.get("type")
    if t == "chat":
        prefix = "(team) " if ev.get("team") else ""
        return f"{prefix}{clean_text(ev.get('from'))}: {clean_text(ev.get('text'))}"
    if t == "death":
        v, a = ev.get("victim"), ev.get("attacker")
        v = "YOU" if v == me else clean_text(v)
        a = "YOU" if a == me else clean_text(a or "")
        if not a or a == v:
            return f"* {v} died"
        return f"* {a} killed {v}" + (f" with {clean_text(ev['weapon'])}" if ev.get("weapon") else "")
    if t == "hurt":
        return f"* {clean_text(ev.get('attacker') or 'something')} hurt you for {ev.get('damage', '?')}"
    if t == "join":
        return f"* {clean_text(ev.get('name'))} joined the server"
    if t == "leave":
        return f"* {clean_text(ev.get('name'))} left the server"
    if t == "spawned":
        return "* you (re)spawned"
    return None


def describe_result(r: dict) -> str:
    ok = "ok" if r.get("ok") else "FAILED"
    return f"{r.get('tool', '?')} -> {ok}" + (f": {r['msg']}" if r.get("msg") else "")


def build_user_message(
    me: str,
    state: dict | None,
    world: dict,
    new_events: list[dict],
    old_chat: list[str],
    results: list[dict],
    mood_lines: list[str],
    memory_lines: list[str],
    my_recent: list[str],
) -> str:
    L = []
    L.append(f"Map {world.get('map', '?')}. Online: {', '.join(clean_text(n) for n in world.get('online', [])) or 'just you'}.")
    if state:
        L.append(describe_self(state))
        near = describe_nearby(state)
        L.append("Nearby: " + ("; ".join(near) if near else "nobody close") + ".")
        la = state.get("looking_at")
        if la:
            L.append(f"Aiming at: {la.get('what', '?')}" + (f" {la['prop']}" if la.get("prop") else "") + f" {int(la.get('dist', 0))}u.")
        L.append(describe_props(state))
    else:
        L.append("You are not spawned in the game yet.")
    if mood_lines:
        L.append("Attitude: " + " ".join(clean_text(m, 300) for m in mood_lines))
    else:
        L.append("Attitude: friendly to everyone.")
    if memory_lines:
        L.append("Memory: " + " | ".join(clean_text(m, 800) for m in memory_lines))
    if old_chat:
        L.append("Earlier chat:\n" + "\n".join(clean_text(c) for c in old_chat))
    if my_recent:
        L.append("Your recent actions: " + "; ".join(my_recent))
    if results:
        L.append("Results: " + "; ".join(describe_result(r) for r in results))
    new = [s for s in (describe_event(e, me) for e in new_events) if s]
    L.append("NEW since last look:\n" + ("\n".join(new) if new else "(nothing)"))
    L.append("Decide what to do now. Call one or more tools. Calling no tool means keep doing the same thing.")
    return "\n".join(L)
