"""Prepare a separate, frozen Stage A language experiment without making API calls."""

from __future__ import annotations

from copy import deepcopy
from pathlib import Path

from .collect.planner import plan_stage
from .prompts import FREEFORM_IDS, prompt_version
from .settings import Config, write_yaml
from .utils import write_json


def language_config(config: Config, models: tuple[str, ...], reps: int, seed: int) -> Config:
    if not models or reps < 2:
        raise ValueError("Select at least one model and at least two repetitions per language/framing.")
    cfg = deepcopy(config)
    selected = []
    for name in dict.fromkeys(models):
        selected.append(deepcopy(config.model(name)))
    for model in selected:
        if "A" not in model.get("stages", []):
            raise ValueError(f"{model['id']} does not support Stage A")
        model.update(optional=False, stages=["A"])
    cfg.models["models"] = selected
    cfg.experiment["experiment_name"] = "english-mandarin-stage-a"
    cfg.experiment["stages"] = {"A": {"prompts": FREEFORM_IDS.copy(), "reps": reps,
                                          "search_enabled": False, "batch_allowed": False}}
    cfg.experiment["optional_arms"] = {"mandarin": {"enabled": True, "stage": "A", "reps": reps}}
    cfg.experiment["collection"]["order_seed"] = seed
    # Serial execution per provider preserves the shuffled dispatch order.
    concurrency = {}
    for model in selected:
        concurrency[model["provider"]] = 1
    cfg.experiment["collection"]["concurrency"] = concurrency
    return cfg


def prepare_language(config: Config, models: tuple[str, ...], reps: int, seed: int, folder: Path) -> dict:
    cfg = language_config(config, models, reps, seed)
    if folder.exists() and any(folder.iterdir()):
        raise ValueError("Output directory is not empty; choose a new directory to preserve the frozen design.")
    folder.mkdir(parents=True, exist_ok=True)
    for name in ("models", "experiment", "universe", "factors", "sources"):
        write_yaml(folder / f"{name}.yaml", getattr(cfg, name))
    write_yaml(folder / "wrds_schema.yaml", cfg.schema)
    for name, value in cfg.prompts.items():
        write_yaml(folder / "prompts" / f"{name}.yaml", value)
    specs = plan_stage(cfg, "A")
    calls = []
    for spec in specs:
        calls.append(spec.as_dict())
    manifest = {"design": "english-mandarin-stage-a", "synthetic": False,
                "note": "Planned calls only; no model responses have been collected.",
                "models": list(dict.fromkeys(models)), "reps_per_cell": reps, "order_seed": seed,
                "planned_calls": len(specs), "prompt_version": prompt_version(cfg),
                "calls": calls}
    write_json(folder / "language_design.json", manifest)
    return manifest
