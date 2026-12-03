from pathlib import Path

import yaml
from fixtures.synthetic_data import small_dict
from synthetic_figures import main


def test_figures_are_written_as_standalone_html(tmp_path: Path) -> None:
    config = tmp_path / "config.yaml"
    config.write_text(yaml.safe_dump(small_dict(), allow_unicode=True), encoding="utf-8")
    output = tmp_path / "figures"
    main(["--config", str(config), "--output", str(output)])
    names = sorted(path.name for path in output.iterdir())
    assert names == ["comparaison_pilotes.html", "pneus_run.html", "vitesse_tour.html"]
    for path in output.iterdir():
        text = path.read_text(encoding="utf-8")
        assert "plotly" in text.lower()
    assert "Pilote Alder" in (output / "comparaison_pilotes.html").read_text(encoding="utf-8")
