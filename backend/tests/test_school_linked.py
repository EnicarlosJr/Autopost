"""Listas escolares: o mesmo item em várias listas editado junto, e opções numeradas no individual."""
from tests.test_publication_flow import env  # noqa: F401  (fixture)
from tests.test_catalog import _second_user


def _list(client, grade, items):
    lid = client.post("/api/school-lists", json={"school": "CPCM", "grade": grade}).json()["id"]
    for section, name, requested, color in items:
        client.post(f"/api/school-lists/{lid}/items", json={"section": section, "name": name, "requested": requested, "color": color})
    return client.get(f"/api/school-lists/{lid}").json()


def _item(detail, name):
    return next(i for i in detail["items"] if i["name"] == name)


def test_same_item_is_edited_in_every_list(env):
    client, Session = env
    m2 = _list(client, "Maternal II", [("coletivo", "Cola branca 90 g", "2", ""), ("coletivo", "Tinta guache 250 ml", "2", "azul")])
    a1 = _list(client, "1º Ano", [("coletivo", "Cola Branca 90 G", "1", ""), ("coletivo", "Tinta guache 250 ml", "1", "vermelho")])
    a6 = _list(client, "6º Ano", [("individual", "Cola branca 90 g", "1", "")])
    m2 = client.get(f"/api/school-lists/{m2['id']}").json()
    cola = _item(m2, "Cola branca 90 g")
    assert {t["grade"] for t in cola["same"]} == {"1º Ano", "6º Ano"} and cola["linked"]
    assert _item(m2, "Tinta guache 250 ml")["same"] == []            # outra cor: outro produto
    # Escolher o produto numa lista leva às iguais; a quantidade é de cada lista.
    r = client.put(f"/api/school-lists/items/{cola['id']}/options/1",
                   json={"url": "https://www.mercadolivre.com.br/cola-branca-90g/p/MLB90", "buy_qty": 2}).json()
    assert r["spread"] == 2
    other = _item(client.get(f"/api/school-lists/{a1['id']}").json(), "Cola Branca 90 G")
    assert [(o["slot"], o["label"], o["original_url"]) for o in other["options"]] == [(1, "Equilibrada", "https://www.mercadolivre.com.br/cola-branca-90g/p/MLB90")]
    assert other["options"][0]["qty_auto"]                              # a quantidade digitada não vai junto
    sixth = _item(client.get(f"/api/school-lists/{a6['id']}").json(), "Cola branca 90 g")
    assert sixth["options"][0]["label"] == "Opção 2"                    # no individual, opções numeradas
    # Nome e conferência vão junto; trocar só numa lista exige desligar "Editar junto".
    client.patch(f"/api/school-lists/items/{cola['id']}/options/1", json={"label": "Tenaz", "watch": False})
    other = _item(client.get(f"/api/school-lists/{a1['id']}").json(), "Cola Branca 90 G")
    assert other["options"][0]["label"] == "Tenaz" and other["options"][0]["watch"] is False
    client.patch(f"/api/school-lists/items/{other['id']}", json={"linked": False})
    client.put(f"/api/school-lists/items/{other['id']}/options/0", json={"url": "https://www.mercadolivre.com.br/cola-bic/p/MLB91"})
    assert len(_item(client.get(f"/api/school-lists/{m2['id']}").json(), "Cola branca 90 g")["options"]) == 1
    # Remover tira dos iguais só onde é o mesmo produto.
    client.delete(f"/api/school-lists/items/{cola['id']}/options/1")
    assert _item(client.get(f"/api/school-lists/{a6['id']}").json(), "Cola branca 90 g")["options"] == []
    assert len(_item(client.get(f"/api/school-lists/{a1['id']}").json(), "Cola Branca 90 G")["options"]) == 2   # desligado: fica
    # Outro dono nunca é tocado.
    stranger = _second_user(Session, client)
    lid = stranger.post("/api/school-lists", json={"school": "X", "grade": "1º Ano"}).json()["id"]
    item = stranger.post(f"/api/school-lists/{lid}/items", json={"name": "Cola branca 90 g"}).json()["items"][0]
    assert item["same"] == []


def test_copy_from_same_and_numbered_individual_options(env):
    client, _ = env
    a1 = _list(client, "1º Ano", [("individual", "Lápis de cor grande", "1", "")])
    a2 = _list(client, "2º Ano", [("individual", "Lápis de cor grande", "1", "")])
    first = _item(a1, "Lápis de cor grande")
    assert first["max_options"] == 8
    client.patch(f"/api/school-lists/items/{_item(a2, 'Lápis de cor grande')['id']}", json={"linked": False})
    for slot in range(5):
        r = client.put(f"/api/school-lists/items/{first['id']}/options/{slot}", json={"url": f"https://www.mercadolivre.com.br/lapis/p/MLB10{slot}"})
        assert r.status_code == 200
    assert client.put(f"/api/school-lists/items/{first['id']}/options/8", json={"url": "https://x.example/p"}).status_code == 422
    labels = [o["label"] for o in _item(client.get(f"/api/school-lists/{a1['id']}").json(), "Lápis de cor grande")["options"]]
    assert labels == ["Opção 1", "Opção 2", "Opção 3", "Opção 4", "Opção 5"]
    # A 2ª lista estava desligada: não recebeu nada; ao copiar, recebe as 5.
    second = _item(client.get(f"/api/school-lists/{a2['id']}").json(), "Lápis de cor grande")
    assert second["options"] == []
    client.patch(f"/api/school-lists/items/{second['id']}", json={"linked": True})
    copied = client.post(f"/api/school-lists/items/{second['id']}/copy-from-same").json()
    assert copied["copied"] == 5 and len(_item(copied, "Lápis de cor grande")["options"]) == 5
    # Coletivo continua com 3 opções.
    c = _list(client, "3º Ano", [("coletivo", "Papel higiênico", "4 rolos", "")])
    assert client.put(f"/api/school-lists/items/{_item(c, 'Papel higiênico')['id']}/options/3",
                      json={"url": "https://x.example/p"}).status_code == 422
