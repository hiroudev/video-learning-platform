"""The video tools (tools/videos): pure parts only; rendering needs a browser and a speech engine."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools" / "videos"))

import demo_content  # noqa: E402
import make_guide  # noqa: E402


def test_merge_boxes_joins_neighbours_only():
    boxes = [(0, 0, 100, 50), (120, 0, 100, 50), (600, 600, 10, 10)]
    assert make_guide.merge_boxes(boxes) == [(0, 0, 220, 50), (600, 600, 10, 10)]


def test_demo_plan_keeps_cues_inside_scenes():
    for v in demo_content.VIDEOS:
        scenes, total = demo_content.plan(v)
        assert len(scenes) == len(v["scenes"])
        end = 0
        for sc in scenes:
            assert sc["startFrame"] == end
            for seg in sc["segments"]:
                assert seg["startFrame"] + seg["durationFrames"] <= sc["durationFrames"]
            end += sc["durationFrames"]
        assert abs(end / demo_content.c.FPS - total) < 0.05


def test_demo_content_is_marked_as_sample():
    for v in demo_content.VIDEOS:
        assert v["id"].startswith("sample-")
        assert "サンプル" in v["title"]
