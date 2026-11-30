#!/usr/bin/env python3
"""Cria listas escolares no Autopost a partir de um arquivo JSON (ex.: deploy/listas/cpcm-2027.json).

Usa a API do painel com o seu login, como se você digitasse no painel: nada é apagado nem alterado.
Lista que já existe (mesma escola, série e ano) é pulada; com --completar, só ganha os itens que faltam.

Uso (no servidor ou em qualquer computador com Python 3):
    python3 deploy/importar-listas.py deploy/listas/cpcm-2027.json
    python3 deploy/importar-listas.py deploy/listas/cpcm-2027.json --ensaiar     # só mostra o que faria
    python3 deploy/importar-listas.py arquivo.json --painel http://localhost:8000 --email voce@exemplo.com

Pede a senha na hora (não fica em lugar nenhum). Só usa a biblioteca padrão do Python.
"""
import argparse
import getpass
import json
import os
import sys
import unicodedata
import urllib.error
import urllib.request

PAINEL = os.environ.get("AUTOPOST_URL", "https://painel.base92.com.br")


def plain(text: str) -> str:
    text = unicodedata.normalize("NFKD", text or "")
    return " ".join("".join(c for c in text if not unicodedata.combining(c)).casefold().split())


class Api:
    def __init__(self, base: str):
        self.base, self.token = base.rstrip("/"), ""

    def call(self, method: str, path: str, body=None):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(f"{self.base}/api{path}", data=data, method=method,
                                     headers={"Content-Type": "application/json", "Accept": "application/json",
                                              **({"Authorization": f"Bearer {self.token}"} if self.token else {})})
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                raw = resp.read()
                return json.loads(raw) if raw else None
        except urllib.error.HTTPError as exc:
            try:
                detail = json.loads(exc.read()).get("detail")
            except ValueError:
                detail = ""
            raise SystemExit(f"Erro {exc.code} em {method} {path}: {detail or exc.reason}") from None
        except urllib.error.URLError as exc:
            raise SystemExit(f"Não consegui falar com {self.base}: {exc.reason}") from None


def school_name(data: dict, existing: list[dict], forced: str) -> str:
    """Usa o nome da escola que já está no painel (mesmo nome ou um apelido do arquivo), para a página dos pais ficar uma só."""
    if forced:
        return forced
    names = {plain(n) for n in [data["school"], *data.get("school_aliases", [])]}
    for row in existing:
        if plain(row.get("school", "")) in names:
            return row["school"]
    return data["school"]


def main() -> None:
    ap = argparse.ArgumentParser(description="Cria listas escolares no Autopost a partir de um JSON.")
    ap.add_argument("arquivo")
    ap.add_argument("--painel", default=PAINEL, help=f"endereço do painel (padrão {PAINEL})")
    ap.add_argument("--email", default=os.environ.get("AUTOPOST_EMAIL", ""))
    ap.add_argument("--escola", default="", help="nome da escola no painel (padrão: o do arquivo ou o que já existe)")
    ap.add_argument("--completar", action="store_true", help="em lista que já existe, acrescenta só os itens que faltam")
    ap.add_argument("--ensaiar", action="store_true", help="só mostra o que seria criado")
    args = ap.parse_args()

    data = json.load(open(args.arquivo, encoding="utf-8"))
    api = Api(args.painel)
    email = args.email or input("E-mail do painel: ").strip()
    api.token = api.call("POST", "/auth/login", {"email": email, "password": getpass.getpass("Senha do painel: ")})["access_token"]

    existing = api.call("GET", "/school-lists") or []
    school = school_name(data, existing, args.escola)
    year = int(data.get("year", 2027))
    print(f"Escola: {school} · ano {year} · {len(data['lists'])} lista(s){' (ensaio)' if args.ensaiar else ''}\n")
    created = completed = skipped = items_added = 0
    for spec in data["lists"]:
        grade, items = spec["grade"], spec["items"]
        same = next((r for r in existing if plain(r.get("school", "")) == plain(school) and plain(r["grade"]) == plain(grade)
                     and int(r.get("year") or 0) == year), None)
        if same and not args.completar:
            print(f"= {grade}: já existe (lista {same['id']}), pulei. Use --completar para acrescentar o que faltar.")
            skipped += 1
            continue
        if same:
            have = {(i["section"], plain(i["name"])) for i in api.call("GET", f"/school-lists/{same['id']}")["items"]}
            todo = [i for i in items if (i["section"], plain(i["name"])) not in have]
            list_id = same["id"]
            print(f"+ {grade}: já existe (lista {list_id}), faltam {len(todo)} de {len(items)} item(ns).")
            completed += 1
        else:
            todo = items
            print(f"+ {grade}: nova lista com {len(items)} item(ns).")
            list_id = None
            if not args.ensaiar:
                list_id = api.call("POST", "/school-lists", {"school": school, "grade": grade, "year": year,
                                                             "notes": spec.get("notes", "")})["id"]
            created += 1
        for item in todo:
            line = f"    {'coletivo  ' if item['section'] == 'coletivo' else 'individual'} {item['requested']:>12}  {item['name']}"
            print(line + (f"  [{item['color']}]" if item.get("color") else ""))
            if not args.ensaiar:
                api.call("POST", f"/school-lists/{list_id}/items", {k: item.get(k, "") for k in ("section", "name", "requested", "color")})
            items_added += 1
    print(f"\nPronto: {created} lista(s) nova(s), {completed} completada(s), {skipped} pulada(s), {items_added} item(ns)"
          f"{' (nada foi gravado: ensaio)' if args.ensaiar else ''}.")
    if not args.ensaiar and (created or completed):
        print("Próximo passo: abra Listas escolares no painel e escolha os produtos de cada item.")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit("\nCancelado.")
