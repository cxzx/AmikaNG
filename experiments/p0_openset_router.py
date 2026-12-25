from experiments.p0_openset_synonym import run as run_synonym

summary = run_synonym(
  prompt_path=ROOT / "experiments/p0_openset_synonym_prompts.json",
  prompt_sha256=frozen_prompt_sha256,
  out_path=ROOT / "experiments/p0_openset_synonym_results.json",
  train_caps=train_caps,
  heldout_caps=heldout_caps,
  predictors={
    "closed": predict_closed_label,
    "open": predict_open_label,
    "hybrid": predict_hybrid_label,
  },
  config=resolved_run_config,
)
print(json.dumps(summary, ensure_ascii=False, indent=2))
