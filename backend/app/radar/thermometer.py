"""Termômetro de preço de uma oferta (puro, sem banco).

O Mercado Livre não mostra o histórico de preço, e o "De R$ X" é informado pelo vendedor. O radar lê os mesmos
anúncios todo dia; com essas leituras dá para dizer se o preço de hoje está mesmo bom:
menor preço em 30 dias, abaixo da média, normal, ou um "De" acima de tudo o que já se viu (desconto de vitrine).
"""
from dataclasses import dataclass, field
from datetime import datetime, timedelta

MIN_POINTS = 3          # leituras mínimas para dar um veredito
MIN_DAYS = 3            # e dias de histórico
NEAR_MIN = 0.01         # até 1% acima do menor preço conta como "menor preço"
BELOW_AVG = 0.05        # 5% abaixo da média
FAKE_FROM = 1.15        # "De" 15% acima do maior preço visto
FAKE_NOT_LOW = 0.97     # ...e o preço de hoje não está abaixo da média

VERDICTS = {
    "lowest": "Menor preço em 30 dias",
    "below_avg": "Abaixo da média",
    "normal": "Preço normal",
    "fake_discount": "Desconto de vitrine",
    "short_history": "Histórico curto",
}
# Peso de cada veredito na ordem da tela "Ofertas do dia".
BONUS = {"lowest": 22, "below_avg": 12, "normal": 0, "fake_discount": -25, "short_history": 0}


@dataclass
class Thermometer:
    price: float | None
    low: float | None = None
    high: float | None = None
    avg: float | None = None
    points: int = 0
    days: float = 0
    prev_day: float | None = None       # último preço lido antes das últimas 20 h
    prev_week: float | None = None      # último preço lido antes de 6 dias atrás
    drop_day_pct: float = 0             # quanto baixou desde a leitura anterior a ontem (negativo = subiu)
    drop_week_pct: float = 0
    is_new: bool = False                # anúncio visto pela primeira vez nas últimas 24 h
    fake_from: bool = False             # o "De" do anúncio é bem maior que qualquer preço visto em 30 dias
    verdict: str = "short_history"
    changes: list[str] = field(default_factory=list)

    @property
    def label(self) -> str:
        return VERDICTS[self.verdict]

    def rank(self, score: int) -> float:
        """Ordem da tela: nota da oferta + veredito + o que mudou (queda de preço e novidade)."""
        drop = max(self.drop_day_pct, self.drop_week_pct / 2)
        # "De" inflado engorda o desconto da nota: mesmo com preço bom, a oferta perde posições.
        fake = -12 if self.fake_from and self.verdict != "fake_discount" else 0
        return score + BONUS[self.verdict] + max(-10.0, min(20.0, drop)) + (6 if self.is_new else 0) + fake

    def as_dict(self) -> dict:
        return {"low": self.low, "high": self.high, "avg": self.avg, "points": self.points, "days": round(self.days, 1),
                "prev_day": self.prev_day, "prev_week": self.prev_week, "drop_day_pct": round(self.drop_day_pct, 1),
                "drop_week_pct": round(self.drop_week_pct, 1), "is_new": self.is_new, "fake_from": self.fake_from, "verdict": self.verdict,
                "label": self.label, "changes": self.changes}


def _pct(before: float | None, now: float | None) -> float:
    if not before or now is None:
        return 0.0
    return (before - now) / before * 100


def _money(value: float) -> str:
    return f"R$ {value:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def measure(price: float | None, original: float | None, history: list[tuple[datetime, float]],
            first_seen: datetime | None, now: datetime) -> Thermometer:
    """history: leituras (quando, preço) dos últimos 30 dias deste anúncio, em qualquer ordem."""
    t = Thermometer(price=price)
    points = sorted((when, value) for when, value in history if value is not None)
    t.is_new = first_seen is not None and first_seen >= now - timedelta(hours=24)
    if points:
        values = [v for _, v in points]
        t.low, t.high, t.points = min(values), max(values), len(values)
        t.avg = round(sum(values) / len(values), 2)
        t.days = (points[-1][0] - points[0][0]).total_seconds() / 86400
        before_day = [v for when, v in points if when < now - timedelta(hours=20)]
        before_week = [v for when, v in points if when < now - timedelta(days=6)]
        t.prev_day = before_day[-1] if before_day else None
        t.prev_week = before_week[-1] if before_week else None
        t.drop_day_pct = _pct(t.prev_day, price)
        t.drop_week_pct = _pct(t.prev_week, price)
    if t.drop_day_pct >= 3:
        t.changes.append(f"Baixou {t.drop_day_pct:.0f}% desde ontem")
    elif t.drop_day_pct <= -3:
        t.changes.append(f"Subiu {-t.drop_day_pct:.0f}% desde ontem")
    if t.drop_week_pct >= 5 and t.drop_week_pct > t.drop_day_pct + 2:
        t.changes.append(f"Baixou {t.drop_week_pct:.0f}% na semana")
    if t.is_new:
        t.changes.append("Novidade no radar")
    if price is None or t.points < MIN_POINTS or t.days < MIN_DAYS:
        # Sem histórico suficiente, só dá para desconfiar de um "De" muito acima do preço de hoje.
        t.verdict = "short_history"
        return t
    t.fake_from = bool(original and original > t.high * FAKE_FROM)
    if t.fake_from:
        t.changes.append(f"O \"De\" ({_money(original)}) nunca foi visto: em 30 dias custou até {_money(t.high)}")
    if price <= t.low * (1 + NEAR_MIN) and t.high > t.low * 1.03:
        t.verdict = "lowest"
    elif price < t.avg * (1 - BELOW_AVG):
        t.verdict = "below_avg"
    elif t.fake_from and price >= t.avg * FAKE_NOT_LOW:
        t.verdict = "fake_discount"
    else:
        t.verdict = "normal"
    return t
