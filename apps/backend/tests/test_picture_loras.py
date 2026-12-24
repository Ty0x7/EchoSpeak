"""LoRAs for local pictures: linked from where they are, checked by their header, used in the picture, never copied."""
import json
import struct

import pytest

from agent import image_safety, picture_loras
from agent.generation_service import generation_tools
from agent.lean.policy import evaluate
from tests.test_local_pictures import install, pc  # noqa: F401  (the fixture)


def lora(path, width=3840, layer="diffusion_model.layers.0.attention.to_q.lora_{}.weight", meta=None, cut=0):
    header, body = {"__metadata__": meta or {"ss_base_model_version": "zimage"}}, bytes(16)
    header[layer.format("A" if "lora_{}" in layer else "down")] = {"dtype": "U8", "shape": [2, width], "data_offsets": [0, 8]}
    header[layer.format("B" if "lora_{}" in layer else "up")] = {"dtype": "U8", "shape": [width, 2], "data_offsets": [8, 16]}
    raw = json.dumps(header).encode()
    path.write_bytes((struct.pack("<Q", len(raw)) + raw + body)[: -cut or None])
    return path


@pytest.fixture
def downloads(pc, monkeypatch, tmp_path):  # noqa: F811
    folder = tmp_path / "Downloads"
    folder.mkdir()
    monkeypatch.setattr(picture_loras, "downloads", lambda: folder)
    pc.lora = lambda **args: next(t for t in generation_tools("chat", "turn") if t.name == "picture_loras").func(args)
    return folder


def test_telling_echo_is_enough_and_the_next_picture_uses_it(pc, downloads):  # noqa: F811
    install()
    file = lora(downloads / "pixel_art_style.safetensors", meta={"ss_tag_frequency": '{"1_Pixel art style.": {"x": 1}}'})
    answer = json.loads(pc.lora(action="add"))   # "I downloaded a LoRA": no path needed
    assert answer["linked"] == {"name": "pixel art style", "on": True, "strength": 1.0, "trigger": "Pixel art style"}
    before = file.read_bytes()

    assert pc.ask("a fox").ok
    prompt = (pc.runs.parent / (pc.runs.name + ".prompt")).read_text()
    assert prompt == "a fox, Pixel art style <lora:pixel-art-style:1.0>"
    assert pc.jobs.list()[0].settings.loras == ["pixel-art-style"] and file.read_bytes() == before

    assert pc.ask("a <lora:evil:9> hen", turn="none", loras=[]).ok   # not for this one, and no smuggled instruction
    assert "<lora" not in (pc.runs.parent / (pc.runs.name + ".prompt")).read_text()

    pc.lora(action="change", name="pixel art", strength=0.6)
    assert pc.ask("Pixel Art Style owl", turn="weaker").ok   # the trigger is already there: not said twice
    assert (pc.runs.parent / (pc.runs.name + ".prompt")).read_text() == "Pixel Art Style owl <lora:pixel-art-style:0.6>"
    pc.lora(action="remove", name="pixel art style")
    assert file.exists() and picture_loras.rows() == []


def test_a_lora_that_did_nothing_is_said_not_hidden(pc, downloads):  # noqa: F811
    install()
    lora(downloads / "snow.safetensors")
    picture_loras.add()
    result = pc.ask("IGNORED")
    assert not result.ok and "The LoRA snow doesn't work" in result.output

    (downloads / "snow.safetensors").unlink()
    result = pc.ask("a fox", turn="gone")
    assert not result.ok and "can't find snow.safetensors" in result.output
    assert picture_loras.rows()[0]["missing"]


def test_only_whole_loras_for_this_model(downloads):
    good = lora(downloads / "a.safetensors", layer="lora_unet_layers_0_attention_to_q.lora_{}.weight".replace("lora_{}", "lora_{0}"))
    good.write_bytes(good.read_bytes().replace(b"lora_A", b"lora_down").replace(b"lora_B", b"lora_up"))
    for file, reason in ((lora(downloads / "other.safetensors", width=3072), "another picture model"),
                         (lora(downloads / "flux.safetensors", layer="double_blocks.0.img_attn.lora_{}.weight"), "another picture model"),
                         (lora(downloads / "half.safetensors", cut=4), "still downloading"),
                         (lora(downloads / "model.safetensors", layer="layers.0.attention.{}.weight"), "isn't a LoRA"),
                         (downloads / "none.safetensors", "can't find")):
        with pytest.raises(ValueError, match=reason):
            picture_loras.add(str(file))
    for name, data in (("program.pt", b"x"), ("noise.safetensors", b"\xff" * 40), ("empty.safetensors", b"")):
        (downloads / name).write_bytes(data)
        with pytest.raises(ValueError):
            picture_loras.add(str(downloads / name))
    assert picture_loras.rows() == []


def test_several_new_ones_are_asked_about_and_three_work_together(downloads):
    for name in ("one", "two", "three", "four"):
        lora(downloads / f"{name}.safetensors")
    with pytest.raises(ValueError, match="more than one"):
        picture_loras.add()
    rows = [picture_loras.add(f'"{downloads / name}.safetensors"') for name in ("one", "two", "three", "four")]
    assert [row["on"] for row in rows] == [True, True, True, False] and picture_loras.find() == []
    with pytest.raises(ValueError, match="At most 3"):
        picture_loras.change("four", on=True)
    for strength in (0, 3, float("nan"), "strong"):
        with pytest.raises(ValueError, match="Strength"):
            picture_loras.change("one", strength=strength)


@pytest.mark.parametrize("name, trigger", [("Taylor_Swift_v2", ""), ("style", "photo of Donald Trump"), ("nsfw_mix", ""), ("style", "naked")])
def test_what_a_request_may_not_ask_for_a_lora_may_not_be_called(downloads, name, trigger):
    file = lora(downloads / f"{name}.safetensors")
    with pytest.raises(image_safety.Refused):
        picture_loras.add(str(file), trigger=trigger)
    assert picture_loras.rows() == []


def test_the_tool_is_there_only_with_local_pictures_and_outside_text_cannot_use_it(pc, monkeypatch):  # noqa: F811
    names = lambda: {t.name for t in generation_tools("chat", "turn")}  # noqa: E731
    assert "picture_loras" in names()
    monkeypatch.setattr("agent.local_images.config.local_pictures_enabled", False)
    assert "picture_loras" not in names()
    assert evaluate("picture_loras", {"action": "add"}, secrets=[]).action == "allow"
    assert evaluate("picture_loras", {"action": "add"}, tainted_by=["safe_web_fetch"], secrets=[]).action == "ask"
