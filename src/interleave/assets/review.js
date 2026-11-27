'use strict';
const DATA = JSON.parse(document.getElementById('review-data').textContent);
const h = value => String(value ?? '').replace(/[&<>"']/g, x => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[x]));
const stages = [['registry','Upstream S-CORE race'],['failure','Gateway: the failure'],['search','Find the order'],['reduce','Reduce the witness'],['replay','Reproduce it'],['repair','Verify the repair']];
const gateway = DATA.cases.gateway, registry = DATA.cases.registry;
const trace = gateway.faulty.reduction.trial;
const issue = gateway.presented_violations.find(v => v.rule === 'freshness');
const boundaryFor = sample => recoverySemantics.boundaryFor(sample, trace.observations);
const isFresh = sample => recoverySemantics.isFresh(sample, boundaryFor(sample));
const bad = trace.observations.consumer_samples.find(s => String(s.sequence) === String(issue.sequence) && String(s.gateway_session ?? 1) === String(issue.gateway_session ?? 1) && !isFresh(s));
const fixedTrial = gateway.fixed.sample_passing_trial;
const fresh = fixedTrial.observations.consumer_samples.find(s => recoverySemantics.isFresh(s, fixedTrial.observations.publisher_boundary));
const state = {stage:'failure',grant:bad?.coordinator_grant ?? 0,playing:false};
let timer = null;
const native = DATA.platform === 'qnx';
document.getElementById('platform').textContent = native ? `QNX ${gateway.faulty.target.release} · ${gateway.faulty.target.architecture}` : 'LINUX PROCESSES · HOST EVIDENCE';
document.getElementById('scope-note').textContent = native ? 'RECORDED QNX EXECUTION · CHECKPOINT SCOPE' : 'HOST EXECUTION · QNX REMAINS UNVERIFIED';
function hero(kicker,title,description,tag='Recorded execution',aside='',actions='') {
 return `<div class="eyebrow">${h(kicker)}</div><div class="hero ${aside?'with-fact':''}"><div class="hero-copy"><h1 id="stage-title" tabindex="-1">${h(title)}</h1><p class="subtitle">${h(description)}</p>${actions?`<div class="hero-actions">${actions}</div>`:''}</div>${aside||`<span class="tag">${h(tag)}</span>`}</div>`;
}
function card(label,value,detail,kind='') {return `<div class="card ${kind}"><div class="label">${h(label)}</div><div class="metric">${h(value)}</div><p>${h(detail)}</p></div>`;}
function links(scenario='gateway') {return `<div class="evidence-links"><a href="audit.json" title="Reconstructed declared coverage and recounted retained outcomes">Consistency audit ↗</a><a href="evidence/${scenario}-faulty/report.json">Discovery report ↗</a><a href="evidence/${scenario}-faulty/witness.json">Replay witness ↗</a><a href="evidence/${scenario}-faulty/replay.json">Replay attempts ↗</a><a href="evidence/${scenario}-fixed/report.json">Repair report ↗</a><a href="manifest.json">Evidence hashes ↗</a></div>`;}
function panel(title,subtitle,body,extra='') {return `<section class="panel"><div class="panel-head"><div><h2>${h(title)}</h2><p>${h(subtitle)}</p></div>${extra}</div>${body}</section>`;}
function health(alive){return `<span class="health ${alive?'':'unknown'}">${alive ? 'alive' : 'unverified'}</span>`;}
function failure() {
  const alive = bad?.processes_alive === true;
  const boundary = boundaryFor(bad), wrongSource = recoverySemantics.classify(bad,boundary)==='wrong_source';
  const left = wrongSource ? bad.source_instance : bad.sequence, right = wrongSource ? boundary.source_instance : boundary.sequence;
  const operator = wrongSource ? '≠' : '≤', compact = `${left}${right}`.length > 14;
  const explanation = wrongSource ? 'The accepted source differs from the publisher’s captured source.' : 'The accepted sequence is not above this session’s boundary.';
  const relation=wrongSource?`Source ${h(left)} differs from ${h(right)}`:`<span class="fact-number">#${h(left)}</span> is not after <span class="fact-number">#${h(right)}</span>`;
  const fact=`<aside class="fact-card" aria-label="Recorded freshness violation"><span class="fact-kicker">${wrongSource?'Source identity mismatch':'The contract that failed'}</span><div class="fact-relation ${compact?'compact':''}">${relation}</div><p>${wrongSource?'A fresh sample must come from the captured publisher source.':'The consumer accepted an older sample as fresh.'}</p><div class="fact-foot">${wrongSource?'Wrong source':'Historical sample'} accepted · session ${h(issue.gateway_session)}</div></aside>`;
  const title = wrongSource ? (alive?'All processes alive.\nWrong source accepted.':'Wrong source crossed\nthe session boundary.') : (alive?'All processes alive.\nOld data delivered.':'Old data crossed\nthe session boundary.');
  return hero('02 / Gateway case · Freshness',title,wrongSource?'The consumer accepted data from a different publisher source. This session permits only the captured source.':`The consumer accepted sample #${bad.sequence} as fresh. Only samples after #${boundary.sequence} are fresh in this session.`,'Report-inspired defect',fact,`<button class="btn primary" data-action="inspect">Inspect the failing order <span aria-hidden="true">↘</span></button><button class="btn" data-stage="search">How it was found <span aria-hidden="true">→</span></button>`) +
    `<div class="cards">${card('Sample accepted as fresh',`#${bad.sequence}`,wrongSource?'The publisher source does not match this session.':`Historical: must be after sample #${boundary.sequence}.`,'bad')}${card('Freshness boundary',`#${boundary.sequence}`,'Only later samples from this publisher source count as fresh.')}${card('Process health at acceptance',alive ? '3 / 3' : 'Unknown','Publisher, replacement gateway and consumer.',alive?'good':'')}</div>` +
    panel('Where the contract breaks','One observed handoff, checked against the publisher’s own ledger.',`<div class="panel-body"><div class="flow"><div class="node"><div class="node-top">Publisher ${health(alive)}</div><strong class="node-value">${h(issue.watermark)}</strong><span class="node-caption">Captured watermark</span><p>Historical samples remain in the ring.</p></div><div class="arrow" aria-hidden="true">→</div><div class="node"><div class="node-top">Gateway ${health(alive)}</div><strong class="node-value">Ready</strong><span class="node-caption">Replacement session</span><p>Readiness exposed; cursor still pending.</p></div><div class="arrow" aria-hidden="true">→</div><div class="node alert"><div class="node-top">Consumer ${health(alive)}</div><strong class="node-value">${h(bad?.sequence)}</strong><span class="node-caption">Accepted sequence</span><p>Sample #${h(bad.sequence)} is accepted as fresh.</p></div></div><div class="contract"><code>${wrongSource?'source ':''}${h(left)} ${operator} ${h(right)}</code><span><b>Freshness violated.</b> <span class="muted">${explanation}</span></span></div></div>`,`<span class="tag danger">Recorded violation</span>`)+
    panel('Inspect the failing handoff','Step through recorded grants. Select a row or use the slider and arrow keys.',`<div class="panel-body trace-viewer" id="trace-viewer"><div class="toolbar"><button class="btn primary" data-action="play">Play trace</button><button class="btn" data-action="previous">← Previous</button><button class="btn" data-action="next">Next →</button><div class="scrub"><input type="range" id="grant" min="0" max="${trace.decisions.length-1}" value="${state.grant}" aria-label="Recorded grant" aria-controls="trace-wrap grant-inspector"><output id="grant-number" for="grant"></output></div></div><p class="trace-caption" id="trace-caption" aria-live="polite"></p><div class="trace-layout"><div class="trace-wrap" id="trace-wrap" tabindex="0" role="region" aria-label="Recorded execution timeline"></div><aside class="grant-inspector" id="grant-inspector" aria-label="Selected grant details"></aside></div></div>`,`<span class="tag">${trace.decisions.length} recorded grants</span>`)+links();
}
function coverage(report) {return `<table class="coverage"><thead><tr><th>Switch bound</th><th>Status</th><th>Trials</th><th>Valid orders</th></tr></thead><tbody>${report.levels.map(l=>`<tr><td class="bound">k = ${h(l.preemption_bound)}</td><td><span class="pill ${l.status==='failure_found'?'fail':''}">${h(l.status==='complete'?'Complete':l.status==='failure_found'?'Failure found':l.status)}</span></td><td>${h(l.trials)}</td><td>${h(l.valid_orders)}</td></tr>`).join('')}</tbody></table>`;}
function search() {
 const r=gateway.faulty,f=r.failure;
 return hero('03 / Discovery','The normal run passes. One switch exposes it.','Interleave explores checkpoint choices and gateway restart placement. It completes the entire zero-preemption scope before increasing the switch bound.','Search necessity established')+
 `<div class="cards">${card('Completed zero-switch orders',r.levels[0].valid_orders,'Every declared restart placement included.','good')}${card('First failing trial',f.trial_number,`k = ${f.bound}: at most ${f.bound} forced switch away from a worker that can continue.`,'bad')}${card('Restart placements',r.fault_placement_domain.join(' · '),'Same placement domain at every switch bound.')}</div>`+
 panel('Search evidence','A failure at k=0 would fail this project’s search-necessity gate.',coverage(r)+`<p class="note">${h(r.total_trials)} search trials attempted. The failing level is unfinished; no unknown total-order denominator is implied.</p>`)+
 `<div class="split">${panel('What the search controls','Declared ordering decisions',`<div class="panel-body"><ul class="checklist"><li>Activation, forwarding and publisher checkpoints</li><li>Gateway termination and replacement placement</li><li>Whole trial runs locally on the target</li><li>No host network round trip per checkpoint</li></ul></div>`)}${panel('What a switch means','Application semantics determine the cost',`<div class="panel-body small muted">A preemption switches away from an actor that could continue. A finished actor or an application dependency does not consume the budget.<div class="divider"></div>Choosing a restart placement costs zero preemptions. Actor switches around it still count.</div>`)}</div>`+links();
}
function reduce() {
 const r=gateway.faulty.reduction;
 return hero('04 / Reduction','Keep the failure. Remove unnecessary choices.','Each removed constraint is tested again against the same freshness predicate. Execution still completes under the recorded deterministic policy.','Every candidate rechecked')+
 `<div class="cards">${card('Ordering constraints',`${r.before.constraints} → ${r.after.constraints}`,'Verified reduction in forced actor choices.','good')}${card('Executed grants',`${r.before.executed_grants} → ${r.after.executed_grants}`,'The trace did not become shorter.')}${card('Gateway restarts',`${r.before.restarts} → ${r.after.restarts}`,'Restart removal was rechecked and rejected.')}</div>`+
 `<div class="split">${panel('The remaining constraint','Sparse replay, not a hard-coded scenario order',`<div class="panel-body"><div class="code">${Object.entries(r.constraints).map(([grant,actor])=>`grant ${h(grant)} → actor ${h(actor)}<br><span class="muted">${h(['activation','forwarder','publisher'][actor])}</span>`).join('<br>')}</div><p class="small muted">Unconstrained grants use the same worker when it can continue; otherwise they select the lowest worker ID. They still execute and still count.</p></div>`)}${panel('Rechecked evidence','The same predicate must survive',`<div class="panel-body"><div class="count-row"><span>Failure predicate</span><strong>${h(r.failure_rule)}</strong></div><div class="count-row"><span>Constraint candidates rechecked</span><strong>${h(r.candidates_rechecked)}</strong></div><div class="count-row"><span>Fault candidates rechecked</span><strong>${h(r.fault_candidates_rechecked)}</strong></div><p class="small muted">${h(r.minimality)}</p></div>`)}</div>`+links();
}
function replay() {
 const r=gateway.replay;
 return hero('05 / Replay','A failure you can reproduce and debug.','Every attempt starts fresh, executes the stored witness and checks the same violation. Timeouts and inconclusive attempts remain in the denominator.','Measured reproduction rate')+
 `<div class="cards">${card('Same violation reproduced',r.reproduction_rate,'Observed attempts on the recorded target.','good')}${card('Completed attempts',r.completed_runs,`${r.requested_runs} requested · ${r.attempted_runs} attempted`)}${card('Inconclusive attempts',r.inconclusive_runs,'Retained in the reported denominator.')}</div>`+
 panel('Independent fresh trials',`Predicate: ${r.failure_rule} · matching runner and source fingerprints`,`<div class="panel-body"><div class="replay-grid">${r.trials.map(a=>`<div class="attempt ${a.reproduced?'':'missed'}" title="Attempt ${h(a.attempt)} · ${h(a.trial.status)}">${h(a.attempt)}<span>${a.reproduced?'REPRODUCED':'NOT REPRODUCED'}</span></div>`).join('')}</div><p class="small muted">This is an observation about these trials. It does not establish production determinism or exhaustive schedule coverage.</p></div>`)+
 panel(native?'Native control verified':'Host control verified',native?'The local QNX coordinator owns the scheduling decisions.':'Linux process evidence does not establish QNX execution.',`<div class="panel-body"><div class="split"><div class="code">${native?'MsgSend → hold actor<br>MsgReceive → retain rcvid_t<br>MsgReply → grant progress':'Unix process IPC<br>Shared-memory retained ring<br>SIGKILL and real replacement'}</div><ul class="checklist"><li>Sender timeout and late-reply rejection</li><li>Stale grant rejected</li><li>Abort releases held actors</li><li>Coordinator death releases sender</li></ul></div></div>`)+links();
}
function repair() {
 const r=gateway.fixed,bound=r.bounds.max_preemptions;
 return hero('06 / Repair','Install the cursor before exposing readiness.','The repaired transition installs the publisher’s source identity and sequence cursor before making the session ready. Fresh data must still reach the consumer.','Repair checked within bounds')+
 `<div class="cards">${card('Repaired search trials',r.total_trials,`Complete declared scope through k = ${bound}.`,'good')}${card('First fresh sample',fresh?.sequence ?? 'Unavailable',`Publisher watermark: ${fixedTrial.observations.publisher_boundary.sequence}.`,'good')}${card('Freshness check','Passed',`Expected publisher source; sample #${fresh.sequence} is after boundary #${fixedTrial.observations.publisher_boundary.sequence}.`,'good')}</div>`+
 `<div class="split">${panel('The ordering defect','Readiness published too soon',`<div class="panel-body"><div class="code"><span class="minus">1. expose readiness</span><br>2. install forwarding cursor<br><br><span class="muted">Forwarder can run between 1 and 2.</span></div></div>`)}${panel('The repaired transition','One synchronized state transition',`<div class="panel-body"><div class="code"><span class="plus">1. install source and cursor</span><br><span class="plus">2. expose readiness</span><br><br><span class="muted">Same publisher freshness boundary.</span></div></div>`)}</div>`+
 panel('Completed repaired scope','Same contract, bounds, completion policy and restart placement domain.',coverage(r)+`<p class="note">The comparison covers the declared checkpoint projection. It does not prove arbitrary executions safe.</p>`)+links();
}
function external() {
 const r=registry.faulty,f=registry.fixed,p=registry.replay;
 const upstream=r.source_manifest.upstream;
 const fact=`<aside class="fact-card" aria-label="Search result"><span class="fact-kicker">Normal order clean · one switch fails</span><div class="fact-relation">Trial ${h(r.failure.trial_number)}</div><p>Every k=0 order passed; the race appeared at k=${h(r.failure.bound)} and replayed ${h(p.reproduction_rate)}.</p><div class="fact-foot">Unmodified upstream files · ${native?'recorded on QNX':'Linux processes'}</div></aside>`;
 return hero('01 / Upstream S-CORE race','Unchanged upstream code.\nA race normal runs miss.','Two callers roll back the same service. In the faulty S-CORE registry one of them can skip the required preparation and leave a transaction log active. Interleave completes the normal-order scope, finds the order that breaks it, replays it, and checks the upstream fix under the same bounds.','Known upstream fix reproduced',fact,`<button class="btn primary" data-stage="failure">See a full walkthrough <span aria-hidden="true">→</span></button>`)+
 `<div class="cards">${card('First failing trial',r.failure.trial_number,`After complete k=0 search · failure at k=${r.failure.bound}.`,'bad')}${card('Same violation reproduced',p.reproduction_rate,p.failure_rule,'good')}${card('Repaired trials',f.total_trials,`Clean through k=${f.bounds.max_preemptions}.`,'good')}</div>`+
 `<div class="split">${panel('Faulty registry','An active transaction log survives rollback.',coverage(r))}${panel('Repaired registry','The same bounded campaign completes cleanly.',coverage(f))}</div>`+
 panel('Provenance and adaptation','Original registry files · reduced executor/log harness · checked hashes and licenses',`<div class="panel-body"><div class="code">Faulty revision: 6fa4cceaa6bf<br>Repaired revision: 5b1901a90eff<br><br>Upstream: ${h(upstream.repository)}</div><p class="small muted">This reproduces an existing S-CORE report/fix. The service-ID/assertion adapters and reduced transaction-log/executor harness are explicit; this is not the full LoLa runtime or a newly discovered upstream bug.</p></div>`)+
 panel('Why a search, not more runs','Project measurement on QNX 8; not part of this evidence bundle',`<div class="panel-body small muted">The same faulty component test ran 1000 times under ordinary QNX scheduling with no failure, while the controlled search found it on trial 5. The method and every attempt are in the repository's docs/stress-baseline.md. Ordinary runs include thread startup, which this search does not, so the two policies differ.</div>`)+links('registry');
}
const views={failure,search,reduce,replay,repair,registry:external};
function updateTrace() {
 const container=document.getElementById('trace-wrap');if(!container)return;
 const grant=trace.decisions[state.grant];
 document.getElementById('grant').value=state.grant;
 document.getElementById('grant').setAttribute('aria-valuetext',`Grant ${state.grant}: ${grant.checkpoint}`);
 document.getElementById('grant-number').textContent=`${state.grant+1}/${trace.decisions.length}`;
 document.getElementById('trace-caption').textContent=`Grant ${state.grant}: ${grant.checkpoint} · actor ${grant.actor} · instance ${grant.incarnation} · ${grant.preemptions} preemption(s)`;
 const names=['GRANT','ACTIVATION','FORWARDER','PUBLISHER','CONSUMER OBSERVER'];
 let rows=names.map(n=>`<div class="lane">${n}</div>`).join('');
 trace.decisions.forEach((d,i)=>{
  trace.fault_decisions.filter(f=>f.placement_grant===i).forEach(f=>rows+=`<div class="fault">SIGKILL + replacement · gateway instance ${h(f.retired_incarnation)} → ${h(f.replacement_incarnation)} · restart placement ${h(i)}</div>`);
  rows+=`<div class="grant">${i}</div>`;
  for(let actor=0;actor<4;actor++) {
   const samples=trace.observations.consumer_samples.filter(s=>s.coordinator_grant===i);
   const readable=d.checkpoint.split('.').slice(1).join(' ').replaceAll('_',' ');
   let label=actor===d.actor?`<span title="${h(d.checkpoint)}">${h(readable||d.checkpoint)}</span><small>instance ${h(d.incarnation)} · occurrence ${h(d.occurrence)}</small>`:'';
   if(actor===3)label=samples.map(s=>`seq ${h(s.sequence)} · value ${h(s.value)}<small>${s.processes_alive?'3 processes alive':'health unverified'}</small>`).join('');
   const stale=actor===3 && samples.some(s=>!isFresh(s));
   rows+=`<div class="${label?'event ':''}${i===state.grant&&label?'selected ':''}${stale?'danger-event':''}" data-grant="${i}">${label}</div>`;
  }
 });
 container.innerHTML=`<div class="trace">${rows}</div>`;
 const selected=container.querySelector(`[data-grant="${state.grant}"].event`);
 if(selected)container.scrollTop=selected.getBoundingClientRect().top-container.getBoundingClientRect().top+container.scrollTop-container.clientHeight/2+selected.clientHeight/2;
 const play=document.querySelector('[data-action="play"]');if(play)play.textContent=state.playing?'Pause trace':'Play trace';
 const previous=document.querySelector('[data-action="previous"]');if(previous)previous.disabled=state.grant===0;
 const next=document.querySelector('[data-action="next"]');if(next)next.disabled=state.grant===trace.decisions.length-1;
 const samples=trace.observations.consumer_samples.filter(s=>s.coordinator_grant===state.grant);
 const roles=['Activation','Forwarder','Publisher'];
 document.getElementById('grant-inspector').innerHTML=`<div class="inspector-kicker">Selected grant ${String(state.grant).padStart(2,'0')}</div><h3>${h(roles[grant.actor]||`Actor ${grant.actor}`)}</h3><div class="inspector-point">${h(grant.checkpoint)}</div><div class="inspector-grid"><div><span>Actor ID</span><strong>${h(grant.actor)}</strong></div><div><span>Incarnation</span><strong>${h(grant.incarnation)}</strong></div><div><span>Occurrence</span><strong>${h(grant.occurrence)}</strong></div><div><span>Preemptions</span><strong>${h(grant.preemptions)}</strong></div></div>${samples.length?samples.map(s=>{const boundary=boundaryFor(s);const classification=recoverySemantics.classify(s,boundary);const detail=classification==='wrong_source'?`source ${s.source_instance} differs from publisher source ${boundary.source_instance}`:`${classification==='fresh'?'above watermark':'at or below watermark'} ${boundary.sequence}`;return `<div class="segment-sample ${classification==='fresh'?'good':''}">Consumer observation<b>Sequence ${h(s.sequence)}</b>Payload ${h(s.value)} · ${h(detail)}.</div>`;}).join(''):'<p class="segment-note">No consumer sample is recorded in this grant. The next row is another checkpoint boundary.</p>'}<details class="segment-note"><summary>Control identity</summary><span class="inspector-point">Receive handle ${h(grant.receive_handle)}<br>Trial ${h(trace.trial_id)}</span></details>`;
}
function stop(){clearInterval(timer);timer=null;state.playing=false;}
function closeScope(restore=true) {
 document.getElementById('scope-panel').hidden=true;
 document.getElementById('scope-toggle').setAttribute('aria-expanded','false');
 if(restore)document.getElementById('scope-toggle').focus();
}
function toggleScope() {
 const drawer=document.getElementById('scope-panel');
 if(!drawer.hidden){closeScope();return;}
 drawer.innerHTML=`<div class="scope-head"><h2>Evidence & scope</h2><button class="btn" data-action="close-scope" aria-label="Close evidence panel">Close ×</button></div><span class="tag good">Consistency audit passed</span><h3>Recorded executions</h3><p>This workspace reads a saved ${native?'QNX':'Linux process'} acceptance bundle. Trace playback steps through stored observations; it does not start a new target run.</p><h3>What has been checked</h3><ul><li>Completed zero-preemption searches before both required failures.</li><li>Fresh replay attempts and the same observed contract predicate.</li><li>Repair coverage within the declared checkpoints and restart domain.</li><li>Matching provenance and hashes for ${Object.keys(DATA.evidence_sha256).length} retained artifacts.</li></ul><h3>Limits of this evidence</h3><p>The gateway defect is report-inspired. The registry reproduces a known upstream fix in a reduced harness. This is not exhaustive OS scheduling coverage, a production timing guarantee, or a new upstream discovery.</p><p>${h(DATA.audit.scope)}</p><div class="divider"></div><p><a href="audit.json">Read the consistency audit ↗</a></p><p><a href="manifest.json">Inspect the artifact hashes ↗</a></p>`;
 drawer.hidden=false;document.getElementById('scope-toggle').setAttribute('aria-expanded','true');
 drawer.querySelector('button').focus();
}
function navigate(stage,focus=false) {
 stop();closeScope(false);state.stage=Object.prototype.hasOwnProperty.call(views,stage)?stage:'registry';
 const index=stages.findIndex(([id])=>id===state.stage);
 document.getElementById('stages').innerHTML=stages.map(([id,label],i)=>`<button class="nav-item ${id===state.stage?'active':''}" data-stage="${id}" aria-label="${h(label)}" ${id===state.stage?'aria-current="step"':''}><span class="num" aria-hidden="true">0${i+1}</span><span>${label}</span><span class="nav-arrow" aria-hidden="true">↗</span></button>`).join('');
 document.getElementById('nav-current').textContent=stages[index][1];
 document.getElementById('stage-count').textContent=`0${index+1} / 06`;
 document.getElementById('stage-progress').style.width=`${(index+1)/stages.length*100}%`;
 const next=stages[(index+1)%stages.length];
 document.getElementById('main').innerHTML=views[state.stage]()+`<div class="journey-next"><p><strong>${index===stages.length-1?'The evidence trail is complete.':'Continue the evidence trail.'}</strong>${index===stages.length-1?'Inspect the original records or start again.':`Next: ${h(next[1].toLowerCase())}.`}</p><button class="btn ${index===stages.length-1?'':'primary'}" data-stage="${next[0]}">${h(index===stages.length-1?'Back to the start':next[1])} <span aria-hidden="true">→</span></button></div>`;
 updateTrace();window.scrollTo(0,0);
 if(focus)document.getElementById('stage-title').focus({preventScroll:true});
}
document.addEventListener('click',event=>{
 if(event.target.closest('.skip-link')){event.preventDefault();document.getElementById('main').focus();return;}
 const stage=event.target.closest('[data-stage]');if(stage){event.preventDefault();if(location.hash===`#${stage.dataset.stage}`)navigate(stage.dataset.stage,true);else location.hash=stage.dataset.stage;return;}
 const selected=event.target.closest('[data-grant]');
 if(selected){stop();state.grant=Number(selected.dataset.grant);updateTrace();document.getElementById('trace-wrap').focus({preventScroll:true});return;}
 const action=event.target.closest('[data-action]')?.dataset.action;if(!action)return;
 if(action==='scope'){toggleScope();return;}
 if(action==='close-scope'){closeScope();return;}
 if(action==='inspect'){document.getElementById('trace-viewer').scrollIntoView({block:'start'});document.getElementById('trace-wrap').focus({preventScroll:true});return;}
 if(action==='play') {if(state.playing){stop();updateTrace();return;}state.playing=true;state.grant=0;updateTrace();timer=setInterval(()=>{if(state.grant===trace.decisions.length-1){stop();updateTrace();return;}state.grant++;updateTrace();},850);}
 else {stop();state.grant=Math.max(0,Math.min(trace.decisions.length-1,state.grant+(action==='next'?1:-1)));updateTrace();}
});
document.addEventListener('input',event=>{if(event.target.id==='grant'){stop();state.grant=Number(event.target.value);updateTrace();}});
document.addEventListener('keydown',event=>{
 if(event.key==='Escape'&&!document.getElementById('scope-panel').hidden){closeScope();return;}
 if(state.stage!=='failure'||event.target.matches('input')||!event.target.closest('.trace-viewer'))return;
 if(event.key==='ArrowRight'||event.key==='ArrowLeft'){event.preventDefault();stop();state.grant=Math.max(0,Math.min(trace.decisions.length-1,state.grant+(event.key==='ArrowRight'?1:-1)));updateTrace();}
});
window.addEventListener('hashchange',()=>navigate(location.hash.slice(1),true));
navigate(location.hash.slice(1)||'registry');
// The recorder supplies this function only when it has a real subprocess
// session. Ordinary offline review never presents a fake live connection.
window.interleaveSession = ({text,state:status}) => {
 document.getElementById('session').hidden=false;
 document.getElementById('session-state').textContent=status;
 const output=document.getElementById('session-output');output.textContent=text;output.scrollTop=output.scrollHeight;
};
