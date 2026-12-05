"""LoRA captions, prune, build and the dataset hash (Task 5). No GPU."""
import json
from pathlib import Path

import pytest
from PIL import Image

import comfy
from lart_art.lora import captions, dataset


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    c = {"stack_dir": str(tmp_path / "stack"), "licenses_accepted": {}}
    monkeypatch.setattr(comfy, "CONFIG", c)
    return c


def ds_dir(cfg, name="hero"):
    return Path(cfg["stack_dir"]) / "training" / "datasets" / name


def png(path, size=(64, 96), color=(120, 40, 40)):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", size, color).save(path)
    return str(path)


def seed(cfg, name="hero", kind="character", base="sdxl_base", prompts=(), class_tag="1girl", triggers=None,
         subsets=None, statuses=None, size=(64, 96)):
    """A dataset with one kept pick per prompt (None = no known prompt)."""
    dataset.new(cfg, name, kind, base=base, triggers=triggers or ["zkhero"], class_tag=class_tag)
    ds = ds_dir(cfg, name)
    items = []
    for n, p in enumerate(prompts):
        fn = f"raw/p{n:02d}.png"
        png(ds / fn, size=size, color=(10 + n, 40, 40))
        items.append(dataset._item(fn, "pick", "generated-local", (statuses or {}).get(n, "kept"), prompt=p,
                                   subset=(subsets or {}).get(n)))
    dataset.save_items(cfg, name, items)
    return ds


def caption_files(cfg, name="hero"):
    return sorted((ds_dir(cfg, name) / "img").glob("*/*.txt"))


def text_of(f):
    return f.read_text(encoding="utf-8")


# ------------------------------------------------------------ captions
def test_noobai_captions_are_comma_tags_trigger_first_boilerplate_removed(cfg):
    seed(cfg, base="noobai", prompts=["masterpiece, best quality, 1girl, red scarf, upper body, highres, red scarf"])
    r = captions.build(cfg, "hero")
    assert text_of(caption_files(cfg)[0]) == "zkhero, 1girl, upper body, red scarf"
    assert r["images"] == 1


def test_noobai_caption_without_prompt_uses_class_tags_and_framing_from_the_crop(cfg):
    seed(cfg, base="noobai", prompts=[None], size=(64, 128))  # tall: full body
    captions.build(cfg, "hero")
    assert text_of(caption_files(cfg)[0]) == "zkhero, 1girl, full body"


def test_zoom_crops_get_their_framing_from_the_crop_name(cfg):
    ds = seed(cfg, base="noobai", prompts=[])
    png(ds / "exp/zoom_p00_face.png", size=(100, 100))
    dataset.save_items(cfg, "hero", [dataset._item("exp/zoom_p00_face.png", "zoom", "generated-local", "kept")])
    captions.build(cfg, "hero")
    assert "portrait" in text_of(caption_files(cfg)[0])


def test_sdxl_base_caption_is_one_sentence_with_trigger_class_framing_and_lighting(cfg):
    seed(cfg, base="sdxl_base", prompts=[None], class_tag="a woman", size=(64, 64))
    items = dataset.load_items(cfg, "hero")
    items[0]["prompt"] = "soft overcast daylight, gentle shading"
    items[0]["origin"] = "lighting"
    dataset.save_items(cfg, "hero", items)
    captions.build(cfg, "hero")
    text = text_of(caption_files(cfg)[0])
    assert text == "a painting of zkhero, a woman, upper body, soft overcast daylight, gentle shading"
    assert "\n" not in text


def test_the_trigger_is_never_repeated_in_the_prompt_tags(cfg):
    seed(cfg, base="noobai", prompts=["zkhero, 1girl, smile"])
    captions.build(cfg, "hero")
    assert text_of(caption_files(cfg)[0]) == "zkhero, 1girl, full body, smile"


def test_prompt_weights_and_brackets_are_cleaned(cfg):
    seed(cfg, base="noobai", prompts=["(red scarf:1.2), [smile]"])
    captions.build(cfg, "hero")
    assert text_of(caption_files(cfg)[0]).endswith("red scarf, smile")


# ------------------------------------------------------------ prune
def identity_set(cfg, n=10, with_70=7):
    prompts = []
    for k in range(n):
        tags = ["1girl", "upper body" if k % 2 else "full body", f"pose{k}"]
        if k < with_70:
            tags.append("green eyes")
        prompts.append(", ".join(tags))
    seed(cfg, base="noobai", prompts=prompts)
    captions.build(cfg, "hero")


def test_prune_drops_a_70_percent_identity_tag_and_keeps_class_and_framing(cfg):
    identity_set(cfg)
    r = captions.prune(cfg, "hero")
    texts = [text_of(f) for f in caption_files(cfg)]
    assert all("green eyes" not in t for t in texts)
    assert all(t.startswith("zkhero, 1girl") for t in texts)
    assert all(("upper body" in t) or ("full body" in t) for t in texts)
    assert any("pose3" in t for t in texts)  # a per-image tag stays
    assert "green eyes" in json.dumps(r)


def test_prune_leaves_a_tag_under_the_share(cfg):
    identity_set(cfg, with_70=5)  # 50%
    captions.prune(cfg, "hero")
    assert sum("green eyes" in text_of(f) for f in caption_files(cfg)) == 5


def test_prune_is_idempotent_and_keeps_the_originals(cfg):
    identity_set(cfg)
    captions.prune(cfg, "hero")
    first = [text_of(f) for f in caption_files(cfg)]
    captions.prune(cfg, "hero")
    assert [text_of(f) for f in caption_files(cfg)] == first
    full = list((ds_dir(cfg) / "captions_full").glob("*/*.txt"))
    assert len(full) == 10
    assert sum("green eyes" in text_of(f) for f in full) == 7


def test_prune_share_can_be_changed_and_restores_from_the_originals(cfg):
    identity_set(cfg, with_70=5)
    captions.prune(cfg, "hero", share=0.4)
    assert all("green eyes" not in text_of(f) for f in caption_files(cfg))
    captions.prune(cfg, "hero", share=0.9)  # re-run: restored from captions_full first
    assert sum("green eyes" in text_of(f) for f in caption_files(cfg)) == 5


def test_prune_never_touches_the_dataset_class_tags(cfg):
    seed(cfg, base="noobai", prompts=["woman, red hair"] * 4 + ["woman, blue hair"] * 2, class_tag="woman")
    captions.build(cfg, "hero")
    captions.prune(cfg, "hero")
    assert all(", woman" in text_of(f) for f in caption_files(cfg))


def test_prune_before_build_is_a_clear_error(cfg):
    seed(cfg, prompts=["a"])
    with pytest.raises(dataset.DatasetError, match="lora build"):
        captions.prune(cfg, "hero")


# ------------------------------------------------------------ build
def test_build_uses_only_kept_images_and_resizes_the_long_side(cfg):
    ds = seed(cfg, base="noobai", prompts=["a", "b", "c"], statuses={1: "candidate", 2: "rejected"})
    png(ds / "raw/p00.png", size=(3000, 2000))
    r = captions.build(cfg, "hero")
    assert r["images"] == 1
    img = next((ds / "img").glob("*/*.png"))
    assert max(Image.open(img).size) == 1536
    assert img.parent.name == "4_zkhero"


def test_build_refuses_an_empty_kept_set(cfg):
    seed(cfg, prompts=["a"], statuses={0: "candidate"})
    with pytest.raises(dataset.DatasetError, match="no kept images"):
        captions.build(cfg, "hero")


def test_build_rechecks_the_do_not_train_rule(cfg):
    seed(cfg, prompts=["a"])
    cfg["do_not_train"] = ["*p00.png"]
    with pytest.raises(dataset.DatasetError, match="do_not_train"):
        captions.build(cfg, "hero")


def test_repeats_balance_subsets_toward_equal_images_times_repeats():
    assert captions.repeats({"a": 20, "b": 5, "c": 5}) == {"a": 4, "b": 12, "c": 12}
    assert captions.repeats({"a": 10, "b": 10}) == {"a": 4, "b": 4}
    assert captions.repeats({"a": 12, "b": 4}) == {"a": 4, "b": 12}
    assert captions.repeats({"a": 1}) == {"a": 4}


def test_outfit_build_has_a_folder_per_subset_with_its_own_trigger_and_repeats(cfg):
    prompts = ["x%d" % k for k in range(25)]
    subsets = {k: ("dress" if k < 20 else "coat") for k in range(25)}
    seed(cfg, kind="outfit", base="noobai", prompts=prompts, subsets=subsets, class_tag="1girl",
         triggers=["dress=zkdress", "coat=zkcoat"])
    r = captions.build(cfg, "hero")
    img = ds_dir(cfg) / "img"
    assert sorted(p.name for p in img.iterdir()) == ["12_zkcoat", "4_zkdress"]
    assert len(list((img / "12_zkcoat").glob("*.png"))) == 5
    assert all(text_of(f).startswith("zkdress") for f in (img / "4_zkdress").glob("*.txt"))
    assert r["folders"]["12_zkcoat"] == 5


def test_build_warns_about_a_tiny_character_set_and_suggests_expand(cfg):
    seed(cfg, prompts=["a", "b"])
    r = captions.build(cfg, "hero")
    assert any("lora expand" in w for w in r["warnings"])


def test_rebuild_replaces_the_folders(cfg):
    seed(cfg, prompts=["a", "b"])
    captions.build(cfg, "hero")
    items = dataset.load_items(cfg, "hero")
    items[1]["status"] = "rejected"
    dataset.save_items(cfg, "hero", items)
    captions.build(cfg, "hero")
    assert len(list((ds_dir(cfg) / "img").glob("*/*.png"))) == 1


# ------------------------------------------------------------ hash
def test_hash_changes_when_one_caption_changes(cfg):
    seed(cfg, base="noobai", prompts=["a", "b", "c"])
    h0 = captions.build(cfg, "hero")["dataset_hash"]
    assert captions.dataset_hash(cfg, "hero") == h0
    f = caption_files(cfg)[0]
    f.write_text(text_of(f) + ", extra", encoding="utf-8")
    assert captions.dataset_hash(cfg, "hero") != h0


def test_hash_changes_when_an_image_is_added_removed_or_replaced(cfg):
    seed(cfg, base="noobai", prompts=["a", "b", "c"])
    h0 = captions.build(cfg, "hero")["dataset_hash"]
    img = next((ds_dir(cfg) / "img").glob("*/*.png"))
    original = img.read_bytes()
    img.write_bytes(original + b"\0")
    assert captions.dataset_hash(cfg, "hero") != h0
    img.write_bytes(original)
    assert captions.dataset_hash(cfg, "hero") == h0
    extra = img.with_name("zz.png")
    extra.write_bytes(b"x")
    assert captions.dataset_hash(cfg, "hero") != h0
    extra.unlink()
    img.unlink()
    assert captions.dataset_hash(cfg, "hero") != h0


def test_hash_ignores_trainer_caches_and_windows_litter(cfg):
    seed(cfg, base="noobai", prompts=["a", "b", "c"])
    h0 = captions.build(cfg, "hero")["dataset_hash"]
    folder = next((ds_dir(cfg) / "img").iterdir())
    for n in ("x_sdxl.npz", "Thumbs.db", "desktop.ini"):
        (folder / n).write_bytes(b"junk")
    assert captions.dataset_hash(cfg, "hero") == h0


def test_style_sets_train_at_two_repeats(cfg):
    seed(cfg, kind="style", base="sdxl_base", prompts=["a", "b"], class_tag=None)
    captions.build(cfg, "hero")
    assert [p.name for p in (ds_dir(cfg) / "img").iterdir()] == ["2_zkhero"]


def test_hash_is_stable_across_rebuilds_of_the_same_set(cfg):
    seed(cfg, base="noobai", prompts=["a", "b", "c"])
    a = captions.build(cfg, "hero")["dataset_hash"]
    assert captions.build(cfg, "hero")["dataset_hash"] == a


def test_hash_before_build_is_an_error(cfg):
    seed(cfg, prompts=["a"])
    with pytest.raises(dataset.DatasetError, match="lora build"):
        captions.dataset_hash(cfg, "hero")


# ------------------------------------------------------------ view tags come from the user
def _pose_set(cfg, prompt, **extra):
    ds = seed(cfg, base="noobai", prompts=["1girl, silver hair"])
    png(ds / "exp/pose1.png")
    its = dataset.load_items(cfg, "hero")
    extra.setdefault("view", "")  # what expand stores on a new pose or heading item
    its.append(dataset._item("exp/pose1.png", "pose", "generated-local", "kept", prompt=prompt, **extra))
    dataset.save_items(cfg, "hero", its)


def _texts(cfg):
    return {f.stem.split("_")[-1]: text_of(f) for f in caption_files(cfg)}


def test_a_new_pose_image_has_no_view_tag_and_build_lists_it(cfg):
    _pose_set(cfg, "1girl, silver hair, solo, full body")
    r = captions.build(cfg, "hero")
    assert not any("view" in t or "side" in t for t in (text_of(f) for f in caption_files(cfg)))
    (w,) = [w for w in r["warnings"] if "no view tag" in w]
    assert "exp/pose1.png" in w and "lora mark hero FILE keep --view" in w


def test_the_view_set_by_mark_is_in_the_caption_and_the_warning_goes(cfg):
    from lart_art.lora import gate
    _pose_set(cfg, "1girl, silver hair, solo, full body")
    gate.mark(cfg, "hero", "exp/pose1.png", "keep", view="from side,  profile")
    r = captions.build(cfg, "hero")
    assert [text_of(f) for f in caption_files(cfg) if "profile" in text_of(f)] == ["zkhero, 1girl, full body, silver hair, solo, from side, profile"]
    assert not [w for w in r["warnings"] if "no view tag" in w]


def test_an_old_dataset_keeps_the_view_tags_already_in_its_prompts(cfg):
    _pose_set(cfg, "1girl, silver hair, solo, full body, from behind", view=None)  # no view key: written before
    r = captions.build(cfg, "hero")
    assert any("from behind" in text_of(f) for f in caption_files(cfg))
    assert not [w for w in r["warnings"] if "no view tag" in w]


def test_looking_at_viewer_in_a_new_pose_prompt_still_warns(cfg):
    _pose_set(cfg, "1girl, silver hair, looking at viewer, solo, full body")
    r = captions.build(cfg, "hero")
    assert [w for w in r["warnings"] if "no view tag" in w]


def test_an_old_item_without_a_view_key_never_warns(cfg):
    _pose_set(cfg, "1girl, silver hair, solo, full body", view=None)
    assert not [w for w in captions.build(cfg, "hero")["warnings"] if "no view tag" in w]


def test_prune_never_removes_a_view_the_user_set(cfg):
    from lart_art.lora import gate
    ds = seed(cfg, base="noobai", prompts=[])
    its = []
    for n in range(4):
        fn = f"exp/pose{n}.png"
        png(ds / fn, color=(10 + n, 40, 40))
        its.append(dataset._item(fn, "pose", "generated-local", "kept", prompt="1girl, silver hair, solo", view=""))
    dataset.save_items(cfg, "hero", its)
    for n in range(4):
        gate.mark(cfg, "hero", f"exp/pose{n}.png", "keep", view="side view, from side, top view, profile view, rear view")
    captions.build(cfg, "hero")
    removed = [t for r in captions.prune(cfg, "hero").values() for t in r["removed"]]
    assert "side view" not in removed and "top view" not in removed and "profile view" not in removed
    assert all("side view" in text_of(f) for f in caption_files(cfg))
