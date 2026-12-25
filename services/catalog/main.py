import json
from fastapi import FastAPI
from shared.common import r
app=FastAPI(title="Catalog CQRS Read Service")
@app.get("/api/stores/{store_id}/products")
def products(store_id:str):
    key=f"catalog:{store_id}:read"
    cached=r.get(key)
    if cached: return {"store_id":store_id,"products":json.loads(cached),"source":"cache"}
    result=[]
    for pid in r.smembers(f"store:{store_id}:products"):
        p=r.hgetall(f"product:{store_id}:{pid}")
        if p:
            stock=int(r.get(f"stock:{store_id}:{pid}") or 0)
            held=int(r.get(f"reserved:{store_id}:{pid}") or 0)
            result.append({"product_id":pid,"name":p.get("name",pid),"price":float(p.get("price",0)),"available":max(0,stock-held)})
    r.setex(key,2,json.dumps(result))
    return {"store_id":store_id,"products":result,"source":"read-model"}
@app.get("/health")
def health(): return {"status":"ok","service":"catalog"}
