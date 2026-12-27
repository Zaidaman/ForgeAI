"""
Selezione degli esempi few-shot dal dataset.

Due strategie:
- "fixed":      il primo esempio easy, medium e hard (comportamento originale);
- "similarity": i k esempi con istruzione piu' simile (coseno sugli embedding).

In entrambe e' possibile escludere un caso (exclude_id): durante la valutazione
leave-one-out il caso in test NON deve comparire tra gli esempi, altrimenti il
modello vedrebbe la soluzione nel prompt (data leakage).
"""

from __future__ import annotations

from typing import Callable, Sequence

import numpy as np
import pandas as pd


# Tag che non cambiano la logica del flusso (metadati, date, impaginazione):
# toglierli dagli esempi riduce il prompt di circa il 25-30%.
_BOILERPLATE_TAGS = ["notepads", "attributes", "partitioning", "remotesteps",
                     "created_user", "created_date", "modified_user", "modified_date",
                     "extended_description", "pipeline_version", "workflow_version"]


def compact_hop_xml(xml: str) -> str:
    """Versione compatta di un XML Hop da usare come esempio few-shot.

    Mantiene transform/action, hop, parametri e <GUI> (richiesto dal system prompt);
    rimuove i metadati e gli elementi vuoti.
    """
    from lxml import etree

    try:
        root = etree.fromstring(xml.encode("utf-8"))
    except etree.XMLSyntaxError:
        return xml
    for tag in _BOILERPLATE_TAGS:
        for e in list(root.iter(tag)):
            e.getparent().remove(e)
    changed = True
    while changed:                      # elementi vuoti, anche annidati
        changed = False
        for e in list(root.iter()):
            if e is not root and len(e) == 0 and not (e.text or "").strip():
                e.getparent().remove(e)
                changed = True
    etree.indent(root, space=" ")
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + etree.tostring(root, encoding="unicode")


def estimate_tokens(text: str) -> int:
    """Stima prudente dei token: l'XML si tokenizza peggio della prosa (~3 caratteri/token)."""
    return len(text) // 3 + 1


class FewShotSelector:
    def __init__(self, df: pd.DataFrame,
                 embed_fn: Callable[[Sequence[str]], Sequence[Sequence[float]]] | None = None):
        # solo i casi con un XML atteso possono fare da esempio
        self.pool = df[df["has_output"]].reset_index(drop=True)
        self.embed_fn = embed_fn
        self._emb = None
        if embed_fn is not None and len(self.pool):
            self._emb = self._normalize(np.asarray(embed_fn(list(self.pool["instruction"])),
                                                   dtype=float))

    @staticmethod
    def _normalize(m: np.ndarray) -> np.ndarray:
        n = np.linalg.norm(m, axis=-1, keepdims=True)
        return m / np.where(n == 0, 1, n)

    def select(self, instruction: str, k: int = 3, strategy: str = "similarity",
               exclude_id: str | None = None) -> list[pd.Series]:
        if k <= 0:
            return []
        mask = (self.pool["id"] != exclude_id).to_numpy() if exclude_id else \
            np.ones(len(self.pool), dtype=bool)
        cand = self.pool[mask]

        if strategy == "fixed":
            out = []
            for diff in ("easy", "medium", "hard"):
                sub = cand[cand["difficulty"] == diff]
                if len(sub):
                    out.append(sub.iloc[0])
            # se k > 3 si completa con i successivi in ordine
            rest = cand[~cand["id"].isin([r["id"] for r in out])]
            out += [r for _, r in rest.iterrows()][: max(0, k - len(out))]
            return out[:k]

        if strategy == "similarity":
            if self._emb is None:
                raise ValueError("strategy='similarity' richiede embed_fn")
            q = self._normalize(np.asarray(self.embed_fn([instruction]), dtype=float))[0]
            sims = self._emb[mask] @ q
            order = np.argsort(-sims)[:k]
            return [cand.iloc[i] for i in order]

        raise ValueError(f"strategia sconosciuta: {strategy}")
