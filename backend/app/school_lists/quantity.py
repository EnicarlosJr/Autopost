"""Quanto comprar de cada opção da lista escolar (puro, sem banco).

A escola pede "4 lápis", "2 caixas" ou "500 folhas"; o anúncio vende unidade, kit com 12 ou pacote de 100 folhas.
`need` lê o pedido e `plan` diz quantas embalagens do anúncio comprar e o que sobra.

Na dúvida (pedido sem número, ou medida que o anúncio não informa), devolve None e vale a quantidade que você digitou.
As medidas do nome do item ("cola 90 g", "caderno 96 folhas") descrevem cada unidade, não o total: só o "como a escola
pede" com medida ("500 folhas", "1 kg") vira total.
"""
import math
import re
from dataclasses import dataclass
from app.school_lists.matching import plain, spec

MAX_QTY = 999
MEASURES = ("folhas", "g", "ml")
MEASURE_LABEL = {"folhas": "{} folhas", "g": "{} g", "ml": "{} ml"}


def measure_label(unit: str, value: float) -> str:
    return "1 folha" if unit == "folhas" and value == 1 else MEASURE_LABEL[unit].format(_fmt(value))
WORD_NUMBERS = {"um": 1, "uma": 1, "dois": 2, "duas": 2, "tres": 3, "quatro": 4, "cinco": 5, "seis": 6, "sete": 7,
                "oito": 8, "nove": 9, "dez": 10, "doze": 12, "duzia": 12, "meia": 6}
# Palavras de embalagem: "2 caixas" pede duas caixas, qualquer que seja o tamanho da caixa do anúncio.
CONTAINERS = ("caixa", "caixas", "cx", "pacote", "pacotes", "pct", "kit", "kits", "jogo", "jogos", "estojo", "estojos",
              "tubo", "tubos", "pote", "potes", "rolo", "rolos", "bloco", "blocos", "resma", "resmas", "frasco", "frascos",
              "conjunto", "conjuntos", "refil", "refis", "vidro", "vidros", "cartela", "cartelas", "envelope", "envelopes")

OTHER_MEASURES = {"m", "mt", "mts", "metro", "metros", "cm", "mm", "jarda", "jardas"}


@dataclass
class Need:
    kind: str           # "units" (unidades), "containers" (embalagens) ou "measure" (folhas, g, ml no total)
    amount: float       # unidades, embalagens ou a medida total
    unit: str = ""      # para "measure": folhas | g | ml
    each_pack: int = 1  # unidades em cada embalagem que a escola cita ("caixa com 12 lápis")
    word: str = ""      # a embalagem pedida ("rolo", "pacote"): um anúncio "com 6 rolos" vale 6 delas

    @property
    def label(self) -> str:
        if self.kind == "measure":
            return measure_label(self.unit, self.amount)
        if self.kind == "containers":
            if self.word:
                return f"{_fmt(self.amount)} {self.word}{'' if self.amount == 1 else ('es' if self.word.endswith('r') else 's')}"
            return f"{_fmt(self.amount)} {'embalagem' if self.amount == 1 else 'embalagens'}"
        return f"{_fmt(self.amount)} un."


@dataclass
class Plan:
    qty: int            # quantas vezes comprar o anúncio
    need: str           # o que a escola pede ("4 un.", "500 folhas")
    pack: str = ""      # o que vem no anúncio, quando não é uma unidade ("kit c/ 12", "100 folhas")
    leftover: str = ""  # o que sobra ("sobram 8")

    @property
    def note(self) -> str:
        parts = [f"pede {self.need}"]
        if self.pack:
            parts.append(f"anúncio: {self.pack}")
        parts.append(f"comprar {self.qty}")
        if self.leftover:
            parts.append(self.leftover)
        return " · ".join(parts)


def _fmt(value: float) -> str:
    return f"{value:g}".replace(".", ",")


def _count(text: str) -> tuple[float | None, str]:
    """Número no começo do texto ("4", "04", "duas", "1 dúzia") e o resto."""
    t = plain(text).strip(" -–:.")
    match = re.match(r"^(\d{1,4}(?:[.,]\d+)?)\s*(?:x\b|-|–)?\s*(.*)$", t)
    if match:
        value, rest = float(match.group(1).replace(",", ".")), match.group(2).strip()
    else:
        word, _, rest = t.partition(" ")
        if word == "meia" and rest.startswith("duzia"):
            return 6.0, rest[5:].lstrip("s").strip()
        if word not in WORD_NUMBERS:
            return None, t
        value = float(WORD_NUMBERS[word])
    if re.match(r"^duzias?\b", rest):                  # "2 dúzias", "uma dúzia"
        return value * 12, re.sub(r"^duzias?\s*(?:de\s+)?", "", rest)
    return value, rest


def _pack(text: str) -> int:
    packs = spec(text).get("pack")
    return int(max(packs)) if packs else 1


def _measure(text: str) -> tuple[str, float] | None:
    found = spec(text)
    for unit in MEASURES:
        if found.get(unit):
            return unit, max(found[unit])
    return None


def _first_word(text: str) -> str:
    return (re.findall(r"[a-z]+", plain(text)) or [""])[0]


def _is_container(text: str) -> bool:
    return _first_word(text) in CONTAINERS


def _singular(word: str) -> str:
    if word.endswith("es") and word[:-2] in CONTAINERS:
        return word[:-2]
    return word[:-1] if word.endswith("s") and word[:-1] in CONTAINERS else word


def _count_of(word: str, title: str) -> int:
    """Quantas embalagens iguais à pedida o anúncio traz ("Papel higiênico com 04 rolos" → 4)."""
    if not word:
        return 1
    found = [int(n) for n in re.findall(rf"\b(\d{{1,3}})\s*{re.escape(word)}(?:s|es)?\b", plain(title))]
    return max(found) if found else 1


def need(item_name: str, requested: str) -> Need | None:
    """O que a escola pede, lido do "como a escola pede" (ou do número no começo do nome do item)."""
    text = (requested or "").strip()
    count, rest = _count(text) if text else (None, "")
    if count is None and not text:
        count, rest = _count(item_name or "")
        if count is None:
            return None
        rest = ""                                   # o resto é o nome do item, não uma medida
    each_pack = _pack(item_name or "")
    if text:
        # "500 folhas", "1 kg": o número é a própria medida. "2 pacotes de 100 folhas": 2 x 100.
        inner = _measure(rest) if rest else None
        whole = _measure(text)
        if inner and count is not None:
            return Need("measure", count * inner[1], inner[0])
        if whole:
            return Need("measure", whole[1], whole[0])
        if count is None:
            return None
        if (re.findall(r"[a-z]+", rest) or [""])[0] in OTHER_MEASURES:
            return None                             # "4 metros": medida que o anúncio não costuma dizer igual
        if _is_container(rest):
            return Need("containers", count, each_pack=max(each_pack, _pack(rest)), word=_singular(_first_word(rest)))
    if count <= 0:
        return None
    if _is_container(item_name or ""):
        return Need("containers", count, each_pack=each_pack, word=_singular(_first_word(item_name)))
    return Need("units", count * each_pack)


def plan(want: Need | None, title: str) -> Plan | None:
    """Quantas vezes comprar o anúncio para cumprir o pedido. None quando não dá para saber."""
    if want is None or not (title or "").strip():
        return None
    pack = _pack(title)
    if want.kind == "measure":
        got = _measure(title)
        if not got or got[0] != want.unit:
            return None
        # Folhas no título já são o total ("Resma 1000 folhas kit 2 und"); g e ml são de cada unidade do kit.
        per = got[1] if want.unit == "folhas" else got[1] * pack
        if per <= 0 or want.amount <= 0:
            return None                             # "0 folhas" no título ou no pedido: não dá para calcular
        qty = max(1, math.ceil(round(want.amount / per, 6)))
        left = qty * per - want.amount
        pack_text = measure_label(want.unit, per)
        return Plan(min(qty, MAX_QTY), want.label, pack_text,
                    f"sobram {measure_label(want.unit, left)}" if left > 0 else "")
    if want.kind == "containers":
        # A escola diz a quantidade de embalagens. Só convertemos quando os dois lados dizem quantas unidades vêm.
        if want.each_pack > 1 and pack > 1 and pack != want.each_pack:
            units = want.amount * want.each_pack
            qty = max(1, math.ceil(units / pack))
            left = qty * pack - units
            return Plan(min(qty, MAX_QTY), f"{_fmt(units)} un.", f"c/ {pack} un.", f"sobram {_fmt(left)} un." if left > 0 else "")
        same = _count_of(want.word, title)          # "4 rolos" pedidos, anúncio "com 6 rolos"
        if same > 1:
            qty = max(1, math.ceil(want.amount / same))
            left = qty * same - want.amount
            return Plan(min(qty, MAX_QTY), want.label, f"{same} {want.word}s",
                        f"sobram {_fmt(left)}" if left > 0 else "")
        qty = max(1, math.ceil(want.amount))
        return Plan(min(qty, MAX_QTY), want.label, "")
    qty = max(1, math.ceil(want.amount / pack))
    left = qty * pack - want.amount
    return Plan(min(qty, MAX_QTY), want.label, f"c/ {pack} un." if pack > 1 else "",
                f"sobram {_fmt(left)} un." if left > 0 else "")
