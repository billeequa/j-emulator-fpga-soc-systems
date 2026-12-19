"use strict";
const $=id=>document.getElementById(id);
const token=document.querySelector('meta[name="jem-token"]').content;
let project,projectPath="",readOnly=false,catalog,profiles,components={},interfaces={},targets={},scope=null,view="System",selected=null,wire=null,dirty=false,zoom=1,values={},trace=[],show=new Set(),time=0,busy=false,resources=null;
let canvasBaseW=1400,canvasBaseH=900;
let projectListData=[],fileListData=[],sideTab="explorer";
let drawerFile=null; // {path, hash, revision, savedText, readOnly}
let undoStack=[],redoStack=[];
const MAX_HISTORY=50;
const names={system:"System",fpga:"FPGA",processor:"Processor",environment:"Environment"};

const THEMES=[
  {id:"midnight",name:"Midnight Slate",swatches:["#11151b","#212a35","#6bb8ff"]},
  {id:"obsidian",name:"Obsidian Dark",swatches:["#090b0f","#141921","#38d9ff"]},
  {id:"nordic",name:"Nordic Frost",swatches:["#242933","#333a48","#88c0d0"]},
  {id:"solarized",name:"Solarized Dark",swatches:["#00212b","#093b48","#2aa198"]},
  {id:"blueprint",name:"CAD Blueprint",swatches:["#0d2240","#163a6e","#7ce2ff"]},
  {id:"paper",name:"Paper Light",swatches:["#f4f6f9","#ffffff","#1d6fd6"]},
];

const DEFAULT_PREFS={theme:"midnight",autoTrust:true,showGrid:true,wireStyle:"curved"};
let prefs={...DEFAULT_PREFS};
try{Object.assign(prefs,JSON.parse(localStorage.getItem("jem_prefs_v1")||"{}"))}catch{}
function savePrefs(){try{localStorage.setItem("jem_prefs_v1",JSON.stringify(prefs))}catch{}}
function applyPrefs(){
  if(prefs.theme&&prefs.theme!=="midnight")document.documentElement.dataset.theme=prefs.theme;
  else delete document.documentElement.dataset.theme;
  $("canvasWrap")?.classList.toggle("no-grid",!prefs.showGrid);
  if($("trust")&&!$("trust").dataset.userToggled)$("trust").checked=Boolean(prefs.autoTrust);
  if(project){wires();draw();drawMath()}
}
applyPrefs();
$("trust").checked=Boolean(prefs.autoTrust);
$("trust").addEventListener("change",()=>{$("trust").dataset.userToggled="1"});

function cssVar(name,fallback){return getComputedStyle(document.documentElement).getPropertyValue(name).trim()||fallback}

const BLOCK_CATEGORIES=[
  {id:"sys",label:"System & Timing",match:(k,w)=>w==="system"},
  {id:"fpga_logic",label:"FPGA — Logic & Registers",match:(k,w)=>w==="fpga"&&["add","and","concat","constant","counter","edge_detect","equal","input_pin","less_than","mux","not","or","output_pin","pwm","register","register_enable","reset_counter","reset_register","shift_left","shift_right","shift_register","sign_extend","signed_less_than","slice","subtract","synchronizer","xor","zero_extend"].includes(k)},
  {id:"fpga_mem",label:"FPGA — Memory & Bus",match:(k,w)=>w==="fpga"&&["dual_clock_fifo","dual_port_ram","fifo","mmio_register","ram","rom"].includes(k)},
  {id:"fpga_dsp",label:"FPGA — Arithmetic & Fixed-Point DSP",match:(k,w)=>w==="fpga"&&(k.startsWith("fixed_")||["accumulator","fir","mac","multiply","nco"].includes(k))},
  {id:"fpga_stream",label:"FPGA — Streaming & Serial",match:(k,w)=>w==="fpga"&&(k.startsWith("stream_")||k.startsWith("uart_")||k.startsWith("spi_"))},
  {id:"fpga_hdl",label:"FPGA — HDL & Subsystems",match:(k,w)=>w==="fpga"&&["subsystem","verilog","verilog_seq"].includes(k)},
  {id:"proc",label:"Processor & Software",match:(k,w)=>w==="processor"},
  {id:"env_rf",label:"Environment — Sources & RF / IQ",match:(k,w)=>w==="environment"&&(k.startsWith("iq_")||["generator","modulator","noise","real_constant","waveform"].includes(k))},
  {id:"env_dyn",label:"Environment — Dynamics, Filters & Converters",match:(k,w)=>w==="environment"&&(k.startsWith("real_")||["adc","dac","gain","integrator","linear_state","sampled_adc","sampled_dac","state_space"].includes(k))},
  {id:"env_models",label:"Environment — Custom Models & TCP",match:(k,w)=>w==="environment"&&["c","c_ode","c_real","c_state","python","python_ode","python_real","python_state","tcp_component"].includes(k)},
];

function el(tag,cls,text){const e=document.createElement(tag);if(cls)e.className=cls;if(text!==undefined)e.textContent=text;return e}
function button(text,fn,cls){const b=el("button",cls,text);b.onclick=fn;return b}
function status(msg,kind=false){$("status").textContent=msg;$("status").className=kind===true?"error":kind||""}

function snapshotGraph(){
  const snap={nodes:structuredClone(project.nodes),connections:structuredClone(project.connections)};
  if(scope)snap.ports=structuredClone(project.ports);
  else{snap.devices=structuredClone(project.devices);snap.buses=structuredClone(project.buses||{})}
  return snap;
}
function applySnapshot(snap){
  project.nodes=structuredClone(snap.nodes);
  project.connections=structuredClone(snap.connections);
  if(scope&&snap.ports)project.ports=structuredClone(snap.ports);
  if(!scope){
    if(snap.devices)project.devices=structuredClone(snap.devices);
    if(snap.buses)project.buses=structuredClone(snap.buses);
  }
  if(selected&&!node(selected))selected=null;
  wire=null;
}
function clearHistory(){undoStack=[];redoStack=[];updateHistoryButtons()}
function updateHistoryButtons(){
  $("undo").disabled=busy||readOnly||!undoStack.length;
  $("redo").disabled=busy||readOnly||!redoStack.length;
}
function pushUndo(snap=null){
  if(readOnly)return;
  undoStack.push(snap||snapshotGraph());
  if(undoStack.length>MAX_HISTORY)undoStack.shift();
  redoStack=[];
  updateHistoryButtons();
}
function undo(){
  if(readOnly||!undoStack.length)return;
  redoStack.push(snapshotGraph());
  applySnapshot(undoStack.pop());
  changed(true);render();task(refreshInterfaces);
  status("Undone ("+undoStack.length+" left)");
}
function redo(){
  if(readOnly||!redoStack.length)return;
  undoStack.push(snapshotGraph());
  applySnapshot(redoStack.pop());
  changed(true);render();task(refreshInterfaces);
  status("Redone");
}

function changed(){
  if(readOnly)return;
  dirty=true;resources=null;
  $("dirty").textContent="Unsaved changes";
  $("dirty").className="changed";
  updateHistoryButtons();
}
function requireEditable(){
  if(!readOnly)return true;
  status("Example is read-only — click 'Clone to workspace to edit' above","warn");
  return false;
}
function drawerDirty(){return Boolean(drawerFile&&!drawerFile.readOnly&&$("drawerCode").value!==drawerFile.savedText)}
function confirmDiscard(msg="Discard unsaved changes?"){
  if(!dirty&&!drawerDirty())return true;
  return confirm(msg);
}

async function api(action,body){
  const opts=body===undefined?{}:{method:"POST",headers:{"Content-Type":"application/json","X-Jem-Token":token},body:JSON.stringify(body)};
  const r=await fetch("/api/"+action,opts);
  const data=await r.json();
  if(!data.ok){
    if(data.final){values=data.final.values;time=data.final.time_ps;graph();signals()}
    let msg=data.error+(data.execution?.phase==="analysis"?" (capture preserved at "+data.execution.end_time_ps+" ps)":"");
    if(/trust/i.test(msg)&&!$("trust").checked)msg+=" — enable 'Trust code' in the top bar.";
    throw Error(msg);
  }
  return data.result;
}

function updateEditableControls(){
  $("readonlyBanner").hidden=!readOnly;
  if(readOnly)$("readonlyText").textContent="Read-only example ("+projectPath+") — inspect, run, and plot freely.";
  $("save").disabled=busy||readOnly;
  $("group").disabled=busy||readOnly||!!scope;
  $("autoLayout").disabled=busy||readOnly||!!scope;
  $("newFileBtn").disabled=busy||readOnly;
  $("newDevice").disabled=busy||readOnly;
  $("plotSave").disabled=busy||readOnly;
  updateHistoryButtons();
}

async function task(fn){
  if(busy)return;
  busy=true;
  for(const id of ["run","step","save","check","reload","reset","undo","redo"])$(id).disabled=true;
  try{await fn()}catch(e){status(e.message,true)}
  finally{
    busy=false;
    for(const id of ["run","step","check","reload","reset"])$(id).disabled=false;
    updateEditableControls();
  }
}

async function refreshExplorer(){
  const [pl,fl]=await Promise.all([api("project_list",{}),api("file_list",{})]);
  projectListData=pl.projects||[];
  fileListData=fl.files||[];
  renderExplorer();
}

function renderExplorer(){
  const pRoot=$("projectList");pRoot.replaceChildren();
  const groups=[["workspace","Workspace"],["current","Current"],["examples","Examples (read-only)"]];
  for(const [g,label] of groups){
    const items=projectListData.filter(x=>x.group===g);
    if(!items.length)continue;
    pRoot.append(el("div","tree-group",label));
    for(const item of items){
      const row=button("",()=>task(()=>switchProject(item.path)),"tree-item"+(item.active?" active":""));
      row.title=item.path;
      row.append(el("span","",item.name));
      if(item.read_only)row.append(el("span","badge","RO"));
      pRoot.append(row);
    }
  }
  const fRoot=$("fileList");fRoot.replaceChildren();
  const byFolder=new Map();
  for(const f of fileListData){
    const key=f.folder==="root"?"Project":f.folder;
    if(!byFolder.has(key))byFolder.set(key,[]);
    byFolder.get(key).push(f);
  }
  for(const [folder,files] of byFolder.entries()){
    fRoot.append(el("div","tree-group",folder));
    for(const f of files){
      const active=drawerFile&&drawerFile.path===f.path;
      const short=f.folder==="root"?f.path:f.path.slice(f.folder.length+1);
      const row=button("",()=>task(()=>openFile(f.path)),"tree-item"+(active?" active":""));
      row.title=f.path;
      row.append(el("span","",short));
      if(active&&drawerDirty())row.append(el("span","badge dirty","●"));
      fRoot.append(row);
    }
  }
  if(!fileListData.length)fRoot.append(el("small","","No editable text files"));
}

function setSideTab(tab){
  sideTab=tab;
  $("explorerPane").hidden=tab!=="explorer";
  $("blocksPane").hidden=tab!=="blocks";
  $("sideExplorerBtn").classList.toggle("active",tab==="explorer");
  $("sideBlocksBtn").classList.toggle("active",tab==="blocks");
  $("sideExplorerBtn").setAttribute("aria-selected",String(tab==="explorer"));
  $("sideBlocksBtn").setAttribute("aria-selected",String(tab==="blocks"));
}

function applyCanvasZoom(anchorClientX=null,anchorClientY=null){
  const wrap=$("canvasWrap");
  let worldX=null,worldY=null,offsetX=0,offsetY=0;
  if(anchorClientX!==null&&anchorClientY!==null){
    const rect=wrap.getBoundingClientRect();
    offsetX=anchorClientX-rect.left;
    offsetY=anchorClientY-rect.top;
    worldX=(wrap.scrollLeft+offsetX)/zoom;
    worldY=(wrap.scrollTop+offsetY)/zoom;
  }
  const sizer=$("canvasSizer"),canvas=$("canvas");
  canvas.style.width=canvasBaseW+"px";
  canvas.style.height=canvasBaseH+"px";
  canvas.style.transform="scale("+zoom+")";
  sizer.style.width=Math.max(wrap.clientWidth+1,Math.round(canvasBaseW*zoom))+"px";
  sizer.style.height=Math.max(wrap.clientHeight+1,Math.round(canvasBaseH*zoom))+"px";
  $("zoom").textContent=Math.round(zoom*100)+"%";
  if(worldX!==null){
    wrap.scrollLeft=Math.max(0,Math.round(worldX*zoom-offsetX));
    wrap.scrollTop=Math.max(0,Math.round(worldY*zoom-offsetY));
  }
  wires();
}

function setZoom(next,anchorClientX=null,anchorClientY=null){
  const clamped=Math.max(0.3,Math.min(2.0,Math.round(next*20)/20));
  if(clamped===zoom)return;
  const wrap=$("canvasWrap");
  let worldX=null,worldY=null,offsetX=0,offsetY=0;
  if(anchorClientX!==null&&anchorClientY!==null){
    const rect=wrap.getBoundingClientRect();
    offsetX=anchorClientX-rect.left;
    offsetY=anchorClientY-rect.top;
    worldX=(wrap.scrollLeft+offsetX)/zoom;
    worldY=(wrap.scrollTop+offsetY)/zoom;
  }else{
    offsetX=wrap.clientWidth/2;
    offsetY=wrap.clientHeight/2;
    worldX=(wrap.scrollLeft+offsetX)/zoom;
    worldY=(wrap.scrollTop+offsetY)/zoom;
  }
  zoom=clamped;
  const sizer=$("canvasSizer"),canvas=$("canvas");
  canvas.style.transform="scale("+zoom+")";
  sizer.style.width=Math.max(wrap.clientWidth+1,Math.round(canvasBaseW*zoom))+"px";
  sizer.style.height=Math.max(wrap.clientHeight+1,Math.round(canvasBaseH*zoom))+"px";
  $("zoom").textContent=Math.round(zoom*100)+"%";
  wrap.scrollLeft=Math.max(0,Math.round(worldX*zoom-offsetX));
  wrap.scrollTop=Math.max(0,Math.round(worldY*zoom-offsetY));
  wires();
}

function fitZoom(){
  const vis=project.nodes.filter(visible);
  if(!vis.length){zoom=1;applyCanvasZoom();return}
  const minX=Math.min(...vis.map(n=>n.x||0));
  const minY=Math.min(...vis.map(n=>n.y||0));
  const maxX=Math.max(...vis.map(n=>(n.x||0)+210));
  const maxY=Math.max(...vis.map(n=>(n.y||0)+190));
  const wrap=$("canvasWrap");
  const w=Math.max(200,maxX-minX+80),h=Math.max(200,maxY-minY+80);
  const fit=Math.min(1.2,Math.max(0.35,Math.min((wrap.clientWidth-30)/w,(wrap.clientHeight-30)/h)));
  zoom=Math.round(fit*20)/20;
  applyCanvasZoom();
  wrap.scrollLeft=Math.max(0,Math.round((minX-30)*zoom));
  wrap.scrollTop=Math.max(0,Math.round((minY-30)*zoom));
  wires();
}

function preferencesDialog(){
  const dialog=el("dialog");
  dialog.append(el("h2","","Preferences"));
  dialog.append(el("small","","Color theme"));
  const grid=el("div","theme-grid");
  const cards=[];
  for(const t of THEMES){
    const card=button("",()=>{
      prefs.theme=t.id;savePrefs();applyPrefs();
      for(const [id,c] of cards)c.classList.toggle("active",id===t.id);
    },"theme-card"+(prefs.theme===t.id?" active":""));
    const sw=el("span","swatches");
    for(const hex of t.swatches){const dot=el("i");dot.style.background=hex;sw.append(dot)}
    card.append(sw,el("span","",t.name));
    cards.push([t.id,card]);
    grid.append(card);
  }
  dialog.append(grid);

  const wireSel=el("select");
  wireSel.append(new Option("Curved (Bézier)","curved"),new Option("Orthogonal (90°)","orthogonal"));
  wireSel.value=prefs.wireStyle||"curved";
  wireSel.onchange=()=>{prefs.wireStyle=wireSel.value;savePrefs();wires()};
  labeled(dialog,"Wire routing style",wireSel);

  const gridLabel=el("label","pref-check");
  const gridBox=el("input");gridBox.type="checkbox";gridBox.checked=Boolean(prefs.showGrid);
  gridBox.onchange=()=>{prefs.showGrid=gridBox.checked;savePrefs();applyPrefs()};
  gridLabel.append(gridBox,document.createTextNode("Show canvas dot grid"));
  dialog.append(gridLabel);

  const trustLabel=el("label","pref-check");
  const trustBox=el("input");trustBox.type="checkbox";trustBox.checked=Boolean(prefs.autoTrust);
  trustBox.onchange=()=>{
    prefs.autoTrust=trustBox.checked;savePrefs();
    delete $("trust").dataset.userToggled;
    $("trust").checked=prefs.autoTrust;
  };
  trustLabel.append(trustBox,document.createTextNode("Auto-enable Trust for C/Python/TCP models"));
  dialog.append(trustLabel);

  const actions=el("div","dialog-actions");
  actions.append(
    button("Reset defaults",()=>{
      prefs={...DEFAULT_PREFS};savePrefs();delete $("trust").dataset.userToggled;applyPrefs();
      dialog.close();preferencesDialog();
    }),
    button("Done",()=>dialog.close(),"primary")
  );
  dialog.append(actions);
  dialog.onclose=()=>dialog.remove();
  document.body.append(dialog);dialog.showModal();
}

async function load(){
  const r=await api("project");
  if(r.version&&$("appVersion"))$("appVersion").textContent="v"+r.version;
  project=r.project;projectPath=r.project_path||project.name;readOnly=Boolean(r.read_only);
  if(r.version)document.title="J-Emulator v"+r.version+" — "+projectPath;
  catalog=r.catalog;profiles=r.profiles;components=r.components||{};interfaces=r.interfaces||{};targets=r.targets||{};
  scope=null;$("back").hidden=true;dirty=false;selected=null;wire=null;trace=[];
  if(typeof traceNotice!=="undefined"&&traceNotice){traceNotice.textContent="";traceNotice.hidden=true}
  values=r.current?.values||{};show=new Set();time=r.current?.time_ps||0;resources=null;
  clearHistory();
  $("projectName").textContent=projectPath+(readOnly?" · read-only":"");
  $("dirty").textContent=readOnly?"Read-only example · rev "+project.revision:"Saved · revision "+project.revision;
  $("dirty").className="";
  await refreshExplorer();
  render();
  updateEditableControls();
  status(r.stale_reason||"Loaded "+projectPath,r.stale_reason?"warn":false);
}

async function switchProject(relPath){
  if(relPath===projectPath&&!scope)return;
  if(!confirmDiscard("Discard unsaved edits before switching projects?"))return;
  closeDrawer(true);
  await api("project_switch",{path:relPath});
  await load();
}

async function cloneCurrentProject(customName=""){
  if(!confirmDiscard("Discard unsaved edits before cloning?"))return;
  closeDrawer(true);
  const res=await api("project_clone",{source:projectPath,name:customName||undefined});
  await load();
  status("Cloned to "+res.project+" (editable)");
}

function newProjectDialog(){
  const dialog=el("dialog");
  dialog.append(el("h2","","New project in workspace/"));
  const nameInput=el("input");nameInput.placeholder="my_design";
  const profileSel=el("select");
  for(const k of Object.keys(profiles||{"small":1,"medium":1,"large":1,"unconstrained":1})){
    const o=el("option","",k);o.value=k;profileSel.append(o);
  }
  profileSel.value="small";
  const tplSel=el("select");
  tplSel.append(new Option("Counter demo","demo"),new Option("Blank project","blank"));
  labeled(dialog,"Project name",nameInput);
  labeled(dialog,"Device profile",profileSel);
  labeled(dialog,"Template",tplSel);
  const actions=el("div","dialog-actions");
  actions.append(
    button("Cancel",()=>dialog.close()),
    button("Create project",()=>task(async()=>{
      if(!confirmDiscard("Discard unsaved edits before creating a project?"))return;
      closeDrawer(true);
      await api("project_new",{name:nameInput.value.trim(),profile:profileSel.value,template:tplSel.value});
      dialog.close();
      await load();
      status("Created project "+projectPath);
    }),"primary")
  );
  dialog.append(actions);
  dialog.onclose=()=>dialog.remove();
  document.body.append(dialog);dialog.showModal();nameInput.focus();
}

const FILE_TEMPLATES={
  ".v":"module block(\n  input clk,\n  input [7:0] a,\n  output reg [7:0] out\n);\n  always @(posedge clk) out <= a;\nendmodule\n",
  ".c":"#include \"jem.h\"\n\nuint64_t jem_evaluate(uint64_t a, uint64_t b, uint64_t t, uint64_t old, uint64_t p) {\n  return a + b;\n}\n",
  ".h":"#ifndef CUSTOM_H\n#define CUSTOM_H\n#include <stdint.h>\n#endif\n",
  ".py":"def evaluate(a, b, time_ps, old, param):\n    return a\n",
  ".json":"{\n  \"schema\": 1\n}\n",
  ".csv":"time_ps,value\n0,0\n",
  ".md":"# Notes\n"
};

function newFileDialog(){
  if(!requireEditable())return;
  const dialog=el("dialog");
  dialog.append(el("h2","","New file in "+projectPath));
  const folderSel=el("select");
  for(const f of ["src/fpga","src/processor","src/environment","components","experiments","layouts","targets"]){
    folderSel.append(new Option(f,f));
  }
  const nameInput=el("input");nameInput.placeholder="logic.v";
  folderSel.onchange=()=>{
    if(!nameInput.value.trim()){
      nameInput.placeholder=folderSel.value==="src/fpga"?"logic.v":folderSel.value==="src/processor"?"task.c":folderSel.value==="src/environment"?"model.py":"definition.json";
    }
  };
  labeled(dialog,"Folder",folderSel);
  labeled(dialog,"Filename",nameInput);
  const actions=el("div","dialog-actions");
  actions.append(
    button("Cancel",()=>dialog.close()),
    button("Create & open",()=>task(async()=>{
      const fname=nameInput.value.trim();
      if(!fname)throw Error("Enter a filename");
      const rel=folderSel.value+"/"+fname;
      const dot=fname.lastIndexOf(".");
      const ext=dot>=0?fname.slice(dot).toLowerCase():"";
      const starter=FILE_TEMPLATES[ext]||"";
      const created=await api("file_create",{path:rel,text:starter});
      dialog.close();
      await refreshExplorer();
      await openFile(created.path);
      status("Created "+created.path);
    }),"primary")
  );
  dialog.append(actions);
  dialog.onclose=()=>dialog.remove();
  document.body.append(dialog);dialog.showModal();nameInput.focus();
}

function updateDrawerMeta(){
  if(!drawerFile)return;
  const txt=$("drawerCode").value;
  const lines=txt.split("\n").length;
  $("drawerMeta").textContent=lines+" lines · "+txt.length+" chars"+(drawerDirty()?" · modified":"");
  const badge=$("drawerBadge");
  if(drawerFile.readOnly){badge.hidden=false;badge.textContent="RO";badge.className="badge"}
  else if(drawerDirty()){badge.hidden=false;badge.textContent="MOD";badge.className="badge dirty"}
  else{badge.hidden=true}
  renderExplorer();
}

async function openFile(relPath){
  if(drawerFile&&drawerFile.path!==relPath&&drawerDirty()&&!confirm("Discard unsaved edits to "+drawerFile.path+"?"))return;
  const r=await api("file_read",{path:relPath});
  drawerFile={path:r.path,hash:r.hash,revision:r.revision,savedText:r.text,readOnly:Boolean(r.read_only)};
  $("fileDrawer").hidden=false;
  $("drawerPath").textContent=r.path;
  $("drawerCode").value=r.text;
  $("drawerCode").readOnly=drawerFile.readOnly;
  $("drawerSave").hidden=drawerFile.readOnly;
  $("drawerOpenSub").hidden=!(r.path.startsWith("components/")&&r.path.endsWith(".json"));
  updateDrawerMeta();
  setTimeout(()=>{applyCanvasZoom()},0);
}

async function saveDrawerFile(){
  if(!drawerFile)return;
  if(drawerFile.readOnly){requireEditable();return}
  if(dirty&&drawerFile.path==="project.json"&&!confirm("Overwrite unsaved schematic changes with project.json edits?"))return;
  const text=$("drawerCode").value;
  const r=await api("file_write",{path:drawerFile.path,text,hash:drawerFile.hash,revision:drawerFile.revision});
  drawerFile.hash=r.hash;drawerFile.revision=r.revision;drawerFile.savedText=text;
  if(drawerFile.path==="project.json"||drawerFile.path.startsWith("components/")){
    await load();
    const latest=await api("file_read",{path:drawerFile.path});
    drawerFile.hash=latest.hash;drawerFile.revision=latest.revision;drawerFile.savedText=latest.text;
    $("drawerCode").value=latest.text;
  }else{
    project.revision=r.revision;
    const state=await api("project");
    components=state.components||{};interfaces=state.interfaces||{};
    if(state.current){values=state.current.values||{};time=state.current.time_ps||0}else{values={};trace=[];time=0}
    if(!dirty)$("dirty").textContent="Saved · revision "+project.revision;
    render();
  }
  updateDrawerMeta();
  status(r.stale_reason?("Saved "+drawerFile.path+" · "+r.stale_reason):("Saved "+drawerFile.path),r.stale_reason?"warn":false);
}

function closeDrawer(force=false){
  if(!drawerFile)return;
  if(!force&&drawerDirty()&&!confirm("Discard unsaved edits to "+drawerFile.path+"?"))return;
  drawerFile=null;
  $("fileDrawer").hidden=true;
  renderExplorer();
  setTimeout(()=>{applyCanvasZoom()},0);
}

async function save(){
  if(!dirty)return;
  if(readOnly){requireEditable();return}
  if(scope){
    const r=await api("component_save",{source:scope.source,hash:scope.hash,revision:scope.revision,definition:{schema:1,nodes:project.nodes,connections:project.connections,ports:project.ports}});
    scope.hash=r.hash;scope.revision=r.revision;
    components[scope.source]={ports:Object.keys(project.ports.inputs),outputs:Object.keys(project.ports.outputs)};
    dirty=false;$("dirty").textContent="Component saved";$("dirty").className="";
    if(drawerFile)drawerFile.revision=r.revision;
    render();return;
  }
  project=await api("save",{project});
  const state=await api("project");
  if(state.current){values=state.current.values||{};time=state.current.time_ps||0}else{values={};trace=[];time=0}
  if(drawerFile&&drawerFile.path!=="project.json")drawerFile.revision=project.revision;
  dirty=false;
  $("dirty").textContent="Saved · revision "+project.revision;$("dirty").className="";
  render();
  if(state.stale_reason)status(state.stale_reason,"warn");
}

function node(id){return project.nodes.find(n=>n.id===id)}
function workspace(n){return catalog[n.kind]?.workspace}
function visible(n){return view==="System"||names[workspace(n)]===view}
function interfaceOf(n){return interfaces[n.id]||(n.kind==="subsystem"?(components[n.params.source]||{ports:[],outputs:[]}):catalog[n.kind])}
async function refreshInterfaces(){interfaces=await api("describe",{nodes:project.nodes});render()}
function pinEndpoint(key){const t=$("bitRange").value.trim();if(!t)return key;if(!/^\d+(?:(?:\.\.|:)\d+)?$/.test(t)){status("Use a range such as 7..4 or a bit such as 0",true);return null}$("bitRange").value="";return key+"["+t+"]"}
function pinText(name,w,f){return f?name+" "+(f.signed?"s":"u")+f.width+"."+f.fraction:w>1?name+" ["+(w-1)+"..0]":name}
function defaults(kind){const p={};if(kind==="clock")p.period="10ns";else if(!["real_constant","real_add","gain","integrator","python_real","c_real","python_state","c_state","linear_state","python_ode","c_ode","real_multiply","real_subtract","state_space","verilog","verilog_seq","subsystem","power_reset"].includes(kind))p.width=kind==="mmio_register"?32:8;if(kind.endsWith("constant"))p.value=0;if(["counter","reset_counter"].includes(kind))p.increment=1;if(["gain","adc","dac"].includes(kind))p.scale=1;if(["c","python","processor","verilog","python_real","c_real","python_state","c_state","processor_mmio","verilog_seq","subsystem","python_ode","c_ode"].includes(kind))p.source="";if(kind==="processor_mmio")p.bus="";if(["ram","fifo"].includes(kind))p.depth=16;if(kind==="subsystem")p.source=Object.keys(components)[0]||"";if(["equal","less_than","signed_less_than","pwm"].includes(kind)){p.input_width=8;p.width=1}if(kind==="slice"){p.width=4;p.input_width=8;p.lsb=0}if(["sign_extend","zero_extend"].includes(kind))p.input_width=4;if(kind==="concat"){p.a_width=4;p.b_width=4}if(kind==="rom")p.words=[0,1,2,3];if(kind==="fir"){p.input_width=8;p.coefficients=[1,2,1];p.frac_bits=2}if(kind==="power_reset")p.release="100ns";if(kind==="linear_state"){p.coefficient=-1;p.gain=1}if(kind==="state_space"){p.A=[[0,1],[-1,0]];p.B=[0,0];p.x0=[1,0]}const rf={generator:{wave:"sine",frequency:"100MHz",amplitude:1,offset:0,phase:0},waveform:{points:[[0,0],["100ns",1]],interpolation:"hold"},modulator:{frequency:"100MHz",wave:"sine",amplitude:1},noise:{amplitude:1,seed:1},real_delay:{cycles:1},real_fir:{coefficients:[0.5,0.5]},real_iir:{a:[1,-0.5],b:[0.5]},sampled_adc:{width:12,minimum:-1,maximum:1,latency_cycles:2},sampled_dac:{width:12,minimum:-1,maximum:1,latency_cycles:1},real_clip:{minimum:-1,maximum:1},real_expression:{expression:"a+b"},tcp_component:{host:"127.0.0.1",port:8766,inputs:{a:"real"},outputs:{out:"real"}},tcp_processor:{host:"127.0.0.1",port:8766,bus:"",width:32}};Object.assign(p,rf[kind]||{});if(kind.startsWith("fixed_")){Object.assign(p,{width:16,fraction:12,signed:true});if(kind==="fixed_fir")Object.assign(p,{coefficients:[0.5,0.5],latency_cycles:1});if(kind==="fixed_pi")p.latency_cycles=1;if(kind==="fixed_iir")Object.assign(p,{coefficients:[0.5,0,-0.5],latency_cycles:1})}if(["stream_fir","stream_fft"].includes(kind))Object.assign(p,{width:16,fraction:12,signed:true});if(kind==="stream_fir")Object.assign(p,{coefficients:[.5,.5],multipliers:1});if(kind==="stream_fft")Object.assign(p,{size:16,butterflies_per_cycle:1});if(["dual_clock_fifo","dual_port_ram","stream_fifo"].includes(kind))p.depth=16;return p}

function add(kind){
  if(!requireEditable())return;
  if(scope&&catalog[kind].workspace!=="fpga"){status("This component editor accepts FPGA blocks",true);return}
  const used=new Set(project.nodes.map(n=>n.id));let i=0;while(used.has(kind+i))i++;const id=kind+i;
  const s=project.nodes.length;const w=catalog[kind].workspace;let device=null;
  if(w==="fpga"){device=Object.keys(project.devices)[0];if(!device){status("Add a device first",true);return}}
  pushUndo();
  project.nodes.push({id,kind,device,params:defaults(kind),x:40+(s%5)*220,y:45+Math.floor(s/5)*180});
  selected=id;if(!visible(node(id)))view="System";
  changed();render();task(refreshInterfaces);status("Added "+id);
}

function removeSelectedNode(askConfirm=false){
  if(!requireEditable())return;
  const n=node(selected);if(!n)return;
  if(askConfirm&&!confirm("Remove "+n.id+" and its connections?"))return;
  pushUndo();
  project.nodes=project.nodes.filter(x=>x!==n);
  project.connections=project.connections.filter(c=>!c.from.startsWith(n.id+".")&&!c.to.startsWith(n.id+"."));
  selected=null;changed();render();status("Removed "+n.id+" (Ctrl+Z to undo)");
}

function palette(){
  const root=$("palette");root.replaceChildren();
  const filter=$("search").value.trim().toLowerCase();
  const allKinds=Object.keys(catalog).filter(k=>!filter||k.toLowerCase().includes(filter)||k.replaceAll("_"," ").toLowerCase().includes(filter));
  const placed=new Set();
  const buckets=[];
  for(const cat of BLOCK_CATEGORIES){
    const items=allKinds.filter(k=>!placed.has(k)&&cat.match(k,catalog[k].workspace)).sort((a,b)=>a.localeCompare(b));
    if(items.length){items.forEach(k=>placed.add(k));buckets.push({label:cat.label,items})}
  }
  const rest=allKinds.filter(k=>!placed.has(k)).sort((a,b)=>a.localeCompare(b));
  if(rest.length)buckets.push({label:"Other Blocks",items:rest});

  for(const b of buckets){
    const det=el("details","block-cat");
    det.open=true;
    const sum=el("summary");
    sum.append(el("span","",b.label),el("small","",String(b.items.length)));
    det.append(sum);
    const list=el("div","block-cat-list");
    for(const k of b.items){
      const ws=catalog[k].workspace;
      const btn=button("",()=>add(k),"blockbtn");
      btn.disabled=readOnly;
      btn.append(el("span","dot "+ws),el("span","",k.replaceAll("_"," ")));
      list.append(btn);
    }
    det.append(list);
    root.append(det);
  }
  if(!buckets.length)root.append(el("small","","No matching blocks"));
}

function tabs(){const t=$("tabs");t.replaceChildren();for(const v of Object.values(names))t.append(button(v,()=>{view=v;wire=null;render()},v===view?"active":""));$("viewTitle").textContent=view}

function connect(src,dst){
  if(!wire||!requireEditable())return;
  const match=project.connections.find(c=>c.to===dst);
  if(match){status("Input already wired. Disconnect it in the inspector.",true);return}
  task(async()=>{
    if(!scope){const r=await api("connection",{source:src,destination:dst,project});if(!r.compatible){status(r.diagnostic.message,true);return}}
    pushUndo();
    project.connections.push({from:src,to:dst});wire=null;changed();render();status("Connected "+src+" → "+dst);
  });
}

function graph(){
  const root=$("nodes");root.replaceChildren();
  for(const n of project.nodes.filter(visible)){
    const card=el("article","node"+(selected===n.id?" selected":""));
    card.dataset.node=n.id;card.style.left=(n.x||0)+"px";card.style.top=(n.y||0)+"px";
    const head=el("div","nodehead");head.append(el("span","dot "+workspace(n)),el("b","",n.id),el("small","",n.kind));card.append(head);
    head.onpointerdown=e=>{
      if(e.button!==0)return;
      e.preventDefault();selected=n.id;
      for(const c of root.children)c.classList.toggle("selected",c===card);
      inspect();
      if(readOnly)return;
      head.setPointerCapture(e.pointerId);
      const x=e.clientX,y=e.clientY,ox=n.x||0,oy=n.y||0,beforeDrag=snapshotGraph();
      head.onpointermove=m=>{
        n.x=Math.max(0,Math.round(ox+(m.clientX-x)/zoom));
        n.y=Math.max(0,Math.round(oy+(m.clientY-y)/zoom));
        card.style.left=n.x+"px";card.style.top=n.y+"px";
        canvasBaseW=Math.max(canvasBaseW,n.x+360);
        canvasBaseH=Math.max(canvasBaseH,n.y+300);
        applyCanvasZoom();
      };
      head.onpointerup=()=>{head.onpointermove=null;head.onpointerup=null;if(n.x!==ox||n.y!==oy){pushUndo(beforeDrag);changed()}};
    };
    const body=el("div","nodebody");const iface=interfaceOf(n),ports=iface?.ports||[],outputs=iface?.outputs||[];
    for(let j=0;j<Math.max(ports.length,outputs.length,1);j++){
      const row=el("div","portrow");
      if(ports[j]){
        const name=ports[j],p=button("",()=>{if(wire){const target=pinEndpoint(n.id+"."+name);if(target)connect(wire,target);}else{selected=n.id;inspect();status("Choose an output first")}},"port");
        p.dataset.port=n.id+"."+name;if(iface.optional_ports?.includes(name))p.title="Optional input";
        p.append(el("span","pin"),el("span","",pinText(name,iface.input_types?.[name]==="real"?1:iface.inputs?.[name],iface.fixed_inputs?.[name])));
        row.append(p);
      }else row.append(el("span"));
      if(outputs[j]){
        const name=outputs[j],key=n.id+"."+name;
        const out=button("",()=>{if(!requireEditable())return;const endpoint=pinEndpoint(key);if(!endpoint)return;wire=wire===endpoint?null:endpoint;graph();status(wire?"Select an input port to connect":"Connection canceled")},"port out"+(wire===key?" active":""));
        out.dataset.port=key;
        out.append(el("span","",pinText(name,iface.output_types?.[name]==="real"||(!iface.output_types&&iface.real)?1:iface.widths?.[name],iface.fixed_outputs?.[name])),el("span","pin"));
        row.append(out);
      }
      body.append(row);
    }
    card.append(body);
    card.append(el("div","value",values[n.id]!==undefined?String(values[n.id]):n.kind==="clock"?String(n.params.period||"10ns"):(n.params.width||"")+" "+(["gain","real_constant","integrator","real_add","dac","python_real","c_real","python_state","c_state"].includes(n.kind)?"real":"bit")));
    root.append(card);
  }
  canvasBaseW=Math.max(1400,...project.nodes.map(n=>(n.x||0)+360));
  canvasBaseH=Math.max(900,...project.nodes.map(n=>(n.y||0)+300));
  applyCanvasZoom();
}

function wires(){
  const svg=$("wires");svg.replaceChildren();
  const r=$("canvas").getBoundingClientRect();
  const ports=new Map([...document.querySelectorAll("[data-port]")].map(p=>[p.dataset.port,p.querySelector(".pin").getBoundingClientRect()]));
  for(const n of project.nodes.filter(n=>["verilog","verilog_seq"].includes(n.kind))){
    const o=interfaceOf(n)?.primary_output||interfaceOf(n)?.outputs?.[0];
    if(o&&ports.has(n.id+"."+o))ports.set(n.id+".out",ports.get(n.id+"."+o));
  }
  const clkColor=cssVar("--wire-clk","#a99be9"),dataColor=cssVar("--wire-data","#6bb8bd");
  for(const c of project.connections){
    const a=ports.get(c.from.replace(/\[.*\]$/,"")),b=ports.get(c.to.replace(/\[.*\]$/,""));
    if(!a||!b)continue;
    const x=(a.x+a.width/2-r.x)/zoom,y=(a.y+a.height/2-r.y)/zoom,x2=(b.x+b.width/2-r.x)/zoom,y2=(b.y+b.height/2-r.y)/zoom;
    const path=document.createElementNS("http://www.w3.org/2000/svg","path");
    if(prefs.wireStyle==="orthogonal"){
      const mx=(x+x2)/2;
      path.setAttribute("d",`M ${x} ${y} L ${mx} ${y} L ${mx} ${y2} L ${x2} ${y2}`);
    }else{
      const d=Math.max(40,Math.abs(x2-x)*.5);
      path.setAttribute("d",`M ${x} ${y} C ${x+d} ${y},${x2-d} ${y2},${x2} ${y2}`);
    }
    path.setAttribute("stroke",c.to.endsWith(".clk")?clkColor:dataColor);
    path.setAttribute("stroke-width","2");path.setAttribute("fill","none");svg.append(path);
  }
}

function labeled(root,name,input){const l=el("label","",name);l.append(input);root.append(l);return input}

function inspect(){
  const root=$("inspect");root.replaceChildren();
  const n=node(selected);
  if(!n){root.append(el("p","","Select a block to edit parameters or inspect its connections."));return}
  root.append(el("strong","",n.id),el("p","",n.kind+" · "+names[workspace(n)]));
  const params=el("textarea");params.value=JSON.stringify(n.params,null,2);params.readOnly=readOnly;
  labeled(root,"Parameters (JSON)",params);
  if(workspace(n)==="fpga"){
    const dev=el("select");dev.disabled=readOnly;
    for(const id of Object.keys(project.devices)){const op=el("option","",id);op.value=id;dev.append(op)}
    dev.value=n.device;labeled(root,"Target device",dev);
    dev.onchange=()=>{pushUndo();n.device=dev.value;changed();render()};
  }
  if(n.kind==="subsystem"){
    const sel=el("select");sel.disabled=readOnly;
    for(const name of Object.keys(components)){const op=el("option","",name);op.value=name;sel.append(op)}
    sel.value=n.params.source;labeled(root,"Component definition",sel);
    sel.onchange=()=>{pushUndo();n.params.source=sel.value;changed();render();task(refreshInterfaces)};
  }
  root.append(button("IP parameter reference",()=>task(async()=>{const r=await api("block",{kind:n.kind,params:n.params});const panel=el("details","devcard");panel.open=true;panel.append(el("summary","","Schema & interface"),el("pre","",JSON.stringify({parameters:r.parameter_schema,interface:r.interface,notes:r.notes,interface_error:r.interface_error},null,2)));root.append(panel)})));
  const applyBtn=button("Apply parameters",()=>{
    if(!requireEditable())return;
    try{const p=JSON.parse(params.value);if(!p||Array.isArray(p)||typeof p!=="object")throw Error("Parameters must be a JSON object");pushUndo();n.params=p;changed();render();task(refreshInterfaces);status("Parameters updated")}catch(e){status(e.message,true)}
  });
  applyBtn.disabled=readOnly;root.append(applyBtn);
  if(n.kind==="subsystem"&&!scope&&n.params.source)root.append(button("Open subsystem diagram",()=>task(()=>openComponent(n))));
  if(n.params.source&&!scope)root.append(button(readOnly?"View source in drawer":"Open source in drawer",()=>task(()=>openFile(n.params.source))));
  if(values[n.id]!==undefined){const f=interfaceOf(n)?.fixed_format;const v=values[n.id];const decoded=f?(f.signed&&v>=2**(f.width-1)?v-2**f.width:v)/2**f.fraction:null;root.append(el("p","","Output: "+v+(f?" (decoded "+decoded+")":"")))}
  for(const c of project.connections.filter(c=>c.from.startsWith(n.id+".")||c.to.startsWith(n.id+"."))){
    const row=el("div","wireItem");
    const rm=button("×",()=>{if(!requireEditable())return;pushUndo();project.connections=project.connections.filter(x=>x!==c);changed();render()});
    rm.disabled=readOnly;
    row.append(el("span","",c.from+" → "+c.to),rm);root.append(row);
  }
  const delBtn=button("Remove component",()=>removeSelectedNode(false),"danger");
  delBtn.disabled=readOnly;root.append(delBtn);
}

function devices(){
  const root=$("devices");root.replaceChildren();
  if(scope){root.append(el("p","","Device inherited from instance."));return}
  for(const [id,d] of Object.entries(project.devices)){
    const card=el("div","devcard");card.append(el("strong","",id));
    const sel=el("select");sel.disabled=readOnly;
    for(const k of [...Object.keys(profiles),...Object.keys(targets),"custom"]){const o=el("option","",k);o.value=k;sel.append(o)}
    sel.value=d.target in targets?d.target:d.profile in profiles?d.profile:"custom";
    card.append(sel);
    sel.onchange=()=>{
      if(!requireEditable())return;
      pushUndo();
      if(sel.value==="custom"){d.profile="custom";delete d.target;}
      else if(sel.value in targets){project.devices[id]=structuredClone(targets[sel.value])}
      else{project.devices[id]={profile:sel.value,resources:structuredClone(profiles[sel.value])}}
      changed();devices();
    };
    const ta=el("textarea");ta.value=JSON.stringify(d.resources,null,2);ta.readOnly=readOnly;
    labeled(card,"Resource limits",ta);
    const applyLim=button("Apply limits",()=>{
      if(!requireEditable())return;
      try{const r=JSON.parse(ta.value);for(const k of ["logic","registers","dsp","ram_bits","ram_blocks","io_pins","clock_domains"])if(r[k]!=null&&(!Number.isInteger(r[k])||r[k]<0))throw Error("Invalid "+k+" limit");pushUndo();d.resources=r;d.profile="custom";delete d.target;changed();devices()}catch(e){status(e.message,true)}
    });
    applyLim.disabled=readOnly;card.append(applyLim);
    if(resources?.resources[id]){const usage=resources.resources[id];for(const k of Object.keys(usage))card.append(el("small","",k+": "+usage[k]+" / "+(d.resources[k]??"∞")))}
    root.append(card);
  }
}

function allSignalKeys(){
  const set=new Set();
  for(const n of project.nodes)for(const port of interfaceOf(n)?.outputs||[]){
    set.add(port==="out"&&n.kind!=="subsystem"?n.id:n.id+"."+port);
  }
  return [...set].sort((a,b)=>a.localeCompare(b,undefined,{numeric:true,sensitivity:"base"}));
}

function signals(){
  const r=$("signals");r.replaceChildren();
  const filter=($("signalFilter")?.value||"").trim().toLowerCase();
  const keys=allSignalKeys().filter(k=>!filter||k.toLowerCase().includes(filter));
  for(const key of keys){
    const l=el("label");l.title=key;
    const box=el("input");box.type="checkbox";box.checked=show.has(key);
    box.onchange=()=>{if(box.checked)show.add(key);else show.delete(key);draw()};
    l.append(box,document.createTextNode(key));
    r.append(l);
  }
  if(!keys.length)r.append(el("small","","No matching signals"));
  const prev=$("clock").value;$("clock").replaceChildren();
  for(const n of project.nodes.filter(n=>n.kind==="clock")){const op=el("option","",n.id);op.value=n.id;$("clock").append(op)}
  if([...$("clock").options].some(o=>o.value===prev))$("clock").value=prev;
  $("simtime").textContent="Virtual time · "+time+" ps";
  instrumentSignals();draw();
}

function draw(){
  const c=$("plot"),r=c.getBoundingClientRect(),dpr=window.devicePixelRatio||1;
  c.width=Math.max(1,Math.floor(r.width*dpr));c.height=Math.max(1,Math.floor(r.height*dpr));
  const ctx=c.getContext("2d");ctx.scale(dpr,dpr);
  const w=r.width,h=r.height;
  ctx.fillStyle=cssVar("--plot-bg","#10161e");ctx.fillRect(0,0,w,h);
  ctx.font="11px monospace";ctx.fillStyle=cssVar("--muted","#98a4b4");
  const keys=[...show].sort((a,b)=>a.localeCompare(b,undefined,{numeric:true,sensitivity:"base"})).filter(k=>trace.some(t=>t[k]!==undefined));
  if(trace.length<2||!keys.length){ctx.fillText("Run or step a project, then check signals on the left to plot.",12,20);return}
  const start=trace[0].time_ps,end=trace.at(-1).time_ps;
  const left=96,right=w-12,top=8,bottom=h-20;
  const height=(bottom-top)/keys.length;
  const isLight=prefs.theme==="paper";
  const colors=isLight?["#0f8a64","#1d6fd6","#c2610c","#7c3aed","#c81e52"]:["#76e1bd","#84c6ff","#efb46e","#bd9cfa","#f595a8"];
  const gridCol=cssVar("--plot-grid","#293644");
  for(let i=0;i<keys.length;i++){
    const k=keys[i],points=trace.filter(t=>t[k]!==undefined),min=Math.min(...points.map(t=>t[k])),max=Math.max(...points.map(t=>t[k]));
    const y0=top+i*height;
    ctx.strokeStyle=gridCol;ctx.beginPath();ctx.moveTo(left,y0+height);ctx.lineTo(right,y0+height);ctx.stroke();
    ctx.fillStyle=colors[i%colors.length];ctx.fillText(k.slice(0,13),6,y0+12);
    ctx.strokeStyle=ctx.fillStyle;ctx.beginPath();
    for(let j=0;j<points.length;j++){
      const t=points[j],x=left+(right-left)*(t.time_ps-start)/Math.max(1,end-start),y=y0+height-3-(height-6)*(max===min?.5:(t[k]-min)/(max-min));
      if(j===0)ctx.moveTo(x,y);else ctx.lineTo(x,y);
    }
    ctx.stroke();
  }
  ctx.fillStyle=cssVar("--muted","#98a4b4");ctx.fillText(start+" ps",left,h-4);ctx.textAlign="right";ctx.fillText(end+" ps",right,h-4);ctx.textAlign="left";
}

function busPanel(){
  const root=$("busPanel");root.replaceChildren();
  if(scope){componentPorts(root);return}
  root.append(el("h2","","Memory maps"));
  const ta=el("textarea");ta.value=JSON.stringify(project.buses||{},null,2);ta.readOnly=readOnly;
  labeled(root,"Buses & register maps (JSON)",ta);
  const applyBus=button("Apply memory maps",()=>{
    if(!requireEditable())return;
    try{const b=JSON.parse(ta.value);if(!b||Array.isArray(b)||typeof b!=="object")throw Error("Expected bus object");pushUndo();project.buses=b;changed();busPanel()}catch(e){status(e.message,true)}
  });
  applyBus.disabled=readOnly;root.append(applyBus);
  root.append(button("Inspect registers",()=>task(async()=>{if(!readOnly)await save();const r=await api("registers",{trust:$("trust").checked});values=r.final.values;time=r.final.time_ps;graph();signals();const display=el("div","devcard");for(const item of r.registers)display.append(el("small","",item.bus+" / 0x"+item.address.toString(16)+" "+item.node+" = "+item.value+" ("+item.access+")"));if(!r.registers.length)display.append(el("small","","No mapped registers"));root.append(display);status("Register inspection complete")})));
}

function componentPorts(root){
  root.append(el("h2","","Exposed ports"));
  for(const direction of ["inputs","outputs"]){
    root.append(el("h3","",direction));
    for(const [name,endpoint] of Object.entries(project.ports[direction])){
      const line=el("div","wireItem");
      const rm=button("×",()=>{if(!requireEditable())return;pushUndo();delete project.ports[direction][name];changed();render()});
      rm.disabled=readOnly;
      line.append(el("span","",name+" → "+endpoint),rm);root.append(line);
    }
    const name=el("input");name.placeholder="Port name";name.disabled=readOnly;
    const endpoint=el("select");endpoint.disabled=readOnly;
    for(const n of project.nodes)for(const port of (direction==="inputs"?interfaceOf(n)?.ports:interfaceOf(n)?.outputs)||[]){const o=el("option","",n.id+"."+port);o.value=n.id+"."+port;endpoint.append(o)}
    const expBtn=button("Expose "+direction.slice(0,-1),()=>{
      if(!requireEditable())return;
      if(!/^[A-Za-z_][A-Za-z_0-9-]*$/.test(name.value)||!endpoint.value){status("Enter a valid name and endpoint",true);return}
      pushUndo();
      const map=project.ports[direction];
      if(direction==="inputs"&&map[name.value])map[name.value]=[...new Set([].concat(map[name.value],endpoint.value))];
      else map[name.value]=endpoint.value;
      changed();render();
    });
    expBtn.disabled=readOnly;
    root.append(name,endpoint,expBtn);
  }
}

async function openComponent(n){
  const source=typeof n==="string"?n:n.params.source;
  if(!readOnly)await save();
  const r=await api("component_read",{source});
  scope={source,hash:r.hash,revision:r.revision};
  project={name:source,devices:{"$device":{profile:"inherited",resources:{}},...project.devices},nodes:r.definition.nodes,connections:r.definition.connections,ports:r.definition.ports};
  for(const child of project.nodes)if(catalog[child.kind]?.workspace==="fpga"&&!child.device)child.device="$device";
  selected=null;wire=null;values={};trace=[];dirty=false;view="System";clearHistory();
  $("projectName").textContent=scope.source+(readOnly?" · read-only":"");$("back").hidden=false;
  await refreshInterfaces();updateEditableControls();status("Viewing reusable subsystem "+source);
}

function groupDialog(){
  if(!requireEditable())return;
  if(scope){status("Finish editing the subsystem first",true);return}
  const dialog=el("dialog");dialog.append(el("h2","","Group FPGA blocks"));
  const name=el("input");name.placeholder="Subsystem ID";dialog.append(name);
  const list=el("div","group-list"),choices=[];
  for(const n of project.nodes.filter(n=>workspace(n)==="fpga")){const label=el("label"),box=el("input");box.type="checkbox";box.checked=n.id===selected;choices.push([n.id,box]);label.append(box,document.createTextNode(n.id+" · "+n.device));list.append(label)}
  const actions=el("div","dialog-actions");
  actions.append(button("Cancel",()=>dialog.close()),button("Create subsystem",()=>task(async()=>{await save();await api("group",{id:name.value,members:choices.filter(([id,b])=>b.checked).map(([id])=>id),revision:project.revision});dialog.close();await load();status("Subsystem created")}),"primary"));
  dialog.append(list,actions);
  dialog.onclose=()=>dialog.remove();document.body.append(dialog);dialog.showModal();
}

function render(){palette();tabs();graph();inspect();devices();busPanel();signals();$("newDevice").hidden=!!scope;updateEditableControls()}

$("prefsBtn").onclick=preferencesDialog;
$("sideExplorerBtn").onclick=()=>setSideTab("explorer");
$("sideBlocksBtn").onclick=()=>setSideTab("blocks");
$("newProjectBtn").onclick=newProjectDialog;
$("cloneProjectBtn").onclick=()=>task(()=>cloneCurrentProject());
$("cloneBannerBtn").onclick=()=>task(()=>cloneCurrentProject());
$("newFileBtn").onclick=newFileDialog;
$("drawerClose").onclick=()=>closeDrawer(false);
$("drawerSave").onclick=()=>task(saveDrawerFile);
$("drawerReload").onclick=()=>task(async()=>{if(drawerFile&&(!drawerDirty()||confirm("Discard unsaved file changes?")))await openFile(drawerFile.path)});
$("drawerOpenSub").onclick=()=>task(async()=>{if(drawerFile)await openComponent(drawerFile.path)});
$("drawerCode").addEventListener("input",updateDrawerMeta);
$("drawerCode").addEventListener("keydown",e=>{
  if(e.key==="Tab"&&!$("drawerCode").readOnly){
    e.preventDefault();
    const ta=$("drawerCode"),s=ta.selectionStart,end=ta.selectionEnd;
    ta.value=ta.value.slice(0,s)+"  "+ta.value.slice(end);
    ta.selectionStart=ta.selectionEnd=s+2;
    updateDrawerMeta();
  }
});

$("signalFilter").oninput=signals;
$("sigAll").onclick=()=>{
  const filter=($("signalFilter").value||"").trim().toLowerCase();
  for(const k of allSignalKeys())if(!filter||k.toLowerCase().includes(filter))show.add(k);
  signals();
};
$("sigNone").onclick=()=>{show.clear();signals()};

$("undo").onclick=undo;
$("redo").onclick=redo;
$("autoLayout").onclick=()=>task(async()=>{if(!requireEditable())return;if(scope){status("Return to project to lay out workspaces",true);return}pushUndo();project=await api("layout_draft",{project});changed();render();status("Schematic layout updated")});
$("group").onclick=groupDialog;
$("back").onclick=()=>task(async()=>{if(!readOnly)await save();await load()});
$("search").oninput=palette;
$("save").onclick=()=>task(async()=>{if(!requireEditable())return;await save();status("Project saved")});
$("reload").onclick=()=>task(async()=>{if(confirmDiscard("Discard unsaved edits?"))await load()});
$("check").onclick=()=>task(async()=>{if(scope){status("Save and return to project to validate",true);return}resources=await api("check",{project});devices();status(resources.warnings.length?resources.warnings.join("; "):"Validation passed")});
$("run").onclick=()=>task(async()=>{if(scope){status("Return to project to run",true);return}if(!readOnly)await save();const result=await api("run",{duration:$("duration").value,sample_period:$("samplePeriod").value||null,trust:$("trust").checked});values=result.final.values;time=result.final.time_ps;trace=result.trace;if(!show.size)for(const id of allSignalKeys().slice(0,4))show.add(id);render();status((result.invalidated_previous_session?result.invalidated_previous_session+" · ":"")+"Run completed · "+trace.length+" samples · "+result.execution.engine+" engine",result.invalidated_previous_session?"warn":false)});
$("step").onclick=()=>task(async()=>{if(scope){status("Return to project to step",true);return}if(!readOnly)await save();const result=await api("step",{clock:$("clock").value,edges:1,trust:$("trust").checked});values=result.final.values;time=result.final.time_ps;trace.push({time_ps:time,...values});render();status(result.invalidated_previous_session||"Clock advanced",result.invalidated_previous_session?"warn":false)});
$("reset").onclick=()=>task(async()=>{await api("reset",{});trace=[];values={};time=0;render();status("Simulation reset")});
$("newDevice").onclick=()=>{if(!requireEditable())return;pushUndo();let n=0;while(project.devices["fpga"+n])n++;project.devices["fpga"+n]={profile:"medium",resources:structuredClone(profiles.medium)};changed();devices()};

$("plus").onclick=()=>setZoom(zoom+0.1);
$("minus").onclick=()=>setZoom(zoom-0.1);
$("zoom").onclick=()=>setZoom(1.0);
$("zoomFit").onclick=fitZoom;
$("canvasWrap").addEventListener("wheel",e=>{
  if(e.ctrlKey||e.metaKey){
    e.preventDefault();
    setZoom(zoom+(e.deltaY<0?0.1:-0.1),e.clientX,e.clientY);
  }
},{passive:false});

window.addEventListener("resize",()=>{draw();applyCanvasZoom()});
window.addEventListener("beforeunload",e=>{if(dirty||drawerDirty()){e.preventDefault();e.returnValue=""}});

window.addEventListener("keydown",e=>{
  const mod=e.ctrlKey||e.metaKey;
  const tag=document.activeElement?.tagName;
  const inText=tag==="INPUT"||tag==="TEXTAREA"||tag==="SELECT"||document.activeElement?.isContentEditable;
  if(mod&&e.key.toLowerCase()==="s"){
    e.preventDefault();
    if(drawerFile&&document.activeElement===$("drawerCode")&&!drawerFile.readOnly){task(saveDrawerFile)}
    else if(drawerDirty()&&!dirty){task(saveDrawerFile)}
    else if(!readOnly){task(async()=>{await save();status("Project saved")})}
    else{requireEditable()}
    return;
  }
  if(e.key==="Escape"){
    if(wire){wire=null;graph();status("Connection canceled");return}
    if(drawerFile&&!drawerDirty()){closeDrawer(true);return}
  }
  if(inText)return;
  if(mod&&e.key.toLowerCase()==="z"){
    e.preventDefault();
    if(e.shiftKey)redo();else undo();
    return;
  }
  if(mod&&e.key.toLowerCase()==="y"){
    e.preventDefault();redo();return;
  }
  if((e.key==="Delete"||e.key==="Backspace")&&selected&&!readOnly){
    e.preventDefault();removeSelectedNode(false);
  }
});

task(load);


let mathResult=null, mathZoom=null, mathCursor=null, mathExtent=null;
function instrumentSignals(){
  const select=$("plotSignal"),old=select.value;
  select.replaceChildren();
  const keys=new Set([...Object.keys(values),...allSignalKeys()]);
  const sorted=[...keys].sort((a,b)=>a.localeCompare(b,undefined,{numeric:true,sensitivity:"base"}));
  for(const k of sorted){const o=el("option","",k);o.value=k;select.append(o)}
  if([...select.options].some(o=>o.value===old))select.value=old;
}
function plotConfig(){return JSON.parse($("plotDefinition").value)}
$("plotDefinition").value=JSON.stringify({schema:1,name:"Diagnostics",mode:"plot",bindings:{},x:"time",traces:[]},null,2);
async function plotList(){const names=await api("plot_list",{});const s=$("plotSelect");s.replaceChildren();for(const name of names){const o=el("option","",name);o.value=name;s.append(o)}}
$("instruments").ontoggle=()=>{if($("instruments").open)task(plotList)};
$("plotLoad").onclick=()=>task(async()=>{const name=$("plotSelect").value;if(!name)return;const cfg=await api("plot_read",{name});$("plotDefinition").value=JSON.stringify(cfg,null,2);$("plotName").value=name;if(cfg.duration!=null)$("duration").value=cfg.duration;if(cfg.sample_period!=null)$("samplePeriod").value=cfg.sample_period});
$("plotSave").onclick=()=>task(async()=>{if(!requireEditable())return;await api("plot_save",{name:$("plotName").value,definition:plotConfig()});await plotList();await refreshExplorer();status("Plot saved")});
$("plotBind").onclick=()=>task(async()=>{const config=plotConfig(),signal=$("plotSignal").value;if(!signal)return;config.bindings??={};config.traces??=[];let n=0;while("s"+n in config.bindings)n++;const alias="s"+n;config.bindings[alias]=signal;config.traces.push({label:signal,expression:alias});$("plotDefinition").value=JSON.stringify(config,null,2)});
const traceNotice=el("div","trace-notice");
traceNotice.setAttribute("role","alert");
traceNotice.hidden=true;
$("mathPlot").before(traceNotice);
function showMath(result,message){
  mathResult=result;mathZoom=null;mathCursor=null;mathExtent=null;$("plotCursor").textContent="";const select=$("plotSeries");select.replaceChildren(new Option("All series","all"),...result.series.map((s,i)=>new Option(s.label,String(i))));if(["network","tone","logic","spi"].includes(result.mode))select.value="0";const summary={mode:result.mode,delay:result.delay,peak:result.peak,iq:result.iq,tone:result.tone,protocol:result.protocol,segments:result.segments,integrated_power:result.integrated_power,window_function:result.window_function,metrics:result.series.map(s=>({label:s.label,unit:s.unit,...s.metrics}))};
  const source=result.trace_source;
  traceNotice.textContent=source?.warning||"";
  traceNotice.hidden=!source?.warning;
  status(source?.warning||message);
  $("status").classList.toggle("warning",!!source?.warning);
  $("plotMetrics").textContent=JSON.stringify({...summary,trace_source:source},null,2);
  drawMath();
}
$("plotAcquire").onclick=()=>task(async()=>{if(scope)throw Error("Return to project");if(!readOnly)await save();const definition=plotConfig();const r=await api("plot_run",{definition,duration:definition.duration??$("duration").value,sample_period:definition.sample_period??($("samplePeriod").value||null),trust:$("trust").checked});values=r.final.values;time=r.final.time_ps;showMath(r.plot,"Instrument capture complete");graph();signals()});
$("plotAnalyze").onclick=()=>task(async()=>{showMath(await api("plot_analyze",{definition:plotConfig()}),"Analyzed captured data without advancing time")});
function drawMath(){
  const c=$("mathPlot"),r=c.getBoundingClientRect(),dpr=window.devicePixelRatio||1;
  if(!r.width)return;c.width=Math.round(r.width*dpr);c.height=Math.round(r.height*dpr);
  const ctx=c.getContext("2d");ctx.scale(dpr,dpr);const w=r.width,h=r.height,l=54,t=25,rr=w-18,b=h-42;
  ctx.fillStyle=cssVar("--plot-bg","#10161e");ctx.fillRect(0,0,w,h);ctx.font="11px monospace";ctx.fillStyle=cssVar("--muted","#b9c5d1");
  if(!mathResult){ctx.fillText("Acquire signals or analyze the previous capture",12,22);return}
  if(mathResult.heatmap){
    const hm=mathResult.heatmap,z=hm.amplitude||hm.values;let max=0;for(const row of z)for(const a of row)max=Math.max(max,a);
    for(let j=0;j<z.length;j++)for(let k=0;k<z[j].length;k++){const v=max?z[j][k]/max:0;ctx.fillStyle=`rgb(${Math.round(v*255)},${Math.round(v*210)},${Math.round(40+100*v)})`;ctx.fillRect(l+j*(rr-l)/z.length,b-(k+1)*(b-t)/z[j].length,Math.ceil((rr-l)/z.length),Math.ceil((b-t)/z[j].length))}
    ctx.fillStyle=cssVar("--text","#b9c5d1");const xx=hm.time_s||hm.x,yy=hm.frequency_hz||hm.y;ctx.fillText((hm.x_label||"Time (s)")+" · "+xx[0]+" … "+xx.at(-1),l,h-12);ctx.fillText((hm.y_label||"Frequency (Hz)")+" · "+yy[0]+" … "+yy.at(-1),l,15);return
  }
  const choice=$("plotSeries").value;const series=choice==="all"?mathResult.series:mathResult.series.filter((_,i)=>String(i)===choice);if(!series.length)return;
  let xmin=Infinity,xmax=-Infinity,ymin=Infinity,ymax=-Infinity;
  for(const s of series){for(const x of s.x){xmin=Math.min(xmin,Number(x));xmax=Math.max(xmax,Number(x))}for(const y of s.y){ymin=Math.min(ymin,Number(y));ymax=Math.max(ymax,Number(y))}}
  if(!Number.isFinite(xmin)||!Number.isFinite(ymin))return;
  if(xmin===xmax)xmax=xmin+1;if(ymin===ymax){ymin-=1;ymax+=1}
  const full=[xmin,xmax];if(mathZoom){xmin=mathZoom[0];xmax=mathZoom[1]}
  mathExtent={xmin,xmax,l,rr,full};
  if(mathZoom){let lo=Infinity,hi=-Infinity;for(const s of series)for(let j=0;j<s.x.length;j++){if(s.x[j]>=xmin&&s.x[j]<=xmax){lo=Math.min(lo,s.y[j]);hi=Math.max(hi,s.y[j])}}if(Number.isFinite(lo)){ymin=lo;ymax=hi===lo?lo+1:hi}}
  const fx=x=>l+(Number(x)-xmin)/(xmax-xmin)*(rr-l),fy=y=>b-(Number(y)-ymin)/(ymax-ymin)*(b-t);
  ctx.strokeStyle=cssVar("--border","#455366");ctx.strokeRect(l,t,rr-l,b-t);ctx.fillText(ymax.toPrecision(4),3,t+8);ctx.fillText(ymin.toPrecision(4),3,b);
  ctx.fillText(xmin.toPrecision(4),l,h-28);ctx.textAlign="right";ctx.fillText(xmax.toPrecision(4),rr,h-28);ctx.textAlign="center";ctx.fillText(mathResult.x_label||"X",(l+rr)/2,h-8);ctx.textAlign="left";
  const isLight=prefs.theme==="paper";
  const colors=isLight?["#0f8a64","#1d6fd6","#c2610c","#7c3aed","#c81e52"]:["#76e1bd","#84c6ff","#efb46e","#bd9cfa","#f595a8"];
  let legend=l;
  for(const [i,s] of series.entries()){ctx.strokeStyle=ctx.fillStyle=colors[i%colors.length];ctx.fillText(s.label,legend,14);legend+=ctx.measureText(s.label).width+15;ctx.save();ctx.beginPath();ctx.rect(l,t,rr-l,b-t);ctx.clip();ctx.beginPath();
    for(let j=0;j<s.x.length;j++){const x=fx(s.x[j]),y=fy(s.y[j]);if(s.style==="points"){ctx.fillRect(x-1,y-1,2,2);continue}if(j===0)ctx.moveTo(x,y);else{if(s.style==="step")ctx.lineTo(x,fy(s.y[j-1]));ctx.lineTo(x,y)}}ctx.stroke();ctx.restore()}
  if(mathCursor!=null&&mathCursor>=xmin&&mathCursor<=xmax){const x=fx(mathCursor);ctx.strokeStyle=cssVar("--text","#c5cbd2");ctx.beginPath();ctx.moveTo(x,t);ctx.lineTo(x,b);ctx.stroke();ctx.fillStyle=cssVar("--text","#c5cbd2");const lines=series.map(s=>{let j=0;for(let k=1;k<s.x.length;k++)if(Math.abs(s.x[k]-mathCursor)<Math.abs(s.x[j]-mathCursor))j=k;return s.label+": "+Number(s.y[j]).toPrecision(6)});$("plotCursor").textContent="X: "+mathCursor.toPrecision(6)+" · "+lines.join(" · ")}
}
window.addEventListener("resize",drawMath);

$("mathPlot").addEventListener("pointerdown",e=>{if(!mathExtent||mathResult?.heatmap)return;const {xmin,xmax,l,rr}=mathExtent;const x=e.clientX-$("mathPlot").getBoundingClientRect().left;if(x>=l&&x<=rr){mathCursor=xmin+(x-l)/(rr-l)*(xmax-xmin);drawMath()}});
$("mathPlot").addEventListener("wheel",e=>{if(!mathExtent||mathResult?.heatmap)return;e.preventDefault();const {xmin,xmax,l,rr,full}=mathExtent;const x=e.clientX-$("mathPlot").getBoundingClientRect().left;const ratio=Math.max(0,Math.min(1,(x-l)/(rr-l)));const span=Math.min(full[1]-full[0],(xmax-xmin)*(e.deltaY>0?1.25:.8));const anchor=xmin+ratio*(xmax-xmin);const lo=Math.max(full[0],Math.min(full[1]-span,anchor-ratio*span));mathZoom=[lo,lo+span];drawMath()},{passive:false});
$("plotResetView").onclick=()=>{mathZoom=null;mathCursor=null;$("plotCursor").textContent="";drawMath()};

async function debugAction(action,args={},refresh=false){
  if(scope)throw Error("Return to project to debug");
  if(!readOnly)await save();
  const r=await api(action,{...args,trust:$("trust").checked});
  $("debugReadback").textContent=JSON.stringify(r,null,2);
  if(refresh){const state=await api("state",{});values=state.values;time=state.time_ps;trace=[];graph();signals();draw()}
  status(action==="until"?(r.matched?"Condition reached":"Duration reached without condition"):"Debug operation complete");
}
$("debugUntil").onclick=()=>task(()=>debugAction("until",{condition:{signal:$("debugSignal").value,op:$("debugOp").value,value:$("debugValue").value},duration:$("duration").value,watch:[...show].slice(0,64)},true));
$("debugInspect").onclick=()=>task(()=>debugAction("state_inspect",{signal:$("debugSignal").value}));
$("debugSave").onclick=()=>task(()=>debugAction("checkpoint_save",{name:$("debugName").value}));
$("debugRestore").onclick=()=>task(()=>debugAction("checkpoint_restore",{name:$("debugName").value},true));
$("recordStart").onclick=()=>task(async()=>{if(confirm("Reset simulation and start a new recording?"))await debugAction("record_start",{reset:true},true)});
$("recordSave").onclick=()=>task(()=>debugAction("record_save",{name:$("debugName").value}));
$("manifestSave").onclick=()=>task(()=>debugAction("run_manifest",{name:$("debugName").value}));

$("plotSeries").onchange=()=>{mathZoom=null;mathCursor=null;drawMath()};
async function traceList(){const r=await api("trace_list",{});$("traceSelect").replaceChildren(...r.names.map(n=>new Option(n,n)))}
$("traceRefresh").onclick=()=>task(traceList);
function traceArgs(){const name=$("traceSelect").value;if(!name)throw Error("Select a saved trace");const offset=Number($("traceOffset").value),raw=$("traceCount").value.trim(),count=raw?Number(raw):null;if(!Number.isSafeInteger(offset)||offset<0||count!==null&&(!Number.isSafeInteger(count)||count<1))throw Error("Invalid row window");return {name,offset,count}}
$("streamAcquire").onclick=()=>task(async()=>{if(scope)throw Error("Return to project");if(!readOnly)await save();const config=plotConfig(),probes=[...new Set(Object.values(config.bindings||{}))];if(!probes.length)throw Error("Bind one or more signals first");const r=await api("stream",{name:$("traceName").value,probes,duration:config.duration??$("duration").value,sample_period:config.sample_period??($("samplePeriod").value||null),history_limit:4096,trust:$("trust").checked});await traceList();$("traceSelect").value=$("traceName").value;const current=await api("state",{});values=current.values;time=current.time_ps;trace=[];graph();signals();draw();$("plotMetrics").textContent=JSON.stringify(r,null,2);status("Saved "+r.samples+" samples to disk")});
$("traceAnalyze").onclick=()=>task(async()=>{
  const result=await api("trace_plot",{...traceArgs(),definition:plotConfig()});
  showMath(result,"Analyzed saved window without advancing time");
});
$("tracePreview").onclick=()=>task(async()=>{
  const args=traceArgs(),signals=[...new Set(Object.values(plotConfig().bindings||{}))];
  const r=await api("trace_preview",{...args,signals,bins:512});
  const origin=BigInt(r.bins[0].start_ps);
  const series=[];
  for(const k of signals)for(const type of ["min","max"]){
    series.push({label:k+" "+type,style:"line",
      x:r.bins.map(b=>Number(BigInt(b.signals[k][type+"_time_ps"])-origin)*1e-12),
      y:r.bins.map(b=>b.signals[k][type]),metrics:{samples:r.samples}});
  }
  showMath({mode:"envelope",x_label:"Relative time (s)",series,trace_source:r.trace_source},
           "Displayed min/max envelope for preview only");
});
