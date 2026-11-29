"""Texto das ofertas: modelo com variáveis, sem inventar preços ou links ausentes."""
import re

from app.models.product import Product

# Nome em negrito, "De" riscado, preço em destaque e o aviso de que preço e estoque mudam.
# O #publi não entra aqui: ele é acrescentado no envio (messages.with_disclosure) e não pode ser removido.
DEFAULT_TEMPLATE = """🔥 *{titulo}*

❌ De ~R$ {preco_de}~
💸 Por *R$ {preco_por}*{condicao}{desconto}
🎟️ {cupom} (ative no anúncio)

🛒 Compre aqui: {link}

_Preço e estoque podem mudar a qualquer momento._"""

# Variáveis obrigatórias na linha: se o produto não tiver o dado, a linha inteira some.
LINE_VARIABLES = {
    "titulo": "Nome do produto",
    "preco_de": "Preço anterior (só aparece quando é maior que o atual)",
    "preco_por": "Preço atual",
    "link": "Link de compra (afiliado)",
    "loja": "Loja ou vendedor",
    "categoria": "Categoria do produto",
    "chamada": 'Chamada que muda com o desconto: 40% ou mais = "🔥 OFERTA IMPERDÍVEL! 🔥", 15% a 39% = '
               '"🔥 SUPER OFERTA! 🔥", menos que isso ou sem desconto = "🛍️ OFERTA"',
    "condicoes": 'Uma linha para cada condição do produto, só as que valem: preço no Pix (e no cartão), '
                 'conta no Mercado Pago (e o preço sem ela) e cupom do anúncio. Sem condições, a linha some',
    "cupom": 'Cupom do anúncio, como o Mercado Livre mostra: "10% OFF com cupom", "R$ 3.199 com cupom" '
             '(a linha some quando não há cupom)',
}
# Variáveis opcionais: viram texto vazio quando não há dado, sem apagar a linha.
INLINE_VARIABLES = {
    "condicao": 'Condição do preço com espaço antes, por exemplo " no Pix". Promoção do Mercado Pago já mostra '
                'o preço no Pix e no cartão: " com conta no Mercado Pago (Pix ou cartão: R$ 33,14)"',
    "preco_sem_mp": 'Preço no Pix ou no cartão quando a promoção é só do Mercado Pago (vazio nos outros casos)',
    "desconto": 'Desconto com espaço antes, por exemplo " (44% OFF)"',
    "desconto_pct": 'Só o número do desconto, por exemplo "44"',
}
VARIABLES = {**LINE_VARIABLES, **INLINE_VARIABLES}
_PLACEHOLDER = re.compile(r"\{([a-z_]+)\}")


def _money(value: float) -> str:
    return f"{value:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def discount_percent(price: float | None, original_price: float | None) -> int | None:
    """Percentual de desconto, só quando os dois preços existem e o anterior é maior."""
    if price is None or original_price is None or original_price <= price or original_price <= 0:
        return None
    # Arredonda para baixo, como o Mercado Livre exibe (44,6% aparece como 44% OFF).
    return int((original_price - price) / original_price * 100)


def is_mercado_pago(note: str | None) -> bool:
    """A condição do preço é ter saldo no Mercado Pago (promoção que nem todo comprador tem)."""
    return "mercado pago" in (note or "").lower()


def clean_coupon(text: str | None) -> str:
    """Texto do cupom lido no anúncio, curto e legível. Sem a palavra "cupom", ganha o prefixo "Cupom:"."""
    text = " ".join((text or "").split())[:120].strip(" ·-")
    if not text:
        return ""
    text = re.sub(r"\bcup[oó]n\b", "cupom", text, flags=re.I)
    text = re.sub(r"\bcupom\b", "cupom", text, flags=re.I)
    return text if "cupom" in text.lower() else f"Cupom: {text}"


def headline(discount: int | None) -> str:
    """Chamada da oferta conforme o desconto real (nunca promete mais do que o preço mostra)."""
    if discount and discount >= 40:
        return "🔥 OFERTA IMPERDÍVEL! 🔥"
    if discount and discount >= 15:
        return "🔥 SUPER OFERTA! 🔥"
    return "🛍️ OFERTA"


def condition_lines(product: Product) -> str:
    """Condições do produto, uma por linha, só as que existem (nada é inventado)."""
    price = product.price
    if price is None:
        return ""
    note = (getattr(product, "price_note", "") or "").strip()
    regular = getattr(product, "regular_price", None)
    other = f"R$ {_money(regular)}" if regular and regular > price else ""
    lines = []
    if is_mercado_pago(note):
        lines.append("💳 Preço com conta no Mercado Pago" + (f" · Pix ou cartão: {other}" if other else ""))
    elif "pix" in note.lower():
        lines.append("💠 Preço no Pix" + (f" · No cartão: {other}" if other else ""))
    elif note:
        lines.append(f"💳 Preço {note}")
    coupon = clean_coupon(getattr(product, "coupon", ""))
    if coupon:
        lines.append(f"🎟️ {coupon} (ative no anúncio)")
    return "\n".join(lines)


def unknown_variables(template: str) -> list[str]:
    return sorted({name for name in _PLACEHOLDER.findall(template) if name not in VARIABLES})


def _values(product: Product) -> dict[str, str]:
    price, original = product.price, product.original_price
    discount = discount_percent(price, original)
    note = (getattr(product, "price_note", "") or "").strip()
    regular = getattr(product, "regular_price", None)
    # Promoção só do Mercado Pago: nem todo mundo tem conta, então a mensagem mostra o preço no Pix e no cartão.
    without_mp = _money(regular) if is_mercado_pago(note) and regular and price is not None and regular > price else ""
    condition = f" {note}" if note and price is not None else ""
    if is_mercado_pago(note) and price is not None:
        condition = " com conta no Mercado Pago" + (f" (Pix ou cartão: R$ {without_mp})" if without_mp else "")
    return {
        "titulo": (product.title or "").strip(),
        "preco_de": _money(original) if discount is not None else "",
        "preco_por": _money(price) if price is not None else "",
        "link": (product.affiliate_url or "").strip(),
        "loja": (product.store or "").strip(),
        "categoria": (product.category or "").strip(),
        "cupom": clean_coupon(getattr(product, "coupon", "")),
        "chamada": headline(discount) if price is not None else "",
        "condicoes": condition_lines(product),
        "condicao": condition,
        "preco_sem_mp": without_mp,
        "desconto": f" ({discount}% OFF)" if discount else "",
        "desconto_pct": str(discount) if discount else "",
    }


def render_template(template: str, product: Product) -> str:
    values = _values(product)
    lines = []
    for line in template.splitlines():
        names = _PLACEHOLDER.findall(line)
        if any(name in LINE_VARIABLES and not values[name] for name in names):
            continue  # falta um dado obrigatório desta linha: a linha não aparece
        lines.append(_PLACEHOLDER.sub(lambda m: values.get(m.group(1), m.group(0)), line))
    text = "\n".join(lines)
    text = re.sub(r"\n{3,}", "\n\n", text)  # linhas removidas não deixam buracos
    return text.strip()


def standard_offer_text(product: Product, template: str | None = None) -> str:
    """Monta a mensagem de oferta com o modelo configurado (ou o padrão)."""
    return render_template(template.strip() if template and template.strip() else DEFAULT_TEMPLATE, product)


DISCLOSURE_DEFAULT = "#publi"


def clean_disclosure(text: str | None) -> str:
    """Identificação de publicidade; nunca fica vazia."""
    text = " ".join((text or "").split())[:40]
    return text or DISCLOSURE_DEFAULT


def with_disclosure(message: str, disclosure: str | None) -> str:
    """Texto que vai para o grupo: a identificação de publicidade na primeira linha, sempre.
    Ela não fica guardada na publicação, então editar o texto à mão não a remove."""
    tag = clean_disclosure(disclosure)
    body = (message or "").strip()
    first = next((line.strip() for line in body.splitlines() if line.strip()), "")
    if first.casefold().startswith(tag.casefold()):
        return body
    return f"{tag}\n\n{body}" if body else tag


def normalize_offer_text(message: str) -> str:
    """Remove textos promocionais antigos sem acrescentar conteúdo à mensagem."""
    legacy_lines = {
        "Link de afiliado: posso receber comissão pela compra, sem custo adicional para você.",
        "Link de afiliado: posso receber comissÃƒÂ£o pela compra, sem custo adicional para vocÃƒÂª.",
        "Link de afiliado: posso receber comissÃ£o pela compra, sem custo adicional para vocÃª.",
    }
    lines = [line for line in message.splitlines() if line.strip() not in legacy_lines]
    while lines and not lines[0].strip():
        lines.pop(0)
    if lines and lines[0].strip().casefold() == "#publi":
        lines.pop(0)
    return "\n".join(lines).strip()


def is_legacy_offer_text(message: str) -> bool:
    first_line = next((line.strip() for line in message.splitlines() if line.strip()), "")
    return first_line.casefold() == "#publi"
