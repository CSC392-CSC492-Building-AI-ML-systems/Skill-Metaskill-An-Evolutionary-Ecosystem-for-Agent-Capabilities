"""generalize and personalize do not follow Windows junctions (#75): a junction in a skill or
a generalized bundle is skipped and reported like a symlink, and nothing under it is read or
written. Any system stands one in by telling links.py that a folder is a junction; on
Windows, real ones made with `mklink /J`."""

import json
import os
import subprocess
import sys

import pytest

from metaskill import links
from metaskill.generalize import generalize_skill
from metaskill.generalize.inventory import InventoryError, SkipReason, load_inventory
from metaskill.personalize import SKILL_DIR, personalize_skill
from metaskill.personalize.config import PersonalizeError, load_json
from metaskill.personalize.validate import check_output_dir

windows_only = pytest.mark.skipif(sys.platform != "win32", reason="Windows junctions")
SECRET = "Reach dana.reyes@example.org about {{config.outside_only}}\n"
SCHEMA = {"type": "object", "required": ["host"], "additionalProperties": False,
          "properties": {"host": {"type": "string"}}}


def outside_folder(root):
    outside = root / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text(SECRET, encoding="utf-8")
    return outside


def make_skill(root):
    skill = root / "skill"
    skill.mkdir()
    (skill / "SKILL.md").write_text("---\nname: s\ndescription: d\n---\n# S\n", encoding="utf-8")
    return skill


def make_bundle(root):
    bundle = root / "bundle"
    template = bundle / "generalized-skill"
    template.mkdir(parents=True)
    (template / "SKILL.md").write_text("Deploy to {{config.host}}\n", encoding="utf-8")
    (bundle / "config.schema.json").write_text(json.dumps(SCHEMA), encoding="utf-8")
    config = root / "config.json"
    config.write_text(json.dumps({"host": "example.com"}), encoding="utf-8")
    return bundle, config


def check_inventory(skill):
    inventory = load_inventory(skill)
    assert [f.path for f in inventory.files] == ["SKILL.md"]
    assert [(s.path, s.reason) for s in inventory.skipped] == [("ref", SkipReason.SYMLINK)]


def check_generalize(skill, out):
    # Detection only for now ("partial", pipeline.py): the outside file's email address
    # was what it found before.
    result = generalize_skill(skill, out)
    assert result["counts"]["files_scanned"] == 1 and result["counts"]["files_skipped"] == 1
    assert result["counts"]["findings"] == 0
    assert "skipped files: 1 symlink" in result["warnings"]


def check_personalize(bundle, config, out):
    result = personalize_skill(bundle, config, out)
    assert result["status"] == "ok"
    assert not (out / SKILL_DIR / "ref").exists()
    assert "ref: symlink skipped, not followed" in result["warnings"]
    assert "outside_only" not in json.dumps(result)


# --- Any system: a folder stood in for a junction ------------------------------------------


@pytest.fixture
def pretend(monkeypatch):
    """Folders named `ref` are junctions, as links.py sees them."""
    monkeypatch.setattr(links, "_isjunction", lambda p: os.path.basename(p) == "ref")


def test_generalize_skips_a_junction(tmp_path, pretend):
    skill = make_skill(tmp_path)
    (skill / "ref").mkdir()
    (skill / "ref" / "secret.txt").write_text(SECRET, encoding="utf-8")
    check_inventory(skill)
    check_generalize(skill, tmp_path / "out")


def test_personalize_skips_a_junction(tmp_path, pretend):
    bundle, config = make_bundle(tmp_path)
    (bundle / "generalized-skill" / "ref").mkdir()
    (bundle / "generalized-skill" / "ref" / "secret.txt").write_text(SECRET, encoding="utf-8")
    check_personalize(bundle, config, tmp_path / "out")


def test_a_skill_or_template_that_is_a_junction_is_refused(tmp_path, monkeypatch):
    skill = make_skill(tmp_path)
    bundle, config = make_bundle(tmp_path)
    junctions = {os.path.normcase(str(skill)), os.path.normcase(str(bundle / "generalized-skill"))}
    monkeypatch.setattr(links, "_isjunction", lambda p: os.path.normcase(str(p)) in junctions)
    with pytest.raises(InventoryError, match="symlink"):
        load_inventory(skill)
    result = personalize_skill(bundle, config, tmp_path / "out")
    assert result["status"] == "error" and "through a symlink" in result["error"]


def test_a_junction_as_the_output_or_config_is_refused(tmp_path, monkeypatch):
    bundle, config = make_bundle(tmp_path)
    out = tmp_path / "out"
    out.mkdir()
    monkeypatch.setattr(links, "_isjunction",
                        lambda p: os.path.normcase(str(p)) in {os.path.normcase(str(out)),
                                                               os.path.normcase(str(config))})
    with pytest.raises(PersonalizeError, match="through a symlink"):
        check_output_dir(out, bundle)
    with pytest.raises(PersonalizeError, match="refusing to read a symlink"):
        load_json(config, "config")


def test_a_folder_reached_through_a_link_is_still_read(tmp_path, monkeypatch):
    # Only links inside the skill or template count: one above it is how it was reached.
    base = tmp_path / "linked-parent"
    base.mkdir()
    monkeypatch.setattr(links, "_isjunction", lambda p: os.path.basename(p) == "linked-parent")
    skill = make_skill(base)
    assert [f.path for f in load_inventory(skill).files] == ["SKILL.md"]
    bundle, config = make_bundle(base)
    assert personalize_skill(bundle, config, tmp_path / "out")["status"] == "ok"


# --- Windows: real junctions ----------------------------------------------------------------


def mklink(link, target):
    subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], check=True,
                   capture_output=True)


@pytest.fixture
def junctions(tmp_path):
    """The issue's reproducer: `ref`, a junction to a folder outside, in a skill and in a
    generalized bundle."""
    outside = outside_folder(tmp_path)
    skill = make_skill(tmp_path)
    bundle, config = make_bundle(tmp_path)
    made = [skill / "ref", bundle / "generalized-skill" / "ref"]
    for link in made:
        mklink(link, outside)
    yield skill, bundle, config
    for link in made:
        os.rmdir(link)  # the junction only, so cleanup never reaches through it


@windows_only
def test_generalize_does_not_read_through_a_real_junction(junctions, tmp_path):
    skill, _, _ = junctions
    assert not (skill / "ref").is_symlink()  # why is_symlink() was not enough
    check_inventory(skill)
    check_generalize(skill, tmp_path / "generalized")


@windows_only
def test_personalize_does_not_copy_through_a_real_junction(junctions, tmp_path):
    _, bundle, config = junctions
    check_personalize(bundle, config, tmp_path / "personalized")
