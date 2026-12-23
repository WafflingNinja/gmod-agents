import pytest

from daemon import tools as T


def test_tool_names_unique_and_well_formed():
    names = [t["name"] for t in T.TOOLS]
    assert len(names) == len(set(names))
    for t in T.TOOLS:
        assert t["description"]
        p = t["parameters"]
        assert p["type"] == "object"
        for req in p.get("required", []):
            assert req in p["properties"]
        for spec in p["properties"].values():
            assert spec["type"] in ("string", "number", "integer", "boolean")


def test_required_tool_set_present():
    need = {"walk_to", "follow", "stop", "look_at", "jump", "say", "spawn_prop", "build", "weld", "rope",
            "freeze", "remove_prop", "equip", "attack", "flee", "use", "wait", "remember", "set_attitude"}
    assert need <= set(T.TOOLS_BY_NAME)


def test_openai_and_mcp_shapes():
    o = T.openai_tools()
    assert all(x["type"] == "function" and "parameters" in x["function"] for x in o)
    m = T.mcp_tools()
    assert all(set(x) == {"name", "description", "inputSchema"} for x in m)


@pytest.mark.parametrize("name, args, ok, expect", [
    ("say", {"text": "  hi  "}, True, {"text": "hi"}),
    ("say", {}, False, "missing"),
    ("say", {"text": ""}, False, "empty"),
    ("say", {"text": "x" * 500}, True, {"text": "x" * 240}),
    ("say", {"text": "!goto 0 0 0"}, False, "must not start"),
    ("say", {"text": "  /kick Bob"}, False, "must not start"),
    ("say", {"text": "hi! /x"}, True, {"text": "hi! /x"}),
    ("jump", {"times": "3"}, True, {"times": 3}),
    ("jump", {"times": 99}, True, {"times": 5}),
    ("follow", {"player": "Bob", "distance": "50"}, True, {"player": "Bob", "distance": 50.0}),
    ("equip", {"weapon": "bfg"}, False, "one of"),
    ("walk_to", {"target": "Bob", "run": "true"}, True, {"target": "Bob", "run": True}),
    ("walk_to", {"target": "Bob", "speed": 9}, True, {"target": "Bob"}),
    ("jump", {"times": True}, False, "number"),
    ("nope", {}, False, "unknown tool"),
    ("stop", None, True, {}),
    ("stop", [1], False, "object"),
])
def test_validate(name, args, ok, expect):
    got_ok, got = T.validate(name, args)
    assert got_ok is ok
    if ok:
        assert got == expect
    else:
        assert expect in got
