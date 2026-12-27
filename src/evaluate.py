"""
Valutazione leave-one-out di ForgeAI.

Per ogni esperimento (es. sistema completo e baseline zero-shot)
e per ogni caso del dataset con XML atteso:
  1. si genera l'XML escludendo il caso stesso dagli esempi few-shot;
  2. lo si salva su disco (cache): se la valutazione si interrompe, ad esempio
     per i limiti di token dell'API, rieseguendo si riparte da dove ci si e' fermati;
  3. si calcolano le metriche di src.hop_metrics.
"""

from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Callable

import jsonschema
import numpy as np
import pandas as pd

from .hop_metrics import evaluate_generation

METRIC_COLS = ["well_formed", "type_correct", "structural_valid", "node_f1", "hop_f1"]


# ── Configurazione ────────────────────────────────────────────────────────────

def load_config(config_path: str | Path, schema_path: str | Path) -> dict:
    """Carica il file di configurazione e lo valida con il relativo JSON schema."""
    config = json.loads(Path(config_path).read_text(encoding="utf-8"))
    schema = json.loads(Path(schema_path).read_text(encoding="utf-8"))
    jsonschema.validate(config, schema)
    return config


# ── Chiamate con retry ────────────────────────────────────────────────────────

class RateLimitStop(RuntimeError):
    """Limite dell'API troppo lungo da attendere: riprendere piu' tardi."""


_WAIT_RE = re.compile(r"try again in (?:(\d+)h)?(?:(\d+)m)?(?:([\d.]+)s)?", re.I)


def _suggested_wait(msg: str) -> float | None:
    m = _WAIT_RE.search(msg)
    if not m or not any(m.groups()):
        return None
    h, mi, s = (float(x) if x else 0.0 for x in m.groups())
    return h * 3600 + mi * 60 + s


def call_with_retry(fn: Callable[[], str], max_retries: int = 5,
                    max_wait_s: float = 120) -> str:
    for attempt in range(max_retries + 1):
        try:
            return fn()
        except Exception as e:  # errori di rete / rate limit dell'API
            msg = str(e)
            if "413" in msg or "request too large" in msg.lower():
                # il prompt da solo supera il limite al minuto: riprovare non serve
                raise RuntimeError(
                    "Richiesta troppo grande per i limiti al minuto del modello "
                    "(ridurre few_shot_k / top_k_rag / PROMPT_TOKEN_BUDGET o MAX_TOKENS). "
                    f"Dettaglio API: {msg[:300]}") from e
            is_rate = "429" in msg or "rate limit" in msg.lower()
            wait = _suggested_wait(msg) if is_rate else None
            wait = wait if wait is not None else min(2 ** attempt * 5, max_wait_s)
            if attempt == max_retries or wait > max_wait_s:
                if is_rate:
                    raise RateLimitStop(
                        f"Rate limit: attesa richiesta {wait:.0f}s. Rieseguire la "
                        f"cella piu' tardi, i risultati gia' generati sono in cache.") from e
                raise
            print(f"    errore ({type(e).__name__}), nuovo tentativo tra {wait:.0f}s")
            time.sleep(wait + 1)
    raise RuntimeError("unreachable")


# ── Esecuzione esperimenti ────────────────────────────────────────────────────

GenerateFn = Callable[..., str]


def run_experiment(df: pd.DataFrame, generate_fn: GenerateFn, exp: dict,
                   out_dir: str | Path, n_runs: int = 1, case_ids: list[str] | None = None,
                   sleep_s: float = 2, max_retries: int = 5, max_wait_s: float = 120,
                   verbose: bool = True) -> pd.DataFrame:
    """
    Esegue (o ricarica dalla cache) un esperimento sui casi del dataset.

    generate_fn(instruction, exclude_id=..., model=..., few_shot_k=..., top_k_rag=...,
                fewshot_strategy=..., temperature=...) -> str
    """
    exp_dir = Path(out_dir) / "generations" / exp["name"]
    exp_dir.mkdir(parents=True, exist_ok=True)
    params = {k: exp[k] for k in ("model", "few_shot_k", "top_k_rag",
                                  "fewshot_strategy", "temperature")}
    cases = df[df["has_output"]]
    if case_ids:
        cases = cases[cases["id"].isin(case_ids)]

    rows = []
    for _, case in cases.iterrows():
        for run in range(n_runs):
            xml_path = exp_dir / f"{case['id']}_run{run}.xml"
            meta_path = exp_dir / f"{case['id']}_run{run}.json"
            meta = json.loads(meta_path.read_text(encoding="utf-8")) \
                if xml_path.exists() and meta_path.exists() else None
            # la cache vale solo se e' stata generata con gli stessi parametri
            if meta is not None and all(meta.get(k) == v for k, v in params.items()):
                xml = xml_path.read_text(encoding="utf-8")
                cached = True
            else:
                t0 = time.perf_counter()
                xml = call_with_retry(
                    lambda: generate_fn(case["instruction"], exclude_id=case["id"], **params),
                    max_retries=max_retries, max_wait_s=max_wait_s)
                meta = {"latency_s": round(time.perf_counter() - t0, 2), **params}
                xml_path.write_text(xml, encoding="utf-8")
                meta_path.write_text(json.dumps(meta, indent=2), encoding="utf-8")
                cached = False
                time.sleep(sleep_s)

            m = evaluate_generation(xml, case["outputs"][0], case["instruction"],
                                    expected_type=case["type"])
            rows.append({"experiment": exp["name"], "id": case["id"],
                         "difficulty": case["difficulty"], "type": case["type"],
                         "run": run, "latency_s": meta.get("latency_s"), **m})
            if verbose:
                print(f"  [{exp['name']}] caso {case['id']} run {run} "
                      f"{'(cache)' if cached else ''} node_f1={m['node_f1']} "
                      f"hop_f1={m['hop_f1']}")
    return pd.DataFrame(rows)


def run_all(df: pd.DataFrame, generate_fn: GenerateFn, config: dict) -> pd.DataFrame:
    """Esegue tutti gli esperimenti abilitati e salva un CSV riassuntivo."""
    out_dir = Path(config["output_dir"])
    results = []
    for exp in config["experiments"]:
        if not exp.get("enabled", True):
            continue
        print(f"\n=== Esperimento: {exp['name']} — {exp.get('description', '')}")
        try:
            results.append(run_experiment(
                df, generate_fn, exp, out_dir,
                n_runs=exp.get("n_runs", config["n_runs"]),
                case_ids=config.get("case_ids"),
                sleep_s=config["sleep_between_calls_s"],
                max_retries=config["max_retries"],
                max_wait_s=config["max_wait_s"]))
        except RateLimitStop as e:
            print(f"\n⚠ {e}")
            break
        except RuntimeError as e:
            # es. modello con limiti incompatibili: si passa all'esperimento successivo
            print(f"\n⚠ Esperimento {exp['name']} interrotto: {e}")
    res = pd.concat(results, ignore_index=True) if results else pd.DataFrame()
    if len(res):
        out_dir.mkdir(parents=True, exist_ok=True)
        res.to_csv(out_dir / "results.csv", index=False)
    return res


def load_cached_results(df: pd.DataFrame, config: dict) -> pd.DataFrame:
    """Ricalcola le metriche solo dalle generazioni in cache, senza chiamare l'API."""
    def _no_call(*a, **k):
        raise RateLimitStop("generazione mancante in cache")

    results = []
    for exp in config["experiments"]:
        if not exp.get("enabled", True):
            continue
        try:
            results.append(run_experiment(df, _no_call, exp, config["output_dir"],
                                          n_runs=exp.get("n_runs", config["n_runs"]),
                                          case_ids=config.get("case_ids"), verbose=False))
        except RateLimitStop:
            print(f"  {exp['name']}: cache incompleta, saltato")
    return pd.concat(results, ignore_index=True) if results else pd.DataFrame()


# ── Statistiche ───────────────────────────────────────────────────────────────

def bootstrap_ci(values, n_boot: int = 2000, alpha: float = 0.05,
                 seed: int = 42) -> tuple[float, float, float]:
    """Media e intervallo di confidenza bootstrap (percentile) al 95%."""
    v = np.asarray([x for x in values if x is not None and not pd.isna(x)], dtype=float)
    if len(v) == 0:
        return np.nan, np.nan, np.nan
    rng = np.random.default_rng(seed)
    means = rng.choice(v, size=(n_boot, len(v)), replace=True).mean(axis=1)
    return v.mean(), np.quantile(means, alpha / 2), np.quantile(means, 1 - alpha / 2)


def summary_table(res: pd.DataFrame, metrics: list[str] = METRIC_COLS) -> pd.DataFrame:
    """Media ± IC95% bootstrap per esperimento e metrica."""
    rows = []
    for exp, g in res.groupby("experiment", sort=False):
        row = {"experiment": exp, "n": len(g)}
        for m in metrics:
            mean, lo, hi = bootstrap_ci(g[m].astype(float))
            row[m] = mean
            row[f"{m}_ci"] = f"[{lo:.2f}, {hi:.2f}]"
        row["latency_s"] = g["latency_s"].mean()
        rows.append(row)
    return pd.DataFrame(rows).set_index("experiment")
