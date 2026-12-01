import json

from dbvisual.app.app_settings import get_appearance, set_appearance


def test_appearance_defaults_validation_independence_and_merge(tmp_path):
    assert get_appearance(tmp_path) == {"display_density": "compact", "theme": "system"}
    path = tmp_path / "settings.json"
    path.write_text(
        json.dumps(
            {
                "startup_mode": "web",
                "theme": "unknown",
                "display_density": "large",
                "other": 37,
            }
        )
    )
    assert get_appearance(tmp_path) == {"display_density": "large", "theme": "system"}
    set_appearance("theme", "dark", tmp_path)
    assert json.loads(path.read_text()) == {
        "startup_mode": "web",
        "theme": "dark",
        "display_density": "large",
        "other": 37,
    }
    set_appearance("display_density", "standard", tmp_path)
    assert get_appearance(tmp_path) == {"display_density": "standard", "theme": "dark"}
    path.write_text(
        json.dumps({"theme": "light", "display_density": {"invalid": True}})
    )
    assert get_appearance(tmp_path) == {"display_density": "compact", "theme": "light"}
