"""
NEXUS Dashboard — Live Confidence Monitoring UI

Serves a professional dark-themed dashboard at /dashboard that auto-refreshes
every 3 seconds showing active investigations with animated confidence bars,
severity badges, agent pills, and resolved incident history.
"""

from nexus.tracing.structured_logger import get_logger

logger = get_logger("Dashboard")


def get_dashboard_html() -> str:
    """
    Generate the complete dashboard HTML page.

    Features:
    - Auto-refresh every 3 seconds via fetch('/api/states')
    - Dark navy theme (#0D1B2A) with cyan accents (#00BCD4)
    - Animated confidence progress bars (red/amber/green)
    - Severity badges with P0 pulse animation
    - Agent status pills with glow effect
    - Resolved incidents history rail

    Returns:
        Complete HTML string
    """
    return '''<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>NEXUS — Live Intelligence Dashboard</title>
<meta name="description" content="NEXUS autonomous engineering intelligence platform — real-time incident monitoring dashboard">
<link href="https://fonts.googleapis.com/css2?family=Inter:wght@300;400;500;600;700;800&family=JetBrains+Mono:wght@400;500&display=swap" rel="stylesheet">
<style>
*{margin:0;padding:0;box-sizing:border-box}
:root{
  --bg-primary:#0D1B2A;--bg-card:#16213E;--bg-card-hover:#1A2744;
  --accent:#00BCD4;--accent-glow:rgba(0,188,212,0.3);
  --text-primary:#E8EDF3;--text-secondary:#8B9DC3;--text-dim:#5C6F8A;
  --p0:#EF5350;--p1:#FF9800;--p2:#FFB300;--p3:#90A4AE;
  --green:#4CAF50;--red:#EF5350;--amber:#FFB300;
  --border:rgba(255,255,255,0.06);
  --radius:12px;--radius-sm:8px;
}
body{
  font-family:'Inter',sans-serif;background:var(--bg-primary);
  color:var(--text-primary);min-height:100vh;overflow-x:hidden;
}

/* ── Top Nav ── */
.topbar{
  display:flex;align-items:center;justify-content:space-between;
  padding:16px 32px;border-bottom:1px solid var(--border);
  background:rgba(13,27,42,0.95);backdrop-filter:blur(12px);
  position:sticky;top:0;z-index:100;
}
.logo{display:flex;align-items:center;gap:12px}
.logo-text{font-size:22px;font-weight:800;letter-spacing:2px;
  background:linear-gradient(135deg,var(--accent),#26C6DA);
  -webkit-background-clip:text;-webkit-text-fill-color:transparent}
.pulse-dot{width:10px;height:10px;border-radius:50%;background:var(--green);
  box-shadow:0 0 8px var(--green);animation:pulse 2s infinite}
@keyframes pulse{0%,100%{opacity:1;transform:scale(1)}50%{opacity:.6;transform:scale(.85)}}
.stats-bar{display:flex;gap:24px;align-items:center}
.stat{text-align:center}
.stat-value{font-size:20px;font-weight:700;color:var(--accent);font-family:'JetBrains Mono',monospace}
.stat-label{font-size:11px;color:var(--text-dim);text-transform:uppercase;letter-spacing:1px}

/* ── Main Content ── */
.container{max-width:1400px;margin:0 auto;padding:24px 32px}
.section-title{font-size:13px;color:var(--text-dim);text-transform:uppercase;
  letter-spacing:1.5px;margin-bottom:16px;font-weight:600}

/* ── Investigation Cards ── */
.cards-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(420px,1fr));gap:20px;margin-bottom:40px}
.card{
  background:var(--bg-card);border:1px solid var(--border);
  border-radius:var(--radius);padding:20px 24px;
  transition:all .3s ease;position:relative;overflow:hidden;
}
.card:hover{background:var(--bg-card-hover);border-color:rgba(0,188,212,0.15);
  box-shadow:0 8px 32px rgba(0,0,0,0.3)}
.card::before{content:'';position:absolute;top:0;left:0;right:0;height:3px;
  background:linear-gradient(90deg,var(--accent),transparent);opacity:0;
  transition:opacity .3s}
.card:hover::before{opacity:1}
.card-header{display:flex;align-items:center;justify-content:space-between;margin-bottom:14px}
.incident-id{font-family:'JetBrains Mono',monospace;font-size:13px;color:var(--text-secondary)}
.severity-badge{
  padding:3px 10px;border-radius:20px;font-size:11px;font-weight:700;
  letter-spacing:.5px;text-transform:uppercase;
}
.severity-P0{background:rgba(239,83,80,0.15);color:var(--p0);border:1px solid rgba(239,83,80,0.3);
  animation:p0pulse 1.5s infinite}
@keyframes p0pulse{0%,100%{box-shadow:0 0 4px rgba(239,83,80,0.3)}50%{box-shadow:0 0 16px rgba(239,83,80,0.5)}}
.severity-P1{background:rgba(255,152,0,0.15);color:var(--p1);border:1px solid rgba(255,152,0,0.3)}
.severity-P2{background:rgba(255,179,0,0.15);color:var(--p2);border:1px solid rgba(255,179,0,0.3)}
.severity-P3{background:rgba(144,164,174,0.15);color:var(--p3);border:1px solid rgba(144,164,174,0.3)}

/* ── Agent & Tool Pills ── */
.agent-row{display:flex;align-items:center;gap:10px;margin-bottom:12px;flex-wrap:wrap}
.agent-pill{
  padding:4px 12px;border-radius:20px;font-size:11px;font-weight:600;
  background:rgba(0,188,212,0.1);color:var(--accent);
  border:1px solid rgba(0,188,212,0.2);
}
.agent-pill.active{background:rgba(0,188,212,0.2);box-shadow:0 0 10px var(--accent-glow);
  border-color:var(--accent)}
.tool-pill{
  padding:3px 8px;border-radius:6px;font-size:10px;font-weight:500;
  background:rgba(255,255,255,0.05);color:var(--text-dim);
  font-family:'JetBrains Mono',monospace;
}

/* ── Hypothesis ── */
.hypothesis{
  font-size:13px;line-height:1.6;color:var(--text-secondary);
  margin-bottom:14px;padding:10px 14px;
  background:rgba(0,0,0,0.2);border-radius:var(--radius-sm);
  border-left:3px solid var(--accent);min-height:40px;
}

/* ── Confidence Bar ── */
.confidence-container{margin-bottom:10px}
.confidence-header{display:flex;justify-content:space-between;margin-bottom:6px}
.confidence-label{font-size:11px;color:var(--text-dim);text-transform:uppercase;letter-spacing:1px}
.confidence-value{font-size:14px;font-weight:700;font-family:'JetBrains Mono',monospace}
.confidence-bar{height:8px;border-radius:4px;background:rgba(255,255,255,0.06);overflow:hidden}
.confidence-fill{height:100%;border-radius:4px;transition:width .8s cubic-bezier(.4,0,.2,1),background .5s ease}
.confidence-low{background:linear-gradient(90deg,var(--red),#E57373)}
.confidence-mid{background:linear-gradient(90deg,var(--amber),#FFD54F)}
.confidence-high{background:linear-gradient(90deg,var(--green),#66BB6A)}

/* ── Timer ── */
.timer{font-size:11px;color:var(--text-dim);font-family:'JetBrains Mono',monospace}

/* ── Resolved Rail ── */
.resolved-rail{margin-top:20px}
.resolved-card{
  background:rgba(22,33,62,0.5);border:1px solid var(--border);
  border-radius:var(--radius-sm);padding:14px 18px;margin-bottom:10px;
  opacity:0.6;display:flex;align-items:center;justify-content:space-between;
  transition:opacity .2s;
}
.resolved-card:hover{opacity:0.85}
.resolved-left{display:flex;align-items:center;gap:12px}
.resolved-badge{font-size:10px;padding:2px 8px;border-radius:4px;
  background:rgba(76,175,80,0.15);color:var(--green);font-weight:600}
.resolved-id{font-family:'JetBrains Mono',monospace;font-size:12px;color:var(--text-dim)}
.resolved-hypothesis{font-size:12px;color:var(--text-secondary);max-width:400px;
  overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.resolved-right{display:flex;align-items:center;gap:16px}
.resolved-time{font-size:11px;color:var(--text-dim);font-family:'JetBrains Mono',monospace}
.pr-link{font-size:11px;color:var(--accent);text-decoration:none;font-weight:500}
.pr-link:hover{text-decoration:underline}

/* ── Empty State ── */
.empty-state{text-align:center;padding:60px 20px;color:var(--text-dim)}
.empty-icon{font-size:48px;margin-bottom:16px;opacity:.4}
.empty-text{font-size:14px}

/* ── Loading Shimmer ── */
@keyframes shimmer{0%{background-position:-200% 0}100%{background-position:200% 0}}
.loading{background:linear-gradient(90deg,var(--bg-card) 25%,var(--bg-card-hover) 50%,var(--bg-card) 75%);
  background-size:200% 100%;animation:shimmer 1.5s infinite;border-radius:var(--radius);height:160px}
/* ── Omium Trace Panel ── */
.omium-panel{margin-top:32px}
.span-row{
  display:flex;align-items:center;gap:12px;
  padding:10px 16px;border-radius:var(--radius-sm);
  background:var(--bg-card);border:1px solid var(--border);
  margin-bottom:6px;transition:background .2s;
}
.span-row:hover{background:var(--bg-card-hover)}
.span-name{font-family:'JetBrains Mono',monospace;font-size:12px;color:var(--accent);min-width:160px;flex-shrink:0}
.span-bar-wrap{flex:1;height:6px;background:rgba(255,255,255,0.05);border-radius:3px;overflow:hidden}
.span-bar{height:100%;border-radius:3px;transition:width .6s ease}
.span-bar-ok{background:linear-gradient(90deg,#00BCD4,#26C6DA)}
.span-bar-error{background:linear-gradient(90deg,#EF5350,#E57373)}
.span-ms{font-family:'JetBrains Mono',monospace;font-size:11px;color:var(--text-dim);min-width:64px;text-align:right}
.span-status-ok{color:#3fb950;font-size:10px;font-weight:700;min-width:36px}
.span-status-error{color:#f85149;font-size:10px;font-weight:700;min-width:36px}
.span-agent{font-size:10px;color:var(--text-dim);min-width:90px}
.omium-header{display:flex;align-items:center;justify-content:space-between;margin-bottom:12px}
.omium-badge{font-size:10px;padding:2px 10px;border-radius:10px;background:rgba(0,188,212,0.1);color:var(--accent);border:1px solid rgba(0,188,212,0.2);font-weight:600}
/* -- Alert Toasts -- */
#toast-container{position:fixed;top:80px;right:24px;z-index:9999;display:flex;flex-direction:column;gap:10px;pointer-events:none}
.toast{pointer-events:all;min-width:320px;max-width:420px;background:#1e2d3d;border:1px solid rgba(0,188,212,0.3);border-left:4px solid var(--accent);border-radius:10px;padding:14px 18px;box-shadow:0 8px 32px rgba(0,0,0,0.5);animation:toast-in .3s ease;display:flex;gap:12px;align-items:flex-start}
.toast.toast-error{border-left-color:var(--red);border-color:rgba(239,83,80,0.3)}
@keyframes toast-in{from{opacity:0;transform:translateX(40px)}to{opacity:1;transform:translateX(0)}}
@keyframes toast-out{from{opacity:1;transform:translateX(0)}to{opacity:0;transform:translateX(40px)}}
.toast-icon{font-size:20px;flex-shrink:0;margin-top:1px}
.toast-body{flex:1}
.toast-title{font-size:13px;font-weight:700;color:var(--text-primary);margin-bottom:3px}
.toast-msg{font-size:11px;color:var(--text-secondary);line-height:1.5}
.toast-time{font-size:10px;color:var(--text-dim);font-family:'JetBrains Mono',monospace;margin-top:4px}
</style>
</head>
<body>
<div id="toast-container"></div>
<nav class="topbar">
  <div class="logo">
    <div class="pulse-dot" id="status-dot"></div>
    <span class="logo-text">NEXUS</span>
    <span style="font-size:12px;color:var(--text-dim);margin-left:4px">INTELLIGENCE</span>
  </div>
  <div class="stats-bar">
    <div class="stat"><div class="stat-value" id="active-count">0</div><div class="stat-label">Active</div></div>
    <div class="stat"><div class="stat-value" id="resolved-count">0</div><div class="stat-label">Resolved</div></div>
    <div class="stat"><div class="stat-value" id="avg-confidence">—</div><div class="stat-label">Avg Conf.</div></div>
    <div id="gh-nav-badge" style="display:none;align-items:center;gap:8px;padding:6px 14px;border-radius:20px;background:rgba(63,185,80,0.12);border:1px solid rgba(63,185,80,0.25)">
      <svg width="14" height="14" viewBox="0 0 16 16" fill="#3fb950"><path d="M8 0C3.58 0 0 3.58 0 8c0 3.54 2.29 6.53 5.47 7.59.4.07.55-.17.55-.38 0-.19-.01-.82-.01-1.49-2.01.37-2.53-.49-2.69-.94-.09-.23-.48-.94-.82-1.13-.28-.15-.68-.52-.01-.53.63-.01 1.08.58 1.23.82.72 1.21 1.87.87 2.33.66.07-.52.28-.87.51-1.07-1.78-.2-3.64-.89-3.64-3.95 0-.87.31-1.59.82-2.15-.08-.2-.36-1.02.08-2.12 0 0 .67-.21 2.2.82.64-.18 1.32-.27 2-.27.68 0 1.36.09 2 .27 1.53-1.04 2.2-.82 2.2-.82.44 1.1.16 1.92.08 2.12.51.56.82 1.27.82 2.15 0 3.07-1.87 3.75-3.65 3.95.29.25.54.73.54 1.48 0 1.07-.01 1.93-.01 2.2 0 .21.15.46.55.38A8.013 8.013 0 0016 8c0-4.42-3.58-8-8-8z"/></svg>
      <span id="gh-nav-user" style="font-size:12px;font-weight:600;color:#3fb950"></span>
    </div>
    <a href="/auth/github" id="gh-connect-btn" style="display:none;align-items:center;gap:7px;padding:7px 16px;border-radius:20px;background:rgba(255,255,255,0.06);border:1px solid rgba(255,255,255,0.12);color:var(--text-primary);text-decoration:none;font-size:12px;font-weight:600;transition:all .2s">
      <svg width="14" height="14" viewBox="0 0 16 16" fill="currentColor"><path d="M8 0C3.58 0 0 3.58 0 8c0 3.54 2.29 6.53 5.47 7.59.4.07.55-.17.55-.38 0-.19-.01-.82-.01-1.49-2.01.37-2.53-.49-2.69-.94-.09-.23-.48-.94-.82-1.13-.28-.15-.68-.52-.01-.53.63-.01 1.08.58 1.23.82.72 1.21 1.87.87 2.33.66.07-.52.28-.87.51-1.07-1.78-.2-3.64-.89-3.64-3.95 0-.87.31-1.59.82-2.15-.08-.2-.36-1.02.08-2.12 0 0 .67-.21 2.2.82.64-.18 1.32-.27 2-.27.68 0 1.36.09 2 .27 1.53-1.04 2.2-.82 2.2-.82.44 1.1.16 1.92.08 2.12.51.56.82 1.27.82 2.15 0 3.07-1.87 3.75-3.65 3.95.29.25.54.73.54 1.48 0 1.07-.01 1.93-.01 2.2 0 .21.15.46.55.38A8.013 8.013 0 0016 8c0-4.42-3.58-8-8-8z"/></svg>
      Connect GitHub
    </a>
  </div>
</nav>
<div class="container">
  <!-- GitHub OAuth Card -->
  <div id="gh-oauth-card" style="background:var(--bg-card);border:1px solid var(--border);border-radius:var(--radius);padding:20px 24px;margin-bottom:28px;display:flex;align-items:center;justify-content:space-between;gap:20px">
    <div style="display:flex;align-items:center;gap:16px">
      <div style="width:44px;height:44px;border-radius:12px;background:rgba(255,255,255,0.05);display:flex;align-items:center;justify-content:center;flex-shrink:0">
        <svg width="22" height="22" viewBox="0 0 16 16" fill="var(--text-secondary)"><path d="M8 0C3.58 0 0 3.58 0 8c0 3.54 2.29 6.53 5.47 7.59.4.07.55-.17.55-.38 0-.19-.01-.82-.01-1.49-2.01.37-2.53-.49-2.69-.94-.09-.23-.48-.94-.82-1.13-.28-.15-.68-.52-.01-.53.63-.01 1.08.58 1.23.82.72 1.21 1.87.87 2.33.66.07-.52.28-.87.51-1.07-1.78-.2-3.64-.89-3.64-3.95 0-.87.31-1.59.82-2.15-.08-.2-.36-1.02.08-2.12 0 0 .67-.21 2.2.82.64-.18 1.32-.27 2-.27.68 0 1.36.09 2 .27 1.53-1.04 2.2-.82 2.2-.82.44 1.1.16 1.92.08 2.12.51.56.82 1.27.82 2.15 0 3.07-1.87 3.75-3.65 3.95.29.25.54.73.54 1.48 0 1.07-.01 1.93-.01 2.2 0 .21.15.46.55.38A8.013 8.013 0 0016 8c0-4.42-3.58-8-8-8z"/></svg>
      </div>
      <div>
        <div style="font-size:14px;font-weight:600;margin-bottom:3px" id="gh-card-title">GitHub Integration</div>
        <div style="font-size:12px;color:var(--text-dim)" id="gh-card-subtitle">Connect to enable PR creation, git blame, and deploy tracking</div>
      </div>
    </div>
    <div id="gh-card-action">
      <div style="width:120px;height:14px;background:rgba(255,255,255,0.05);border-radius:4px;animation:shimmer 1.5s infinite"></div>
    </div>
  </div>
  <div class="section-title">&#9889; Active Investigations</div>
  <div class="cards-grid" id="active-cards">
    <div class="empty-state"><div class="empty-icon">&#128737;</div><div class="empty-text">No active investigations. All systems nominal.</div></div>
  </div>
  <div class="section-title">&#10003; Recently Resolved</div>
  <div class="resolved-rail" id="resolved-rail">
    <div class="empty-state" style="padding:30px"><div class="empty-text" style="font-size:12px">No resolved incidents yet.</div></div>
  </div>
</div>
  <!-- Omium Trace Panel -->
  <div class="omium-panel">
    <div class="omium-header">
      <div class="section-title" style="margin-bottom:0">&#128279; Omium Trace Spans</div>
      <span class="omium-badge" id="omium-count">0 spans</span>
    </div>
    <div id="omium-spans-container">
      <div class="empty-state" style="padding:24px"><div class="empty-text" style="font-size:12px">No spans recorded yet. Run the pipeline to see traces.</div></div>
    </div>
  </div>
</div>
<script>
const SEVERITY_EMOJI = {P0:"&#128308;",P1:"&#128992;",P2:"&#128993;",P3:"&#9898;"};
const AGENT_COLORS = {signal:"#00BCD4",investigator:"#7C4DFF",fix:"#FF6D00",comms:"#00BFA5",runbook:"#F50057"};

function getConfidenceClass(c){if(c>=0.82)return"confidence-high";if(c>=0.60)return"confidence-mid";return"confidence-low"}
function getConfidenceColor(c){if(c>=0.82)return"#4CAF50";if(c>=0.60)return"#FFB300";return"#EF5350"}
function formatElapsed(createdAt){
  if(!createdAt)return"—";
  const secs=Math.floor((new Date()-new Date(createdAt))/1000);
  if(secs<60)return secs+"s";return Math.floor(secs/60)+"m "+(secs%60)+"s";
}

// ── GitHub OAuth Status ───────────────────────────────────────
async function refreshGitHubStatus(){
  try{
    const r=await fetch("/auth/github/status").then(r=>r.json());
    const card=document.getElementById("gh-oauth-card");
    const title=document.getElementById("gh-card-title");
    const sub=document.getElementById("gh-card-subtitle");
    const action=document.getElementById("gh-card-action");
    const navBadge=document.getElementById("gh-nav-badge");
    const navUser=document.getElementById("gh-nav-user");
    const connectBtn=document.getElementById("gh-connect-btn");

    if(r.authenticated){
      title.textContent="GitHub Connected";
      sub.innerHTML=`Authenticated as <strong style="color:#e6edf3">@${r.user}</strong>${r.name?" ("+r.name+")":""} &mdash; PR creation &amp; blame active`;
      action.innerHTML=`<span style="display:flex;align-items:center;gap:8px;padding:6px 14px;border-radius:20px;background:rgba(63,185,80,0.12);border:1px solid rgba(63,185,80,0.25);font-size:12px;font-weight:600;color:#3fb950"><svg width="12" height="12" viewBox="0 0 16 16" fill="#3fb950"><path d="M13.78 4.22a.75.75 0 010 1.06l-7.25 7.25a.75.75 0 01-1.06 0L2.22 9.28a.75.75 0 011.06-1.06L6 10.94l6.72-6.72a.75.75 0 011.06 0z"/></svg>Connected</span>`;
      card.style.borderColor="rgba(63,185,80,0.2)";
      navBadge.style.display="flex";
      navUser.textContent="@"+r.user;
      connectBtn.style.display="none";
    } else {
      title.textContent="GitHub Not Connected";
      sub.textContent="Connect to enable PR creation, git blame, and deploy tracking";
      action.innerHTML=`<a href="/auth/github" style="display:inline-flex;align-items:center;gap:8px;padding:8px 18px;border-radius:8px;background:#238636;color:#fff;text-decoration:none;font-size:13px;font-weight:600;transition:all .2s"><svg width="14" height="14" viewBox="0 0 16 16" fill="currentColor"><path d="M8 0C3.58 0 0 3.58 0 8c0 3.54 2.29 6.53 5.47 7.59.4.07.55-.17.55-.38 0-.19-.01-.82-.01-1.49-2.01.37-2.53-.49-2.69-.94-.09-.23-.48-.94-.82-1.13-.28-.15-.68-.52-.01-.53.63-.01 1.08.58 1.23.82.72 1.21 1.87.87 2.33.66.07-.52.28-.87.51-1.07-1.78-.2-3.64-.89-3.64-3.95 0-.87.31-1.59.82-2.15-.08-.2-.36-1.02.08-2.12 0 0 .67-.21 2.2.82.64-.18 1.32-.27 2-.27.68 0 1.36.09 2 .27 1.53-1.04 2.2-.82 2.2-.82.44 1.1.16 1.92.08 2.12.51.56.82 1.27.82 2.15 0 3.07-1.87 3.75-3.65 3.95.29.25.54.73.54 1.48 0 1.07-.01 1.93-.01 2.2 0 .21.15.46.55.38A8.013 8.013 0 0016 8c0-4.42-3.58-8-8-8z"/></svg>Connect GitHub</a>`;
      navBadge.style.display="none";
      connectBtn.style.display="flex";
    }
  } catch(e){ /* server not running */ }
}

// ── Omium Spans ───────────────────────────────────────────────
async function refreshSpans(){
  try{
    const r=await fetch("/api/spans?limit=50").then(r=>r.json());
    const spans=r.spans||[];
    const container=document.getElementById("omium-spans-container");
    document.getElementById("omium-count").textContent=spans.length+" spans";
    if(!spans.length){
      container.innerHTML=\'<div class="empty-state" style="padding:24px"><div class="empty-text" style="font-size:12px">No spans recorded yet. Run the pipeline to see traces.</div></div>\';
      return;
    }
    // Find max duration for bar scaling
    const maxMs=Math.max(...spans.map(s=>s.duration_ms||0),1);
    let html="";
    spans.forEach(s=>{
      const pct=Math.min(100,((s.duration_ms||0)/maxMs)*100).toFixed(1);
      const isOk=s.status==="ok";
      const agent=s.agent||"";
      const conf=s.confidence!=null?` &bull; conf <strong>${(s.confidence*100).toFixed(0)}%</strong>`:"";
      const indent=s.parent_id?"margin-left:20px;border-left:2px solid rgba(0,188,212,0.15);padding-left:12px":"";
      html+=`<div class="span-row" style="${indent}">`;
      html+=`<span class="span-name">${s.span_name}</span>`;
      html+=`<span class="span-agent">${agent}</span>`;
      html+=`<div class="span-bar-wrap"><div class="span-bar ${isOk?"span-bar-ok":"span-bar-error"}" style="width:${pct}%"></div></div>`;
      html+=`<span class="span-ms">${(s.duration_ms||0).toFixed(0)}ms</span>`;
      html+=`<span class="${isOk?"span-status-ok":"span-status-error"}">${isOk?"OK":"ERR"}</span>`;
      if(conf)html+=`<span style="font-size:10px;color:var(--text-dim)">${conf}</span>`;
      html+="</div>";
    });
    container.innerHTML=html;
  } catch(e){}
}

// ── Active Incident Cards ─────────────────────────────────────
function renderActiveCards(states){
  const container=document.getElementById("active-cards");
  if(!states||!states.length){
    container.innerHTML=\'<div class="empty-state"><div class="empty-icon">&#128737;</div><div class="empty-text">No active investigations. All systems nominal.</div></div>\';
    return;
  }
  const grouped={};
  states.forEach(s=>{
    const iid=s.incident_id;
    if(!grouped[iid])grouped[iid]={agents:[],severity:s.severity||"P3",created:s.incident_created_at};
    grouped[iid].agents.push(s);
  });
  let html="";
  Object.entries(grouped).forEach(([iid,data])=>{
    const latest=data.agents.sort((a,b)=>new Date(b.updated_at)-new Date(a.updated_at))[0];
    const sev=data.severity||"P3";
    const conf=latest.confidence||0;
    const hypo=latest.hypothesis||"Analyzing...";
    const step=latest.current_step||"";
    const tool=latest.last_tool_call||"";
    const agentName=latest.agent_name||"";
    const elapsed=formatElapsed(data.created);
    const confPct=(conf*100).toFixed(0);
    html+=`<div class="card">
      <div class="card-header">
        <div><span class="incident-id">${iid.substring(0,8)}</span></div>
        <div style="display:flex;align-items:center;gap:10px">
          <span class="timer">&#9201; ${elapsed}</span>
          <span class="severity-badge severity-${sev}">${SEVERITY_EMOJI[sev]||""} ${sev}</span>
        </div>
      </div>
      <div class="agent-row">
        ${["signal","investigator","fix","comms","runbook"].map(a=>`<span class="agent-pill${a===agentName?" active":""}">${a}</span>`).join("")}
        ${tool?`<span class="tool-pill">${tool}</span>`:""}
        ${step?`<span class="tool-pill">${step}</span>`:""}
      </div>
      <div class="hypothesis">${hypo}</div>
      <div class="confidence-container">
        <div class="confidence-header">
          <span class="confidence-label">Confidence</span>
          <span class="confidence-value" style="color:${getConfidenceColor(conf)}">${confPct}%</span>
        </div>
        <div class="confidence-bar"><div class="confidence-fill ${getConfidenceClass(conf)}" style="width:${confPct}%"></div></div>
      </div>
    </div>`;
  });
  container.innerHTML=html;
}

function renderResolved(incidents){
  const container=document.getElementById("resolved-rail");
  if(!incidents||!incidents.length){
    container.innerHTML=\'<div class="empty-state" style="padding:30px"><div class="empty-text" style="font-size:12px">No resolved incidents yet.</div></div>\';
    return;
  }
  let html="";
  incidents.forEach(inc=>{
    const iid=(inc.id||"").substring(0,8);
    const hypo=inc.hypothesis||"Resolved";
    const prUrl=inc.pr_url||"";
    const resolvedAt=inc.resolved_at?new Date(inc.resolved_at).toLocaleString():"";
    const sev=inc.severity||"P3";
    html+=`<div class="resolved-card">
      <div class="resolved-left">
        <span class="resolved-badge">RESOLVED</span>
        <span class="severity-badge severity-${sev}" style="font-size:9px;padding:2px 6px">${sev}</span>
        <span class="resolved-id">${iid}</span>
        <span class="resolved-hypothesis">${hypo}</span>
      </div>
      <div class="resolved-right">
        <span class="resolved-time">${resolvedAt}</span>
        ${prUrl?`<a href="${prUrl}" target="_blank" class="pr-link">View PR &rarr;</a>`:""}
      </div>
    </div>`;
  });
  container.innerHTML=html;
}

async function refresh(){
  try{
    const [statesRes,incidentsRes,statsRes]=await Promise.all([
      fetch("/api/states").then(r=>r.json()),
      fetch("/api/incidents").then(r=>r.json()),
      fetch("/api/stats").then(r=>r.json())
    ]);
    renderActiveCards(statesRes.states||[]);
    const resolved=(incidentsRes.incidents||[]).filter(i=>i.status==="resolved").slice(0,5);
    renderResolved(resolved);
    const stats=statsRes.stats||{};
    document.getElementById("active-count").textContent=stats.active_count||0;
    document.getElementById("resolved-count").textContent=stats.resolved_count||0;
    const avgConf=stats.avg_confidence;
    document.getElementById("avg-confidence").textContent=avgConf?(avgConf*100).toFixed(0)+"%":"—";
    document.getElementById("status-dot").style.background=(stats.active_count>0)?"#FFB300":"#4CAF50";
  } catch(e){console.error("Dashboard refresh error:",e)}
}

// Boot
refresh();
refreshGitHubStatus();
refreshSpans();
setInterval(refresh,3000);
setInterval(refreshSpans,5000);
setInterval(refreshGitHubStatus,15000);

// ── SSE Real-time Alerts ──────────────────────────────────────
function showToast(alert){
  const sev=alert.severity_hint||"";
  const isError=["P0","P1"].includes(sev)||alert.error_type&&alert.error_type!=="unknown";
  const icon=isError?"&#x26A0;":"&#128204;";
  const title=alert.error_type||"New Incident";
  const msg=(alert.message||"").substring(0,120)+(alert.message&&alert.message.length>120?"...":"");
  const time=new Date().toLocaleTimeString();
  const id="toast-"+Date.now();

  const el=document.createElement("div");
  el.className="toast"+(isError?" toast-error":"");
  el.id=id;
  el.innerHTML=`<div class="toast-icon">${icon}</div>
    <div class="toast-body">
      <div class="toast-title">${title} &mdash; ${alert.source||"github"}</div>
      <div class="toast-msg">${msg}</div>
      <div class="toast-time">${time} &bull; <a href="/dashboard" style="color:var(--accent)">View #${(alert.incident_id||"").substring(0,8)}</a></div>
    </div>`;

  const container=document.getElementById("toast-container");
  container.prepend(el);

  // Auto-dismiss after 8s
  setTimeout(()=>{
    el.style.animation="toast-out .3s ease forwards";
    setTimeout(()=>el.remove(),300);
  },8000);
}

(function connectSSE(){
  const es=new EventSource("/api/alerts");
  es.onmessage=(e)=>{
    try{
      const data=JSON.parse(e.data);
      if(data.type==="heartbeat"||data.type==="connected")return;
      showToast(data);
      // Immediate refresh to pick up new incident card
      setTimeout(refresh,500);
    }catch(err){}
  };
  es.onerror=()=>{
    // Reconnect after 5s on error
    es.close();
    setTimeout(connectSSE,5000);
  };
})();
</script>
</body>
</html>'''
