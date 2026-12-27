"""
Parsing, validazione e metriche per file Apache Hop (.hpl / .hwf).

Un LLM non produce una "classe" ma un documento XML: la valutazione e' quindi
scomposta in livelli, dal piu' semplice al piu' informativo:

1. Validita' sintattica  -> l'XML e' ben formato?
2. Tipo corretto         -> pipeline vs workflow (classificazione binaria)
3. Validita' strutturale -> hop che puntano a nodi esistenti, nodi isolati,
                            nomi duplicati, Start nei workflow
4. Nodi  (P/R/F1)        -> multinsieme dei tipi di transform/action generati
                            confrontato con quello atteso
5. Hop   (P/R/F1)        -> multinsieme delle coppie (tipo_da -> tipo_a):
                            misura se la topologia del flusso e' corretta
6. Entita' (recall)      -> nomi di tabelle, file, valori citati
                            nell'istruzione e presenti nell'XML generato
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field

from lxml import etree

# Tipi "di servizio" dei workflow: Start (SPECIAL) e Success sono sempre presenti
# e gonfierebbero le metriche; si possono escludere con ignore_service_nodes=True.
WORKFLOW_SERVICE_TYPES = {"SPECIAL", "SUCCESS"}


@dataclass
class HopGraph:
    """Rappresentazione minima di una pipeline/workflow Apache Hop."""

    well_formed: bool
    root: str | None = None                       # "pipeline" | "workflow" | altro
    nodes: list[tuple[str, str]] = field(default_factory=list)   # (nome, tipo)
    hops: list[tuple[str, str]] = field(default_factory=list)    # (da, a) per nome
    connections: set[str] = field(default_factory=set)
    text: str = ""                                # testo XML normalizzato
    error: str | None = None

    @property
    def node_types(self) -> list[str]:
        return [t for _, t in self.nodes]

    def type_of(self, name: str) -> str | None:
        for n, t in self.nodes:
            if n == name:
                return t
        return None

    def typed_hops(self) -> list[tuple[str, str]]:
        """Hop espressi come coppie di tipi (indipendenti dai nomi scelti)."""
        out = []
        for a, b in self.hops:
            ta, tb = self.type_of(a), self.type_of(b)
            if ta is not None and tb is not None:
                out.append((ta, tb))
        return out


# ── Parsing ───────────────────────────────────────────────────────────────────

def clean_llm_output(text: str) -> str:
    """Rimuove backtick markdown e testo prima del primo tag XML."""
    if text is None:
        return ""
    # alcuni modelli "reasoning" (es. Qwen) possono includere il ragionamento nel testo
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S)
    text = re.sub(r"^```[a-zA-Z]*\s*", "", text.strip())
    text = re.sub(r"\s*```$", "", text)
    first = text.find("<")
    return text[first:].strip() if first >= 0 else text.strip()


def parse_hop_xml(text: str) -> HopGraph:
    """Converte un XML Apache Hop in HopGraph. Non solleva eccezioni."""
    text = clean_llm_output(text)
    if not text:
        return HopGraph(well_formed=False, error="output vuoto")
    try:
        # encode: lxml rifiuta stringhe unicode con dichiarazione di encoding
        root = etree.fromstring(text.encode("utf-8"),
                                parser=etree.XMLParser(resolve_entities=False))
    except etree.XMLSyntaxError as e:
        return HopGraph(well_formed=False, text=text, error=str(e))

    g = HopGraph(well_formed=True, root=root.tag, text=text)
    if root.tag == "pipeline":
        elems, hop_path = root.findall("transform"), "order/hop"
    elif root.tag == "workflow":
        elems, hop_path = root.findall("actions/action"), "hops/hop"
    else:
        g.error = f"root inattesa: <{root.tag}>"
        return g

    for e in elems:
        g.nodes.append(((e.findtext("name") or "").strip(),
                        (e.findtext("type") or "").strip()))
        conn = (e.findtext("connection") or "").strip()
        if conn:
            g.connections.add(conn)
    for h in root.findall(hop_path):
        if (h.findtext("enabled") or "Y").strip().upper() == "N":
            continue
        g.hops.append(((h.findtext("from") or "").strip(),
                       (h.findtext("to") or "").strip()))
    return g


# ── Controlli strutturali ─────────────────────────────────────────────────────

def structural_checks(g: HopGraph) -> dict[str, bool]:
    """Controlli che non richiedono l'output atteso."""
    names = [n for n, _ in g.nodes]
    name_set = set(names)
    linked = {x for hop in g.hops for x in hop}
    checks = {
        "root_valida": g.root in ("pipeline", "workflow"),
        "ha_nodi": len(g.nodes) > 0,
        "nomi_unici": len(names) == len(name_set),
        "hop_validi": all(a in name_set and b in name_set for a, b in g.hops),
        # con un solo nodo non servono hop
        "nessun_nodo_isolato": len(g.nodes) <= 1 or name_set <= linked,
    }
    if g.root == "workflow":
        checks["ha_start"] = "SPECIAL" in g.node_types
    return checks


# ── Metriche di confronto ─────────────────────────────────────────────────────

def multiset_prf(pred: list, gold: list) -> tuple[float, float, float]:
    """Precision / recall / F1 su multinsiemi (conta le ripetizioni)."""
    cp, cg = Counter(pred), Counter(gold)
    tp = sum((cp & cg).values())
    if not cp and not cg:
        return 1.0, 1.0, 1.0
    p = tp / sum(cp.values()) if cp else 0.0
    r = tp / sum(cg.values()) if cg else 0.0
    f = 2 * p * r / (p + r) if p + r else 0.0
    return p, r, f


_IDENT_RE = re.compile(
    r'"([^"]+)"'                                  # testo tra virgolette
    r"|\b([\w./:-]+\.(?:csv|hpl|hwf|xlsx?|txt|json))\b"   # nomi di file
    r"|\b([A-Za-z]+_[A-Za-z0-9_]+)\b"             # identificatori snake_case
)


def extract_entities(instruction: str) -> set[str]:
    """Estrae dall'istruzione le entita' che devono comparire nell'XML."""
    ents = set()
    for m in _IDENT_RE.finditer(instruction or ""):
        val = next(x for x in m.groups() if x)
        ents.add(val.strip())
    return ents


def entity_recall(instruction: str, xml_text: str) -> float | None:
    """Frazione di entita' dell'istruzione presenti (case-insensitive) nell'XML."""
    ents = extract_entities(instruction)
    if not ents:
        return None
    low = (xml_text or "").lower()

    def _found(e: str) -> bool:
        e = e.lower()
        # Hop salva nome file ed estensione in tag separati (es. TextFileOutput)
        stem = re.sub(r"\.(csv|hpl|hwf|xlsx?|txt|json)$", "", e)
        return e in low or (stem != e and stem in low)

    return sum(_found(e) for e in ents) / len(ents)


def evaluate_generation(generated_xml: str, gold_xml: str, instruction: str = "",
                        expected_type: str | None = None,
                        ignore_service_nodes: bool = True) -> dict:
    """
    Confronta un XML generato con quello atteso e restituisce un dizionario
    piatto di metriche (comodo da trasformare in DataFrame).
    """
    pred = parse_hop_xml(generated_xml)
    gold = parse_hop_xml(gold_xml) if gold_xml else None
    expected_type = expected_type or (gold.root if gold else None)

    res = {
        "well_formed": pred.well_formed,
        "pred_type": pred.root,
        "type_correct": pred.root == expected_type if expected_type else None,
        "n_nodes_pred": len(pred.nodes),
        "n_nodes_gold": len(gold.nodes) if gold else None,
        "parse_error": pred.error,
    }

    checks = structural_checks(pred) if pred.well_formed else {}
    for k in ("root_valida", "ha_nodi", "nomi_unici", "hop_validi", "nessun_nodo_isolato"):
        res[f"chk_{k}"] = checks.get(k, False)
    res["chk_ha_start"] = checks.get("ha_start") if pred.root == "workflow" else None
    res["structural_valid"] = bool(checks) and all(checks.values())

    def _filter(types):
        if not ignore_service_nodes:
            return types
        return [t for t in types if t not in WORKFLOW_SERVICE_TYPES]

    def _filter_hops(hops):
        if not ignore_service_nodes:
            return hops
        return [h for h in hops if h[0] not in WORKFLOW_SERVICE_TYPES
                and h[1] not in WORKFLOW_SERVICE_TYPES]

    if gold is not None and gold.well_formed:
        res["node_precision"], res["node_recall"], res["node_f1"] = multiset_prf(
            _filter(pred.node_types), _filter(gold.node_types))
        res["hop_precision"], res["hop_recall"], res["hop_f1"] = multiset_prf(
            _filter_hops(pred.typed_hops()), _filter_hops(gold.typed_hops()))
        if not _filter(pred.node_types):
            # output senza nodi utili: niente punteggio "gratuito" sugli hop vuoti
            res["hop_precision"] = res["hop_recall"] = res["hop_f1"] = 0.0
        if not _filter_hops(gold.typed_hops()):
            # l'atteso non ha hop utili (es. un solo nodo): non c'e' nulla da misurare,
            # NaN viene escluso dalle medie invece di regalare 1
            res["hop_precision"] = res["hop_recall"] = res["hop_f1"] = float("nan")
    else:
        for k in ("node_precision", "node_recall", "node_f1",
                  "hop_precision", "hop_recall", "hop_f1"):
            res[k] = None

    res["entity_recall"] = entity_recall(instruction, pred.text) if instruction else None
    return res
