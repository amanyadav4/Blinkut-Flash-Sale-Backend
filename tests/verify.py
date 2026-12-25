"""Run against the gateway; fresh IDs isolate each test. Standard library only."""
import os,json,uuid,time,hmac,hashlib,urllib.request,urllib.error,concurrent.futures,collections
BASE=os.getenv('BASE_URL','http://localhost:8080'); SECRET=os.getenv('PAYMENT_WEBHOOK_SECRET','whsec_aiopen_r2_test')
def call(path,body=None,headers=None):
 raw=None if body is None else body if isinstance(body,bytes) else json.dumps(body).encode()
 req=urllib.request.Request(BASE+path,data=raw,headers={'Content-Type':'application/json',**(headers or {})})
 try:
  with urllib.request.urlopen(req,timeout=30) as res:return res.status,json.load(res)
 except urllib.error.HTTPError as e:return e.code,e.read().decode()
def ok(path,body=None,headers=None):
 code,data=call(path,body,headers);assert code==200,(path,code,data);return data
def seed(stock,users):
 s='test-'+str(uuid.uuid4()); data=ok('/api/eval/setup',{'store_id':s,'product_id':'p1','stock':stock,'users':users});return s,[{'Authorization':'Bearer '+u['token']} for u in data['users']]
def reserve(s,h):return call('/api/cart/reserve',{'store_id':s,'product_id':'p1','qty':1},h)
def available(s):
 time.sleep(2.2);return ok('/api/stores/'+s+'/products')['products'][0]['available']
def checkout(rid,h,key):return call('/api/checkout',{'reservation_id':rid},{**h,'Idempotency-Key':key})
def webhook(oid,status='paid',eid=None,bad=False):
 raw=json.dumps({'event_id':eid or str(uuid.uuid4()),'order_id':oid,'status':status}).encode();t=str(int(time.time()));sig=hmac.new(SECRET.encode(),t.encode()+b'.'+raw,hashlib.sha256).hexdigest()
 return call('/api/payments/webhook',raw,{'X-Signature':f't={t},v1={"bad" if bad else sig}'})
def parallel(fn,n,workers):
 with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:return list(pool.map(fn,range(n)))
def main():
 n=int(os.getenv('TEST_REQUESTS','1000')); stock=max(1,n//10);s,users=seed(stock,min(n,1000));start=time.monotonic()
 results=parallel(lambda i:reserve(s,users[i%len(users)]),n, min(100,n));counts=collections.Counter(c for c,_ in results);elapsed=time.monotonic()-start
 print('Reservation counts',dict(counts),'RPS',round(n/elapsed,2));assert counts[200]==stock and counts[409]==n-stock and available(s)==0;print('PASS zero oversell')
 s,users=seed(5,1);h=users[0];c,d=reserve(s,h);assert c==200;rid=d['reservation_id'];key=str(uuid.uuid4())
 for different in (False,True):
  results=parallel(lambda i:checkout(rid,h,str(uuid.uuid4()) if different else key),100,20);assert all(c==200 for c,_ in results);ids={d['id'] for _,d in results};assert len(ids)==1
  if not different:oid=next(iter(ids))
  else:assert ids=={oid}
 print('PASS checkout concurrency');c,d=reserve(s,h);assert c==200;rid2=d['reservation_id'];assert checkout(rid2,h,key)[0]==409;c,d=checkout(rid2,h,str(uuid.uuid4()));assert c==200;oid2=d['id']
 eid=str(uuid.uuid4());assert webhook(oid,eid=eid)[0]==200;assert ok('/api/orders/'+oid)['status']=='CONFIRMED';assert available(s)==3
 for _ in range(100):assert webhook(oid,eid=eid)[0]==200
 assert webhook(oid)[0]==200;assert webhook(oid,'failed')[0]==409;assert webhook(oid,bad=True)[0]==401;assert webhook(oid2,'failed')[0]==200;assert available(s)==4;print('PASS payment replay and failure')
 s,users=seed(5,1);h=users[0];c,d=reserve(s,h);assert c==200;c,d=checkout(d['reservation_id'],h,str(uuid.uuid4()));assert c==200;oid=d['id'];print('Waiting for reservation expiry...',flush=True);time.sleep(int(os.getenv('TEST_TTL','120'))+5);assert available(s)==5;eid=str(uuid.uuid4());assert webhook(oid,eid=eid)[0]==200;assert webhook(oid,eid=eid)[0]==200;assert ok('/api/orders/'+oid)['status']=='REFUNDED';assert available(s)==5;print('PASS late payment refund');print('ALL CHECKS PASSED')
if __name__=='__main__':main()
