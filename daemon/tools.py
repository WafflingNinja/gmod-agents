"""Tool schemas the model can call, plus a small JSON-schema-subset validator.

The same list is sent to OpenAI-compatible providers, the mock provider and
the MCP server. Tools in DAEMON_ONLY are handled inside the daemon and never
sent to Lua.
"""

from __future__ import annotations

from .summary import clean_text

TARGET_DESC = (
    "Player name (partial ok), '#N' for one of your props, 'x,y,z' world coords, "
    "'looking' (what you are aiming at) or 'random' (somewhere nearby)."
)

PROP_KINDS = [
    "crate", "barrel", "blue_barrel", "chair", "table", "couch", "fridge", "door",
    "melon", "tire", "plate_small", "plate", "plate_big", "plate_long", "block",
    "block_big", "wedge", "pipe", "lamp", "bathtub", "dumpster", "car", "tnt",
    "cube_tiny", "beam", "slab", "sphere", "cone", "disc", "tube",
]
STRUCTURES = ["wall", "tower", "ramp", "platform", "fort", "stairs", "bridge", "tnt_box"]
WEAPONS = [
    "physgun", "toolgun", "camera", "crowbar", "stunstick", "pistol", "357",
    "smg", "ar2", "ak47", "shotgun", "crossbow", "rpg", "grenade", "slam", "fists", "gravgun",
]
GESTURES = ["wave", "agree", "disagree", "laugh", "salute", "cheer", "dance", "bow", "becon", "robot", "zombie", "muscle"]

TOOLS: list[dict] = [
    {"name": "walk_to", "description": "Walk (or run) to a target and stop there.",
     "parameters": {"type": "object", "properties": {
         "target": {"type": "string", "description": TARGET_DESC},
         "run": {"type": "boolean", "description": "Sprint instead of walk."}},
         "required": ["target"]}},
    {"name": "follow", "description": "Keep following a player until told otherwise.",
     "parameters": {"type": "object", "properties": {
         "player": {"type": "string"},
         "distance": {"type": "number", "minimum": 40, "maximum": 800, "description": "Stay this far away (units, default 120)."}},
         "required": ["player"]}},
    {"name": "stop", "description": "Stop moving/following/attacking/building. Stand still.",
     "parameters": {"type": "object", "properties": {}}},
    {"name": "look_at", "description": "Turn to look at a target for a few seconds.",
     "parameters": {"type": "object", "properties": {
         "target": {"type": "string", "description": TARGET_DESC},
         "seconds": {"type": "number", "minimum": 0.5, "maximum": 30}},
         "required": ["target"]}},
    {"name": "jump", "description": "Jump (optionally several times).",
     "parameters": {"type": "object", "properties": {
         "times": {"type": "integer", "minimum": 1, "maximum": 5}}}},
    {"name": "crouch", "description": "Crouch for some seconds.",
     "parameters": {"type": "object", "properties": {
         "seconds": {"type": "number", "minimum": 0.2, "maximum": 10}}}},
    {"name": "say", "description": "Type a message in the in-game text chat. Short, casual, like a real player.",
     "parameters": {"type": "object", "properties": {
         "text": {"type": "string", "minLength": 1, "maxLength": 240},
         "team": {"type": "boolean"}},
         "required": ["text"]}},
    {"name": "gesture", "description": "Play an emote / taunt animation.",
     "parameters": {"type": "object", "properties": {
         "name": {"type": "string", "enum": GESTURES}}, "required": ["name"]}},
    {"name": "spawn_prop", "description": "Spawn one prop where you are looking (or near a target).",
     "parameters": {"type": "object", "properties": {
         "kind": {"type": "string", "enum": PROP_KINDS},
         "near": {"type": "string", "description": "Optional target to place it at/on. " + TARGET_DESC},
         "freeze": {"type": "boolean"}},
         "required": ["kind"]}},
    {"name": "build", "description": "Build a small structure in front of you, prop by prop (takes a few seconds). tnt_box = a cube full of TNT with an open lid. TNT is live: it explodes when shot.",
     "parameters": {"type": "object", "properties": {
         "structure": {"type": "string", "enum": STRUCTURES},
         "size": {"type": "integer", "minimum": 1, "maximum": 4}},
         "required": ["structure"]}},
    {"name": "build_design", "description": (
        "Build ANYTHING you can design yourself (house, robot, car, statue, letters, ship...) from up to 100 parts, welded into one thing that players can drag. "
        "Use it when a player asks for something that 'build' does not have. Make it recognisable, with colors. "
        "parts = 'kind x y z pitch yaw roll color' separated by ';'. Units: a player is 72 tall. x = away from you, y = left, "
        "z = height of the part's BOTTOM above the ground (0 = on the ground); x and y are the part's middle. Angles in degrees, "
        "color optional. Sizes (x,y,z unrotated): block_big 47 cube, block 24 cube, cube_tiny 12 cube, beam 12x95x12, "
        "slab 47x95x47, plate 95x95x3, plate_small 47x47x3, plate_long 47x190x3, plate_big 190x190x3, sphere 47, cone 47, "
        "disc 95x95x3, tube 47x47x95 (hollow), wedge 47, plus the other prop kinds. pitch 90 stands a plate up facing x; "
        "pitch 90 yaw 90 facing y. Colors: red orange yellow green blue purple pink brown black gray white cyan. "
        "Example: 'block_big 0 0 0 0 0 0 red; cone 0 0 47 0 0 0 green'")
     , "parameters": {"type": "object", "properties": {
         "name": {"type": "string", "maxLength": 40, "description": "What it is, e.g. 'house'."},
         "parts": {"type": "string", "minLength": 5, "maxLength": 8000}},
         "required": ["name", "parts"]}},
    {"name": "weld", "description": "Weld two of your props together ('#A', '#B').",
     "parameters": {"type": "object", "properties": {
         "a": {"type": "string"}, "b": {"type": "string", "description": "'#N' or 'world' to weld to the ground."}},
         "required": ["a", "b"]}},
    {"name": "rope", "description": "Tie a rope between two of your props.",
     "parameters": {"type": "object", "properties": {
         "a": {"type": "string"}, "b": {"type": "string"},
         "slack": {"type": "number", "minimum": 0, "maximum": 300}},
         "required": ["a", "b"]}},
    {"name": "freeze", "description": "Freeze (or unfreeze) one of your props, or 'all'.",
     "parameters": {"type": "object", "properties": {
         "prop": {"type": "string"}, "frozen": {"type": "boolean"}},
         "required": ["prop"]}},
    {"name": "remove_prop", "description": "Remove one of your props ('#N') or 'all' of them.",
     "parameters": {"type": "object", "properties": {"prop": {"type": "string"}}, "required": ["prop"]}},
    {"name": "equip", "description": "Switch to a weapon (spawns it for you if you don't have it).",
     "parameters": {"type": "object", "properties": {
         "weapon": {"type": "string", "enum": WEAPONS}}, "required": ["weapon"]}},
    {"name": "attack", "description": "Fight a player or NPC with your current weapon for a while.",
     "parameters": {"type": "object", "properties": {
         "target": {"type": "string", "description": "Player name, 'npc' for the nearest NPC, or an NPC class name like 'npc_zombie'."},
         "seconds": {"type": "number", "minimum": 1, "maximum": 60}},
         "required": ["target"]}},
    {"name": "flee", "description": "Run away from someone.",
     "parameters": {"type": "object", "properties": {
         "from": {"type": "string"}, "seconds": {"type": "number", "minimum": 1, "maximum": 30}},
         "required": ["from"]}},
    {"name": "use", "description": "Press USE (E) on what you are looking at (buttons, doors, seats).",
     "parameters": {"type": "object", "properties": {}}},
    {"name": "noclip", "description": "Toggle noclip flying (if the server allows it).",
     "parameters": {"type": "object", "properties": {"on": {"type": "boolean"}}, "required": ["on"]}},
    {"name": "wait", "description": "Do nothing new for a few seconds (keep current activity).",
     "parameters": {"type": "object", "properties": {
         "seconds": {"type": "number", "minimum": 1, "maximum": 60}}}},
    {"name": "remember", "description": "Save a short note to your long-term memory (about a player or event).",
     "parameters": {"type": "object", "properties": {
         "note": {"type": "string", "minLength": 1, "maxLength": 160},
         "player": {"type": "string"}},
         "required": ["note"]}},
    {"name": "set_attitude", "description": "Record how you feel about a player (use 'provoked' only if they were rude to you; 'calm' to forgive).",
     "parameters": {"type": "object", "properties": {
         "player": {"type": "string"}, "attitude": {"type": "string", "enum": ["calm", "provoked"]}},
         "required": ["player", "attitude"]}},
]

TOOLS_BY_NAME = {t["name"]: t for t in TOOLS}
DAEMON_ONLY = {"wait", "remember", "set_attitude"}

_PY_TYPES = {"string": str, "number": (int, float), "integer": int, "boolean": bool, "object": dict}


def openai_tools() -> list[dict]:
    return [{"type": "function", "function": t} for t in TOOLS]


def mcp_tools() -> list[dict]:
    return [{"name": t["name"], "description": t["description"], "inputSchema": t["parameters"]} for t in TOOLS]


def validate(name: str, args) -> tuple[bool, dict | str]:
    """Check args against the tool schema. Returns (True, cleaned_args) or (False, error)."""
    tool = TOOLS_BY_NAME.get(name)
    if tool is None:
        return False, f"unknown tool {name!r}"
    if args is None:
        args = {}
    if not isinstance(args, dict):
        return False, "arguments must be an object"
    schema = tool["parameters"]
    props = schema.get("properties", {})
    for req in schema.get("required", []):
        if req not in args:
            return False, f"{name}: missing required argument {req!r}"
    clean = {}
    for key, val in args.items():
        spec = props.get(key)
        if spec is None:
            continue  # light models invent args; drop them silently
        typ = _PY_TYPES[spec["type"]]
        if spec["type"] == "number" and isinstance(val, str):
            try:
                val = float(val)
            except ValueError:
                return False, f"{name}.{key} must be a number"
        if spec["type"] == "integer" and isinstance(val, (float, str)):
            try:
                val = int(float(val))
            except ValueError:
                return False, f"{name}.{key} must be an integer"
        if spec["type"] == "boolean" and isinstance(val, str) and val.lower() in ("true", "false"):
            val = val.lower() == "true"
        if isinstance(val, bool) and spec["type"] in ("number", "integer"):
            return False, f"{name}.{key} must be a number"
        if not isinstance(val, typ):
            return False, f"{name}.{key} must be {spec['type']}"
        if "enum" in spec and val not in spec["enum"]:
            return False, f"{name}.{key} must be one of {spec['enum']}"
        if spec["type"] in ("number", "integer"):
            val = max(spec.get("minimum", val), min(spec.get("maximum", val), val))
        if spec["type"] == "string":
            val = clean_text(val, 10_000)  # before the checks below, so they see what the game will see
            if len(val) < spec.get("minLength", 0):
                return False, f"{name}.{key} is empty"
            if name == "say" and key == "text" and val[0] in "!/":
                # chat-command addons (ULX, DarkRP...) would run it as a command
                return False, f"{name}.{key} must not start with '!' or '/'"
            val = val[: spec.get("maxLength", 200)]
        clean[key] = val
    return True, clean
