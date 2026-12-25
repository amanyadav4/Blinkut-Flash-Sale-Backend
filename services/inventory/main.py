import os, uuid, time, secrets, asyncio, logging
from fastapi import FastAPI, HTTPException, Header
from pydantic import BaseModel, Field
from shared.common import r, publish
app=FastAPI(title='Inventory Service')
TTL=int(os.getenv('RESERVATION_TTL_SECONDS','120'))
EVAL=os.getenv('ENABLE_EVAL','false').lower()=='true'
RATE=int(os.getenv('RATE_LIMIT_PER_SECOND','100'))
log=logging.getLogger(__name__)
reserve_script=r.register_script('''
local stock=tonumber(redis.call('GET',KEYS[1]) or '0')
local held=tonumber(redis.call('GET',KEYS[2]) or '0')
local qty=tonumber(ARGV[1])
if stock-held<qty then return 0 end
local now=redis.call('TIME')
local deadline=tonumber(now[1])+tonumber(now[2])/1000000+tonumber(ARGV[4])
redis.call('INCRBY',KEYS[2],qty)
redis.call('HSET',KEYS[3],'store_id',ARGV[2],'product_id',ARGV[3],'qty',qty,'status','HELD','expires_at',deadline)
redis.call('ZADD',KEYS[4],deadline,ARGV[5])
redis.call('DEL',KEYS[5])
redis.call('XADD',KEYS[6],'*','data',ARGV[6])
return 1
''')
transition_script=r.register_script('''
local status=redis.call('HGET',KEYS[3],'status')
if not status then return 'NOT_FOUND' end
if status~='HELD' then return status end
local qty=tonumber(redis.call('HGET',KEYS[3],'qty'))
local deadline=tonumber(redis.call('HGET',KEYS[3],'expires_at'))
local now=redis.call('TIME')
local current=tonumber(now[1])+tonumber(now[2])/1000000
local target=ARGV[1]
if target=='EXPIRED' and current<deadline then return 'HELD' end
if current>=deadline then target='EXPIRED' end
local held=tonumber(redis.call('GET',KEYS[2]) or '0')
local stock=tonumber(redis.call('GET',KEYS[1]) or '0')
if held<qty then return 'INCONSISTENT' end
if target=='CONFIRMED' then
 if stock<qty then return 'INCONSISTENT' end
 redis.call('DECRBY',KEYS[1],qty)
end
redis.call('DECRBY',KEYS[2],qty)
redis.call('HSET',KEYS[3],'status',target)
redis.call('ZREM',KEYS[4],ARGV[2])
redis.call('DEL',KEYS[5])
local event=cjson.decode(ARGV[3]); event.status=target
if target=='CONFIRMED' then event.event_type='InventoryConfirmed' end
redis.call('XADD',KEYS[6],'*','data',cjson.encode(event))
return target
''')
seed_script=r.register_script('''
if redis.call('EXISTS',KEYS[1])==1 then return 0 end
redis.call('SET',KEYS[1],ARGV[1]); redis.call('SET',KEYS[2],0)
redis.call('SADD',KEYS[3],ARGV[2]); redis.call('HSET',KEYS[4],'name',ARGV[2],'price','99')
redis.call('DEL',KEYS[5]); return 1
''')
class Seed(BaseModel):
 store_id:str
 product_id:str
 stock:int=Field(ge=0)
 users:int=Field(ge=1,le=1000)
class Reserve(BaseModel):
 store_id:str
 product_id:str
 qty:int=Field(gt=0,le=100)
def keys(s,p,rid):
 return [f'stock:{s}:{p}',f'reserved:{s}:{p}',f'reservation:{rid}','reservation-expiry',f'catalog:{s}:read','blinkut:events']
@app.post('/api/eval/setup')
def setup(b:Seed):
 if not EVAL: raise HTTPException(404,'eval disabled')
 s,p=b.store_id,b.product_id
 if not seed_script(keys=[f'stock:{s}:{p}',f'reserved:{s}:{p}',f'store:{s}:products',f'product:{s}:{p}',f'catalog:{s}:read'],args=[b.stock,p]): raise HTTPException(409,'use a fresh store/product')
 users=[]
 with r.pipeline() as pipe:
  for _ in range(b.users):
   token=secrets.token_urlsafe(24); uid=str(uuid.uuid4()); pipe.setex('auth:'+token,86400,uid); users.append({'id':uid,'token':token})
  pipe.execute()
 return {'users':users}
@app.post('/api/cart/reserve')
def reserve(b:Reserve,authorization:str=Header(default='')):
 if authorization and not r.exists('auth:'+authorization.removeprefix('Bearer ').strip()): raise HTTPException(401,'invalid token')
 bucket=f'limit:{authorization or "anon"}:{int(time.time())}'
 with r.pipeline() as pipe:
  pipe.incr(bucket); pipe.expire(bucket,2); n,_=pipe.execute()
 if n>RATE: raise HTTPException(429,'busy',headers={'Retry-After':'1'})
 rid=str(uuid.uuid4()); s,p=b.store_id,b.product_id
 from shared.common import event_json
 event=event_json('InventoryReserved',f'{s}:{p}',{'reservation_id':rid,'store_id':s,'product_id':p,'qty':b.qty})
 if not reserve_script(keys=keys(s,p,rid),args=[b.qty,s,p,TTL,rid,event]): raise HTTPException(409,'sold out')
 return {'reservation_id':rid}
def transition(rid,target):
 from shared.common import event_json
 d=r.hgetall(f'reservation:{rid}')
 if not d:return 'NOT_FOUND'
 s,p=d['store_id'],d['product_id']
 event=event_json('InventoryReleased',f'{s}:{p}',{'reservation_id':rid,'store_id':s,'product_id':p,'qty':int(d['qty'])})
 return transition_script(keys=keys(s,p,rid),args=[target,rid,event])
@app.post('/internal/reservations/{rid}/confirm')
def confirm(rid:str):
 status=transition(rid,'CONFIRMED')
 if status=='NOT_FOUND':raise HTTPException(404,'reservation not found')
 if status!='CONFIRMED':raise HTTPException(409,f'cannot confirm reservation: {status}')
 return {'status':status}
@app.post('/internal/reservations/{rid}/release')
def release(rid:str):
 status=transition(rid,'RELEASED')
 if status in ('NOT_FOUND','INCONSISTENT'):raise HTTPException(409,status)
 return {'status':status}
@app.get('/health')
def health():return {'status':'ok','service':'inventory'}
def reap():
 for rid in r.zrangebyscore('reservation-expiry','-inf',time.time(),start=0,num=500):
  if transition(rid,'EXPIRED')=='NOT_FOUND':r.zrem('reservation-expiry',rid)
@app.on_event('startup')
async def startup():
 async def loop():
  while True:
   try:await asyncio.to_thread(reap)
   except Exception:log.exception('reaper failure')
   await asyncio.sleep(.5)
 app.state.reaper=asyncio.create_task(loop())
@app.on_event('shutdown')
async def shutdown():
 app.state.reaper.cancel()
