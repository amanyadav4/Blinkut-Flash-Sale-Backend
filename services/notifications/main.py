import json, time, socket, logging
from redis.exceptions import RedisError, ResponseError
from shared.common import r
S='blinkut:events'; G='notification-workers'; C=socket.gethostname(); D=S+':dlq'
logging.basicConfig(level=logging.INFO)
def process(mid,fields):
 try:
  data=json.loads(fields['data']); eid=data['event_id']; kind=data['event_type']
  if not isinstance(eid,str) or not isinstance(kind,str):raise ValueError('invalid event')
  with r.pipeline(transaction=True) as p:
   p.set('notification:processed:'+eid,'1',nx=True,ex=604800); p.xack(S,G,mid); first,_=p.execute()
  if first:logging.info('MOCK_DELIVERED %s',json.dumps(data))
 except RedisError:raise
 except Exception as e:
  pending=r.xpending_range(S,G,min=mid,max=mid,count=1)
  attempts=pending[0]['times_delivered'] if pending else 1
  logging.warning('Message %s failed. Attempt %s/3: %s',mid,attempts,e)
  if attempts>=3:
   with r.pipeline(transaction=True) as p:
    p.xadd(D,{'source_id':mid,'source_stream':S,'data':fields.get('data',''),'error':str(e),'attempts':str(attempts)}); p.xack(S,G,mid); p.execute()
   logging.error('Moved message %s to DLQ',mid)
def main():
 while True:
  try:
   try:r.xgroup_create(S,G,id='0',mkstream=True)
   except ResponseError as e:
    if 'BUSYGROUP' not in str(e):raise
   while True:
    cursor='0-0'
    while True:
     cursor,messages,*_=r.xautoclaim(S,G,C,5000,cursor,count=50)
     for mid,fields in messages:process(mid,fields)
     if cursor=='0-0':break
    for _,messages in r.xreadgroup(G,C,{S:'>'},count=50,block=2000):
     for mid,fields in messages:process(mid,fields)
  except RedisError:logging.exception('Redis unavailable');time.sleep(3)
if __name__=='__main__':main()
