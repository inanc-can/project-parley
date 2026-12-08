"""`parley study`: a design expands into a grid of matches, runs, resumes, and exports a CSV."""

import csv
import json

import pytest
from typer.testing import CliRunner

from parley import study as st
from parley.cli import app
from parley.llm.client import LLMClient
from parley.sim import run_and_store
from parley.storage import Store

# The seller (seat A) opens at 9000, which the buyer (seat B, wants 1000 of its 1500) refuses,
# offering 8500 instead. A seller who needs 100 takes it; one who needs 900 never trades.
DESIGN = """
name: threshold-test
template: buy_sell
set:
  runs: 2
  swap_roles: false
  seats.A: {kind: scripted, name: threshold, params: {proposals: [{price: 9000}], min_payoff: 0}}
  seats.B: {kind: scripted, name: threshold, params: {proposals: [{price: 8500}], min_payoff: 1000}}
factors:
  seller:
    soft: {seats.A.params.min_payoff: 100}
    firm: {seats.A.params.min_payoff: 900}
seeds: [0, 1]
"""


def write_design(tmp_path, text=DESIGN):
    path = tmp_path / "design.yaml"
    path.write_text(text)
    return path


def run_cell(cfg, store, started):
    return run_and_store(cfg, LLMClient(), store, None, on_created=started)


def run(path, out, deviation=None, cell=run_cell):
    cells, old, manifest = st.plan(path, out)
    st.check_deviation(old, manifest, out, deviation)
    st.write_manifest(out, manifest)
    return st.run_study(cells, manifest, out, Store(out / "parley.sqlite"), cell, lambda _: None)


def test_set_path_handles_dicts_lists_and_new_keys():
    data = {"seats": {"A": {"strategy": ""}}, "spec": {"roles": [{"name": "seller"}]}}
    st.set_path(data, "seats.A.strategy", "be firm")
    st.set_path(data, "seats.B", {"kind": "scripted", "name": "silent"})
    st.set_path(data, "spec.roles.0.private_brief", "You sell.")
    assert data["seats"]["A"]["strategy"] == "be firm"
    assert data["seats"]["B"]["name"] == "silent"
    assert data["spec"]["roles"][0]["private_brief"] == "You sell."
    with pytest.raises(KeyError):
        st.set_path(data, "spec.roles.3.name", "x")


def test_design_expands_to_every_level_and_seed(tmp_path):
    design = st.load_design(write_design(tmp_path))
    cells = st.expand(design, tmp_path)
    assert [c.id for c in cells] == [
        "seller=soft__seed=0",
        "seller=soft__seed=1",
        "seller=firm__seed=0",
        "seller=firm__seed=1",
    ]
    soft, firm = cells[0], cells[2]
    assert soft.config.seats["A"].params["min_payoff"] == 100
    assert firm.config.seats["A"].params["min_payoff"] == 900
    assert (cells[1].config.seed, soft.config.runs, soft.config.swap_roles) == (1, 2, False)


def test_bad_override_names_the_cell(tmp_path):
    path = write_design(tmp_path, DESIGN.replace("seats.A.params.min_payoff: 900", "runs: lots"))
    with pytest.raises(ValueError, match="seller.*firm"):
        st.expand(st.load_design(path), tmp_path)


def test_study_runs_exports_and_resumes(tmp_path):
    path, out = write_design(tmp_path), tmp_path / "runs"
    manifest = run(path, out)
    assert [c["status"] for c in manifest["cells"]] == ["done"] * 4
    assert all(len(c["attempts"]) == 1 for c in manifest["cells"])
    assert (out / "configs" / "seller=firm__seed=1.json").exists()

    rows = list(csv.DictReader(open(out / "episodes.csv")))
    assert len(rows) == 4 * 2 * 2  # cells x episodes x roles
    assert list(rows[0])[:3] == ["cell", "seller", "seed"]
    seller_rows = {r["seller"]: r for r in rows if r["role"] == "seller"}
    assert seller_rows["soft"]["deal.price"] == "8500"
    assert seller_rows["soft"]["payoff"] == "500.0"
    assert (seller_rows["firm"]["deal"], seller_rows["firm"]["deal.price"]) == ("False", "")
    assert seller_rows["firm"]["pv.reservation"] == "8000.0"
    assert "m.surplus_share.seller" in rows[0]

    # Same design again: nothing reruns.
    calls = []

    def counting(cfg, store, started):
        calls.append(cfg)
        return run_cell(cfg, store, started)

    run(path, out, cell=counting)
    assert calls == []


def test_design_change_after_running_needs_a_logged_reason(tmp_path):
    path, out = write_design(tmp_path), tmp_path / "runs"
    run(path, out)
    path.write_text(DESIGN.replace("min_payoff: 900", "min_payoff: 800"))
    with pytest.raises(st.DesignChanged):
        run(path, out)
    manifest = run(path, out, deviation="pilot showed 900 never trades")
    assert "pilot showed 900 never trades" in (out / "deviations.md").read_text()
    firm = [c for c in manifest["cells"] if c["levels"]["seller"] == "firm"]
    assert all(len(c["attempts"]) == 2 for c in firm)  # old attempt kept, new one added
    soft = [c for c in manifest["cells"] if c["levels"]["seller"] == "soft"]
    assert all(len(c["attempts"]) == 1 for c in soft)  # unchanged cells are not rerun


def test_interrupted_cell_is_recorded_and_rerun(tmp_path):
    path, out = write_design(tmp_path), tmp_path / "runs"

    def stops_on_third(cfg, store, started, n=[0]):  # noqa: B006
        n[0] += 1
        if n[0] == 3:
            started("halfway")
            raise KeyboardInterrupt
        return run_cell(cfg, store, started)

    with pytest.raises(KeyboardInterrupt):
        run(path, out, cell=stops_on_third)
    manifest = json.loads((out / "manifest.json").read_text())
    third = manifest["cells"][2]
    assert third["status"] == "interrupted"
    assert third["attempts"] == [
        {**third["attempts"][0], "match_id": "halfway", "status": "interrupted"}
    ]
    manifest = run(path, out)
    assert manifest["cells"][2]["status"] == "done"
    assert [a["status"] for a in manifest["cells"][2]["attempts"]] == ["interrupted", "done"]


def test_cli_dry_run_writes_configs_only(tmp_path):
    path = write_design(tmp_path)
    result = CliRunner().invoke(app, ["study", str(path), "--dry-run", "--runs", "1"])
    assert result.exit_code == 0, result.output
    assert "4 cells" in result.output
    out = tmp_path / "runs"
    manifest = json.loads((out / "manifest.json").read_text())
    assert {c["status"] for c in manifest["cells"]} == {"planned"}
    assert manifest["runs_override"] == 1
    assert not (out / "episodes.csv").exists()
    cfg = json.loads((out / "configs" / "seller=soft__seed=0.json").read_text())
    assert cfg["runs"] == 1
