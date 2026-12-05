"""Listas escolares no automático: uma busca por pedido diferente escolhe as 3 opções de menor custo,
atualiza o preço pelo resultado da busca, respeita as fixadas e o "Não usar este"."""
from datetime import timedelta
from app.school_lists import matching, service
from tests.test_publication_flow import env  # noqa: F401  (fixture)


def test_auto_choice_keeps_current_unless_clearly_cheaper():
    current = [{"url": "a", "catalog_id": "", "cost": 10.0, "slot": 0}]
    fresh = [{"url": "b", "cost": 9.8, "score": 50}, {"url": "c", "cost": 12.0, "score": 50},
             {"url": "d", "cost": 9.0, "score": 50, "catalog_product_id": "MLB9"},
             {"url": "e", "cost": 8.0, "score": 50, "catalog_product_id": "MLB9"}]      # mesmo produto de catálogo
    chosen = matching.auto_choice(fresh, current, 3)
    assert [c["url"] for c in chosen] == ["e", "a", "b"]          # "a" fica: "b" é só 2% mais barato
    assert chosen[1]["current"] and matching.auto_choice(fresh, current, 0) == []


def _item(i, title, price, **extra):
    return {"external_id": f"MLB{1000000 + i}", "url": f"https://produto.mercadolivre.com.br/MLB-{1000000 + i}", "title": title,
            "price": price, "rating": 4.7, "sold": 500, **extra}


def _run_search(client, items):
    due = client.get("/api/school-searches/due").json()
    assert due, "nenhuma busca na fila"
    r = client.post(f"/api/school-searches/{due['id']}/results", json={"items": items})
    assert r.status_code == 200, r.text
    return due


def test_autopilot_fills_twins_by_cost_updates_prices_and_respects_pins(env, monkeypatch):
    client, Session = env
    monkeypatch.setattr(service, "AUTO_GAP", timedelta(0))
    l1 = client.post("/api/school-lists", json={"school": "A", "grade": "1º ano"}).json()["id"]
    l2 = client.post("/api/school-lists", json={"school": "A", "grade": "2º ano"}).json()["id"]
    i1 = client.post(f"/api/school-lists/{l1}/items", json={"name": "Cola branca 90 g", "requested": "1"}).json()["items"][0]["id"]
    i2 = client.post(f"/api/school-lists/{l2}/items", json={"name": "Cola branca 90 g", "requested": "2"}).json()["items"][0]["id"]
    # Uma opção escolhida por você (fixada) na 1ª série.
    pinned = client.put(f"/api/school-lists/items/{i1}/options/2",
                        json={"url": "https://produto.mercadolivre.com.br/MLB-1000007"}).json()["product_id"]
    client.post(f"/api/products/{pinned}/browser-data", json={"title": "Cola Branca Tenaz 90g", "price": 9.0})
    client.post(f"/api/school-searches/{client.get('/api/school-searches/due').json()['id']}/results", json={"items": []})

    run = client.post("/api/school-lists/autopilot/run").json()
    assert run["queued"] == 1 and run["requests"] == 1                    # os dois itens iguais são um pedido só
    results = [_item(1, "Cola Branca Pritt 90g", 6.5), _item(2, "Cola Branca Acrilex 90g", 4.2),
               _item(3, "Cola Branca Tenaz 90g Original", 5.0), _item(4, "Cola Branca 90g Faber", 5.9),
               _item(5, "Cola Branca 110g", 2.0),                          # outra medida: não cumpre o pedido
               _item(7, "Cola Branca Tenaz 90g", 7.5)]                     # a fixada, com preço novo
    _run_search(client, results)

    d1, d2 = client.get(f"/api/school-lists/{l1}").json(), client.get(f"/api/school-lists/{l2}").json()
    o1 = {o["slot"]: o for o in d1["items"][0]["options"]}
    assert o1[2]["product_id"] == pinned and not o1[2]["auto"] and o1[2]["price"] == 7.5      # preço veio da busca
    assert sorted(o["price"] for s, o in o1.items() if s != 2) == [4.2, 5.0] and o1[0]["auto"]
    o2 = d2["items"][0]["options"]                                           # a fixada vale para a outra série também
    assert sorted(o["price"] for o in o2) == [4.2, 5.0, 7.5] and all(o["auto"] and o["buy_qty"] == 2 for o in o2 if o["slot"] != 2)
    page = service.page_data(d2)["items"][0]
    assert page["options"][page["default"]]["price"] == 4.2                  # a página já vem na mais barata
    assert page["options"][0]["key"].startswith("MLB")

    # Dia seguinte: 1% mais barato não troca nada; 20% mais barato entra no lugar da mais cara.
    client.post("/api/school-lists/autopilot/run")
    _run_search(client, results + [_item(8, "Cola Branca Leo 90g", 4.95)])
    assert sorted(o["price"] for o in client.get(f"/api/school-lists/{l2}").json()["items"][0]["options"]) == [4.2, 5.0, 7.5]
    client.post("/api/school-lists/autopilot/run")
    _run_search(client, results + [_item(9, "Cola Branca Leo 90g", 4.0)])
    assert sorted(o["price"] for o in client.get(f"/api/school-lists/{l2}").json()["items"][0]["options"]) == [4.0, 4.2, 7.5]

    # "Não usar este": sai das duas listas e não volta; a busca nova preenche a vaga.
    slot = next(o["slot"] for o in client.get(f"/api/school-lists/{l2}").json()["items"][0]["options"] if o["price"] == 4.0)
    r = client.post(f"/api/school-lists/items/{i2}/options/{slot}/veto")
    assert r.status_code == 200 and r.json()["removed"] == 2
    _run_search(client, results + [_item(9, "Cola Branca Leo 90g", 4.0)])
    prices = sorted(o["price"] for o in client.get(f"/api/school-lists/{l2}").json()["items"][0]["options"])
    assert prices == [4.2, 5.0, 7.5]

    # Fixar e liberar.
    assert not client.patch(f"/api/school-lists/items/{i2}/options/0", json={"auto": False}).json()["items"][0]["options"][0]["auto"]
    assert client.post("/api/school-lists/autopilot/release", json={}).json()["released"] >= 2

    overview = client.get("/api/school-lists/autopilot").json()
    assert overview["enabled"] and overview["empty"] == [] and overview["missing_links"]
    assert client.put("/api/school-lists/autopilot", json={"enabled": False}).json()["enabled"] is False
    assert client.post("/api/school-lists/autopilot/run").status_code == 409


def test_overview_lists_items_without_options(env):
    client, _ = env
    lid = client.post("/api/school-lists", json={"school": "A", "grade": "1º ano"}).json()["id"]
    client.post(f"/api/school-lists/{lid}/items", json={"name": "Régua 30 cm"})
    overview = client.get("/api/school-lists/autopilot").json()
    assert [e["name"] for e in overview["empty"]] == ["Régua 30 cm"] and overview["empty"][0]["where"][0]["grade"] == "1º ano"


def test_daily_searches_queue_without_the_extension_and_warn_when_stalled(env, monkeypatch):
    """A busca do dia entra na fila pelo servidor (beat e painel), sem esperar a extensão pedir; com buscas
    na fila e nada pego há 10 min, o painel avisa."""
    from datetime import datetime, timezone
    from app.workers import tasks
    client, Session = env
    noon = datetime(2026, 12, 5, 15, 0, tzinfo=timezone.utc)                # 12h em Brasília
    monkeypatch.setattr(service, "now", lambda: noon)
    lid = client.post("/api/school-lists", json={"school": "A", "grade": "1º ano", "year": 2027}).json()["id"]
    client.post(f"/api/school-lists/{lid}/items", json={"name": "Régua 30 cm"})
    client.post(f"/api/school-lists/{lid}/items", json={"name": "Borracha branca"})
    monkeypatch.setattr(tasks, "SessionLocal", Session)
    assert tasks.queue_school_autopilot() == {"queued": 2}
    assert tasks.queue_school_autopilot() == {"queued": 0}                   # uma por dia
    overview = client.get("/api/school-lists/autopilot").json()
    assert overview["queued"] == 2 and overview["stalled"] and overview["last_pickup_at"] is None
    assert client.get("/api/school-searches/due").json()["item_id"]          # a extensão pegou uma
    assert not client.get("/api/school-lists/autopilot").json()["stalled"]


def test_collective_items_only_take_exact_matches():
    """Coletivo: só o que é exatamente o pedido (todas as palavras, medida, cor e variação ditas no anúncio).
    Individual continua aceitando parecidos."""
    ref = matching.make_reference("Caderno espiral 96 folhas azul", "", "")
    exact = "Caderno Espiral Capa Dura 96 Folhas Azul Tilibra"
    assert matching.compare(ref, exact, True)[0] == ""
    assert matching.compare(ref, "Caderno Espiral Azul Tilibra", True)[0] == "não diz 96 folhas"
    assert matching.compare(ref, "Caderno Espiral 96 Folhas Tilibra", True)[0] == "não diz a cor (azul)"
    assert matching.compare(ref, "Caderno 96 Folhas Azul", True)[0] == "nome diferente do item"
    assert matching.compare(ref, "Caderno Espiral 96 Folhas Tilibra")[0] == ""          # individual: passa (com menos pontos)
    ref = matching.make_reference("Caneta permanente preta", "", "")
    assert matching.compare(ref, "Caneta Preta Pilot", True)[0].startswith("nome diferente")
    ref = matching.make_reference("Pincel atômico", "", "")
    assert matching.compare(ref, "Pincel Atômico Permanente Pilot", True)[0] == ""


def test_real_cpcm_list_end_to_end(env, monkeypatch):
    """Lista real do CPCM 2027: importa as séries, a extensão pega as buscas do dia uma a uma e devolve anúncios
    escritos como no Mercado Livre. Itens sem opção ganham opções; as fixadas por você não mudam até
    "Deixar tudo no automático"."""
    import json as _json
    import re
    from datetime import datetime, timezone
    from pathlib import Path
    client, Session = env
    monkeypatch.setattr(service, "AUTO_GAP", timedelta(0))
    monkeypatch.setattr(service, "now", lambda: datetime(2026, 12, 5, 15, 0, tzinfo=timezone.utc))
    data = _json.loads((Path(__file__).parents[2] / "deploy/listas/cpcm-2027.json").read_text(encoding="utf-8"))
    for grade in data["lists"][:4]:
        lid = client.post("/api/school-lists", json={"school": data["school"], "grade": grade["grade"], "year": data["year"]}).json()["id"]
        for it in grade["items"]:
            client.post(f"/api/school-lists/{lid}/items", json={k: it[k] for k in ("name", "color", "requested", "section")})
    # Uma opção escolhida por você antes do piloto (fixada) num item do coletivo.
    lists = client.get("/api/school-lists").json()
    first = client.get(f"/api/school-lists/{lists[0]['id']}").json()
    cola = next(i for i in first["items"] if i["name"] == "Cola branca 90 g")
    pinned = client.put(f"/api/school-lists/items/{cola['id']}/options/0",
                        json={"url": "https://produto.mercadolivre.com.br/MLB-9000001"}).json()["product_id"]
    client.post(f"/api/products/{pinned}/browser-data", json={"title": "Cola Branca Escolar 90g Tenaz", "price": 9.9})

    def listings_for(name: str, color: str, n: int) -> list[dict]:
        base = re.sub(r"\(.*?\)", "", name).split(" ou ")[0]
        shade = color.split(",")[0].split(" ou ")[0].strip() if color else ""
        return [_item(n * 10 + k, f"{base} {shade} {brand}".strip(), price) for k, (brand, price) in
                enumerate([("Acrilex", 4.5), ("Faber-Castell", 6.0), ("Tris", 5.2), ("Leo", 7.1)])]

    done, n = 0, 0
    while (due := client.get("/api/school-searches/due").json()) and n < 400:
        n += 1
        item = next(i for lst in lists for i in client.get(f"/api/school-lists/{lst['id']}").json()["items"] if i["id"] == due["item_id"])
        # O termo digitado no site não leva observações nem alternativas (o ML não acha nada com elas).
        term = due["terms"][0]["term"]
        assert "(" not in term and " ou " not in f" {term} " and "conforme" not in term.lower(), term
        r = client.post(f"/api/school-searches/{due['id']}/results", json={"items": listings_for(item["name"], item["color"], n)})
        assert r.status_code == 200, r.text
        done += 1
        # Busca que preencheu opções não aparece como "não achou nada".
        if r.json()["status"] == "no_results":
            assert not client.get("/api/school-lists/autopilot").json()["recent"][0]["changed"]
    overview = client.get("/api/school-lists/autopilot").json()
    recent = overview["recent"]
    assert len(recent) == 8 and all(r["read"] == 4 and r["term"] for r in recent)
    assert any(r["accepted"] for r in recent)
    assert done >= overview["requests"] - 1 and overview["queued"] == 0 and not overview["stalled"]
    filled = [i for lst in lists for i in client.get(f"/api/school-lists/{lst['id']}").json()["items"] if i["options"]]
    total = sum(len(client.get(f"/api/school-lists/{lst['id']}").json()["items"]) for lst in lists)
    assert len(filled) >= total * 0.9, (len(filled), total)
    # A fixada não mudou; as outras vagas da cola receberam as automáticas.
    cola_now = next(i for i in client.get(f"/api/school-lists/{lists[0]['id']}").json()["items"] if i["id"] == cola["id"])
    slots = {o["slot"]: o for o in cola_now["options"]}
    assert slots[0]["product_id"] == pinned and not slots[0]["auto"] and slots[1]["auto"]


def test_search_text_drops_notes_and_alternatives():
    cases = {
        "Tinta guache 250 ml amarelo pêssego, amarelo limão ou amarelo ouro (conforme a turma)": "Tinta guache 250 ml amarelo pêssego",
        "Folhas A3 encadernadas (caderno ou bloco de desenho A3)": "Folhas A3 encadernadas",
        "Balão nº 9 laranja ou transparente (conforme a turma)": "Balão n 9 laranja",
        "Dicionário inglês-português / português-inglês": "Dicionário inglês-português",
        "Giz de cera (caixa)": "Giz de cera",
        "Cola branca 90 g": "Cola branca 90 g",
    }
    for name, text in cases.items():
        assert matching.search_text(name) == text
    terms = matching.build_terms("Papel crepom", "verde ou laranja", "")
    assert terms[0]["term"] == "Papel crepom verde" and terms[0]["url"].endswith("/papel-crepom-verde")
