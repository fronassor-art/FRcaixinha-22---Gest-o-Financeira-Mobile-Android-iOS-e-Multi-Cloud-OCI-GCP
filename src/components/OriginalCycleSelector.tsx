import React,{useEffect,useRef,useState} from 'react';
import {authService} from '../services/authService';
import {productTransactionalApiV23 as api} from '../services/productTransactionalApiV23';
import type {Directory,Scope} from '../services/productTransactionalBoundaryV23';

type Selection={key:string;page:Directory|null;offset:number;id:string;busy:boolean;error:boolean};
const empty=(key:string):Selection=>({key,page:null,offset:0,id:'',busy:false,error:false});
export function useOriginalCycleSelection(userId:string,tenantId:string,role:string,openOnly:boolean){
 const key=JSON.stringify([userId,tenantId,role,openOnly]);
 const currentKey=useRef(key);currentKey.current=key;
 const serial=useRef(0);
 const [raw,setRaw]=useState<Selection>(()=>empty(key));
 const state=raw.key===key?raw:empty(key);
 const allowed=Boolean(userId&&tenantId&&(role==='TENANT_ADMIN'||role==='TENANT_MEMBER'));
 useEffect(()=>{serial.current++;setRaw(empty(key));return()=>{serial.current++;};},[key]);
 const items=(state.page?.items??[]).filter(c=>(!openOnly||c.status==='ABERTO')&&
   (role==='TENANT_ADMIN'||c.membership_state==='ADMITTED'));
 const selected=items.find(c=>c.cycle_id===state.id);
 async function load(offset=0){
  if(!allowed||!Number.isInteger(offset)||offset<0||offset>10000)return;
  const n=++serial.current,snapshot=authService.captureSession();
  const still=()=>serial.current===n&&currentKey.current===key&&authService.isSessionSnapshotCurrent(snapshot);
  setRaw({...empty(key),offset,busy:true});
  try{
   const scope:Scope={userId,tenantId,role:role as Scope['role']};
   const page=await api.directory(scope,offset);
   if(still())setRaw({...empty(key),page,offset});
  }catch{if(still())setRaw({...empty(key),offset,error:true});}
 }
 function choose(id:string){
  if(id&&!items.some(c=>c.cycle_id===id))return;
  setRaw({...state,id});
 }
 return {selected,items,state,allowed,load,choose};
}
export function OriginalCycleSelector({selection}:{selection:ReturnType<typeof useOriginalCycleSelection>}){
 const {state,items,selected,allowed,load,choose}=selection;
 if(!allowed)return null;
 return <div className="space-y-2 rounded-lg border p-3">
  <button type="button" disabled={state.busy} onClick={()=>void load(0)} className="rounded border px-3 py-2 text-sm">Consultar ciclos no servidor</button>
  {state.busy&&<p role="status">Consultando ciclos...</p>}
  {state.error&&<p role="alert">Ciclos indisponíveis. Nenhum ciclo será presumido.</p>}
  {state.page&&<>
   <label className="block text-sm">Ciclo selecionado
    <select className="block w-full rounded border p-2" value={selected?.cycle_id??''} onChange={e=>choose(e.target.value)}>
     <option value="">Selecione um ciclo</option>
     {items.map(c=><option key={c.cycle_id} value={c.cycle_id}>{c.start_date} a {c.closing} · {c.status}</option>)}
    </select>
   </label>
   {!items.length&&<p>Nenhum ciclo elegível nesta página.</p>}
   {state.offset>0&&<button type="button" onClick={()=>void load(state.offset-50)}>Anterior</button>}
   {state.page.has_more&&state.offset<10000&&<button type="button" onClick={()=>void load(state.offset+50)}>Mais ciclos</button>}
  </>}
 </div>;
}
