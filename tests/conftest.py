import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from daemon.config import parse_config  # noqa: E402


class FakeClock:
    def __init__(self, t: float = 1000.0):
        self.t = t

    def __call__(self) -> float:
        return self.t

    def advance(self, dt: float) -> None:
        self.t += dt


@pytest.fixture
def clock():
    return FakeClock()


@pytest.fixture
def make_cfg(tmp_path):
    """Build a Config from a dict, with personality files in tmp_path."""

    def _make(bots=None, **top):
        (tmp_path / "p.md").write_text("Personality: test bot.", encoding="utf-8")
        (tmp_path / "base.md").write_text("Base rules.", encoding="utf-8")
        raw = {
            "data_dir": str(tmp_path / "data"),
            "base_prompt": "base.md",
            "providers": {"mock": {"type": "mock"}},
            "defaults": {"think_interval": 0.05, "idle_interval": 60, "min_think_gap": 0.0,
                         "typing_cps": 40, "chattiness": 0.0, "max_calls_per_minute": 600},
            "bots": bots or [{"id": "alex", "name": "alex", "personality": "p.md", "provider": "mock"}],
        }
        raw.update(top)
        return parse_config(raw, tmp_path)

    return _make


def bot_state(name="alex", **kw):
    st = {"name": name, "alive": True, "hp": 100, "armor": 0, "pos": [0, 0, 0], "yaw": 0,
          "weapon": "physgun", "weapons": ["physgun", "toolgun"], "task": {"type": "idle"},
          "nearby": [{"name": "Human", "kind": "player", "dist": 150, "dir": "ahead", "hp": 100,
                      "weapon": "crowbar", "visible": True, "facing_me": True, "bot": False}],
          "props": [], "prop_count": 0, "prop_max": 30}
    st.update(kw)
    return st
