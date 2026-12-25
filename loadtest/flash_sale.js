import http from 'k6/http';
import { check, sleep } from 'k6';
import { Counter, Rate } from 'k6/metrics';
const base=__ENV.BASE_URL||'http://localhost:8080', vus=Number(__ENV.VUS||100), stock=Number(__ENV.STOCK||50);
const successes=new Counter('successful_reservations'), bad=new Rate('unexpected_errors');
export const options={scenarios:{spike:{executor:'constant-vus',vus,duration:'60s'}},thresholds:{http_req_duration:['p(95)<1000']}};
export function setup(){
 const res=http.post(base+'/api/eval/setup',JSON.stringify({store_id:'k6',product_id:'sku',stock,users:vus}),{headers:{'Content-Type':'application/json'}});
 check(res,{'seeded':r=>r.status===200}); return {users:res.json('users')};
}
export default function(data){
 const u=data.users[(__VU-1)%data.users.length];
 const res=http.post(base+'/api/cart/reserve',JSON.stringify({store_id:'k6',product_id:'sku',qty:1}),{headers:{'Content-Type':'application/json','Authorization':'Bearer '+u.token}});
 if(res.status===200) successes.add(1);
 bad.add(![200,409,429].includes(res.status)); check(res,{'safe result':r=>[200,409,429].includes(r.status)}); sleep(.1);
}
export function handleSummary(d){
 const n=d.metrics.successful_reservations?.values?.count||0;
 return {stdout:`RPS ${d.metrics.http_reqs.values.rate.toFixed(2)}\np95 ${d.metrics.http_req_duration.values['p(95)'].toFixed(2)} ms\nerror rate ${(d.metrics.unexpected_errors.values.rate*100).toFixed(2)}%\nsuccess reservations ${n}\nseed stock ${stock}\noversell signal ${n>stock?'FAIL':'0'}\n`};
}
