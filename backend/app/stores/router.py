"""Lojas com API oficial: se as chaves estão no servidor e um teste de conexão. Nunca devolve as chaves."""
from fastapi import APIRouter, HTTPException
from app.stores import amazon, shopee

router = APIRouter(prefix="/api/stores", tags=["stores"])


@router.get("")
def stores_status():
    # A tag da Amazon não é segredo (aparece em todo link); as chaves da Shopee nunca saem.
    return {"shopee": {"configured": shopee.configured()}, "amazon": {"configured": amazon.configured(), "tag": amazon.tag()}}


@router.post("/shopee/test")
def test_shopee():
    """Uma consulta pequena na API da Shopee: confere as chaves e a assinatura."""
    try:
        data = shopee.call('{productOfferV2(keyword:"fone",limit:1){nodes{productName}}}')
    except shopee.ShopeeError as exc:
        raise HTTPException(502, str(exc))
    nodes = (data.get("productOfferV2") or {}).get("nodes") or []
    return {"ok": True, "sample": nodes[0].get("productName", "") if nodes else ""}
