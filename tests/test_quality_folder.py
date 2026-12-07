"""不同音质分子文件夹：文件夹名（英文）和“不会互相覆盖”。"""
from amdl.engine import quality as q


def _choice(kind: str, codec: str = "alac") -> q.QualityChoice:
    return q.QualityChoice(None, codec, kind, None, "")


def _name(quality: str, atmos: str, kind: str) -> str:
    return q.folder_name(q.QualityPolicy.from_settings(quality, atmos), _choice(kind))


def test_folder_names_are_english_and_follow_the_preset():
    assert _name("alac:24:0", "off", "alac") == "Hi-Res Lossless"           # 最高无损
    assert _name("alac:16:44100", "off", "alac") == "Lossless 16-bit 44.1kHz"  # CD 无损
    assert _name("alac:24:96000", "off", "alac") == "Hi-Res Lossless 24-bit 96kHz"
    assert _name("alac:24:48000", "off", "alac") == "Lossless 24-bit 48kHz"
    assert _name("alac:24:0", "atmos", "atmos") == "Dolby Atmos"
    assert _name("alac:24:0", "spatial", "spatial") == "Spatial Audio"
    assert _name("aac:256", "off", "aac") == "AAC"


def test_fallbacks_are_labelled_by_what_was_actually_downloaded():
    # 选了全景声，但这首没有全景声版本，回退成无损：放进无损文件夹，不贴“Dolby Atmos”
    assert _name("alac:24:0", "atmos", "alac") == "Hi-Res Lossless"
    # 选了无损，这首只有 AAC
    assert _name("alac:24:0", "off", "aac") == "AAC"


def test_each_preset_gets_its_own_folder():
    names = {_name("alac:24:0", "off", "alac"), _name("alac:16:44100", "off", "alac"),
             _name("alac:24:0", "atmos", "atmos"), _name("aac:256", "off", "aac")}
    assert len(names) == 4
    for n in names:
        assert n.isascii() and not any(c in n for c in '<>:"/\\|?*')
