import os,json,uuid
from datetime import datetime,timezone
from redis import Redis
r=Redis.from_url(os.getenv("REDIS_URL","redis://localhost:6379/0"),decode_responses=True)
def publish(kind,aggregate,payload):
    data={"event_id":str(uuid.uuid4()),"event_type":kind,"occurred_at":datetime.now(timezone.utc).isoformat(),
          "aggregate_id":aggregate,"aggregate_version":1,"correlation_id":str(uuid.uuid4()),**payload}
    r.xadd("blinkut:events",{"data":json.dumps(data)})
    return data

def event_json(kind,aggregate,payload):
    return json.dumps({'event_id':str(uuid.uuid4()),'event_type':kind,'occurred_at':datetime.now(timezone.utc).isoformat(),'aggregate_id':aggregate,'aggregate_version':1,'correlation_id':str(uuid.uuid4()),**payload})
