"""Listas escolares: quantidade a comprar pelo pedido da escola e comparação pelo custo de cumprir o pedido."""
import pytest
from app.campaigns.search_service import suspicious_term
from app.school_lists import matching, service
from app.school_lists.quantity import need, plan
from tests.test_publication_flow import env  # noqa: F401  (fixture)
from tests.test_school_search import _cand


@pytest.mark.parametrize("name, requested, title, qty, note", [
    ("Lápis preto", "4", "Lápis Preto Nº2 Kit c/ 12", 1, "pede 4 un. · anúncio: c/ 12 un. · comprar 1 · sobram 8 un."),
    ("Lápis preto", "4", "Lápis Preto Nº2 Faber", 4, "pede 4 un. · comprar 4"),
    ("Lápis preto", "4", "Lápis preto kit c/ 3", 2, "pede 4 un. · anúncio: c/ 3 un. · comprar 2 · sobram 2 un."),
    ("Giz de cera", "2 caixas", "Giz de cera caixa com 12", 2, "pede 2 caixas · comprar 2"),
    ("Papel higiênico folha dupla", "4 rolos", "Papel Higiênico Folha Dupla Com 04 Rolos Neve", 1, "pede 4 rolos · anúncio: 4 rolos · comprar 1"),
    ("Papel higiênico folha dupla", "4 rolos", "Papel Higiênico Mili 6 Rolos 60 Metros", 1, "pede 4 rolos · anúncio: 6 rolos · comprar 1 · sobram 2"),
    ("Balão nº 9", "2 pacotes", "Balão São Roque N9 50 unidades", 2, "pede 2 pacotes · comprar 2"),
    ("Papel sulfite A4", "500 folhas", "Papel Sulfite A4 100 folhas", 5, "pede 500 folhas · anúncio: 100 folhas · comprar 5"),
    ("Papel sulfite A4", "500 folhas", "Resma sulfite A4 500 folhas", 1, "pede 500 folhas · anúncio: 500 folhas · comprar 1"),
    ("Massinha", "1 kg", "Massinha 500g", 2, "pede 1000 g · anúncio: 500 g · comprar 2"),
    ("Folha A4", "2 pacotes de 100 folhas", "Papel A4 50 folhas", 4, "pede 200 folhas · anúncio: 50 folhas · comprar 4"),
    ("Cola branca 90 g", "2", "Cola branca 90g", 2, "pede 2 un. · comprar 2"),          # 90 g é o tamanho de cada uma
    ("Caixa de lápis de cor 12 cores", "1", "Lápis de cor 12 cores", 1, "pede 1 caixa · comprar 1"),
    ("Borracha", "uma dúzia", "Borracha branca c/ 24", 1, "pede 12 un. · anúncio: c/ 24 un. · comprar 1 · sobram 12 un."),
    ("Borracha", "meia dúzia", "Borracha branca", 6, "pede 6 un. · comprar 6"),
    ("Caixa com 12 lápis", "2", "Lápis kit c/ 24", 1, "pede 24 un. · anúncio: c/ 24 un. · comprar 1"),
])
def test_plan_reads_what_the_school_asks(name, requested, title, qty, note):
    p = plan(need(name, requested), title)
    assert p is not None and p.qty == qty and p.note == note


@pytest.mark.parametrize("name, requested, title", [
    ("Tesoura", "", "Tesoura sem ponta"),                  # sem número: vale o que você digitou
    ("Papel sulfite", "500 folhas", "Papel sulfite A4"),   # o anúncio não diz quantas folhas
    ("Lápis", "4", ""),                                    # anúncio ainda não lido
    ("TNT laranja", "4 metros", "TNT laranja"),            # medida que a regra não conhece
])
def test_plan_gives_up_when_unsure(name, requested, title):
    assert plan(need(name, requested), title) is None


def test_number_in_the_item_name_counts_when_nothing_else_is_said():
    assert plan(need("4 lápis preto", ""), "Lápis preto kit c/ 12").qty == 1


def test_pick_compares_the_cost_of_meeting_the_request():
    # A escola pede 4 lápis: o kit com 4 por R$ 6 sai mais barato que 4 unidades de R$ 2 (R$ 8).
    ref = matching.make_reference("Lápis preto nº 2", "", "Lápis Preto Nº2 Faber", requested="4")
    cands = [_cand(1, "Lápis Preto Nº 2 Unidade", 2.0), _cand(2, "Lápis Preto Nº 2 Kit c/ 4", 6.0),
             _cand(3, "Lápis Preto Nº 2 Kit c/ 24", 30.0)]                    # sobra demais: fora
    out = matching.pick(ref, cands, [], [0, 1, 2], suspicious=suspicious_term)
    cheap = out["slots"]["0"]
    assert [c["listing_id"] for c in cheap] == [2, 1]
    assert cheap[0]["buy_qty"] == 1 and cheap[0]["cost"] == 6.0 and "kit c/ 4" in cheap[0]["signals"]
    assert cheap[1]["buy_qty"] == 4 and cheap[1]["cost"] == 8.0
    assert out["reasons"] == {"vem em kit de 24": 1}
    # "mais barato" também pelo custo: a opção atual é 4 x R$ 1,80 = R$ 7,20; o kit de R$ 6 ganha, a unidade não.
    full = matching.pick(ref, cands, [{"slot": s, "price": 1.8, "cost": 7.2, "url": f"https://x/{s}"} for s in (0, 1, 2)], [],
                         suspicious=suspicious_term)
    assert [c["listing_id"] for c in full["cheaper"]] == [2]


def test_kit_is_still_refused_when_the_school_asks_for_one_unit():
    ref = matching.make_reference("Cola branca 90 g", "", "Cola Branca Tenaz 90g", requested="1")
    assert matching.compare(ref, "Cola Branca 90g Kit c/ 6")[0] == "vem em kit de 6"


def test_option_quantity_is_automatic_until_you_type_it(env):
    client, _ = env
    lid = client.post("/api/school-lists", json={"grade": "1º ano"}).json()["id"]
    item = client.post(f"/api/school-lists/{lid}/items", json={"name": "Lápis preto", "requested": "4"}).json()["items"][0]
    url = f"/api/school-lists/items/{item['id']}/options/0"
    pid = client.put(url, json={"url": "https://www.mercadolivre.com.br/lapis/p/MLB90"}).json()["product_id"]
    client.post(f"/api/products/{pid}/browser-data", json={"title": "Lápis Preto Nº2 Kit c/ 12", "price": 10.0})
    detail = client.get(f"/api/school-lists/{lid}").json()
    option = detail["items"][0]["options"][0]
    assert option["buy_qty"] == 1 and option["qty_auto"] and option["auto_qty"] == 1
    assert option["qty_note"] == "pede 4 un. · anúncio: c/ 12 un. · comprar 1 · sobram 8 un."
    assert detail["totals"]["coletivo"]["min"] == 10.0
    page_option = service.page_data(detail)["items"][0]["options"][0]
    assert page_option["qty"] == 1 and page_option["qty_note"] == "vem c/ 12 un. · sobram 8 un."
    # o pedido da escola muda: a quantidade acompanha
    client.patch(f"/api/school-lists/items/{item['id']}", json={"requested": "30"})
    option = client.get(f"/api/school-lists/{lid}").json()["items"][0]["options"][0]
    assert option["buy_qty"] == 3 and option["qty_auto"]
    # digitar deixa manual; "automático" volta a calcular
    option = client.patch(url, json={"buy_qty": 5}).json()["items"][0]["options"][0]
    assert option["buy_qty"] == 5 and not option["qty_auto"] and option["auto_qty"] == 3
    assert service.page_data(client.get(f"/api/school-lists/{lid}").json())["items"][0]["options"][0]["qty_note"] == ""
    option = client.patch(url, json={"qty_auto": True}).json()["items"][0]["options"][0]
    assert option["buy_qty"] == 3 and option["qty_auto"]


def test_zero_in_title_or_request_never_breaks():
    assert plan(need("Papel sulfite", "500 folhas"), "Papel 0 folhas") is None
    assert plan(need("Massinha", "1 kg"), "Massinha 0g") is None
    assert plan(need("Lápis", "0 folhas"), "Papel 100 folhas") is None


def test_sheet_count_in_title_is_the_total_even_in_a_kit():
    p = plan(need("Folhas de ofício A4", "1000 folhas"), "Papel Sulfite Oficio A4 Report Resma 1000 Folhas Kit 2 Und")
    assert p.qty == 1 and p.leftover == ""


def test_zero_price_option_stays_out_of_the_page_and_the_total():
    from app.school_lists.service import grade_order, page_data, totals
    items = [{"section": "coletivo", "name": "Cola", "requested": "1", "color": "", "options": [
        {"label": "Opção 1", "title": "Cola", "price": 0.0, "original_price": None, "regular_price": None, "price_note": "",
         "price_conditions": "", "buy_qty": 1, "image_source_url": "", "affiliate_url": "", "original_url": "u", "has_affiliate_link": False},
        {"label": "Opção 2", "title": "Cola boa", "price": 19.0, "original_price": None, "regular_price": None, "price_note": "",
         "price_conditions": "", "buy_qty": 1, "image_source_url": "", "affiliate_url": "", "original_url": "u2", "has_affiliate_link": False}]}]
    assert totals(items)["coletivo"]["min"] == 19.0
    page = page_data({"school": "X", "grade": "1º Ano", "year": 2027, "items": items})
    assert [o["label"] for o in page["items"][0]["options"]] == ["Opção 2"]
    assert sorted(["1º Ano", "2º Período", "Maternal III", "1º Período", "10º Ano", "2º Ano", "Maternal II"], key=grade_order) == \
        ["Maternal II", "Maternal III", "1º Período", "2º Período", "1º Ano", "2º Ano", "10º Ano"]
