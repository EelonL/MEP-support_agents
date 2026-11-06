"""The research demo page (one HTML file, vanilla JS + plotly). Live mode polls the running workflow; replay mode plays back the recorded events with their real timestamps."""

PAGE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>MEP support design - agent demo</title>
<script src="plotly.min.js"></script>
<style>
:root{--bg:#0f1318;--panel:#171d25;--line:#2a3340;--fg:#e6edf3;--mut:#8b98a8;--ok:#3fb950;--warn:#d29922;--bad:#f85149;--blue:#58a6ff}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:13px/1.45 system-ui,Segoe UI,sans-serif;height:100vh;display:grid;grid-template-columns:420px 1fr;grid-template-rows:auto 1fr 210px;gap:8px;padding:8px}
.panel{background:var(--panel);border:1px solid var(--line);border-radius:8px;padding:10px;min-height:0;overflow:auto}
h2{margin:0 0 6px;font-size:11px;letter-spacing:.08em;text-transform:uppercase;color:var(--mut)}
#brief{grid-column:1;grid-row:1;max-height:190px}#activity{grid-column:1;grid-row:2 / span 2}#model{grid-column:2;grid-row:2;padding:0;overflow:hidden;position:relative}#status{grid-column:2;grid-row:1;display:flex;gap:14px;flex-wrap:wrap;align-items:center}#bottom{grid-column:2;grid-row:3;display:grid;grid-template-columns:minmax(250px,36%) 1fr;gap:8px;min-height:0}#bottom .panel{min-height:0;overflow:auto}#products{display:none}.sel{color:var(--ok);font-weight:600}.chipf{display:inline-block;padding:1px 7px;margin:1px 3px 1px 0;border-radius:8px;background:#243044;font-size:11px}.chipf.t{background:#12301c;color:var(--ok)}.chipf.f{background:#33290d;color:var(--warn)}
#brieftext{white-space:pre-wrap;color:#c9d4e0}#plot{width:100%;height:100%}
.ev{padding:3px 0;border-bottom:1px solid #1f2733;display:grid;grid-template-columns:52px 1fr;gap:6px}.ev .t{color:var(--mut);font-variant-numeric:tabular-nums}
.chip{display:inline-block;font-size:10px;padding:0 5px;border-radius:8px;margin-right:5px;background:#243044;color:#a9c4ff}
.ev.bad .m{color:var(--bad)}.ev.warn .m{color:var(--warn)}.ev.good .m{color:var(--ok)}.ev.key .m{font-weight:600}
.stat{min-width:90px}.stat b{display:block;font-size:18px}.stat span{color:var(--mut);font-size:11px}
.pill{padding:2px 9px;border-radius:10px;font-weight:600}.PASS,.ACCEPTED{background:#12301c;color:var(--ok)}.UNRESOLVED,.PASS_WITH_WARNINGS{background:#33290d;color:var(--warn)}.FAIL,.REJECTED{background:#3b1414;color:var(--bad)}.RUNNING{background:#122a44;color:var(--blue)}
#legend{position:absolute;left:8px;bottom:8px;background:#0f1318dd;padding:6px 8px;border-radius:6px;font-size:11px;color:var(--mut);max-width:calc(100% - 16px)}#legend i{display:inline-block;width:10px;height:10px;border-radius:2px;margin:0 4px 0 8px;vertical-align:-1px}
#viewtools{position:absolute;right:10px;top:10px;display:flex;gap:5px;background:#0f1318dd;padding:5px;border:1px solid var(--line);border-radius:6px;z-index:2}#viewtools button{cursor:pointer;padding:4px 9px}#viewtools button.active{background:#315b82;border-color:#6ba7db}
.kv{display:grid;grid-template-columns:150px 1fr;gap:2px 8px}.kv div:nth-child(odd){color:var(--mut)}ul{margin:2px 0 6px 16px;padding:0}
button,select{background:#243044;color:var(--fg);border:1px solid var(--line);border-radius:5px;padding:2px 8px}
</style></head><body>
<div class="panel" id="brief"><h2>Design brief</h2><div id="brieftext">waiting for the brief...</div></div>
<div class="panel" id="status"><h2 style="margin:0;width:100%">Design status</h2></div>
<div class="panel" id="activity"><h2>Agent activity <span id="mode" style="float:right"></span></h2><div id="log"></div></div>
<div class="panel" id="model"><div id="plot"></div><div id="viewtools"><button id="solid-view" class="active" type="button">Solid</button><button id="line-view" type="button">Centerline</button><button id="fit-view" type="button">Fit view</button></div><div id="legend"></div></div>
<div id="bottom"><div class="panel" id="products"><h2>Product selection</h2><div id="prod"></div></div><div class="panel" id="inspect"><h2>Design inspection - click a support in the 3D view when the design is complete</h2><div id="insp">The final design is inspectable after DESIGN_COMPLETED.</div></div></div>
<script>
const MODE="__MODE__"; const REPLAY=__DATA__;
let events=[], scene=null, finalDesign=null, selected=null, viewMode='solid', S={braces:0,len:null,validation:'RUNNING',supports:0,reloc:0,coll:0,unres:0,tools:0,layout:'-',elapsed:0,done:false};
const $=id=>document.getElementById(id);
const KEY=new Set(['RUN_RECONSTRUCTION_COMPLETED','SUPPORT_SYSTEM_SELECTED','FINAL_LAYOUT_ACCEPTED','NO_FEASIBLE_LAYOUT','DESIGN_COMPLETED','REPLAN_COMPLETED','BOM_GENERATED']);
const BAD=new Set(['ROD_COLLISION_FOUND','CHANNEL_COLLISION_FOUND','HOST_NOT_FOUND','NO_FEASIBLE_LAYOUT','REVISION_FAILED','ERROR','TOOL_CALL_REJECTED']);
const WARN=new Set(['EVIDENCE_GAP_FOUND','UNRESOLVED_DECISION','ASSUMPTION_USED']);
const GOOD=new Set(['HOST_FOUND','SUPPORT_RELOCATED','SUPPORT_INSERTED','FINAL_LAYOUT_ACCEPTED','EVIDENCE_FOUND']);
const HIDE=new Set(['TOOL_CALL_STARTED','SCENE_UPDATE','RELOCATION_TRY']);
let tryCount=0;
let prod={od:null,mat:null,ins:null,query:null,cands:[],selected:null,function:null,ready:null};
function showProd(){const d=$('products'); d.style.display='block'; let h='';
  if(prod.od!=null) h+='<div class="kv"><div>Pipe outside diameter</div><div><b>'+prod.od+' mm</b> ('+esc(prod.mat||'material unknown')+', '+esc(prod.ins||'')+')</div>';
  if(prod.function) h+='<div>Required function</div><div>'+esc(prod.function)+'</div>';
  if(prod.query) h+='<div>Catalogue query</div><div>'+esc(prod.query)+'</div>';
  if(prod.cands.length) h+='<div>Compatible products</div><div><ul>'+prod.cands.map(x=>'<li>'+esc(x)+'</li>').join('')+'</ul></div>';
  if(prod.selected) h+='<div>Selected</div><div class="sel">'+esc(prod.selected)+'</div>';
  if(prod.ready){h+='<div>Readiness</div><div>'+Object.entries(prod.ready).filter(([k,v])=>typeof v==='boolean'||(v&&typeof v==='object')).map(([k,v])=>'<span class="chipf '+((v===true||(typeof v==='object'))?'t':'f')+'">'+k+(v===true?'':(v===false?' = no':''))+'</span>').join('')+'</div>';}
  if(h) h+='</div>'; $('prod').innerHTML=h;}
function fmt(t){return t.toFixed(1)+'s'}
function addEvent(e){
  events.push(e); S.elapsed=e.t_rel_s;
  if(e.event_type==='TOOL_CALL_COMPLETED') S.tools++;
  if(e.event_type==='RUN_RECONSTRUCTION_COMPLETED') S.len=e.data.length_m;
  if(e.event_type==='LAYOUT_VALIDATED'){S.validation=e.data.status;S.layout=e.data.layout;}
  if(e.event_type==='SUPPORT_RELOCATED') S.reloc++;
  if(e.event_type==='ROD_COLLISION_FOUND'||e.event_type==='CHANNEL_COLLISION_FOUND') S.coll++;
  if(e.event_type==='UNRESOLVED_DECISION') S.unres++;
  if(e.event_type==='PIPE_DIAMETER_DETERMINED'){prod.od=e.data.od_mm;prod.mat=e.data.material;prod.ins=e.data.insulation;showProd();}
  if(e.event_type==='SUPPORT_FUNCTIONS_DERIVED'){prod.function='VERTICAL_LOAD_SUPPORT (gravity) first; restraint functions per the derived loads';showProd();}
  if(e.event_type==='CLAMP_CATALOG_QUERY'){prod.query=e.message;prod.cands=[];showProd();}
  if(e.event_type==='CLAMP_CANDIDATE_FOUND'){prod.cands.push(e.message);showProd();}
  if(e.event_type==='CLAMP_SELECTED'){prod.selected=e.message.split('. Reason')[0]+'. Reason'+e.message.split('. Reason')[1].split('. DIMENSIONALLY')[0];showProd();}
  if(e.event_type==='DEMO_READINESS'){prod.ready=e.data;showProd();}
  if(e.event_type==='BRACE_SELECTED') S.braces=(S.braces||0)+1;
  if(e.event_type==='BRIEF_RECEIVED') loadPayload(e.payload_ref,p=>{if(p&&p.brief)$('brieftext').textContent=p.brief.text;});
  if(e.event_type==='SCENE_UPDATE') loadPayload(e.payload_ref,p=>{scene=p;S.supports=p.supports.length;render();});
  if(e.event_type==='DESIGN_COMPLETED'){S.done=true;loadFinal();}
  if(e.event_type==='RELOCATION_TRY'){tryCount++; const last=$('log').firstChild; if(last&&last.dataset&&last.dataset.try==='1'){last.querySelector('.m').textContent='Testing alternative stations: '+tryCount+' tried; latest: '+e.message;return;} }
  else tryCount=0;
  if(HIDE.has(e.event_type)&&e.event_type!=='RELOCATION_TRY'){status();return;}
  const d=document.createElement('div');d.className='ev'+(BAD.has(e.event_type)?' bad':WARN.has(e.event_type)?' warn':GOOD.has(e.event_type)?' good':'')+(KEY.has(e.event_type)?' key':'');
  if(e.event_type==='RELOCATION_TRY')d.dataset.try='1';
  d.innerHTML='<div class="t">'+fmt(e.t_rel_s)+'</div><div class="m"><span class="chip">'+e.actor+'</span>'+esc(e.message)+'</div>';
  $('log').insertBefore(d,$('log').firstChild); status();
}
function esc(s){return String(s).replace(/[&<>]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;'}[c]))}
function loadPayload(ref,cb){ if(!ref)return; if(MODE==='replay'){cb(REPLAY.payloads[ref]);return;} fetch('/api/payload/'+ref).then(r=>r.json()).then(cb); }
function loadFinal(){ if(MODE==='replay'){finalDesign=REPLAY.final;render();return;} fetch('/api/final').then(r=>r.json()).then(j=>{finalDesign=j;render();}); }
function status(){
  const el=$('status'); const cls=S.done?(S.validation):'RUNNING';
  el.innerHTML='<h2 style="margin:0;width:100%">Design status</h2>'
   +st('Run length',S.len==null?'-':S.len.toFixed(1)+' m')+st('Layout',S.layout)+st('Supports',S.supports)+st('Relocations',S.reloc)+(S.braces?st('Braces',S.braces):'')+st('Collisions found',S.coll)+st('Unresolved',S.unres)+st('Tool calls',S.tools)+st('Elapsed',S.elapsed.toFixed(0)+' s')
   +'<div class="stat"><span>Validation</span><b><span class="pill '+(S.done?S.validation:'RUNNING')+'">'+(S.done?S.validation:(S.validation==='RUNNING'?'RUNNING':S.validation+' (so far)'))+'</span></b></div>'
   +(S.done&&finalDesign?'<div class="stat"><span>Result</span><b><span class="pill '+(finalDesign.accepted?'ACCEPTED':'REJECTED')+'">'+(finalDesign.accepted?'LAYOUT ACCEPTED':'NO FEASIBLE LAYOUT')+'</span></b></div>':'');
}
function st(a,b){return '<div class="stat"><span>'+a+'</span><b>'+b+'</b></div>'}
const SC={ACCEPTED:'#3fb950',ACCEPTED_WITH_WARNINGS:'#d29922',REJECTED:'#f85149',PROPOSED:'#58a6ff'};
function box(b){const [x0,y0,z0]=b.bmin,[x1,y1,z1]=b.bmax;const p=[[x0,y0,z0],[x1,y0,z0],[x1,y1,z0],[x0,y1,z0],[x0,y0,z0],[x0,y0,z1],[x1,y0,z1],[x1,y1,z1],[x0,y1,z1],[x0,y0,z1],[null,null,null],[x1,y0,z0],[x1,y0,z1],[null,null,null],[x1,y1,z0],[x1,y1,z1],[null,null,null],[x0,y1,z0],[x0,y1,z1]];return {x:p.map(a=>a[0]),y:p.map(a=>a[1]),z:p.map(a=>a[2])}}
function tube(path,radius,color,hover){
  if(!radius||path.length<2)return null;
  const x=[],y=[],z=[],i=[],j=[],k=[],sides=12;
  const unit=v=>{const n=Math.hypot(...v);return n>1e-9?v.map(a=>a/n):null};
  const cross=(a,b)=>[a[1]*b[2]-a[2]*b[1],a[2]*b[0]-a[0]*b[2],a[0]*b[1]-a[1]*b[0]];
  for(let q=0;q<path.length;q++){
    const a=path[Math.max(0,q-1)],b=path[Math.min(path.length-1,q+1)];
    const tangent=unit([b[0]-a[0],b[1]-a[1],b[2]-a[2]]);if(!tangent)return null;
    const side=unit(cross(tangent,Math.abs(tangent[2])<0.9?[0,0,1]:[0,1,0]));
    const up=cross(tangent,side);
    for(let h=0;h<sides;h++){const angle=2*Math.PI*h/sides;const c=Math.cos(angle),sn=Math.sin(angle);x.push(path[q][0]+radius*(side[0]*c+up[0]*sn));y.push(path[q][1]+radius*(side[1]*c+up[1]*sn));z.push(path[q][2]+radius*(side[2]*c+up[2]*sn));}
    if(q)for(let h=0;h<sides;h++){const a=(q-1)*sides+h,b=(q-1)*sides+(h+1)%sides,c=q*sides+h,d=q*sides+(h+1)%sides;i.push(a,b);j.push(b,d);k.push(c,c);}
  }
  return {type:'mesh3d',x,y,z,i,j,k,color,opacity:1,flatshading:true,lighting:{ambient:.75,diffuse:.8,specular:.18,roughness:.8},hovertext:hover,hoverinfo:'text',showlegend:false};
}
function setView(mode){viewMode=mode;$('solid-view').classList.toggle('active',mode==='solid');$('line-view').classList.toggle('active',mode==='line');render();}
$('solid-view').onclick=()=>setView('solid');$('line-view').onclick=()=>setView('line');
$('fit-view').onclick=()=>{const p=$('plot');if(p&&p.data)Plotly.relayout(p,{'scene.camera':{eye:{x:1.5,y:1.5,z:1.15},up:{x:0,y:0,z:1}}});};
function render(){
  if(!scene||!window.Plotly)return; const T=[];
  $('solid-view').style.display=scene.mode==='pipe'?'':'none';$('line-view').style.display=scene.mode==='pipe'?'':'none';
  if(viewMode==='solid')for(const m of (scene.host_meshes||[])){T.push({type:'mesh3d',x:m.vertices.map(v=>v[0]),y:m.vertices.map(v=>v[1]),z:m.vertices.map(v=>v[2]),i:m.faces.map(f=>f[0]),j:m.faces.map(f=>f[1]),k:m.faces.map(f=>f[2]),color:'#9b94b9',opacity:.28,flatshading:true,hovertext:'IFC host mesh: '+m.name+'<br>GUID '+m.guid,hoverinfo:'text',showlegend:false});}
  for(const e of scene.run){const hover=e.kind+' '+(e.name||'')+'<br>station '+e.station[0]+'-'+e.station[1]+' m<br>confidence '+e.confidence+(e.radius_m?'<br>outside diameter '+(e.radius_m*2000).toFixed(1)+' mm; '+(e.diameter_source||'source unavailable'):'<br>constructed fitting centerline (visual proxy)');
    const solid=viewMode==='solid'&&scene.mode==='pipe'?tube(e.path,e.radius_m,e.color,hover):null;
    if(solid)T.push(solid);else T.push({type:'scatter3d',mode:'lines',x:e.path.map(p=>p[0]),y:e.path.map(p=>p[1]),z:e.path.map(p=>p[2]),line:{width:e.kind==='LINEAR_SEGMENT'?7:5,color:e.color,dash:e.kind==='LINEAR_SEGMENT'?'solid':'dash'},name:e.kind,hovertext:hover,hoverinfo:'text',showlegend:false});}
  if(scene.candidates.length&&!scene.supports.length){T.push({type:'scatter3d',mode:'markers',x:scene.candidates.map(c=>c.xyz[0]),y:scene.candidates.map(c=>c.xyz[1]),z:scene.candidates.map(c=>c.xyz[2]),marker:{size:3,symbol:'diamond',color:scene.candidates.map(c=>c.feasible===false?'#f85149':'#8b98a8')},hovertext:scene.candidates.map(c=>c.candidate+' @ '+c.station.toFixed(2)+' m '+(c.feasible===false?'(no feasible host/path)':'')),hoverinfo:'text',showlegend:false,name:'candidate stations'});}
  const sx=[],sy=[],sz=[],sc=[],sid=[],sh=[];
  for(const s of scene.supports){const col=SC[s.state]||'#999';
    T.push({type:'scatter3d',mode:'lines',x:[s.channel.a[0],s.channel.b[0]],y:[s.channel.a[1],s.channel.b[1]],z:[s.channel.a[2],s.channel.b[2]],line:{width:8,color:col},hoverinfo:'skip',showlegend:false});
    for(const r of s.rods){const top=r.top||[r.bottom[0],r.bottom[1],r.bottom[2]+0.5];const rc=r.state==='OK'?'#3fb950':r.state==='BLOCKED'?'#f85149':'#d29922';
      T.push({type:'scatter3d',mode:'lines',x:[r.bottom[0],top[0]],y:[r.bottom[1],top[1]],z:[r.bottom[2],top[2]],line:{width:4,color:rc,dash:r.top?'solid':'dash'},hoverinfo:'skip',showlegend:false});
      if(r.host){sx.push(r.host.point[0]);sy.push(r.host.point[1]);sz.push(r.host.point[2]);sh.push(r.host.class+' '+(r.host.name||''));}}
    sc.push(col);sid.push(s.support_id);}
  if(scene.supports.length){T.push({type:'scatter3d',mode:'markers+text',x:scene.supports.map(s=>s.centre[0]),y:scene.supports.map(s=>s.centre[1]),z:scene.supports.map(s=>s.centre[2]),text:sid,textposition:'top center',textfont:{color:'#e6edf3',size:10},marker:{size:6,color:sc},customdata:sid,hovertext:scene.supports.map(s=>s.support_id+' @ '+s.station.toFixed(2)+' m ['+s.state+']'+(s.relocated?' (relocated)':'')),hoverinfo:'text',showlegend:false,name:'supports'});}
  if(sx.length)T.push({type:'scatter3d',mode:'markers',x:sx,y:sy,z:sz,marker:{size:4,symbol:'square',color:'#58a6ff'},hovertext:sh,hoverinfo:'text',showlegend:false,name:'GEOMETRIC_HOST_CANDIDATE'});
  if(scene.collisions.length)T.push({type:'scatter3d',mode:'markers',x:scene.collisions.map(c=>c.at[0]),y:scene.collisions.map(c=>c.at[1]),z:scene.collisions.map(c=>c.at[2]),marker:{size:6,symbol:'x',color:'#ff4d4d'},hovertext:scene.collisions.map(c=>c.support+' '+c.subject+' x '+c.element),hoverinfo:'text',showlegend:false,name:'blocking collisions'});
  for(const o of scene.obstacles){const b=box(o);T.push({type:'scatter3d',mode:'lines',x:b.x,y:b.y,z:b.z,line:{width:2,color:'#ff7b72'},hovertext:o.name,hoverinfo:'text',showlegend:false});}
  for(const b of (scene.braces||[])){const col=b.state==='SELECTED'?'#ff9f1c':'#f85149';
    T.push({type:'scatter3d',mode:'lines',x:[b.start[0],b.end[0]],y:[b.start[1],b.end[1]],z:[b.start[2],b.end[2]],line:{width:5,color:col,dash:b.state==='SELECTED'?'solid':'dash'},hovertext:b.support_id+' brace '+(b.axial_n?b.sense.toLowerCase()+' '+b.axial_n.toFixed(0)+' N at '+b.angle_deg.toFixed(1)+' deg':'NO FEASIBLE BRACE'),hoverinfo:'text',showlegend:false});}
  if((scene.bends||[]).length)T.push({type:'scatter3d',mode:'markers',x:scene.bends.map(b=>b.xyz[0]),y:scene.bends.map(b=>b.xyz[1]),z:scene.bends.map(b=>b.xyz[2]),marker:{size:4,color:'#b279a2',symbol:'diamond'},hovertext:scene.bends.map(b=>'bend: screening force '+b.force_n.map(v=>v.toFixed(0)).join(', ')+' N'),hoverinfo:'text',showlegend:false});
  const lay={margin:{l:0,r:0,t:0,b:0},paper_bgcolor:'#171d25',scene:{aspectmode:'data',bgcolor:'#0f1318',xaxis:{showgrid:false,visible:false},yaxis:{showgrid:false,visible:false},zaxis:{showgrid:false,visible:false}},uirevision:'keep'};
  Plotly.react('plot',T,lay,{responsive:true,displaylogo:false});
  $('legend').innerHTML=(scene.mode==='pipe'?'pipe <i style="background:#4c78a8"></i>horizontal<i style="background:#e45756"></i>vertical<i style="background:#f58518"></i>sloped<i style="background:#b279a2"></i>constructed fitting path<i style="background:#9b94b9"></i>IFC host mesh &nbsp;|&nbsp; ':'run elements <i style="background:#4c78a8"></i>segment<i style="background:#f58518"></i>elbow<i style="background:#b279a2"></i>tee &nbsp;|&nbsp; ')+'supports <i style="background:#3fb950"></i>accepted<i style="background:#f85149"></i>rejected<i style="background:#58a6ff"></i>host candidate<i style="background:#ff4d4d"></i>blocking collision &nbsp;|&nbsp; '+esc(scene.note||'');
  const pl=$('plot'); if(!pl._bound){pl._bound=true;pl.on('plotly_click',d=>{const p=d.points[0];if(p&&p.customdata)inspect(p.customdata);});}
  status();
}
function inspectPipe(id){
  const t=finalDesign.support_traces[id], li=a=>'<ul>'+a.map(x=>'<li>'+esc(x)+'</li>').join('')+'</ul>';
  const R=t.rule||{}, C=t.clamp, A=t.attachment, D=t.decision, X=t.restraint;
  $('insp').innerHTML='<div class="kv"><div>Support</div><div><b>'+id+'</b> (GRAVITY_SUPPORT) @ station '+t.station_m.toFixed(2)+' m</div>'
   +'<div>PIPE</div><div>GUID '+t.pipe.element_guid+', OD '+t.pipe.outside_diameter_mm+' mm, '+esc(t.pipe.material||'?')+', '+t.pipe.orientation+', system '+esc(t.pipe.system||'?')+', insulation '+t.pipe.insulation+(t.service?', service '+t.service.medium+' ('+t.service.confidence+')':'')+'</div>'
   +'<div>RULE</div><div>spacing '+(R.max_support_spacing_m==null?'unresolved':R.max_support_spacing_m+' m')+' - '+esc(R.authority||'')+'; '+esc(R.edition||'')+(R.current_standard?'; current standard '+esc(R.current_standard.status):'')+'; verification '+esc(R.verification||'')+'</div>'
   +'<div>CLAMP</div><div>fischer '+esc(C.family)+' '+C.od_range_mm.join('-')+' mm, thread '+esc(C.thread_interface.join('/'))+', manufacturer article <b>'+C.article+'</b>, Dahl LVI <b>'+C.lvi_number+'</b> ('+C.scope+'; '+C.engineering_suitability+')</div>'
   +'<div>ATTACHMENT</div><div>'+esc(A.strategy)+' ['+A.status+'] rod '+(A.rod_length_m??'-')+' m ('+esc(A.rod_article||'-')+') to '+esc(A.host?A.host.class+' '+A.host.name:'no host')+'; geometry: '+esc(A.geometry)+li(A.components.map(c=>c.from+' -> '+c.to+' ['+c.interface+']'))+'</div>'
   +'<div>DECISION</div><div>'+esc(D.required_because)+'; origin '+esc(D.origin)+(D.relocation?'; RELOCATED '+D.relocation.original_station.toFixed(2)+' -> '+D.relocation.new_station.toFixed(2)+' m ('+esc(D.relocation.reason.slice(0,110))+')':'')+'; alternatives rejected: '+esc((A.alternatives_rejected||[]).join(' | ').slice(0,260))+'</div>'
   +(X?'<div>RESTRAINT</div><div>'+esc(X.support_object)+': horizontal screening load '+X.load.horizontal_magnitude_n.toFixed(0)+' N ('+esc(X.load.function)+'); '+(X.selected_brace?'brace '+esc(X.selected_brace.candidate_id)+' '+esc(X.selected_brace.axial_sense)+' '+X.selected_brace.axial_force_n.toFixed(0)+' N at '+X.selected_brace.actual_angle_deg.toFixed(1)+' deg, '+X.selected_brace.length_m.toFixed(2)+' m; combined reaction on structure '+esc(JSON.stringify(X.reaction.resultant_on_structure_n))+' N; anchors '+X.reaction.anchor_status:'NO FEASIBLE BRACE')+'</div>':'')
   +'<div>UNRESOLVED</div><div>'+li(t.unresolved.map(u=>u.check+': '+u.message.slice(0,150)))+'</div></div>';
}
function inspect(id){
  if(finalDesign&&finalDesign.support_traces&&finalDesign.support_traces[id]&&finalDesign.support_traces[id].pipe){return inspectPipe(id);}
  if(!finalDesign||!finalDesign.support_traces||!finalDesign.support_traces[id]){$('insp').textContent='The inspection data is available after the design is complete.';return;}
  const t=finalDesign.support_traces[id], sup=finalDesign.supports.find(s=>s.support_id===id);
  const li=a=>'<ul>'+a.map(x=>'<li>'+esc(x)+'</li>').join('')+'</ul>';
  $('insp').innerHTML='<div class="kv"><div>Support</div><div><b>'+id+'</b> @ station '+t.station_m.toFixed(2)+' m, supported element '+esc(t.supported_element.kind)+' '+esc(t.supported_element.name||'')+' (GUID '+t.supported_element.guid+')</div>'
   +'<div>WHY THIS SUPPORT?</div><div><b>Required because:</b> '+esc(t.required_because)+'<br><b>Located here because:</b> origin '+esc(t.located_here_because.origin)+(t.located_here_because.relocation?'; relocated '+t.located_here_because.relocation.original_station.toFixed(2)+' -> '+t.located_here_because.relocation.new_station.toFixed(2)+' m ('+esc(t.located_here_because.relocation.reason.slice(0,120))+')':'')+'; hosts: '+t.located_here_because.host.map(h=>h.side+': '+esc(h.class||'none')+' '+(h.rod_length_m??'-')+' m ['+h.status+']').join(' | ')+'</div>'
   +'<div>Product</div><div>'+esc(t.product.system)+'; channel '+t.product.channel.article+' (Dahl LVI '+t.product.channel.lvi+'); rods '+t.product.rods.map(r=>r.article+' '+(r.length_m??'-')+' m').join(', ')+'; FCN Clix '+t.product.fcn_clix.article+' (LVI '+t.product.fcn_clix.lvi+')</div>'
   +'<div>Geometry</div><div>channel: '+esc(t.geometry.channel.source)+', rods: '+esc(t.geometry.rods.source)+' - '+esc(t.geometry.note)+'</div>'
   +'<div>Engineering status</div><div>'+li(t.engineering_evidence.map(e=>e.status+' '+e.check+': '+e.message.slice(0,140)+' ['+e.evidence+']'))+'</div>'
   +'<div>Assumptions used</div><div>'+esc(t.assumptions.join(', '))+'</div>'
   +'<div>Unresolved</div><div>'+(t.unresolved.length?li(t.unresolved.map(u=>u.check+': '+u.message.slice(0,140))):'none for this support')+'</div></div>';
}
if(MODE==='live'){
  let n=0; const poll=()=>fetch('/api/events?after='+n).then(r=>r.json()).then(j=>{for(const e of j.events){addEvent(e);n=e.seq+1;} $('mode').textContent=j.done?'finished':'live'; if(!j.done)setTimeout(poll,400);}).catch(()=>setTimeout(poll,1000)); poll();
}else{
  let i=0,speed=4; $('mode').innerHTML='replay <select id="sp"><option value="1">1x</option><option value="4" selected>4x</option><option value="16">16x</option><option value="0">instant</option></select>';
  $('sp').onchange=e=>speed=+e.target.value;
  const step=()=>{ if(i>=REPLAY.events.length)return; const e=REPLAY.events[i++]; addEvent(e); const nx=REPLAY.events[i]; if(!nx)return; const dt=speed===0?0:Math.min(1500,(nx.t_rel_s-e.t_rel_s)*1000/speed); setTimeout(step,dt); }; step();
}
</script></body></html>
"""


def render_page(mode: str, data_json: str = "null") -> str:
    return PAGE.replace("__MODE__", mode).replace("__DATA__", data_json)
