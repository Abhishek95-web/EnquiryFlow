"use strict";
const $ = (s) => document.querySelector(s);
const labels = {booking:"Booking",pricing:"Pricing",status:"Job status",cancellation:"Cancellation",billing:"Billing / refund",complaint:"Complaint",safety:"Safety concern",other:"Unclear / other"};
const statuses = {ready:"Ready for approval",review:"Needs attention",approved:"Approved",processing:"Processing"};
const names = {all:"All enquiries",ready:"Ready for approval",review:"Needs attention",approved:"Approved"};
let llmConfigured=false, policies={}, records=[], selected=null, filter="all", detailSequence=0, refreshSequence=0, requestId=null, busy=false;
const escapeHtml = (value) => String(value ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const e = escapeHtml;
// Only shorten the display. Conversation keeps the original email, including quotes.
function customerMessage(r) {
  if (!["gmail","imap","email_file"].includes(r.channel)) return r.message;
  const lines = r.message.trimEnd().split(/\r?\n/);
  if (!/^\s*>/.test(lines.at(-1))) return r.message;
  // Stop at any inline answer. Gmail may wrap the attribution over several lines.
  while (lines.length && /^\s*(?:>|$)/.test(lines.at(-1))) lines.pop();
  const before = lines.join("\n");
  const latest = before.replace(/(?:^|\n)[ \t]*On [^\n]+(?:\n[^\n]+){0,2}\s+wrote:$/i,"");
  return latest.trimEnd() || r.message;
}
// Keep unsaved replies in this tab only, keyed to their original server text.
const edits=new Map();
let noticeTimer;
const fmt = date => new Date(date).toLocaleString([], {month:"short",day:"numeric",hour:"2-digit",minute:"2-digit"});
const badge = (text, type="") => `<span class="badge ${e(type)}">${e(text)}</span>`;
const channel = r => ({manual:"Manual",email_file:"Email file",imap:"IMAP email",gmail:"Gmail"}[r.channel]||"Manual");
const stateBadge = r => badge(statuses[r.status]||r.status,r.status);
const engine = r => ({rules:"Policy rules",local_ml:"Offline ML",llm:"AI classifier",fallback:"Fallback mode",operator:"Operator corrected"}[r.source] || "Pending");
async function api(path, options={}) {
  let response;
  try{response=await fetch(path,{...options,headers:{"Content-Type":"application/json",...options.headers}});}
  catch{throw Error(path.endsWith("/gmail-reply")?"Connection lost. Check Gmail Sent and Drafts before taking further action.":"Cannot reach EnquiryFlow. Check the local server and refresh.");}
  let result;
  try {result=await response.json();} catch {throw Error("Server returned an unreadable response.");}
  if (!response.ok) {
    throw Error(typeof result.detail==="string"?result.detail:Array.isArray(result.detail)?result.detail.map(x=>x.msg).join("; "):"Request failed.");
  }
  return result;
}
function notify(message,error=false){
  const node=$("#notice");
  clearTimeout(noticeTimer);
  node.hidden=false;node.className=error?"error":"";node.querySelector("span").textContent=message;
  if(!error)noticeTimer=setTimeout(()=>node.hidden=true,6000);
}
$("#notice button").onclick=()=>$("#notice").hidden=true;
function renderList(){
  const counts = {all:records.length,ready:0,review:0,approved:0,unresolved:records.filter(unresolved).length,overdue:records.filter(overdue).length};
  $("#alerts").textContent=counts.overdue ? counts.overdue+" overdue · Check response deadlines" : "";
  records.forEach(r=>{if(r.status in counts) counts[r.status]++;});
  for(const key in counts) $("#nav-"+key).textContent=counts[key];
  $("#total").textContent=counts.all;
  for(const key of ["ready","review","approved"]) $("#"+key).textContent=counts[key];
  $("#filter-title").textContent=names[filter];
  const term=$("#search").value.toLowerCase().trim();
  const visible=records.filter(r=>(filter==="all"||r.status===filter||(filter==="overdue"&&overdue(r))||(filter==="unresolved"&&unresolved(r)))&&[r.customer,r.email,r.subject,r.message,labels[r.category],...(r.secondary||[]).map(k=>labels[k]),channel(r),ticketName[r.ticket]].join(" ").toLowerCase().includes(term));
  $("#shown").textContent=visible.length+" shown";
  $("#enquiry-list").innerHTML=visible.length?visible.map(r=>`<button class="enquiry-item ${r.id===selected?"selected":""}" data-id="${e(r.id)}" aria-pressed="${r.id===selected}">
  <div class="item-top"><span class="customer">${e(r.customer)}</span><time class="date">${e(fmt(r.created_at))}</time></div>
  <div class="subject">${e(r.subject)}</div><div class="preview">${e(customerMessage(r))}</div>
  <div class="tags">${stateBadge(r)}${r.category?badge(labels[r.category]):""}${r.priority==="urgent"?badge("Urgent","urgent"):""}${ticketBadge(r)}</div></button>`).join(""):`<div class="empty-small">${!records.length?"<strong>No enquiries yet</strong>Import an email or create a new enquiry.":term?"<strong>No matching enquiries</strong>Try another search or clear the search field.":"<strong>No enquiries in this view</strong>Choose All enquiries to view the inbox."}</div>`;
  return visible;
}
function applyFilter(){
  const visible=renderList();
  if(visible.some(r=>r.id===selected))return;
  if(visible.length)return select(visible[0].id);
  ++detailSequence;selected=null;renderDetail(null);
}
function renderDetail(r){
  const d=$("#detail");
  d.setAttribute("aria-busy","false");
  if(!r){d.innerHTML='<div class="empty"><span class="empty-icon">▤</span><h2>No enquiry selected</h2><p>Choose an enquiry to see its classification, customer message and draft response.</p></div>';return;}
  const canApprove=["ready","review"].includes(r.status);
  const canRetry=(r.source==="fallback"&&r.status==="review")||(r.status==="processing"&&Date.now()-Date.parse(r.updated_at)>60000);
  d.innerHTML=`<div class="detail-top"><h2>${e(r.subject)}</h2>${stateBadge(r)}</div>
  <p class="meta">${e(r.customer)} · ${e(r.email)} · ${e(fmt(r.created_at))} · ${e(channel(r))}</p>
  <p class="section-label">Customer message</p><div class="message">${e(customerMessage(r))}</div>
  <section class="decision"><div class="decision-head"><h3><span class="spark">✦</span> Classification</h3>${badge(engine(r),r.source==="fallback"?"fallback":"")}</div>
  <div class="decision-grid"><div><small>Intent</small><strong>${e(labels[r.category]||"Pending")}</strong></div><div><small>Assigned queue</small><strong>${e(r.queue||"Pending")}</strong></div><div><small>Priority</small>${badge(r.priority||"Pending",r.priority||"")}</div><div><small>Certainty</small><strong>${e(r.certainty||"Pending")}</strong></div></div>
  <p class="reason">${e(r.explanation||"Classification is in progress. Refresh to check the status.")}${r.processing_ms!=null?" · "+e(r.processing_ms.toFixed(1))+" ms classification time":""}</p>
  ${canApprove?`<details class="correction"><summary>Correct classification</summary><form id="correct-form"><label>Intent<select name="category">${Object.entries(labels).map(([key,label])=>`<option value="${e(key)}" ${key===r.category?"selected":""}>${e(label)}</option>`).join("")}</select></label><label>Reason for correction<input name="reason" required minlength="3" maxlength="300" placeholder="Explain what the customer actually needs"></label><button type="submit" class="subtle">Apply correction & regenerate draft</button></form></details>`:""}
  </section>
  <section class="draft-section"><div class="draft-head"><h3 class="section-label">Response draft</h3>${badge(r.status==="approved"?"Operator approved":r.policy_ref?"Policy "+r.policy_ref:"Policy-based")}</div>
  ${r.policy_ref?`<details class="policy-details"><summary>Source policy · ${e(r.policy_ref)} · v${e(r.policy_version||"unknown")}</summary><p>${r.policy_version===policies.version?e(policies.categories?.[r.category]?.facts||"Policy reference unavailable"):"This draft refers to an earlier policy version; verify before using."}</p></details>`:""}
  <textarea id="draft" class="draft-box" aria-label="Response draft" maxlength="4000" ${canApprove?"":"readonly"}>${e(r.draft)}</textarea>
  ${r.status==="review"?'<p class="live-note">Review classification and response carefully before approving. No message is sent automatically.</p>':""}
  <div class="action-row"><small>${canApprove?"You can edit this draft.":r.status==="approved"?"Saved for manual sending. Verify recipient.":"Waiting for classification."}</small><div class="actions">${canRetry?'<button class="subtle" id="retry">Retry classification</button>':""}${canApprove?'<button class="primary" id="approve">Approve draft</button>':""}${r.status==="approved"?`<button class="subtle" id="copy-draft">Copy draft</button><a class="subtle export-link" href="/api/enquiries/${e(r.id)}/reply.eml" download>Export .eml</a>`:""}</div></div></section>
  <section class="audit"><h3>Activity</h3>${(r.audit||[]).map(a=>`<div class="audit-entry"><span class="audit-dot"></span><div><strong>${e(a.event)}</strong><p>${e(a.detail)}</p></div><time>${e(fmt(a.at))}</time></div>`).join("")}</section>`;
  if(canApprove){
    const input=$("#draft"),edit=edits.get(r.id);
    if(edit && edit.original===r.draft && edit.category===r.category)input.value=edit.text;
    else edits.delete(r.id);
    input.oninput=()=>{
      if(input.value===r.draft)edits.delete(r.id);
      else edits.set(r.id,{original:r.draft,category:r.category,text:input.value});
    };
  }else edits.delete(r.id);
  if(r.secondary?.length || Object.keys(r.details||{}).length){
    const terms={earliest:"Earliest appointment requested",reference:"Reference supplied",area:"Service area supplied",refund:"Refund requested",warranty:"Check warranty terms"};
    const facts=Object.entries(r.details).map(([key,value])=>terms[key]||key.replaceAll("_"," ")+": "+value);
    $(".decision .reason").insertAdjacentHTML("beforebegin",
      `<div class="tags">${(r.secondary||[]).map(k=>badge("Also · "+labels[k])).join("")}</div>
       ${facts.length?`<p class="reason">${e(facts.join(" · "))}</p>`:""}`);
  }
  ticketControls(r);
  if($("#correct-form")) $("#correct-form").addEventListener("submit",async event=>{
    event.preventDefault();
    const values=Object.fromEntries(new FormData(event.currentTarget));
    if(!confirm("Replace the current draft with the corrected intent's approved policy?"))return;
    await action(r,"correct",{...values,revision:r.revision},"Classification corrected. Review the regenerated draft before approval.");
  });
  if($("#approve")) $("#approve").addEventListener("click",async()=>{
    const draft=$("#draft").value.trim();
    if(!draft){notify("Draft cannot be empty.",true);return;}
    if(r.status==="review"&&!confirm("Confirm that you reviewed the enquiry, its routing and the response draft. Approval does not send a message.")) return;
    await action(r,"approve",{draft,revision:r.revision},"Draft approved. No email has been sent.");
  });
  if($("#retry")) $("#retry").addEventListener("click",()=>action(r,"retry",{},"Classification retried."));
  if($("#copy-draft")) $("#copy-draft").addEventListener("click",async()=>{
    try{await navigator.clipboard.writeText(r.draft);notify("Approved draft copied.");}
    catch{ $("#draft").select();notify("Select and copy the approved draft manually.",true);}
  });
}
async function select(id, scroll=false){
  selected=id;renderList(); const seq=++detailSequence;
  const d=$("#detail");
  d.setAttribute("aria-busy","true");
  d.innerHTML='<div class="empty" role="status">Loading enquiry…</div>';
  try{const r=await api("/api/enquiries/"+encodeURIComponent(id));if(seq!==detailSequence)return;renderDetail(r);if(scroll&&window.matchMedia("(max-width:740px)").matches) d.scrollIntoView({block:"start"});}
  catch(x){if(seq===detailSequence){d.setAttribute("aria-busy","false");d.innerHTML='<div class="empty"><h2>Could not load enquiry</h2><p>Select it again or refresh the inbox.</p></div>';notify(x.message,true);}}
}
async function refresh(preferred=selected){
  const seq=++refreshSequence;
  const button=$("#refresh-button"),selection=detailSequence;
  button.disabled=true;button.textContent="Refreshing…";
  try {
    const [data,health,knowledge]=await Promise.all([api("/api/enquiries"),api("/api/health"),api("/api/policies")]);if(seq!==refreshSequence)return;
    records=data;policies=knowledge;llmConfigured=health.mode==="llm";$("#sync-button").hidden=!health.imap_configured;$("#mode-title").textContent=health.mode==="llm"?"AI classifier configured":"Offline ML + rules";
    $("#mode-description").textContent=health.mode==="llm"?"Policy-grounded replies":"No API key required";$("#mode-dot").classList.add("on");
    $(".workspace strong").textContent=knowledge.business;
    $(".workspace-avatar").textContent=knowledge.business[0];
    const visible=renderList();
    const target=visible.find(r=>r.id===(selection===detailSequence?preferred:selected))||visible[0];
    if(target)await select(target.id);else{selected=null;++detailSequence;renderDetail(null);}
  }catch(x){
    if(seq!==refreshSequence)return;
    if(!records.length){
      $("#detail").setAttribute("aria-busy","false");
      $("#detail").innerHTML='<div class="empty"><h2>Inbox unavailable</h2><p>Check the local server and use Refresh.</p></div>';
    }
    $("#mode-dot").classList.remove("on");$("#mode-title").textContent="Refresh failed";
    $("#mode-description").textContent="Check the local server";
    notify(x.message,true);
  }finally{if(seq===refreshSequence){button.disabled=false;button.textContent="↻ Refresh";}}
}
async function action(record,path,body,message){
  if(busy)return;busy=true;$("#detail").querySelectorAll("button").forEach(x=>x.disabled=true);
  try{await api("/api/enquiries/"+encodeURIComponent(record.id)+"/"+path,{method:"POST",body:JSON.stringify(body)});
    if(path!=="ticket")edits.delete(record.id);
    notify(message);await refresh(selected||record.id);
  }catch(x){notify(x.message,true);await refresh(selected||record.id);}
  finally{busy=false;$("#detail").querySelectorAll("button").forEach(x=>x.disabled=false);}
}
$("#enquiry-list").addEventListener("click",event=>{const item=event.target.closest("[data-id]");if(item)select(item.dataset.id,true);});
$(".sidebar nav").addEventListener("click",event=>{const n=event.target.closest("[data-filter]");if(!n)return;filter=n.dataset.filter;document.querySelectorAll(".nav").forEach(x=>x.classList.toggle("active",x===n));applyFilter();});
$("#search").addEventListener("input",applyFilter);
$("#refresh-button").addEventListener("click",()=>refresh());
const showAll=()=>{filter="all";$("#search").value="";document.querySelectorAll(".nav").forEach(x=>x.classList.toggle("active",x.dataset.filter==="all"));};
$("#import-button").addEventListener("click",()=>$("#import-file").click());
$("#import-file").addEventListener("change",async event=>{
  const file=event.target.files[0];
  if(!file)return;
  event.target.value="";
  if(llmConfigured&&!confirm("An external AI provider is configured. Only import authorized or fictional messages; subject and message text may be sent to that provider. Continue?"))return;
  if(file.size>1048576){notify("Maximum email size is 1 MiB.",true);return;}
  const button=$("#import-button");button.disabled=true;button.textContent="Importing…";
  try{
    const result=await api("/api/email/import",{method:"POST",headers:{"Content-Type":"message/rfc822"},body:await file.arrayBuffer()});
    showAll();await refresh(result.record.id);
    notify(result.created?"Email imported and classified.":"This email was already imported; no duplicate created.");
  }catch(x){notify(x.message,true);}
  finally{button.disabled=false;button.textContent="Import email";}
});
$("#sync-button").addEventListener("click",async()=>{
  if(!confirm("Read up to 10 recent messages from the configured support mailbox? Only use a dedicated test or authorized support inbox. If an external AI provider is configured, message text may be sent to it."))return;
  const button=$("#sync-button");button.disabled=true;button.textContent="Syncing…";
  try{const r=await api("/api/email/sync",{method:"POST",body:JSON.stringify({limit:10})});showAll();notify(`Scanned ${r.scanned}: ${r.imported} imported, ${r.duplicates} duplicate, ${r.rejected} rejected, ${r.skipped} skipped.`);await refresh(r.latest_id||selected);}
  catch(x){notify(x.message,true);}
  finally{button.disabled=false;button.textContent="Sync inbox";}
});
const evaluationDialog=$("#evaluation-dialog");
$("#evaluation-button").addEventListener("click",async()=>{
  const container=$("#evaluation-body");container.textContent="Loading evaluation…";evaluationDialog.showModal();
  try{
    const r=await api("/api/evaluation"),m=r.metrics;
    container.innerHTML=`<p class="muted">${e(r.scope)}</p>
    <div class="eval-grid">
      <div><small>Intent accuracy</small><strong>${e(m.intent_accuracy_pct)}%</strong><span>${e(m.correct_intents)} of ${e(r.cases)} correct</span></div>
      <div><small>Rules-only baseline</small><strong>${e(m.rules_only_accuracy_pct)}%</strong><span>${e(m.rules_only_correct)} of ${e(r.cases)} correct</span></div>
      <div><small>Required review recall</small><strong>${e(m.review_recall_pct)}%</strong><span>${e(m.required_review_correct)} of ${e(m.required_review_cases)} flagged</span></div>
      <div><small>Urgent safety recall</small><strong>${e(m.urgent_safety_recall_pct)}%</strong><span>${e(m.urgent_safety_correct)} of ${e(m.safety_cases)} urgent</span></div>
    </div>
    <h3>Routine draft coverage</h3><p class="muted">${e(m.routine_correct_ready)} of ${e(m.routine_cases)} routine cases correctly classified and ready for approval (the remainder are not counted as successfully automated).</p>
    <h3 class="eval-heading">Measured local processing</h3><p class="muted">Median ${e(m.api_median_ms)} ms · P95 ${e(m.api_p95_ms)} ms, warm API + SQLite. Does not measure staff time saved.</p>
    <h3 class="eval-heading">Intent performance</h3><div class="eval-table">${r.per_category.map(c=>`<div><span>${e(labels[c.category])}</span><span>${e(c.correct)} / ${e(c.support)}</span></div>`).join("")}</div>
    <p class="muted eval-heading">Training: ${e(r.training_examples)} fictional examples. Full developer-authored test set and every prediction are included in the repository. Not an independently validated benchmark.</p>`;
  }catch(x){container.textContent=x.message;}
});
$("#close-evaluation").addEventListener("click",()=>evaluationDialog.close());
$("#done-evaluation").addEventListener("click",()=>evaluationDialog.close());
const dialog=$("#new-dialog"),form=$("#new-form");
const newId=()=>globalThis.crypto?.randomUUID?.()||"request_"+Date.now()+"_"+Math.random().toString(36).slice(2);
let attemptedPayload=null;
$("#new-button").addEventListener("click",()=>{form.reset();requestId=newId();attemptedPayload=null;$("#form-error").hidden=true;dialog.showModal();});
const close=()=>{if(!$("#submit-button").disabled)dialog.close();};
$("#close-dialog").addEventListener("click",close);$("#cancel-dialog").addEventListener("click",close);
dialog.addEventListener("cancel",event=>{if($("#submit-button").disabled)event.preventDefault();});
const samples={
 pricing:["Maya Desai","maya@example.test","Repair estimate","How much would it cost to repair a refrigerator that is not cooling?"],
 complaint:["Neha Shah","neha@example.test","Complaint about service","My washing machine was repaired last week but is broken again. I am unhappy with the service."],
 safety:["Rohan Mehta","rohan@example.test","Burning smell","There is a burning smell coming from my microwave. What should I do?"],
 unknown:["Isha Patil","isha@example.test","Please help","I need someone to help with a situation from yesterday."]
};
$(".sample-row").addEventListener("click",event=>{const s=event.target.closest("[data-sample]");if(!s)return;["customer","email","subject","message"].forEach((key,i)=>form.elements[key].value=samples[s.dataset.sample][i]);});
form.addEventListener("submit",async event=>{
 event.preventDefault();const submit=$("#submit-button");if(submit.disabled)return;
 const data=Object.fromEntries(new FormData(form));
 // Reuse the key for identical retries after a lost response; changed data is a new request.
 const payload=JSON.stringify(data);if(attemptedPayload!==null&&attemptedPayload!==payload)requestId=newId();attemptedPayload=payload;data.request_id=requestId;
 submit.disabled=true;submit.textContent="Classifying…";$("#form-error").hidden=true;
 try{const record=await api("/api/enquiries",{method:"POST",body:JSON.stringify(data)});dialog.close();filter="all";$("#search").value="";document.querySelectorAll(".nav").forEach(x=>x.classList.toggle("active",x.dataset.filter==="all"));notify("Enquiry received and saved.");await refresh(record.id);}
 catch(x){$("#form-error").textContent=x.message;$("#form-error").hidden=false;}
 finally{submit.disabled=false;submit.textContent="Classify enquiry";}
});
setupOperations();
refresh();
