import copy
import json
from pathlib import Path

import pytest

from check_manifest import validate

ROOT = Path(__file__).resolve().parents[2]
REAL = ROOT / "skills" / "local-ai-art" / "assets" / "models.json"


def good_model(**over):
    m = {
        "id": "m1", "group": "g", "repo": "owner/repo", "path": "a/b.safetensors",
        "dest": "checkpoints/b.safetensors", "bytes": 10, "license": "apache-2.0",
        "license_url": "https://example.com/l", "kind": "checkpoint", "purpose": "test",
        "commercial_output": "yes", "license_summary": "Fine.", "default_for": ["anime"],
    }
    m.update(over)
    return m


def good_manifest(*models):
    return {"models": list(models) or [good_model()],
            "tiers": {"t": {"groups": ["g"]}}}


def test_real_manifest_valid():
    assert validate(json.loads(REAL.read_text(encoding="utf-8"))) == []


def test_good_manifest_valid():
    assert validate(good_manifest()) == []


def test_missing_field_reported():
    m = good_model()
    del m["license_summary"]
    errs = validate(good_manifest(m))
    assert any("m1" in e and "license_summary" in e for e in errs)


def test_duplicate_id_reported():
    errs = validate(good_manifest(good_model(), good_model()))
    assert any("duplicate" in e and "m1" in e for e in errs)


def test_non_commercial_default_rejected():
    m = good_model(commercial_output="restricted", default_for=["tabletop-map"])
    errs = validate(good_manifest(m))
    assert any("m1" in e and "commercial" in e for e in errs)


def test_anime_default_may_be_restricted():
    m = good_model(commercial_output="restricted", default_for=["anime"])
    assert validate(good_manifest(m)) == []


def test_denylisted_repo_rejected():
    for repo in ("tencent/Hunyuan3D-2.1", "briaai/RMBG-2.0"):
        errs = validate(good_manifest(good_model(repo=repo)))
        assert any("m1" in e and "deny" in e for e in errs), repo


def test_unknown_group_in_tier_rejected():
    man = good_manifest()
    man["tiers"]["t"]["groups"] = ["g", "nope"]
    assert any("nope" in e for e in validate(man))


def test_bad_dest_and_path_rejected():
    assert validate(good_manifest(good_model(dest="elsewhere/x.safetensors")))
    assert validate(good_manifest(good_model(path="x.ckpt")))


def test_non_safetensors_allowed_only_for_3d_with_note():
    m = good_model(kind="image_to_3d", path="x.ckpt", dest="3d/x.ckpt")
    assert validate(good_manifest(m))
    m["format_note"] = "upstream ships only .ckpt"
    assert validate(good_manifest(m)) == []


def test_zero_bytes_rejected():
    assert validate(good_manifest(good_model(bytes=0)))


def test_models_md_in_sync():
    import gen_models_md
    expected = gen_models_md.render(json.loads(REAL.read_text(encoding="utf-8")))
    on_disk = (ROOT / "skills" / "local-ai-art" / "references" / "models.md").read_bytes().decode("utf-8")
    assert on_disk == expected, "references/models.md is stale: run python scripts/gen_models_md.py"


def test_new_groups_present_and_image3d_tier():
    man = json.loads(REAL.read_text(encoding="utf-8"))
    groups = {m["group"] for m in man["models"]}
    assert {"paint", "control", "upscale", "cutout", "image3d"} <= groups
    assert man["tiers"]["image3d"]["groups"] == ["image3d"]
    assert man["tiers"]["image3d"]["min_vram_gb"] > 0


def test_no_group_or_tier_name_starts_with_a_digit():
    # PowerShell parses a bare 3d in `-Groups paint,3d` as the number 3, so names must not look like numbers.
    man = json.loads(REAL.read_text(encoding="utf-8"))
    names = {m["group"] for m in man["models"]} | set(man["tiers"])
    assert "3d" not in names
    assert not [n for n in names if n[:1].isdigit()]
    paint = [m for m in man["models"] if m["group"] == "paint"]
    assert paint and all(m["commercial_output"] == "yes" for m in paint)
    assert all("tabletop-map" in m["default_for"] and "tabletop-art" in m["default_for"] for m in paint)


def test_new_entries_record_sha256():
    man = json.loads(REAL.read_text(encoding="utf-8"))
    for m in man["models"]:
        if m["group"] in ("paint", "control", "upscale", "cutout", "image3d"):
            assert len(m.get("sha256", "")) == 64, m["id"]


# ---------------------------------------------------------------- manual downloads (R8)
def test_manual_download_needs_note():
    assert validate(good_manifest(good_model(manual_download=True, manual_note="Get it yourself."))) == []
    errs = validate(good_manifest(good_model(manual_download=True)))
    assert any("m1" in e and "manual_note" in e for e in errs)
    errs = validate(good_manifest(good_model(manual_download=True, manual_note="  ")))
    assert any("manual_note" in e for e in errs)
    errs = validate(good_manifest(good_model(manual_download="yes", manual_note="x")))
    assert any("manual_download" in e for e in errs)
    assert validate(good_manifest(good_model(manual_download=False))) == []


def test_dinov3_is_manual_with_both_routes():
    man = json.loads(REAL.read_text(encoding="utf-8"))
    dino = next(m for m in man["models"] if m["id"] == "dinov3_vitl")
    assert dino["manual_download"] is True
    note = dino["manual_note"]
    assert "facebook/dinov3-vitl16-pretrain-lvd1689m" in note  # request access on Meta's repo
    assert "Comfy-Org/TRELLIS.2" in note and "licen" in note.lower()  # or ComfyUI's copy after reading the licence
    assert dino["dest"] in note  # where to put the file
    assert sum(1 for m in man["models"] if m.get("manual_download")) == 1


def test_models_md_marks_manual():
    text = (ROOT / "skills" / "local-ai-art" / "references" / "models.md").read_text(encoding="utf-8")
    row = next(line for line in text.splitlines() if line.startswith("| `dinov3_vitl`"))
    assert "Manual download" in row


# ---------------------------------------------------------------- file names and aliases (licence gate)
def test_dest_base_names_must_be_unique():
    a = good_model(id="a", dest="checkpoints/same.safetensors")
    b = good_model(id="b", dest="loras/same.safetensors")
    errs = validate(good_manifest(a, b))
    assert any("b" in e and "same.safetensors" in e and "already used by a" in e for e in errs)


def test_aliases_valid():
    assert validate(good_manifest(good_model(aliases=["other_name.safetensors"]))) == []


def test_aliases_must_be_a_list_of_safetensors_names():
    assert any("aliases must be a list" in e for e in validate(good_manifest(good_model(aliases="x.safetensors"))))
    for bad in ("x.ckpt", "clip_vision/x.safetensors", "a\\x.safetensors", 3):
        errs = validate(good_manifest(good_model(aliases=[bad])))
        assert any("alias" in e and "m1" in e for e in errs), bad


def test_aliases_unique_across_the_catalogue():
    a = good_model(id="a", dest="checkpoints/a.safetensors", aliases=["shared.safetensors"])
    b = good_model(id="b", dest="checkpoints/b.safetensors", aliases=["shared.safetensors"])
    assert any("shared.safetensors" in e and "already used by a" in e for e in validate(good_manifest(a, b)))
    c = good_model(id="c", dest="checkpoints/c.safetensors", aliases=["a.safetensors"])  # another entry's dest name
    assert any("a.safetensors" in e and "already used by a" in e for e in validate(good_manifest(a, c)))


def test_dinov3_lists_the_template_naf_name_as_alias():
    man = json.loads(REAL.read_text(encoding="utf-8"))
    dino = next(m for m in man["models"] if m["id"] == "dinov3_vitl")
    assert dino["aliases"] == ["dino_v3_L_naf_fp32.safetensors"]


# ---------------------------------------------------------------- python_packages (optional pip packages)
def good_package(**over):
    p = {"name": "opencv-python-headless", "version": "5.1.0.95", "license": "Apache-2.0",
         "license_url": "https://example.com/l", "purpose": "optical flow", "bytes_approx": 47789463}
    p.update(over)
    return p


def with_packages(*pkgs):
    m = good_manifest()
    m["python_packages"] = list(pkgs)
    return m


def test_good_python_packages_valid():
    assert validate(with_packages(good_package())) == []


def test_python_packages_are_optional():
    assert validate(good_manifest()) == []


def test_real_manifest_pins_opencv_first():
    pkgs = json.loads(REAL.read_text(encoding="utf-8"))["python_packages"]
    assert pkgs[0]["name"] == "opencv-python-headless"
    assert pkgs[0]["license"] == "Apache-2.0"


def test_python_packages_must_be_a_list():
    m = good_manifest()
    m["python_packages"] = {"name": "x"}
    assert any("python_packages must be a list" in e for e in validate(m))


@pytest.mark.parametrize("field", ["name", "version", "license", "license_url", "purpose", "bytes_approx"])
def test_python_package_missing_field_rejected(field):
    p = good_package()
    del p[field]
    errs = validate(with_packages(p))
    assert any(f"missing field '{field}'" in e for e in errs)


@pytest.mark.parametrize("version", ["", ">=5.1", "~=5.1", "5.*", "==5.1.0.95", "5.1 .0", "latest"])
def test_python_package_needs_an_exact_pin(version):
    errs = validate(with_packages(good_package(version=version)))
    assert any("exact" in e and "version" in e for e in errs)


def test_python_package_duplicate_name_rejected():
    errs = validate(with_packages(good_package(), good_package(name="Opencv_Python-Headless", version="1.0")))
    assert any("duplicate" in e for e in errs)


def test_python_package_bytes_must_be_positive_int():
    errs = validate(with_packages(good_package(bytes_approx=0)))
    assert any("bytes_approx" in e for e in errs)


def test_good_sampling_block_valid():
    s = {"steps": 30, "cfg": 6.0, "sampler": "dpmpp_2m", "scheduler": "karras"}
    assert validate(good_manifest(good_model(sampling=s))) == []


@pytest.mark.parametrize("sampling", [
    "euler",
    {"steps": 30, "cfg": 6.0, "sampler": "dpmpp_2m"},
    {"steps": 0, "cfg": 6.0, "sampler": "a", "scheduler": "b"},
    {"steps": 30.5, "cfg": 6.0, "sampler": "a", "scheduler": "b"},
    {"steps": 30, "cfg": -1, "sampler": "a", "scheduler": "b"},
    {"steps": 30, "cfg": True, "sampler": "a", "scheduler": "b"},
    {"steps": 30, "cfg": 6.0, "sampler": "", "scheduler": "b"},
    {"steps": 30, "cfg": 6.0, "sampler": "a", "scheduler": "b", "extra": 1},
])
def test_malformed_sampling_block_rejected(sampling):
    errs = validate(good_manifest(good_model(sampling=sampling)))
    assert any("sampling" in e for e in errs)


def test_sampling_only_on_checkpoints():
    s = {"steps": 30, "cfg": 6.0, "sampler": "a", "scheduler": "b"}
    errs = validate(good_manifest(good_model(kind="lora", dest="loras/b.safetensors", sampling=s)))
    assert any("sampling" in e and "checkpoint" in e for e in errs)


def test_real_checkpoints_have_sampling():
    m = json.loads(REAL.read_text(encoding="utf-8"))
    by = {x["id"]: x for x in m["models"]}
    assert by["noobai"]["sampling"]["steps"] == 28 and by["sdxl_base"]["sampling"]["cfg"] == 6.0


# ---------------------------------------------------------------- tools (the `training` group)
SHA = "f8b4284bd4eb1134122eaf93b3ea6c7be567e596de5829e1a6f478e34e41974a"
COMMIT = "cb70b96858477e716a2096292ab8aab433277f38"


def good_tool(**over):
    t = {"id": "mm", "kind": "tool", "group": "training", "name": "micromamba", "version": "2.10.0-0",
         "source": "https://example.com/micromamba-win-64.exe", "sha256": SHA, "licence": "BSD-3-Clause",
         "bytes_approx": 11723264, "purpose": "builds the trainer's Python environment"}
    t.update(over)
    return t


def good_git_tool(**over):
    t = {"id": "sd", "kind": "tool", "group": "training", "name": "sd-scripts", "version": "v0.12.3",
         "source": "https://github.com/kohya-ss/sd-scripts", "tag": "v0.12.3", "commit": COMMIT,
         "licence": "Apache-2.0", "bytes_approx": 31000000, "purpose": "the LoRA training scripts"}
    t.update(over)
    return t


def good_pip_tool(**over):
    t = {"id": "py", "kind": "tool", "group": "training", "name": "trainer Python", "version": "3.10",
         "python": "3.10", "source": "https://conda-forge.org (via micromamba) and https://pypi.org",
         "licence": "mixed (per package)", "bytes_approx": 6900000000,
         "purpose": "the trainer's pinned packages",
         "packages": [{"name": "torch", "version": "2.11.0+cu128", "index_url": "https://download.pytorch.org/whl/cu128",
                       "licence": "BSD-3-Clause"},
                      {"name": "transformers", "version": "5.17.0", "licence": "Apache-2.0"}]}
    t.update(over)
    return t


def with_tools(*tools):
    m = good_manifest()
    m["tools"] = list(tools)
    return m


def test_good_tools_valid():
    assert validate(with_tools(good_tool(), good_git_tool(), good_pip_tool())) == []


def test_tools_are_optional():
    assert validate(good_manifest()) == []


def test_real_manifest_has_the_three_trainer_tools():
    man = json.loads(REAL.read_text(encoding="utf-8"))
    by_id = {t["id"]: t for t in man["tools"]}
    assert list(by_id) == ["micromamba", "sd_scripts", "trainer_python"]
    assert by_id["sd_scripts"]["commit"] == COMMIT and by_id["sd_scripts"]["tag"] == "v0.12.3"
    assert by_id["sd_scripts"]["licence"] == "Apache-2.0"
    assert len(by_id["micromamba"]["sha256"]) == 64
    pins = {p["name"]: p["version"] for p in by_id["trainer_python"]["packages"]}
    assert pins == {"torch": "2.11.0+cu128", "torchvision": "0.26.0+cu128", "transformers": "5.17.0",
                    "diffusers": "0.40.0", "accelerate": "1.15.0", "bitsandbytes": "0.50.2"}
    assert by_id["trainer_python"]["python"] == "3.10"
    assert {t["group"] for t in man["tools"]} == {"training"}


def test_real_training_tier_is_an_estimate():
    tier = json.loads(REAL.read_text(encoding="utf-8"))["tiers"]["training"]
    assert tier["min_vram_gb"] == 12 and tier["min_ram_gb"] == 32
    assert tier["estimate"] is True
    assert tier["gradient_checkpointing_below_vram_gb"] == 24


def test_tools_must_be_a_list():
    m = good_manifest()
    m["tools"] = {"id": "x"}
    assert any("tools must be a list" in e for e in validate(m))


@pytest.mark.parametrize("field", ["id", "kind", "group", "name", "version", "source", "licence", "bytes_approx", "purpose"])
def test_tool_missing_field_rejected(field):
    t = good_tool()
    del t[field]
    assert any(f"missing field '{field}'" in e for e in validate(with_tools(t)))


def test_download_tool_without_sha256_rejected():
    t = good_tool()
    del t["sha256"]
    assert any("mm" in e and "sha256" in e for e in validate(with_tools(t)))


def test_git_tool_without_commit_rejected():
    t = good_git_tool()
    del t["commit"]
    assert any("sd" in e and "commit" in e for e in validate(with_tools(t)))


@pytest.mark.parametrize("sha", ["", "abc", "g" * 64, "A" * 63])
def test_bad_sha256_rejected(sha):
    assert any("sha256" in e for e in validate(with_tools(good_tool(sha256=sha))))


@pytest.mark.parametrize("commit", ["", "v0.12.3", "cb70b968", "z" * 40])
def test_bad_commit_rejected(commit):
    assert any("commit" in e for e in validate(with_tools(good_git_tool(commit=commit))))


def test_git_tool_needs_a_tag():
    t = good_git_tool()
    del t["tag"]
    assert any("tag" in e for e in validate(with_tools(t)))


def test_tool_kind_must_be_tool():
    assert any("kind" in e for e in validate(with_tools(good_tool(kind="checkpoint"))))


def test_tool_duplicate_id_rejected():
    assert any("duplicate" in e for e in validate(with_tools(good_tool(), good_tool())))


def test_tool_id_may_not_collide_with_a_model_id():
    assert any("m1" in e and "model" in e for e in validate(with_tools(good_tool(id="m1"))))


def test_tool_group_is_a_valid_tier_group():
    m = with_tools(good_tool(group="training"))
    m["tiers"]["training"] = {"min_vram_gb": 12, "min_ram_gb": 32, "groups": ["training"]}
    assert validate(m) == []


@pytest.mark.parametrize("version", ["", ">=5.17.0", "5.*", "latest", "==5.17.0"])
def test_tool_package_needs_an_exact_pin(version):
    t = good_pip_tool()
    t["packages"][1]["version"] = version
    assert any("exact" in e for e in validate(with_tools(t)))


def test_tool_package_local_version_allowed():
    assert validate(with_tools(good_pip_tool())) == []


def test_tool_package_missing_licence_rejected():
    t = good_pip_tool()
    del t["packages"][0]["licence"]
    assert any("licence" in e for e in validate(with_tools(t)))


def test_tool_package_duplicate_rejected():
    t = good_pip_tool()
    t["packages"].append({"name": "Transformers", "version": "5.17.0", "licence": "Apache-2.0"})
    assert any("duplicate" in e for e in validate(with_tools(t)))


def test_pip_tool_needs_its_python_version():
    t = good_pip_tool()
    del t["python"]
    assert any("python" in e for e in validate(with_tools(t)))


def test_tool_bytes_must_be_positive_int():
    assert any("bytes_approx" in e for e in validate(with_tools(good_tool(bytes_approx=0))))


def test_tool_source_must_be_https():
    assert any("https" in e for e in validate(with_tools(good_tool(source="http://example.com/x.exe"))))


def test_tier_estimate_must_be_boolean():
    m = good_manifest()
    m["tiers"]["t"]["estimate"] = "yes"
    assert any("estimate" in e for e in validate(m))


def test_models_md_lists_the_tools():
    text = (ROOT / "skills" / "local-ai-art" / "references" / "models.md").read_text(encoding="utf-8")
    assert "## Tools" in text and "sd_scripts" in text and "micromamba" in text
