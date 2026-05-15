"""
nexus/warroom/dashboard.py — War Room HTML Generator

Returns the complete single-page war room dashboard with:
- 5 agent status cards (idle/running/done/failed)
- Real-time confidence meter for Investigator
- Live tool call feed
- Log stream at bottom
- Connected via WebSocket to /ws/warroom
"""


def get_warroom_html() -> str:
    return '''<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>NEXUS — Incident War Room</title>
<meta name="description" content="NEXUS live incident war room — real-time agent monitoring">
<link href="https://fonts.googleapis.com/css2?family=Inter:wght@300;400;500;600;700;800&family=JetBrains+Mono:wght@400;500;600&display=swap" rel="stylesheet">
<style>
*{margin:0;padding:0;box-sizing:border-box}
:root{
  --bg:#080f1a;--bg-card:#0d1929;--bg-card2:#111f33;
  --accent:#00e5ff;--accent2:#7c3aed;--green:#22c55e;
  --amber:#f59e0b;--red:#ef4444;--dim:#334155;
  --text:#e2e8f0;--text2:#94a3b8;--text3:#475569;
  --border:rgba(255,255,255,0.06);--radius:14px;
}
body{font-family:'Inter',sans-serif;background:var(--bg);color:var(--text);
  min-height:100vh;overflow-x:hidden}

/* ── Header ── */
.header{
  display:flex;align-items:center;justify-content:space-between;
  padding:16px 32px;border-bottom:1px solid var(--border);
  background:rgba(8,15,26,0.95);backdrop-filter:blur(16px);
  position:sticky;top:0;z-index:100;
}
.header-left{display:flex;align-items:center;gap:16px}
.war-badge{
  display:flex;align-items:center;gap:8px;
  padding:6px 14px;border-radius:6px;
  background:rgba(239,68,68,0.15);border:1px solid rgba(239,68,68,0.3);
  font-size:11px;font-weight:700;letter-spacing:2px;color:var(--red);
  animation:warPulse 2s infinite;
}
@keyframes warPulse{0%,100%{opacity:1}50%{opacity:.65}}
.logo-text{font-size:20px;font-weight:800;letter-spacing:3px;
  background:linear-gradient(135deg,var(--accent),#818cf8);
  -webkit-background-clip:text;-webkit-text-fill-color:transparent}
.header-right{display:flex;align-items:center;gap:20px}
.ws-status{display:flex;align-items:center;gap:6px;font-size:12px;color:var(--text2)}
.ws-dot{width:8px;height:8px;border-radius:50%;background:var(--dim);transition:background .3s}
.ws-dot.connected{background:var(--green);box-shadow:0 0 8px var(--green)}
.incident-badge{
  font-family:'JetBrains Mono',monospace;font-size:12px;
  padding:4px 12px;border-radius:6px;
  background:rgba(0,229,255,0.08);border:1px solid rgba(0,229,255,0.2);
  color:var(--accent);
}

/* ── Main Grid ── */
.main{display:grid;grid-template-columns:1fr 340px;gap:20px;
  padding:24px 32px;height:calc(100vh - 65px)}
.left-col{display:flex;flex-direction:column;gap:20px;overflow:hidden}
.right-col{display:flex;flex-direction:column;gap:16px;overflow:hidden}

/* ── Agent Cards ── */
.agents-grid{display:grid;grid-template-columns:repeat(5,1fr);gap:12px}
.agent-card{
  background:var(--bg-card);border:1px solid var(--border);
  border-radius:var(--radius);padding:16px;
  transition:all .3s ease;position:relative;overflow:hidden;
}
.agent-card::before{content:'';position:absolute;top:0;left:0;right:0;height:2px;
  background:var(--dim);transition:background .3s}
.agent-card.running::before{background:var(--amber);box-shadow:0 0 12px var(--amber)}
.agent-card.done::before{background:var(--green);box-shadow:0 0 12px var(--green)}
.agent-card.failed::before{background:var(--red);box-shadow:0 0 12px var(--red)}
.agent-card.running{border-color:rgba(245,158,11,0.2);background:rgba(245,158,11,0.04)}
.agent-card.done{border-color:rgba(34,197,94,0.2);background:rgba(34,197,94,0.04)}
.agent-card.failed{border-color:rgba(239,68,68,0.2);background:rgba(239,68,68,0.04)}

.agent-header{display:flex;align-items:center;justify-content:space-between;margin-bottom:12px}
.agent-name{font-size:11px;font-weight:700;letter-spacing:1px;
  text-transform:uppercase;color:var(--text2)}
.status-dot{width:10px;height:10px;border-radius:50%;background:var(--dim);
  transition:all .3s flex-shrink:0}
.status-dot.running{background:var(--amber);box-shadow:0 0 10px var(--amber);
  animation:dotPulse 1s infinite}
.status-dot.done{background:var(--green);box-shadow:0 0 8px var(--green)}
.status-dot.failed{background:var(--red);box-shadow:0 0 8px var(--red)}
@keyframes dotPulse{0%,100%{transform:scale(1)}50%{transform:scale(1.3)}}

.agent-status-text{font-size:12px;color:var(--text3);margin-bottom:8px;min-height:16px}
.agent-tool{
  font-family:'JetBrains Mono',monospace;font-size:10px;
  color:var(--accent);min-height:14px;
  overflow:hidden;text-overflow:ellipsis;white-space:nowrap;
}
.agent-icon{font-size:24px;margin-bottom:8px}

/* ── Confidence Panel ── */
.confidence-panel{
  background:var(--bg-card);border:1px solid var(--border);
  border-radius:var(--radius);padding:20px;flex-shrink:0;
}
.panel-title{font-size:11px;font-weight:700;letter-spacing:1.5px;
  text-transform:uppercase;color:var(--text3);margin-bottom:16px}
.confidence-big{font-family:'JetBrains Mono',monospace;font-size:48px;
  font-weight:700;text-align:center;margin-bottom:4px;
  transition:color .5s,all .3s}
.confidence-sub{font-size:11px;color:var(--text3);text-align:center;
  margin-bottom:16px;font-family:'JetBrains Mono',monospace}
.conf-bar{height:10px;background:rgba(255,255,255,0.06);
  border-radius:5px;overflow:hidden;margin-bottom:12px}
.conf-fill{height:100%;border-radius:5px;
  transition:width 1s cubic-bezier(.4,0,.2,1),background .5s}
.passes-row{display:flex;gap:6px}
.pass-chip{flex:1;padding:5px 0;text-align:center;border-radius:6px;
  font-size:10px;font-weight:600;font-family:'JetBrains Mono',monospace;
  background:rgba(255,255,255,0.04);color:var(--text3);
  border:1px solid var(--border);transition:all .3s}
.pass-chip.active{background:rgba(0,229,255,0.12);
  color:var(--accent);border-color:rgba(0,229,255,0.3)}
.pass-chip.done-pass{background:rgba(34,197,94,0.12);
  color:var(--green);border-color:rgba(34,197,94,0.3)}

/* ── Incident Info Panel ── */
.incident-panel{
  background:var(--bg-card);border:1px solid var(--border);
  border-radius:var(--radius);padding:16px;flex-shrink:0;
}
.incident-id{font-family:'JetBrains Mono',monospace;font-size:13px;
  color:var(--accent);margin-bottom:6px}
.incident-type{font-size:13px;font-weight:600;margin-bottom:4px}
.incident-meta{font-size:11px;color:var(--text3)}
.sev-badge{display:inline-block;padding:2px 8px;border-radius:4px;
  font-size:10px;font-weight:700;margin-left:6px}
.sev-P0{background:rgba(239,68,68,.2);color:#f87171;border:1px solid rgba(239,68,68,.3)}
.sev-P1{background:rgba(245,158,11,.2);color:#fbbf24;border:1px solid rgba(245,158,11,.3)}
.sev-P2{background:rgba(250,204,21,.2);color:#fde047;border:1px solid rgba(250,204,21,.3)}
.sev-P3{background:rgba(148,163,184,.15);color:#94a3b8;border:1px solid rgba(148,163,184,.2)}

/* ── Live Feed ── */
.feed-panel{
  background:var(--bg-card);border:1px solid var(--border);
  border-radius:var(--radius);padding:16px;
  flex:1;display:flex;flex-direction:column;overflow:hidden;
}
.feed-inner{flex:1;overflow-y:auto;display:flex;flex-direction:column;gap:3px}
.feed-inner::-webkit-scrollbar{width:4px}
.feed-inner::-webkit-scrollbar-track{background:transparent}
.feed-inner::-webkit-scrollbar-thumb{background:var(--dim);border-radius:2px}
.log-line{
  font-family:'JetBrains Mono',monospace;font-size:11px;
  padding:4px 8px;border-radius:4px;line-height:1.5;
  display:flex;gap:8px;align-items:baseline;
}
.log-line:hover{background:rgba(255,255,255,0.03)}
.log-ts{color:var(--text3);flex-shrink:0;min-width:80px}
.log-agent{flex-shrink:0;min-width:80px;font-weight:600}
.log-agent-signal{color:#38bdf8}
.log-agent-investigator{color:#a78bfa}
.log-agent-fix{color:#fb923c}
.log-agent-comms{color:#34d399}
.log-agent-runbook{color:#f472b6}
.log-agent-chaos{color:#f43f5e}
.log-agent-system{color:var(--text3)}
.log-msg{color:var(--text2);word-break:break-word}
.log-tool{color:var(--accent);font-style:italic}
.log-error{color:var(--red)}
.log-success{color:var(--green)}

/* ── Tool Feed ── */
.tool-feed{
  background:var(--bg-card);border:1px solid var(--border);
  border-radius:var(--radius);padding:16px;flex-shrink:0;
}
.tool-item{
  display:flex;align-items:center;gap:10px;padding:7px 0;
  border-bottom:1px solid var(--border);
}
.tool-item:last-child{border-bottom:none}
.tool-name{font-family:'JetBrains Mono',monospace;font-size:11px;color:var(--accent)}
.tool-result{font-size:11px;color:var(--text3);flex:1;
  overflow:hidden;text-overflow:ellipsis;white-space:nowrap}

/* ── Timeline ── */
.timeline{
  background:var(--bg-card);border:1px solid var(--border);
  border-radius:var(--radius);padding:16px;flex-shrink:0;
}
.timeline-item{display:flex;gap:10px;align-items:flex-start;margin-bottom:10px}
.timeline-dot{width:8px;height:8px;border-radius:50%;background:var(--dim);
  flex-shrink:0;margin-top:4px}
.timeline-dot.active{background:var(--accent);box-shadow:0 0 8px var(--accent)}
.timeline-dot.completed{background:var(--green)}
.timeline-label{font-size:11px;color:var(--text2)}
.timeline-time{font-size:10px;color:var(--text3);font-family:'JetBrains Mono',monospace}
</style>
</head>
<body>
<header class="header">
  <div class="header-left">
    <div class="war-badge">&#x26A0; WAR ROOM</div>
    <span class="logo-text">NEXUS</span>
    <span style="font-size:12px;color:var(--text3);margin-left:4px">INCIDENT COMMAND</span>
  </div>
  <div class="header-right">
    <div class="ws-status">
      <div class="ws-dot" id="ws-dot"></div>
      <span id="ws-status-text">Connecting...</span>
    </div>
    <div class="incident-badge" id="incident-id-badge">No active incident</div>
  </div>
</header>

<div class="main">
  <div class="left-col">
    <!-- Agent Cards -->
    <div class="agents-grid">
      <div class="agent-card" id="card-signal">
        <div class="agent-header">
          <span class="agent-name">Signal</span>
          <div class="status-dot" id="dot-signal"></div>
        </div>
        <div class="agent-icon">&#128268;</div>
        <div class="agent-status-text" id="status-signal">Idle</div>
        <div class="agent-tool" id="tool-signal"></div>
      </div>
      <div class="agent-card" id="card-investigator">
        <div class="agent-header">
          <span class="agent-name">Investigator</span>
          <div class="status-dot" id="dot-investigator"></div>
        </div>
        <div class="agent-icon">&#128269;</div>
        <div class="agent-status-text" id="status-investigator">Idle</div>
        <div class="agent-tool" id="tool-investigator"></div>
      </div>
      <div class="agent-card" id="card-fix">
        <div class="agent-header">
          <span class="agent-name">Fix</span>
          <div class="status-dot" id="dot-fix"></div>
        </div>
        <div class="agent-icon">&#128295;</div>
        <div class="agent-status-text" id="status-fix">Idle</div>
        <div class="agent-tool" id="tool-fix"></div>
      </div>
      <div class="agent-card" id="card-comms">
        <div class="agent-header">
          <span class="agent-name">Comms</span>
          <div class="status-dot" id="dot-comms"></div>
        </div>
        <div class="agent-icon">&#128226;</div>
        <div class="agent-status-text" id="status-comms">Idle</div>
        <div class="agent-tool" id="tool-comms"></div>
      </div>
      <div class="agent-card" id="card-runbook">
        <div class="agent-header">
          <span class="agent-name">Runbook</span>
          <div class="status-dot" id="dot-runbook"></div>
        </div>
        <div class="agent-icon">&#128218;</div>
        <div class="agent-status-text" id="status-runbook">Idle</div>
        <div class="agent-tool" id="tool-runbook"></div>
      </div>
    </div>

    <!-- Live Log Feed -->
    <div class="feed-panel">
      <div class="panel-title">&#9889; Live Agent Log</div>
      <div class="feed-inner" id="log-feed"></div>
    </div>
  </div>

  <div class="right-col">
    <!-- Current Incident -->
    <div class="incident-panel">
      <div class="panel-title">&#128680; Active Incident</div>
      <div class="incident-id" id="r-incident-id">—</div>
      <div class="incident-type" id="r-error-type">Waiting for incident...</div>
      <div class="incident-meta">
        Source: <span id="r-source">—</span>
        <span class="sev-badge sev-P3" id="r-severity">—</span>
      </div>
    </div>

    <!-- Confidence Meter -->
    <div class="confidence-panel">
      <div class="panel-title">&#129504; Investigator Confidence</div>
      <div class="confidence-big" id="conf-value" style="color:var(--text3)">—</div>
      <div class="confidence-sub" id="conf-pass">awaiting analysis</div>
      <div class="conf-bar">
        <div class="conf-fill" id="conf-fill" style="width:0%;background:var(--dim)"></div>
      </div>
      <div class="passes-row">
        <div class="pass-chip" id="pass-1">Pass 1</div>
        <div class="pass-chip" id="pass-2">Pass 2</div>
        <div class="pass-chip" id="pass-3">Pass 3</div>
      </div>
    </div>

    <!-- Tool Calls -->
    <div class="tool-feed">
      <div class="panel-title" style="margin-bottom:10px">&#128270; Recent Tool Calls</div>
      <div id="tool-list"></div>
    </div>

    <!-- Timeline -->
    <div class="timeline">
      <div class="panel-title" style="margin-bottom:12px">&#128336; Pipeline Timeline</div>
      <div id="timeline-items">
        <div class="timeline-item"><div class="timeline-dot" id="tl-signal"></div>
          <div><div class="timeline-label">Signal Agent</div><div class="timeline-time" id="tt-signal">—</div></div></div>
        <div class="timeline-item"><div class="timeline-dot" id="tl-investigator"></div>
          <div><div class="timeline-label">Investigator Agent</div><div class="timeline-time" id="tt-investigator">—</div></div></div>
        <div class="timeline-item"><div class="timeline-dot" id="tl-fix"></div>
          <div><div class="timeline-label">Fix Agent</div><div class="timeline-time" id="tt-fix">—</div></div></div>
        <div class="timeline-item"><div class="timeline-dot" id="tl-comms"></div>
          <div><div class="timeline-label">Comms Agent</div><div class="timeline-time" id="tt-comms">—</div></div></div>
        <div class="timeline-item"><div class="timeline-dot" id="tl-runbook"></div>
          <div><div class="timeline-label">Runbook Agent</div><div class="timeline-time" id="tt-runbook">—</div></div></div>
      </div>
    </div>
  </div>
</div>

<script>
const AGENTS = ["signal","investigator","fix","comms","runbook"];
const agentTimes = {};
let currentIncidentId = null;
let toolCallHistory = [];
let maxPass = 0;
let ws = null;

// ── Confidence helpers ────────────────────────────────────────
function getConfColor(c){
  if(c>=0.82)return"#22c55e";if(c>=0.6)return"#f59e0b";return"#ef4444";
}
function getConfBg(c){
  if(c>=0.82)return"linear-gradient(90deg,#22c55e,#4ade80)";
  if(c>=0.6)return"linear-gradient(90deg,#f59e0b,#fbbf24)";
  return"linear-gradient(90deg,#ef4444,#f87171)";
}

// ── Agent state update ────────────────────────────────────────
function setAgentStatus(agent,status,tool,confidence){
  const card=document.getElementById("card-"+agent);
  const dot=document.getElementById("dot-"+agent);
  const statusEl=document.getElementById("status-"+agent);
  const toolEl=document.getElementById("tool-"+agent);
  const tldot=document.getElementById("tl-"+agent);
  const tltime=document.getElementById("tt-"+agent);

  if(!card)return;
  card.className="agent-card"+(status?" "+status:"");
  dot.className="status-dot"+(status?" "+status:"");
  statusEl.textContent={running:"Running...",done:"Done",failed:"Failed",idle:"Idle"}[status]||"Idle";
  if(tool)toolEl.textContent="→ "+tool;

  if(status==="running"){
    agentTimes[agent]=Date.now();
    if(tldot)tldot.className="timeline-dot active";
    if(tltime)tltime.textContent=new Date().toLocaleTimeString();
  } else if(status==="done"){
    const elapsed=agentTimes[agent]?((Date.now()-agentTimes[agent])/1000).toFixed(1)+"s":"";
    if(tldot)tldot.className="timeline-dot completed";
    if(tltime&&elapsed)tltime.textContent+=" ("+elapsed+")";
  }
}

// ── Confidence update ─────────────────────────────────────────
function updateConfidence(score,pass,summary){
  const pct=(score*100).toFixed(0);
  const col=getConfColor(score);
  document.getElementById("conf-value").textContent=pct+"%";
  document.getElementById("conf-value").style.color=col;
  document.getElementById("conf-pass").textContent="Pass "+pass+" — "+summary.substring(0,60);
  document.getElementById("conf-fill").style.width=pct+"%";
  document.getElementById("conf-fill").style.background=getConfBg(score);
  if(pass>maxPass){
    maxPass=pass;
    for(let i=1;i<=3;i++){
      const chip=document.getElementById("pass-"+i);
      if(i<pass)chip.className="pass-chip done-pass";
      else if(i===pass)chip.className="pass-chip active";
      else chip.className="pass-chip";
    }
  }
}

// ── Log line ──────────────────────────────────────────────────
function addLog(agent,message,level,tool){
  const feed=document.getElementById("log-feed");
  const line=document.createElement("div");
  const agentClass="log-agent-"+(agent||"system").toLowerCase();
  const ts=new Date().toLocaleTimeString("en",{hour12:false,hour:"2-digit",minute:"2-digit",second:"2-digit"});
  let msgClass="log-msg";
  if(level==="error")msgClass="log-msg log-error";
  else if(level==="success")msgClass="log-msg log-success";
  else if(tool)msgClass="log-msg log-tool";
  line.className="log-line";
  line.innerHTML=`<span class="log-ts">${ts}</span><span class="log-agent ${agentClass}">${(agent||"sys").toUpperCase()}</span><span class="${msgClass}">${message}</span>`;
  feed.appendChild(line);
  feed.scrollTop=feed.scrollHeight;
  // Keep max 300 lines
  while(feed.children.length>300)feed.removeChild(feed.firstChild);
}

// ── Tool call ─────────────────────────────────────────────────
function addToolCall(agent,tool,preview){
  const list=document.getElementById("tool-list");
  toolCallHistory.unshift({agent,tool,preview});
  if(toolCallHistory.length>8)toolCallHistory.pop();
  list.innerHTML=toolCallHistory.map(t=>`
    <div class="tool-item">
      <span class="tool-name">${t.tool}</span>
      <span class="tool-result">${t.preview||""}</span>
    </div>`).join("");
}

// ── Incident info ─────────────────────────────────────────────
function setIncident(ev){
  currentIncidentId=ev.incident_id;
  document.getElementById("r-incident-id").textContent="#"+ev.incident_id.substring(0,8);
  document.getElementById("r-error-type").textContent=ev.error_type||"Unknown";
  document.getElementById("r-source").textContent=ev.source||"—";
  const sevEl=document.getElementById("r-severity");
  sevEl.textContent=ev.severity||"—";
  sevEl.className="sev-badge sev-"+(ev.severity||"P3");
  document.getElementById("incident-id-badge").textContent="#"+ev.incident_id.substring(0,8);
  // Reset agents
  AGENTS.forEach(a=>setAgentStatus(a,"idle",""));
  maxPass=0;
  ["pass-1","pass-2","pass-3"].forEach(id=>document.getElementById(id).className="pass-chip");
  document.getElementById("conf-value").textContent="—";
  document.getElementById("conf-fill").style.width="0%";
}

// ── WebSocket ─────────────────────────────────────────────────
function connect(){
  const proto=location.protocol==="https:"?"wss:":"ws:";
  ws=new WebSocket(`${proto}//${location.host}/ws/warroom`);

  ws.onopen=()=>{
    document.getElementById("ws-dot").className="ws-dot connected";
    document.getElementById("ws-status-text").textContent="Connected";
    addLog("system","War room WebSocket connected","success");
  };

  ws.onmessage=(e)=>{
    try{
      const ev=JSON.parse(e.data);
      handleEvent(ev);
    }catch(err){}
  };

  ws.onclose=()=>{
    document.getElementById("ws-dot").className="ws-dot";
    document.getElementById("ws-status-text").textContent="Reconnecting...";
    addLog("system","Connection lost — reconnecting in 3s","error");
    setTimeout(connect,3000);
  };
}

function handleEvent(ev){
  switch(ev.type){
    case"agent_status":
      setAgentStatus(ev.agent,ev.status,ev.tool,ev.confidence);
      addLog(ev.agent,ev.status+(ev.tool?" → "+ev.tool:""),ev.status==="failed"?"error":"");
      if(ev.confidence!=null&&ev.status==="done"){
        updateConfidence(ev.confidence,maxPass||1,"Final score");
      }
      break;
    case"confidence_update":
      updateConfidence(ev.score,ev.pass,ev.summary||"");
      setAgentStatus("investigator","running","reasoning pass "+ev.pass);
      addLog("investigator","Confidence pass "+ev.pass+": "+(ev.score*100).toFixed(0)+"%"+(ev.summary?" — "+ev.summary:""));
      break;
    case"tool_call":
      addToolCall(ev.agent,ev.tool,ev.result_preview||"");
      setAgentStatus(ev.agent,"running",ev.tool);
      addLog(ev.agent,"→ "+ev.tool,null,true);
      break;
    case"log":
      addLog(ev.agent,ev.message,ev.level);
      break;
    case"new_incident":
      setIncident(ev);
      addLog("system","NEW INCIDENT: "+ev.error_type+" ("+ev.severity+")","success");
      break;
  }
}

connect();
</script>
</body>
</html>'''
