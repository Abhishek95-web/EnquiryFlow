"use strict";
const unresolved = r => r.ticket !== "resolved";
const overdue = r => unresolved(r) && !r.responded_at && Date.parse(r.due_at) <= Date.now();
const ticketName = {open:"Open",in_progress:"In progress",resolved:"Resolved"};
const ticketBadge = r => overdue(r) ? badge("Overdue","urgent") : badge(ticketName[r.ticket],r.ticket);

function ticketControls(r) {
  const buttons = unresolved(r) ? [["resolved","Resolve"]] : [["open","Reopen"]];
  if(r.ticket==="open") buttons.unshift(["in_progress","Start work"]);
  if(unresolved(r) && r.status==="approved" && !r.responded_at && r.gmail_send!=="pending") buttons.unshift(["responded","Record reply"]);
  $(".meta").insertAdjacentHTML("afterend",`
    <div class="tools ticket">${badge(ticketName[r.ticket],r.ticket)}
      <span id="deadline"></span>
      ${r.status==="processing"?"":buttons.map(([k,v])=>`<button class="subtle" data-ticket="${k}">${v}</button>`).join("")}
    </div>
    ${r.history.length>1?`<details class="reference"><summary>Conversation · ${r.history.length} messages</summary>
      ${r.history.map(m=>`<article class="${m.id===r.id?"current":""}"><small>${e(fmt(m.created_at))}${m.id===r.id?" · Current message":""}</small><br><strong>${e(m.subject)}</strong>
        <p>${e(m.message)}</p>${m.status==="approved"?`<b>${m.responded_at?"Reply recorded · approved text":"Approved draft"}</b><p>${e(m.draft)}</p>`:""}</article>`).join("")}</details>`:""}
    ${r.history.length<=1 && customerMessage(r)!==r.message?`<details class="reference"><summary>Conversation · Original email</summary><p>${e(r.message)}</p></details>`:""}
    <details class="reference"><summary>Services &amp; FAQs</summary><p>${e(policies.services)}</p><p>${e(policies.faqs)}</p></details>`);
  updateDeadline(r);
  document.querySelectorAll("[data-ticket]").forEach(b=>b.onclick=()=>{
    const next=b.dataset.ticket;
    if(next==="responded"&&!confirm("Confirm you already replied outside EnquiryFlow. This records the first response time now."))return;
    action(r,"ticket",{action:next,revision:r.revision},"Ticket updated.");
  });
  if(r.gmail_id && r.status!=="processing") gmailActions(r);
}

function gmailActions(r){
  const hint=$(".draft-section .action-row small");
  if(r.gmail_send==="unknown" && r.responded_at){
    hint.textContent="Reply manually verified · "+fmt(r.responded_at);
    return;
  }
  if(r.gmail_send) {
    hint.textContent=["unknown","pending"].includes(r.gmail_send)?"Sending unconfirmed. Check Gmail Sent before taking further action.":"Sent via Gmail · "+fmt(r.responded_at);
    return;
  }
  if(r.responded_at || !unresolved(r)){hint.textContent=r.responded_at?"Reply recorded.":"Reopen to reply.";return;}
  if(!r.message_id){hint.textContent="Missing Message-ID. Use manual export.";return;}
  if(["pending","unknown"].includes(r.gmail_draft)){hint.textContent="Draft unconfirmed. Check Gmail Drafts.";return;}
  const controls=$(".draft-section .actions");
  if($("#approve")) {
    $("#approve").textContent="Approve locally";
    $("#approve").className="subtle";
  }
  hint.textContent=r.gmail_draft?"Draft saved in Gmail.":"Review the recipient and response.";
  if(!r.gmail_draft){
    controls.insertAdjacentHTML("beforeend",'<button class="subtle" id="gmail-draft">Confirm draft</button>');
    $("#gmail-draft").onclick=()=>reviewReply(r,false);
  }
  controls.insertAdjacentHTML("beforeend",'<button class="primary" id="gmail-send">Send email</button>');
  $("#gmail-send").onclick=()=>reviewReply(r,true);
}

function reviewReply(r,sending){
  const draft=$("#draft").value.trim();
  if(!draft){notify("Draft cannot be empty.",true);return;}
  const subject=/^re:/i.test(r.subject)?r.subject:"Re: "+r.subject;
  const body=panel(sending?"Send this email?":"Save this Gmail draft?");
  body.innerHTML=`<p>From <strong>${e(r.gmail_account)}</strong><br>To <strong>${e(r.email)}</strong></p>
    <strong>${e(subject)}</strong><div class="reply-preview">${e(draft)}</div>
    <p class="muted">${sending?"Confirming approves and sends this exact text now.":"Confirming approves this reply and saves it in Gmail without sending."}
    ${r.gmail_draft?"This replaces any edits made to the draft in Gmail.":""}</p>
    <div class="dialog-actions"><button id="cancel-reply" class="subtle">Cancel</button>
    <button id="confirm-reply" class="primary">${sending?"Send now":"Save draft"}</button></div>`;
  $("#cancel-reply").onclick=()=>$("#operations").close();
  $("#cancel-reply").focus();
  $("#confirm-reply").onclick=()=>{
    $("#operations").close();
    action(r,"gmail-reply",{revision:r.revision,draft,recipient:r.email,account:r.gmail_account,
      confirmation:sending?"send_now":"save_draft"},sending?"Gmail accepted the reply.":"Draft saved in Gmail. No email sent.");
  };
}

function updateDeadline(r){
  const node=$("#deadline");
  if(!node||!r)return;
  node.textContent=r.responded_at?"Reply recorded "+fmt(r.responded_at):
    !unresolved(r)?"Closed without recorded reply":r.due_at?(overdue(r)?"Overdue since ":"Due ")+fmt(r.due_at):"";
  node.className=overdue(r)?"late":"muted";
}

function panel(title) {
  $("#op-title").textContent=title;
  $("#op-error").hidden=true;
  const body=document.createElement("div");
  body.id="op-body";body.textContent="Loading…";
  $("#op-body").replaceWith(body);
  $("#operations").showModal();
  $("#operations").scrollTop=0;
  return body;
}
function opError(x,body){
  if(!body.isConnected || !$("#operations").open)return;
  if(!body.children.length)body.textContent="";
  $("#op-error").hidden=false;
  $("#op-error").textContent=x.message;
  $("#op-error").scrollIntoView({block:"nearest"});
}

async function editSettings(){
  const body=panel("Business settings");
  try {
    const cfg=await api("/api/settings");
    if(!body.isConnected)return;
    const field=(label,name,value)=>`<label>${e(label)}<textarea name="${name}" rows="3" required maxlength="2000">${e(value)}</textarea></label>`;
    body.innerHTML=`<form id="settings-form">
      <p class="muted">New classifications and corrections use these templates and deadlines. Review existing drafts separately.</p>
      <label>Business name<input name="business" required maxlength="100" value="${e(cfg.business)}"></label>
      ${field("Services","services",cfg.services)}${field("FAQs","faqs",cfg.faqs)}
      <h3>Response targets in minutes</h3>
      <div class="targets">${["normal","high","urgent"].map(k=>`<label>${k}<input type="number" name="${k}" min="1" max="43200" required value="${cfg[k]}"></label>`).join("")}</div>
      <h3>Policies and reply templates</h3>
      ${Object.entries(cfg.categories).map(([k,p])=>`<details class="reference"><summary>${e(labels[k])}</summary>
        ${field("Policy facts",k+"_facts",p.facts)}${field("Response body",k+"_draft",p.draft)}</details>`).join("")}
      <div class="dialog-actions"><button class="primary">Save settings</button></div></form>`;
    $("#settings-form").onsubmit=async ev=>{
      ev.preventDefault();
      const submit=ev.currentTarget.querySelector("button");
      if(submit.disabled)return;
      submit.disabled=true;submit.textContent="Saving…";
      const fields=new FormData(ev.currentTarget);
      for(const k of ["business","services","faqs"])cfg[k]=fields.get(k);
      for(const k of ["normal","high","urgent"])cfg[k]=Number(fields.get(k));
      for(const [k,p] of Object.entries(cfg.categories))for(const f of ["facts","draft"])p[f]=fields.get(k+"_"+f);
      try{
        await api("/api/settings",{method:"PUT",body:JSON.stringify(cfg)});
        if(body.isConnected)$("#operations").close();
        notify("Business settings saved.");await refresh();
      }catch(x){opError(x,body);}
      finally{submit.disabled=false;submit.textContent="Save settings";}
    };
  }catch(x){opError(x,body);}
}

async function analyticsPanel(){
  const body=panel("Operations analytics");
  try{
    const a=await api("/api/analytics");
    const metrics=[["Unresolved",a.unresolved],["Overdue",a.overdue],["Classification corrections",a.corrections],
      ["Mean first reply",a.responses?a.mean_response_minutes+" min":"—"]];
    body.innerHTML=`<div class="eval-grid">${metrics.map(([k,v])=>`<div><small>${k}</small><strong>${v}</strong></div>`).join("")}</div>
      <p class="muted">Time from intake to Gmail acceptance or manual confirmation · ${a.responses} recorded ${a.responses===1?"reply":"replies"}</p>
      <h3>Current category distribution</h3><div class="eval-table">
      ${Object.entries(a.categories).map(([k,v])=>`<div><span>${e(labels[k]||"Pending")}</span><span>${v}</span></div>`).join("")}</div>
      <h3>Recent workspace activity</h3>${a.events.map(x=>`<div class="activity-row"><time>${e(fmt(x.at))}</time><strong>${e(x.event.replaceAll("_"," "))}</strong> · ${e(x.detail)}</div>`).join("")||'<p class="muted">No settings changes or mailbox activity yet.</p>'}`;
  }catch(x){opError(x,body);}
}

async function gmailPanel(){
  const body=panel("Gmail");
  try{
    const g=await api("/api/gmail/status");
    if(!body.isConnected)return;
    setConnection(g.connected);
    const canSetup=!g.connected&&!g.environment&&!g.error;
    const setupForm=`<form id="gmail-setup">
      <label>Gmail address<input type="email" name="account" autocomplete="off" required maxlength="254"
         placeholder="name@example.test" value="${e(g.account)}"></label>
      <p class="muted">Select the Desktop app OAuth JSON downloaded from Google Cloud. Keep the original outside the project. The file opens on this computer and stays out of the browser.</p>
      <button class="primary" type="submit">Choose JSON and save</button>
      <p class="muted" id="picker-status" role="status">After saving, select Connect Gmail to review Google’s permissions.</p>
      </form>`;
    body.innerHTML=`<div class="tools">${badge(g.connected?"Connected":g.configured?"Disconnected":"Setup required",g.connected?"approved":"review")}
        <strong>${e(g.account)}</strong></div>
      ${g.error?`<p class="error">${e(g.error)}</p>`:""}
      ${g.environment?'<p class="muted">Configured by the server environment.</p>':""}
      ${g.configured?`<p class="muted">Sync reads recent mail. Only Send now sends a reply. Disconnect clears saved tokens and keeps your mailbox settings.</p>
      <div class="tools">${g.connected?'<button class="primary" id="gmail-sync">Sync Gmail</button><button class="subtle" id="disconnect">Disconnect</button>':'<button class="primary" id="connect">Connect Gmail</button>'}</div>`:""}
      ${canSetup?(g.configured?`<details class="reference"><summary>Change account or OAuth client</summary>${setupForm}</details>`:setupForm):""}`;
    const post=(path,data={})=>api("/api/gmail/"+path,{method:"POST",body:JSON.stringify(data)});
    const form=body.querySelector("#gmail-setup");
    if(form)form.onsubmit=async event=>{
      event.preventDefault();
      const button=form.querySelector("button");
      if(button.disabled)return;
      button.disabled=true;
      $("#op-error").hidden=true;
      const hint=form.querySelector("#picker-status");
      hint.textContent="Choose the JSON in the desktop file picker. It may be behind this window.";
      try{
        await post("setup",{account:form.elements.account.value.trim()});
        if(body.isConnected && $("#operations").open)await gmailPanel();
      }catch(x){hint.textContent="Your previous settings were kept.";opError(x,body);}
      finally{button.disabled=false;}
    };
    body.onclick=async ev=>{
      const b=ev.target.closest("button");
      if(!b || b.form)return;
      b.disabled=true;
      try{
        if(b.id==="connect"){location.assign((await post("connect")).url);return;}
        if(b.id==="disconnect"){await post("disconnect");setConnection(false);notify("Disconnected locally.");}
        if(b.id==="gmail-sync")syncInbox(false);
        if(body.isConnected)$("#operations").close();
      }catch(x){opError(x,body);}
      finally{b.disabled=false;}
    };
  }catch(x){opError(x,body);}
}

let syncing=false;
function setConnection(connected){
  $("#gmail-tools").hidden=!connected;
  $("#gmail").classList.toggle("connected",connected);
  $("#gmail").title=connected?"Gmail connected":"Gmail connection settings";
  if(!connected){$("#auto-sync").checked=false;$("#sync-status").textContent="";}
}

function allowSync(repeat){
  return confirm("Store the latest 10 Gmail inbox messages locally"+(repeat?" every minute while this dashboard is visible":"")+"? Only use authorized test mail. An external AI provider, if configured, may receive subject and text.");
}

async function syncInbox(automatic){
  if(syncing || (automatic && (document.hidden || !$("#auto-sync").checked)))return;
  if(!automatic && !allowSync(false))return;
  const status=$("#sync-status");
  syncing=true;
  $("#sync-now").disabled=true;
  status.textContent="Syncing…";
  try{
    const result=await api("/api/gmail/sync",{method:"POST",body:JSON.stringify({limit:10})});
    const seq=refreshSequence;
    const data=await api("/api/enquiries");
    if(seq===refreshSequence && !busy){
      records=data;
      await applyFilter();
    }
    status.textContent=`${new Date().toLocaleTimeString()} · ${result.imported} new · ${result.duplicates} duplicate${result.duplicates===1?"":"s"} · ${result.rejected} rejected · ${result.skipped} skipped`;
  }catch(x){
    $("#auto-sync").checked=false;
    status.textContent="Sync paused. "+x.message;
    api("/api/gmail/status").then(g=>setConnection(g.connected)).catch(()=>{});
    notify(status.textContent,true);
  }finally{syncing=false;$("#sync-now").disabled=false;}
}

function setupOperations(){
  api("/api/gmail/status").then(g=>setConnection(g.connected)).catch(()=>setConnection(false));
  $("#sync-now").onclick=()=>syncInbox(false);
  $("#auto-sync").onchange=event=>{
    if(!event.target.checked)return;
    if(!allowSync(true)){event.target.checked=false;return;}
    syncInbox(true);
  };
  setInterval(()=>syncInbox(true),60000);
  document.addEventListener("visibilitychange",()=>syncInbox(true));
  Object.assign(names,{unresolved:"Unresolved",overdue:"Overdue"});
  $("#op-close").onclick=()=>$("#operations").close();
  $("#analytics").onclick=analyticsPanel;
  $("#settings").onclick=editSettings;
  $("#gmail").onclick=gmailPanel;
  const result=new URLSearchParams(location.search).get("gmail");
  if(result){
    notify(result==="connected"?"Gmail connected. Open Gmail to sync.":result==="storage"?"Could not save Gmail access. Check secure storage and reconnect.":"Consent failed. Check the account and permissions.",result!=="connected");
    history.replaceState(null,"","/");
  }
  setInterval(()=>{applyFilter();updateDeadline(records.find(r=>r.id===selected));},30000);
}
