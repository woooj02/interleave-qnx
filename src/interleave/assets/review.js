'use strict';
const DATA = JSON.parse(document.getElementById('review-data').textContent);
const h = value => String(value ?? '').replace(/[&<>"']/g, x => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[x]));
const stages = [['failure','The failure'],['search','Find the order'],['reduce','Reduce the witness'],['replay','Reproduce it'],['repair','Verify the repair'],['registry','External benchmark']];
const gateway = DATA.cases.gateway, registry = DATA.cases.registry;
const trace = gateway.faulty.reduction.trial;
const issue = gateway.presented_violations.find(v => v.rule === 'freshness');
const bad = trace.observations.consumer_samples.find(s => s.sequence === issue.sequence && s.gateway_session === issue.gateway_session);
const fixedTrial = gateway.fixed.sample_passing_trial;
const fresh = fixedTrial.observations.consumer_samples.find(s => s.sequence > fixedTrial.observations.publisher_boundary.sequence);
const state = {stage:'failure',grant:bad?.coordinator_grant ?? 0,playing:false};
let timer = null;
const native = DATA.platform === 'qnx';
document.getElementById('platform').textContent = native ? `QNX ${gateway.faulty.target.release} · ${gateway.faulty.target.architecture}` : 'LINUX PROCESSES · HOST EVIDENCE';
document.getElementById('scope-note').textContent = native ? 'RECORDED QNX EXECUTION · CHECKPOINT SCOPE' : 'HOST EXECUTION · QNX REMAINS UNVERIFIED';
function hero(kicker,title,description,tag='Recorded execution') {return `<div class="eyebrow">${h(kicker)}</div><div class="hero"><div><h1>${h(title)}</h1><p class="subtitle">${h(description)}</p></div><span class="tag">${h(tag)}</span></div>`;}
function card(label,value,detail,kind='') {return `<div class="card ${kind}"><div class="label">${h(label)}</div><div class="metric">${h(value)}</div><p>${h(detail)}</p></div>`;}
function links(scenario='gateway') {return `<div class="evidence-links"><a href="audit.json" title="Reconstructed declared coverage and recounted retained outcomes">Consistency audit ↗</a><a href="evidence/${scenario}-faulty/report.json">Discovery report ↗</a><a href="evidence/${scenario}-faulty/witness.json">Replay witness ↗</a><a href="evidence/${scenario}-faulty/replay.json">Replay attempts ↗</a><a href="evidence/${scenario}-fixed/report.json">Repair report ↗</a><a href="manifest.json">Evidence hashes ↗</a></div>`;}
function panel(title,subtitle,body,extra='') {return `<section class="panel"><div class="panel-head"><div><h2>${h(title)}</h2><p>${h(subtitle)}</p></div>${extra}</div>${body}</section>`;}
function health(alive){return `<span class="health">${alive ? 'alive' : 'unverified'}</span>`;}
function failure() {
  const alive = bad?.processes_alive === true;
  return hero('01 / Failure · replay of a discovered execution','Historical data accepted as fresh.','The gateway restarts. Its processes recover, but its readiness flag is visible before the forwarding cursor is installed. An integration test must check what reaches the consumer.','Report-inspired defect') +
    `<div class="cards">${card('Value accepted by the consumer',bad?.value ?? 'Unavailable',`Sequence ${bad?.sequence} · source instance ${bad?.source_instance}`,'bad')}${card('Publisher freshness boundary',issue.watermark,'A fresh sequence must be strictly above this watermark.')}${card('Process health at acceptance',alive ? '3 / 3' : 'Unknown','Publisher, replacement gateway and consumer.','good')}</div>` +
    panel('A successful restart can still violate the data contract','Recorded consumer observation · application semantics checked against the publisher ledger',`<div class="panel-body"><div class="flow"><div class="node"><div class="node-top">Publisher ${health(alive)}</div><p>Captures boundary <b>${h(issue.watermark)}</b><br>Retains historical samples in shared memory</p></div><div class="arrow">→</div><div class="node"><div class="node-top">Gateway · session ${h(issue.gateway_session)} ${health(alive)}</div><p>Readiness exposed<br>Forwarding cursor not yet installed</p></div><div class="arrow">→</div><div class="node alert"><div class="node-top">Consumer ${health(alive)}</div><p>Accepts value <b>${h(bad?.value)}</b> as fresh<br>Actual sequence: <b>${h(bad?.sequence)}</b></p></div></div><div class="contract"><code>${h(bad?.sequence)} ≤ ${h(issue.watermark)}</code><span><b>Freshness violated.</b> <span class="muted">The consumer accepted a historical sample after the session boundary.</span></span></div></div>`)+
    panel('Inspect the discovered order','Each row is one actual coordinator grant. Scrubbing reads the recorded trace.',`<div class="panel-body"><div class="toolbar"><button class="btn primary" data-action="play">Play trace</button><button class="btn" data-action="previous">← Previous</button><button class="btn" data-action="next">Next →</button><div class="scrub"><input type="range" id="grant" min="0" max="${trace.decisions.length-1}" value="${state.grant}" aria-label="Recorded grant"><span id="grant-number" class="small"></span></div></div><p class="trace-caption" id="trace-caption"></p><div class="trace-wrap" id="trace-wrap"></div></div>`)+links();
}
function coverage(report) {return `<table class="coverage"><thead><tr><th>Switch bound</th><th>Status</th><th>Trials</th><th>Valid orders</th></tr></thead><tbody>${report.levels.map(l=>`<tr><td class="bound">k = ${h(l.preemption_bound)}</td><td><span class="pill ${l.status==='failure_found'?'fail':''}">${h(l.status==='complete'?'Complete':l.status==='failure_found'?'Failure found':l.status)}</span></td><td>${h(l.trials)}</td><td>${h(l.valid_orders)}</td></tr>`).join('')}</tbody></table>`;}
function search() {
 const r=gateway.faulty,f=r.failure;
 return hero('02 / Discovery','The normal run passes. One switch exposes it.','Interleave explores checkpoint choices and gateway restart placement. It completes the entire zero-preemption scope before increasing the switch bound.','Search necessity established')+
 `<div class="cards">${card('Completed zero-switch orders',r.levels[0].valid_orders,'Every declared restart placement included.','good')}${card('First failing trial',f.trial_number,`Discovered at preemption bound k = ${f.bound}.`,'bad')}${card('Restart placements',r.fault_placement_domain.join(' · '),'Same placement domain at every switch bound.')}</div>`+
 panel('Search evidence','A failure at k=0 would fail this project’s search-necessity gate.',coverage(r)+`<p class="note">${h(r.total_trials)} search trials attempted. The failing level is unfinished; no unknown total-order denominator is implied.</p>`)+
 `<div class="split">${panel('What the search controls','Declared ordering decisions',`<div class="panel-body"><ul class="checklist"><li>Activation, forwarding and publisher checkpoints</li><li>Gateway termination and replacement placement</li><li>Whole trial runs locally on the target</li><li>No host network round trip per checkpoint</li></ul></div>`)}${panel('What a switch means','Application semantics determine the cost',`<div class="panel-body small muted">A preemption switches away from an actor that could continue. A finished actor or an application dependency does not consume the budget.<div class="divider"></div>Choosing a restart placement costs zero preemptions. Actor switches around it still count.</div>`)}</div>`+links();
}
function reduce() {
 const r=gateway.faulty.reduction;
 return hero('03 / Reduction','Keep the failure. Remove unnecessary choices.','Each removed constraint is tested again against the same freshness predicate. Execution still completes under the recorded deterministic policy.','Every candidate rechecked')+
 `<div class="cards">${card('Ordering constraints',`${r.before.constraints} → ${r.after.constraints}`,'Verified reduction in forced actor choices.','good')}${card('Executed grants',`${r.before.executed_grants} → ${r.after.executed_grants}`,'The trace did not become shorter.')}${card('Gateway restarts',`${r.before.restarts} → ${r.after.restarts}`,'Restart removal was rechecked and rejected.')}</div>`+
 `<div class="split">${panel('The remaining constraint','Sparse replay, not a hard-coded scenario order',`<div class="panel-body"><div class="code">${Object.entries(r.constraints).map(([grant,actor])=>`grant ${h(grant)} → actor ${h(actor)}<br><span class="muted">${h(['activation','forwarder','publisher'][actor])}</span>`).join('<br>')}</div><p class="small muted">Unconstrained grants use <code>continue_enabled_else_lowest_v1</code>. They still execute and still count.</p></div>`)}${panel('Rechecked evidence','The same predicate must survive',`<div class="panel-body"><div class="count-row"><span>Failure predicate</span><strong>${h(r.failure_rule)}</strong></div><div class="count-row"><span>Constraint candidates rechecked</span><strong>${h(r.candidates_rechecked)}</strong></div><div class="count-row"><span>Fault candidates rechecked</span><strong>${h(r.fault_candidates_rechecked)}</strong></div><p class="small muted">${h(r.minimality)}</p></div>`)}</div>`+links();
}
function replay() {
 const r=gateway.replay;
 return hero('04 / Replay','A failure you can reproduce and debug.','Every attempt starts fresh, executes the stored witness and checks the same violation. Timeouts and inconclusive attempts remain in the denominator.','Measured reproduction rate')+
 `<div class="cards">${card('Same violation reproduced',r.reproduction_rate,'Observed attempts on the recorded target.','good')}${card('Completed attempts',r.completed_runs,`${r.requested_runs} requested · ${r.attempted_runs} attempted`)}${card('Inconclusive attempts',r.inconclusive_runs,'Retained in the reported denominator.')}</div>`+
 panel('Independent fresh trials',`Predicate: ${r.failure_rule} · matching runner and source fingerprints`,`<div class="panel-body"><div class="replay-grid">${r.trials.map(a=>`<div class="attempt ${a.reproduced?'':'missed'}" title="Attempt ${h(a.attempt)} · ${h(a.trial.status)}">${h(a.attempt)}<span>${a.reproduced?'REPRODUCED':'NOT REPRODUCED'}</span></div>`).join('')}</div><p class="small muted">This is an observation about these trials. It does not establish production determinism or exhaustive schedule coverage.</p></div>`)+
 panel(native?'Native control verified':'Host control verified',native?'The local QNX coordinator owns the scheduling decisions.':'Linux process evidence does not establish QNX execution.',`<div class="panel-body"><div class="split"><div class="code">${native?'MsgSend → hold actor<br>MsgReceive → retain rcvid_t<br>MsgReply → grant progress':'Unix process IPC<br>Shared-memory retained ring<br>SIGKILL and real replacement'}</div><ul class="checklist"><li>Sender timeout and late-reply rejection</li><li>Stale grant rejected</li><li>Abort releases held actors</li><li>Coordinator death releases sender</li></ul></div></div>`)+links();
}
function repair() {
 const r=gateway.fixed,bound=r.bounds.max_preemptions;
 return hero('05 / Repair','Install the cursor before exposing readiness.','The repaired transition installs the publisher’s source identity and sequence cursor before making the session ready. Fresh data must still reach the consumer.','Repair checked within bounds')+
 `<div class="cards">${card('Repaired search trials',r.total_trials,`Complete declared scope through k = ${bound}.`,'good')}${card('First fresh sample',fresh?.sequence ?? 'Unavailable',`Publisher watermark: ${fixedTrial.observations.publisher_boundary.sequence}.`,'good')}${card('Accepted payload',fresh?.value ?? 'Unavailable','A repaired gateway must deliver fresh data.')}</div>`+
 `<div class="split">${panel('The ordering defect','Readiness published too soon',`<div class="panel-body"><div class="code"><span class="minus">1. expose readiness</span><br>2. install forwarding cursor<br><br><span class="muted">Forwarder can run between 1 and 2.</span></div></div>`)}${panel('The repaired transition','One synchronized state transition',`<div class="panel-body"><div class="code"><span class="plus">1. install source and cursor</span><br><span class="plus">2. expose readiness</span><br><br><span class="muted">Same publisher freshness boundary.</span></div></div>`)}</div>`+
 panel('Completed repaired scope','Same contract, bounds, completion policy and restart placement domain.',coverage(r)+`<p class="note">The comparison covers the declared checkpoint projection. It does not prove arbitrary executions safe.</p>`)+links();
}
function external() {
 const r=registry.faulty,f=registry.fixed,p=registry.replay;
 const upstream=r.source_manifest.upstream;
 return hero('06 / External benchmark','Original upstream code. The same tool.','A reduced harness compiles unmodified S-CORE rollback registry files before and after their known fix. The tool finds the faulty order on the recorded execution platform.','Known upstream fix reproduced')+
 `<div class="cards">${card('First failing trial',r.failure.trial_number,`After complete k=0 search · failure at k=${r.failure.bound}.`,'bad')}${card('Same violation reproduced',p.reproduction_rate,p.failure_rule,'good')}${card('Repaired trials',f.total_trials,`Clean through k=${f.bounds.max_preemptions}.`,'good')}</div>`+
 `<div class="split">${panel('Faulty registry','An active transaction log survives rollback.',coverage(r))}${panel('Repaired registry','The same bounded campaign completes cleanly.',coverage(f))}</div>`+
 panel('Provenance and adaptation','Original registry files · reduced executor/log harness · checked hashes and licenses',`<div class="panel-body"><div class="code">Faulty revision: 6fa4cceaa6bf<br>Repaired revision: 5b1901a90eff<br><br>Upstream: ${h(upstream.repository)}</div><p class="small muted">This reproduces an existing S-CORE report/fix. The service-ID/assertion adapters and reduced transaction-log/executor harness are explicit; this is not the full LoLa runtime or a newly discovered upstream bug.</p></div>`)+links('registry');
}
const views={failure,search,reduce,replay,repair,registry:external};
function updateTrace() {
 const container=document.getElementById('trace-wrap');if(!container)return;
 const grant=trace.decisions[state.grant];
 document.getElementById('grant').value=state.grant;
 document.getElementById('grant-number').textContent=`${state.grant+1}/${trace.decisions.length}`;
 document.getElementById('trace-caption').textContent=`Grant ${state.grant}: ${grant.checkpoint} · actor ${grant.actor} · instance ${grant.incarnation} · ${grant.preemptions} preemption(s)`;
 const names=['GRANT','ACTIVATION','FORWARDER','PUBLISHER','CONSUMER OBSERVER'];
 let rows=names.map(n=>`<div class="lane">${n}</div>`).join('');
 trace.decisions.forEach((d,i)=>{
  trace.fault_decisions.filter(f=>f.placement_grant===i).forEach(f=>rows+=`<div class="fault">SIGKILL + replacement · gateway instance ${h(f.retired_incarnation)} → ${h(f.replacement_incarnation)} · restart placement ${h(i)}</div>`);
  rows+=`<div class="grant">${i}</div>`;
  for(let actor=0;actor<4;actor++) {
   const samples=trace.observations.consumer_samples.filter(s=>s.coordinator_grant===i);
   let label=actor===d.actor?`${h(d.checkpoint)}<small>instance ${h(d.incarnation)} · occurrence ${h(d.occurrence)}</small>`:'';
   if(actor===3)label=samples.map(s=>`seq ${h(s.sequence)} · value ${h(s.value)}<small>${s.processes_alive?'3 processes alive':'health unverified'}</small>`).join('');
   const stale=actor===3 && samples.some(s=>s.sequence<=issue.watermark);
   rows+=`<div class="${label?'event ':''}${i===state.grant&&label?'selected ':''}${stale?'danger-event':''}" data-grant="${i}">${label}</div>`;
  }
 });
 container.innerHTML=`<div class="trace">${rows}</div>`;
 const selected=container.querySelector(`[data-grant="${state.grant}"].event`);
 if(selected)container.scrollTop=selected.getBoundingClientRect().top-container.getBoundingClientRect().top+container.scrollTop-container.clientHeight/2+selected.clientHeight/2;
 const play=document.querySelector('[data-action="play"]');if(play)play.textContent=state.playing?'Pause trace':'Play trace';
}
function stop(){clearInterval(timer);timer=null;state.playing=false;}
function navigate(stage) {
 stop();state.stage=views[stage]?stage:'failure';
 document.getElementById('stages').innerHTML=stages.map(([id,label],i)=>`<button class="nav-item ${id===state.stage?'active':''}" data-stage="${id}" ${id===state.stage?'aria-current="step"':''}><span class="num">0${i+1}</span>${label}</button>`).join('');
 document.getElementById('main').innerHTML=views[state.stage]();updateTrace();window.scrollTo(0,0);
}
document.addEventListener('click',event=>{
 const stage=event.target.closest('[data-stage]');if(stage){location.hash=stage.dataset.stage;return;}
 const action=event.target.closest('[data-action]')?.dataset.action;if(!action)return;
 if(action==='play') {if(state.playing){stop();updateTrace();return;}state.playing=true;state.grant=0;updateTrace();timer=setInterval(()=>{if(state.grant===trace.decisions.length-1){stop();updateTrace();return;}state.grant++;updateTrace();},850);}
 else {stop();state.grant=Math.max(0,Math.min(trace.decisions.length-1,state.grant+(action==='next'?1:-1)));updateTrace();}
});
document.addEventListener('input',event=>{if(event.target.id==='grant'){stop();state.grant=Number(event.target.value);updateTrace();}});
document.addEventListener('keydown',event=>{if(state.stage!=='failure'||event.target.matches('input'))return;if(event.key==='ArrowRight'||event.key==='ArrowLeft'){event.preventDefault();stop();state.grant=Math.max(0,Math.min(trace.decisions.length-1,state.grant+(event.key==='ArrowRight'?1:-1)));updateTrace();}});
window.addEventListener('hashchange',()=>navigate(location.hash.slice(1)));
navigate(location.hash.slice(1)||'failure');
// The recorder supplies this function only when it has a real subprocess
// session. Ordinary offline review never presents a fake live connection.
window.interleaveSession = ({text,state:status}) => {
 document.getElementById('session').hidden=false;
 document.getElementById('session-state').textContent=status;
 const output=document.getElementById('session-output');output.textContent=text;output.scrollTop=output.scrollHeight;
};
