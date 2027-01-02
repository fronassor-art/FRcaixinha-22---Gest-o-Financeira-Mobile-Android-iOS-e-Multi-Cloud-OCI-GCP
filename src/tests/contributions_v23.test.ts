import assert from 'node:assert/strict';
import {normalizeV23Contributions} from '../services/contributionsData';

const tenant='123e4567-e89b-42d3-a456-426614174000';
const user='123e4567-e89b-42d3-a456-426614174001';
const member='123e4567-e89b-42d3-a456-426614174002';
const cycle='123e4567-e89b-42d3-a456-426614174003';
const contribution='123e4567-e89b-42d3-a456-426614174004';
const base={source:'POSTGRESQL_V23_ATTESTED',consistency:'PER_ATTESTED_READ',tenant_id:tenant,user_id:user,role:'TENANT_MEMBER',items:[{
  tenant_id:tenant,cycle_id:cycle,contribution_id:contribution,membership_id:member,
  competence:'2026-12',due_date:'2026-12-31',due_cents:15000,paid_cents:5000,payment_status:'PARCIAL',
}]};

const valid=normalizeV23Contributions(base,tenant,user,'TENANT_MEMBER');
assert.equal(valid.length,1);
assert.equal(valid[0].paid_cents,5000);
assert.throws(()=>normalizeV23Contributions(base,tenant,user,'TENANT_ADMIN'));
assert.throws(()=>normalizeV23Contributions({...base,tenant_id:cycle},tenant,user,'TENANT_MEMBER'));
assert.throws(()=>normalizeV23Contributions({...base,unexpected:'field'},tenant,user,'TENANT_MEMBER'));
assert.throws(()=>normalizeV23Contributions({...base,items:[...base.items,{...base.items[0]}]},tenant,user,'TENANT_MEMBER'));
assert.throws(()=>normalizeV23Contributions({...base,items:[{...base.items[0],payment_status:'QUITADA'}]},tenant,user,'TENANT_MEMBER'));
assert.throws(()=>normalizeV23Contributions({...base,items:[{...base.items[0],token:'should-not-exist'}]},tenant,user,'TENANT_MEMBER'));
console.log('V23 contribution boundary: positive and negative cases passed');
