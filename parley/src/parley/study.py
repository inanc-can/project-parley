"""`parley study`: run a designed experiment as a grid of matches and export one tidy CSV.

A design file (YAML or JSON) names a base match and the factors to vary:

    name: persuasion-pilot
    template: buy_sell            # or  base: match.json  (a MatchConfig, path relative to here)
    set:                          # overrides applied to every cell (dotted paths)
      runs: 10
      seats.A: {kind: llm, model: openrouter/meta-llama/llama-3.1-8b-instruct}
      seats.B: {kind: llm, model: openrouter/meta-llama/llama-3.1-8b-instruct}
    factors:                      # every combination of levels is a cell
      condition:
        neutral: {}
        social_proof: {seats.B.strategy: "Mention that most buyers paid more."}
    seeds: [0, 1]                 # replications: each seed is its own match per cell

Results go to an output folder (default `runs/` beside the design):

    configs/<cell>.json   the exact MatchConfig of each cell
    manifest.json         design hash, git commit, every cell and every match attempt
    episodes.csv          one row per (episode, role), with the factor levels as columns
    deviations.md         changes to the design after a cell was run, with the reason
    parley.sqlite         the full episode records (transcripts, seeds, versions)

The manifest records every attempt, including interrupted and failed matches, so nothing is
selected silently. A cell already done with the same config is skipped, so an interrupted
study can be resumed by running the same command again.
"""

import csv
import hashlib
import itertools
import json
import re
import subprocess
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field

from parley.matches.runner import EpisodeRecord, MatchConfig
from parley.matches.seats import ScriptedSeat
from parley.storage import Store
from parley.templates import TEMPLATES


class Design(BaseModel):
    name: str
    template: str | None = None
    base: str | None = None  # path to a MatchConfig JSON, relative to the design file
    set: dict[str, Any] = Field(default_factory=dict)
    factors: dict[str, dict[str, dict[str, Any]]] = Field(default_factory=dict)
    seeds: list[int] = Field(default_factory=lambda: [0])


class Cell(BaseModel):
    id: str
    levels: dict[str, str]  # factor -> level
    seed: int
    config: MatchConfig


class DesignChanged(Exception):
    """The design changed after cells were run, and no deviation reason was given."""


# --- building the grid ---------------------------------------------------------------------


def load_design(path: Path) -> Design:
    data = yaml.safe_load(path.read_text())  # JSON is valid YAML
    design = Design.model_validate(data)
    if bool(design.template) == bool(design.base):
        raise ValueError("a design needs exactly one of `template` or `base`")
    if design.template and design.template not in TEMPLATES:
        raise ValueError(f"unknown template {design.template!r}; one of {sorted(TEMPLATES)}")
    return design


def set_path(data: dict[str, Any], path: str, value: Any) -> None:
    """Set data["a"]["b"][0] for "a.b.0"; missing dict keys are created, list indices must exist."""
    keys = path.split(".")
    node: Any = data
    for i, key in enumerate(keys):
        last = i == len(keys) - 1
        if isinstance(node, list):
            if not key.isdigit() or int(key) >= len(node):
                raise KeyError(f"{path}: no item {key} in a list of {len(node)}")
            if last:
                node[int(key)] = value
            else:
                node = node[int(key)]
        elif isinstance(node, dict):
            if last:
                node[key] = value
            else:
                node = node.setdefault(key, {})
        else:
            raise KeyError(f"{path}: {'.'.join(keys[:i])} is not an object or a list")


def base_config(design: Design, design_dir: Path) -> dict[str, Any]:
    if design.template:
        cfg = MatchConfig(
            spec=TEMPLATES[design.template](),
            seats={"A": ScriptedSeat(name="silent"), "B": ScriptedSeat(name="silent")},
        )
    else:
        cfg = MatchConfig.model_validate_json((design_dir / design.base).read_text())
    return cfg.model_dump(mode="json")


def _slug(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "-", text).strip("-") or "x"


def expand(design: Design, design_dir: Path) -> list[Cell]:
    """Every combination of factor levels, times every seed."""
    base = base_config(design, design_dir)
    for path, value in design.set.items():
        set_path(base, path, value)
    factors = list(design.factors.items())
    combos = (
        itertools.product(*[list(levels.items()) for _, levels in factors]) if factors else [()]
    )
    cells = []
    for combo in combos:
        levels = {name: level for (name, _), (level, _) in zip(factors, combo, strict=True)}
        for seed in design.seeds:
            data = json.loads(json.dumps(base))
            for _, overrides in combo:
                for path, value in overrides.items():
                    set_path(data, path, value)
            data["seed"] = seed
            try:
                config = MatchConfig.model_validate(data)
            except Exception as e:
                raise ValueError(f"cell {levels} seed {seed}: {e}") from e
            parts = [f"{_slug(k)}={_slug(v)}" for k, v in levels.items()] + [f"seed={seed}"]
            cells.append(Cell(id="__".join(parts), levels=levels, seed=seed, config=config))
    ids = [c.id for c in cells]
    if len(set(ids)) != len(ids):
        raise ValueError("two cells got the same id; make factor and level names distinct")
    return cells


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def config_hash(cfg: MatchConfig) -> str:
    return sha256(cfg.model_dump_json())


def git_commit(path: Path) -> str | None:
    try:
        out = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=path, capture_output=True, text=True, check=True
        )
        dirty = subprocess.run(
            ["git", "status", "--porcelain", "--", "."], cwd=path, capture_output=True, text=True
        ).stdout.strip()
        return out.stdout.strip() + ("-dirty" if dirty else "")
    except (OSError, subprocess.CalledProcessError):
        return None


# --- the manifest --------------------------------------------------------------------------


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def plan(
    design_path: Path, out: Path, runs: int | None = None
) -> tuple[list[Cell], dict | None, dict]:
    """Expand the design and write every cell's config. Returns (cells, the manifest on disk
    or None, the new manifest); the caller checks for deviations, then writes the new one.
    `runs` overrides episodes per cell (e.g. a pilot written to another folder)."""
    design = load_design(design_path)
    cells = expand(design, design_path.parent)
    if runs is not None:
        for c in cells:
            c.config.runs = runs
    out.mkdir(parents=True, exist_ok=True)
    (out / "configs").mkdir(exist_ok=True)
    for c in cells:
        (out / "configs" / f"{c.id}.json").write_text(c.config.model_dump_json(indent=2))

    path = out / "manifest.json"
    old = json.loads(path.read_text()) if path.exists() else None
    old_cells = {c["id"]: c for c in (old or {}).get("cells", [])}
    manifest = {
        "name": design.name,
        "design_file": str(design_path),
        "design_sha256": sha256(design_path.read_text()),
        "runs_override": runs,
        "git_commit": git_commit(design_path.parent),
        "planned_at": (old or {}).get("planned_at", _now()),
        "cells": [],
    }
    for c in cells:
        prev = old_cells.get(c.id, {})
        same = prev.get("config_sha256") == config_hash(c.config)
        manifest["cells"].append(
            {
                "id": c.id,
                "levels": c.levels,
                "seed": c.seed,
                "config_sha256": config_hash(c.config),
                "status": prev.get("status", "planned") if same else "planned",
                "match_id": prev.get("match_id") if same else None,
                "attempts": prev.get("attempts", []),  # every match ever started for this cell
            }
        )
    # Cells dropped from the design keep their record: nothing run is ever forgotten.
    new_ids = {c.id for c in cells}
    manifest["dropped_cells"] = (old or {}).get("dropped_cells", []) + [
        c for cid, c in old_cells.items() if cid not in new_ids and c.get("attempts")
    ]
    return cells, old, manifest


def check_deviation(old: dict | None, new: dict, out: Path, reason: str | None) -> None:
    """Once any cell has run, the design is frozen: a change needs a reason, which is logged."""
    if not old or old["design_sha256"] == new["design_sha256"]:
        return
    ran = [c for c in old["cells"] + old.get("dropped_cells", []) if c.get("attempts")]
    if not ran:
        return
    if not reason:
        raise DesignChanged(
            f"the design changed after {len(ran)} cell(s) ran. If this is intended, rerun with "
            '--deviation "why"; it is logged in deviations.md.'
        )
    with open(out / "deviations.md", "a") as f:
        f.write(
            f"\n## {_now()}\n\nDesign {old['design_sha256']} -> {new['design_sha256']} "
            f"(git {new['git_commit']}).\n\nReason: {reason}\n"
        )


def write_manifest(out: Path, manifest: dict) -> None:
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")


# --- running -------------------------------------------------------------------------------


RunCell = Callable[[MatchConfig, Store, Callable[[str], None]], tuple[str, list[EpisodeRecord]]]


def run_study(
    cells: list[Cell],
    manifest: dict,
    out: Path,
    store: Store,
    run_cell: RunCell,
    log: Callable[[str], None] = print,
) -> dict:
    """Run every cell not yet done. `run_cell(config, store, on_started)` runs one match and
    calls on_started(match_id) as soon as the match exists. The manifest and the CSV are
    rewritten after each cell, so an interruption loses at most the running cell."""
    by_id = {c["id"]: c for c in manifest["cells"]}
    todo = [c for c in cells if by_id[c.id]["status"] != "done"]
    log(f"{manifest['name']}: {len(cells)} cells, {len(cells) - len(todo)} already done")
    for n, cell in enumerate(todo, 1):
        entry = by_id[cell.id]

        def started(match_id: str, entry=entry, cell=cell) -> None:
            entry["attempts"].append(
                {
                    "match_id": match_id,
                    "started_at": _now(),
                    "config_sha256": entry["config_sha256"],
                }
            )
            entry.update(status="running", match_id=match_id)
            write_manifest(out, manifest)

        log(f"[{n}/{len(todo)}] {cell.id}")
        try:
            match_id, records = run_cell(cell.config, store, started)
        except KeyboardInterrupt:
            entry["status"] = "interrupted"
            entry["attempts"][-1]["status"] = "interrupted"
            write_manifest(out, manifest)
            export_csv(manifest, store, out / "episodes.csv")
            raise
        except BaseException:
            entry["status"] = "failed"
            if entry["attempts"]:
                entry["attempts"][-1]["status"] = "failed"
            write_manifest(out, manifest)
            raise
        failed = sum(r.error is not None for r in records)
        entry.update(status="done", episodes=len(records), failed_episodes=failed)
        entry["attempts"][-1].update(status="done", finished_at=_now())
        write_manifest(out, manifest)
        export_csv(manifest, store, out / "episodes.csv")
        if failed:
            log(f"  {failed} of {len(records)} episodes failed (kept in the CSV, payoff empty)")
    export_csv(manifest, store, out / "episodes.csv")
    return manifest


# --- export --------------------------------------------------------------------------------


FIXED = [
    "cell",
    "seed",
    "match_id",
    "episode",
    "episode_seed",
    "game",
    "role",
    "seat",
    "agent_kind",
    "model",
    "strategy_sha256",
    "payoff",
    "end_reason",
    "deal",
    "deal_source",
    "error",
]


def episode_rows(record: EpisodeRecord) -> list[dict[str, Any]]:
    """One row per role: who played it, the outcome, its private values, deal terms, metrics."""
    out = record.outcome
    roles = {r.name: r for r in record.spec.roles}
    rows = []
    for role, seat in record.assignment.items():
        cfg = record.seats.get(seat) or {}
        row: dict[str, Any] = {
            "match_id": record.match_id,
            "episode": record.index,
            "episode_seed": record.seed,
            "game": record.spec.title,
            "role": role,
            "seat": seat,
            "agent_kind": cfg.get("kind"),
            "model": cfg.get("model") or cfg.get("proposer_model") or cfg.get("name"),
            "strategy_sha256": cfg.get("strategy_sha256"),
            "payoff": out.payoffs.get(role) if record.error is None else None,
            "end_reason": out.end_reason,
            "deal": out.deal is not None,
            "deal_source": out.deal.source if out.deal else None,
            "error": record.error,
        }
        for k, v in (roles[role].private_values if role in roles else {}).items():
            if isinstance(v, int | float | str | bool):
                row[f"pv.{k}"] = v
        for k, v in (out.deal.terms if out.deal else {}).items():
            row[f"deal.{k}"] = v
        for k, v in out.metrics.items():
            row[f"m.{k}"] = v
        rows.append(row)
    return rows


def export_csv(manifest: dict, store: Store, path: Path) -> int:
    """Every episode of every cell's current match, with the factor levels as columns."""
    factors = list(manifest["cells"][0]["levels"]) if manifest["cells"] else []
    rows = []
    for cell in manifest["cells"]:
        if cell.get("status") not in ("done", "interrupted") or not cell.get("match_id"):
            continue
        for record in store.episodes(cell["match_id"]):
            for row in episode_rows(record):
                rows.append({"cell": cell["id"], "seed": cell["seed"], **cell["levels"], **row})
    extra = sorted({k for r in rows for k in r} - set(FIXED) - set(factors))
    header = FIXED[:1] + factors + FIXED[1:] + extra
    with open(path, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=header)
        writer.writeheader()
        writer.writerows(rows)
    return len(rows)
