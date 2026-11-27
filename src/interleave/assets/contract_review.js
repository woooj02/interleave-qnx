'use strict';
const DATA = JSON.parse(document.getElementById('review-data').textContent);
const h = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const BEFORE = DATA.before, AFTER = DATA.candidate, REPLAY = DATA.replay;
const TRACE = BEFORE.reduction.trial, FINDING = DATA.finding;
const POLICY = BEFORE.recovery_context.contract;
const FLOW = POLICY.flows.find(row => row.stream === FINDING.stream && row.consumer === FINDING.consumer);
const STAGES = [['failure','The contract failure'],['search','Find the order'],['reduce','Reduce the witness'],['replay','Reproduce it'],['repair','Verify the repair']];
const NATIVE = DATA.platform === 'qnx';
const sample = TRACE.observations.consumer_samples.find(row => String(row.sequence) === String(FINDING.sequence) && String(row.gateway_session) === String(TRACE.observations.publisher_boundary.gateway_session));
const state = {stage:'failure',grant:sample?.coordinator_grant ?? 0};
let timer = null;
document.body.classList.add('contract-review');
document.title='Interleave · Contract review';
document.getElementById('platform').textContent = NATIVE ? `QNX ${BEFORE.target.release} · ${BEFORE.target.architecture}` : 'LINUX PROCESSES · HOST EVIDENCE';
document.getElementById('scope-note').textContent = 'RECORDED RUNS · FINAL GATEWAY SESSION';
const receipt = document.querySelector('.rail-foot > a');
receipt.href = 'evidence/before/report.json'; receipt.textContent = 'Search report ↗';
const card = (label,value,detail,kind='') => `<div class="card ${kind}"><div class="label">${h(label)}</div><div class="metric">${h(value)}</div><p>${h(detail)}</p></div>`;
const panel = (title,description,body) => `<section class="panel"><div class="panel-head"><div><h2>${h(title)}</h2><p>${h(description)}</p></div></div><div class="panel-body">${body}</div></section>`;
const hero = (number,title,description,fact='',actions='') => `<div class="eyebrow">${h(number)} / DECLARED RECOVERY CONTRACT</div><div class="hero ${fact?'with-fact':''}"><div class="hero-copy"><h1 id="stage-title" tabindex="-1">${h(title)}</h1><p class="subtitle">${h(description)}</p>${actions?`<div class="hero-actions">${actions}</div>`:''}</div>${fact||'<span class="tag">Recorded execution</span>'}</div>`;
const code = value => `<pre class="code">${h(typeof value === 'string' ? value : JSON.stringify(value,null,2))}</pre>`;
const links = () => `<div class="evidence-links"><a href="audit.json">Consistency checks ↗</a><a href="evidence/before/report.json">Discovery report ↗</a><a href="evidence/before/witness.json">Pinned witness ↗</a>${REPLAY?'<a href="evidence/before/replay.json">Replay attempts ↗</a>':''}<a href="evidence/candidate/report.json">Candidate report ↗</a><a href="manifest.json">Evidence hashes ↗</a></div>`;
function coverage(report) {
 return `<div class="coverage-wrap"><table class="coverage"><thead><tr><th>Switch bound</th><th>Status</th><th>Trials</th><th>Valid orders</th></tr></thead><tbody>${report.levels.map(row => `<tr><td class="bound">k = ${h(row.preemption_bound)}</td><td>${h(row.status)}</td><td>${h(row.trials)}</td><td>${h(row.valid_orders)}</td></tr>`).join('')}</tbody></table></div>`;
}
function policyPanel() {
 const meaning={'fresh-events':'Only new data','latest-state':'The most recent state','buffered-events':'Resume the event history'}[FLOW.semantics];
 const delivery={'at-most-once':'No duplicates; intermediate samples may be omitted','at-least-once':'Every required event; repeats permitted','exactly-once':'Every required event once'}[FLOW.delivery]??'Intermediate state may be coalesced';
 return panel('The promise being tested','Chosen before search and pinned through replay and repair checking.',`<div class="policy-grid"><div><span class="label">STREAM → RECEIVER</span><p><strong>${h(FLOW.stream)} → ${h(FLOW.consumer)}</strong></p><span class="label">DATA MEANING</span><p>${h(meaning)}</p></div><div><span class="label">DELIVERY / ORDER</span><p>${h(delivery)}. ${FLOW.ordering==='any-order'?'Any order permitted.':'Preserve version order.'}</p><span class="label">OBSERVATION SCOPE</span><p>Final gateway session; publisher ledger and a separate receiver observer.</p></div></div><details><summary>Policy details and optional reference</summary>${code(BEFORE.recovery_context)}</details>`);
}
function tracePanel() {
 return panel('Inspect the recorded execution','Each row is a recorded grant. These controls do not run the target.',`<div class="trace-viewer"><div class="toolbar"><button class="btn primary" data-action="play">Play trace</button><button class="btn" data-action="previous">← Previous</button><button class="btn" data-action="next">Next →</button><div class="scrub"><input id="grant" type="range" min="0" max="${TRACE.decisions.length-1}" value="${state.grant}" aria-label="Recorded grant" aria-controls="trace-wrap grant-inspector"><output id="grant-number" for="grant"></output></div></div><p class="trace-caption" id="trace-caption" aria-live="polite"></p><div class="trace-layout"><div class="trace-wrap" id="trace-wrap" tabindex="0" role="region" aria-label="Recorded execution timeline"></div><aside class="grant-inspector" id="grant-inspector" aria-label="Selected grant details"></aside></div></div>`);
}
function failure() {
 const names = {pre_fence_delivery:'Old data crossed the declared boundary.',required_event_missing:'A required event never reached the receiver.',buffered_events_missing:'Recovery dropped required event history.',wrong_source_instance:'A different producer reached this receiver.'};
 const early=FINDING.contract_rule==='pre_fence_delivery', missing=['required_event_missing','buffered_events_missing'].includes(FINDING.contract_rule);
 const cut=FINDING.publisher_fence?.lower,operator=FLOW.semantics==='fresh-events'?'≤':'<';
 const title=early&&sample?.processes_alive===true?'All processes alive.\nOld data delivered.':names[FINDING.contract_rule]??'The recorded run violated its data contract.';
 const explanation=early?`Sample #${FINDING.sequence} arrived, but this session permits only ${FLOW.semantics==='fresh-events'?'samples after':'state at or after'} #${cut}.`:missing?'The finite observation window ended without events required by the declared product promise.':'The receiver observations disagree with the product requirement declared before this search.';
 const fact=early?`<aside class="fact-card" aria-label="Recorded contract violation"><span class="fact-kicker">THE CONTRACT THAT FAILED</span><div class="fact-relation ${`${FINDING.sequence}${cut}`.length>14?'compact':''}"><span class="fact-number">#${h(FINDING.sequence)}</span> ${FLOW.semantics==='fresh-events'?'is not after':'is before'} <span class="fact-number">#${h(cut)}</span></div><p>The delivered sample does not meet this session's data requirement.</p><div class="fact-foot">${h(FINDING.stream)} → ${h(FINDING.consumer)}</div></aside>`:'';
 const observed=early?card('Sample delivered',`#${FINDING.sequence}`,`Required boundary: ${FLOW.semantics==='fresh-events'?'after':'at or after'} #${cut}.`,'bad'):missing?card('Missing events',(FINDING.sequences??[]).map(v=>`#${v}`).join(', '),'The publisher ledger records these committed versions.','bad'):card('Contract result','Violation',FINDING.contract_rule.replaceAll('_',' '),'bad');
 const detail=early?`Sample #${h(FINDING.sequence)} reached the receiver before the permitted boundary #${h(cut)}.`:missing?`The receiver did not observe required events ${h((FINDING.sequences??[]).map(v=>`#${v}`).join(', '))}.`:'The independent observations violate the selected rule.';
 return hero('01',title,explanation,fact,`<button class="btn primary" data-action="inspect">Inspect the failing order ↘</button><button class="btn" data-stage="repair">Check the candidate →</button>`)+`<div class="cards">${observed}${card('First failing trial',BEFORE.failure.trial_number,BEFORE.search_necessity_gate?`k = ${BEFORE.failure.bound} · normal-order scope passed.`:`k = ${BEFORE.failure.bound} · search-necessity gate not established.`)}${card('Candidate outcome',DATA.confirmed?'Passed':AFTER.status==='failure'?'Still failing':'Incomplete',DATA.confirmed?'Every order in the declared candidate scope checked.':'A repair has not been established.',DATA.confirmed?'good':AFTER.status==='failure'?'bad':'pending')}</div>`+panel('Why this execution fails','Checked against publisher observations, independently of gateway claims.',`<p class="contract-explanation">${detail}</p><details><summary>Exact violation fields</summary>${code(FINDING)}</details>`)+tracePanel()+policyPanel()+links();
}
function search() {
 return hero('02','The declared policy guides the search.','Every completed process trial is checked against this same policy. An uncertain result stops the search instead of becoming a passing order.')+`<div class="cards">${card('Search trials',BEFORE.total_trials,'Attempted executions, not an unknown denominator.')}${card('First failing bound',`k = ${BEFORE.failure.bound}`,BEFORE.search_necessity_gate?'The complete zero-switch scope passed.':'This policy did not establish a positive-switch necessity gate.',BEFORE.search_necessity_gate?'good':'bad')}${card('Restart placements',BEFORE.fault_placement_domain.join(' · '),'Placement itself uses no switch budget.')}</div>`+panel('Recorded discovery scope','The failing level stops at its counterexample; later orders are unexplored.',coverage(BEFORE))+policyPanel()+links();
}
function reduce() {
 const r=BEFORE.reduction;
 const grantCopy=r.after.executed_grants<r.before.executed_grants?'The recorded execution became shorter.':'The recorded execution did not become shorter.';
 return hero('03','Keep the same failure. Remove forcing choices.','Every candidate is re-executed. The selected stream, receiver and contract rule must still fail; a different failure is insufficient.')+`<div class="cards">${card('Forcing decisions',`${r.before.constraints} → ${r.after.constraints}`,'Verified constraints, distinct from executed steps.','good')}${card('Executed grants',`${r.before.executed_grants} → ${r.after.executed_grants}`,grantCopy)}${card('Restarts',`${r.before.restarts} → ${r.after.restarts}`,'Fault removal was checked when the budget permitted.')}</div>`+`<div class="split">${panel('Remaining choices','Unforced grants follow the recorded completion policy.',code(r.constraints))}${panel('Same failure predicate','Rule and receiver remain fixed.',code({stream:FINDING.stream,receiver:FINDING.consumer,rule:FINDING.contract_rule,candidates_rechecked:r.candidates_rechecked,minimality:r.minimality}))}</div>`+links();
}
function replay() {
 if(!REPLAY) return hero('04','Replay is not recorded in this snapshot.','The search finding is retained, but this snapshot contains no measured reproduction rate.')+panel('Next step','Provide the matching replay receipt, or replay into a fresh output directory.',code('interleave replay path/to/witness.json --output runs/new-replay'))+links();
 return hero('04','Reproduce the same contract failure.','The policy, projection, receiver predicate, executable and forcing decisions are pinned. Inconclusive attempts stay in the denominator.')+`<div class="cards">${card('Same violation reproduced',REPLAY.reproduction_rate,'Observed fresh attempts on this recorded platform.',REPLAY.reproduced?'good':'bad')}${card('Completed attempts',REPLAY.completed_runs,`${REPLAY.requested_runs} requested · ${REPLAY.attempted_runs} attempted`)}${card('Inconclusive attempts',REPLAY.inconclusive_runs,'A timeout never counts as a clean pass.')}</div>`+panel('Recorded attempts','These are saved outcomes, not a live replay session.',`<div class="replay-grid">${REPLAY.trials.map(row => `<div class="attempt ${row.reproduced?'':'missed'}">${row.attempt}<span>${row.reproduced?'REPRODUCED':h(row.trial.status)}</span></div>`).join('')}</div>`)+links();
}
function repair() {
 return hero('05',DATA.confirmed?'The candidate passes the same declared scope.':'The candidate has not established a repair.','Policy, publisher inputs, optional reference, projection, bounds, fault domain and execution platform match. A passing result applies to this recorded scope.')+`<div class="cards">${card('Candidate result',DATA.confirmed?'Passed':AFTER.status==='failure'?'Still failing':'Incomplete',DATA.confirmed?'All declared bounds and placements completed.':'Inspect incomplete executions or remaining violations.',DATA.confirmed?'good':AFTER.status==='failure'?'bad':'pending')}${card('Candidate trials',AFTER.total_trials,`Declared maximum k = ${AFTER.bounds.max_preemptions}`)}${card('Policy identity','Same policy','The candidate was checked against the original product promise.','good')}</div>`+`<div class="split">${panel('Baseline','An observed violation is required to establish a repair.',coverage(BEFORE))}${panel('Candidate','Coverage is reconstructed from retained trial records.',coverage(AFTER))}</div>`+panel('What the result establishes','The scope is explicit, even when the candidate passes.','<p class="small muted">The comparison covers the declared checkpoint and restart domain. It does not establish arbitrary operating-system schedules, production deadlines or new target execution during review.</p>')+policyPanel()+links();
}
const VIEWS={failure,search,reduce,replay,repair};
function updateTrace() {
 const container=document.getElementById('trace-wrap'); if(!container) return;
 const focused=document.activeElement?.dataset.grant;
 const decision=TRACE.decisions[state.grant];
 document.getElementById('grant').value=state.grant;
 document.getElementById('grant').setAttribute('aria-valuetext',`Grant ${state.grant}: ${decision.checkpoint}`);
 document.getElementById('grant-number').textContent=`${state.grant+1} / ${TRACE.decisions.length}`;
 document.getElementById('trace-caption').textContent=`Grant ${state.grant} · actor ${decision.actor} · ${decision.checkpoint}`;
 container.innerHTML=`<table class="coverage"><thead><tr><th>Grant</th><th>Actor</th><th>Checkpoint</th></tr></thead><tbody>${TRACE.decisions.map((row,i) => `<tr class="${i===state.grant?'selected':''}"><td><button class="trace-grant" data-grant="${i}" aria-label="Inspect grant ${i}" aria-current="${i===state.grant?'step':'false'}">${i}</button></td><td>${row.actor}</td><td>${h(row.checkpoint)}</td></tr>`).join('')}</tbody></table>`;
 const deliveries=TRACE.observations.consumer_samples.filter(row => row.coordinator_grant===state.grant);
 document.getElementById('grant-inspector').innerHTML=`<span class="label">GRANT ${state.grant}</span><h3>Actor ${decision.actor}</h3><p>${h(decision.checkpoint)}</p><div class="divider"></div><span class="label">OBSERVED DELIVERY</span>${deliveries.length?deliveries.map(row => `<p>Sequence ${h(row.sequence)}<br>Source ${h(row.source_instance)}<br>Health at this delivery: ${row.processes_alive===true?'alive':'unverified'}</p>`).join(''):'<p>No receiver delivery recorded at this grant.</p>'}`;
 const selected=container.querySelector('tr.selected');
 if(selected)container.scrollTop+=selected.getBoundingClientRect().top-container.getBoundingClientRect().top-container.clientHeight/2+selected.clientHeight/2;
 if(focused!==undefined)container.querySelector(`button[data-grant="${focused}"]`)?.focus({preventScroll:true});
}
function chooseGrant(value) {state.grant=Math.max(0,Math.min(TRACE.decisions.length-1,Number(value)));updateTrace();}
function render() {
 document.getElementById('stages').innerHTML=STAGES.map(([id,label],i) => `<button class="nav-item ${state.stage===id?'active':''}" role="tab" id="tab-${id}" data-stage="${id}" aria-controls="main" aria-selected="${state.stage===id}" tabindex="${state.stage===id?'0':'-1'}"><span class="num">0${i+1}</span>${label}<span class="nav-arrow" aria-hidden="true">→</span></button>`).join('');
 const i=STAGES.findIndex(([id]) => id===state.stage);
 document.getElementById('stages').setAttribute('role','tablist');
 document.getElementById('stages').setAttribute('aria-label','Contract evidence stages');
 document.getElementById('stages').setAttribute('aria-orientation',innerWidth<=720?'horizontal':'vertical');
 document.getElementById('nav-current').textContent=STAGES[i][1];
 document.getElementById('stage-count').textContent=`0${i+1} / 05`;
 document.getElementById('stage-progress').style.width=`${(i+1)*20}%`;
 const main=document.getElementById('main');main.setAttribute('role','tabpanel');main.setAttribute('aria-labelledby',`tab-${state.stage}`);main.innerHTML=VIEWS[state.stage]();
 updateTrace();
}
function select(id,focus=false) {if(!VIEWS[id])return;clearInterval(timer);timer=null;state.stage=id;history.replaceState(null,'',`#${id}`);render();if(focus)document.getElementById('stage-title').focus();}
const scope=document.getElementById('scope-panel'),toggle=document.getElementById('scope-toggle');
function closeScope(){scope.hidden=true;toggle.setAttribute('aria-expanded','false');toggle.focus();}
document.addEventListener('click',event => {
 const button=event.target.closest('button,a[data-stage]');if(!button)return;
 if(button.dataset.stage){event.preventDefault();select(button.dataset.stage,true);return;}
 if(button.dataset.grant!==undefined){chooseGrant(button.dataset.grant);return;}
 const action=button.dataset.action;
 if(action==='scope'){scope.hidden=!scope.hidden;toggle.setAttribute('aria-expanded',String(!scope.hidden));if(!scope.hidden){scope.innerHTML=`<div class="scope-head"><h2>Evidence & scope</h2><button class="btn" data-action="close-scope">Close</button></div><p>${NATIVE?'QNX target execution':'Linux host execution'}. This page shows recorded results and makes no connection to the target.</p><h3>Observation boundary</h3><p>Final gateway session. Earlier setup-session deliveries are outside the selected projection.</p><h3>Selected policy</h3>${code(POLICY)}<h3>Independent consistency checks</h3><p>Search coverage, reduction and any colocated replay were reconstructed before export. Hashes do not authenticate the original machine.</p><a href="audit.json">Open consistency checks ↗</a>`;scope.querySelector('button').focus();}return;}
 if(action==='close-scope'){closeScope();return;}
 if(action==='inspect'){document.getElementById('trace-wrap').focus();return;}
 if(action==='previous'||action==='next'){chooseGrant(state.grant+(action==='next'?1:-1));return;}
 if(action==='play'){if(timer){clearInterval(timer);timer=null;button.textContent='Play trace';}else{button.textContent='Pause trace';timer=setInterval(()=>{chooseGrant((state.grant+1)%TRACE.decisions.length);},650);}}
});
document.addEventListener('input',event => {if(event.target.id==='grant')chooseGrant(event.target.value);});
document.addEventListener('keydown',event => {
 if(!scope.hidden){if(event.key==='Escape'){event.preventDefault();closeScope();}if(event.key==='Tab'){const nodes=[...scope.querySelectorAll('button,a')];if(event.shiftKey&&document.activeElement===nodes[0]){event.preventDefault();nodes.at(-1).focus();}else if(!event.shiftKey&&document.activeElement===nodes.at(-1)){event.preventDefault();nodes[0].focus();}}return;}
 const tab=event.target.closest('.nav-item');
 if(tab&&['ArrowLeft','ArrowRight','ArrowUp','ArrowDown','Home','End'].includes(event.key)){event.preventDefault();const current=STAGES.findIndex(([id])=>id===tab.dataset.stage);const next=event.key==='Home'?0:event.key==='End'?STAGES.length-1:(current+(['ArrowRight','ArrowDown'].includes(event.key)?1:-1)+STAGES.length)%STAGES.length;select(STAGES[next][0]);document.getElementById(`tab-${state.stage}`).focus();}
 if(event.target.id==='trace-wrap'&&['ArrowLeft','ArrowRight'].includes(event.key)){event.preventDefault();chooseGrant(state.grant+(event.key==='ArrowRight'?1:-1));}
});
window.addEventListener('hashchange',()=>select(location.hash.slice(1)));
window.addEventListener('resize',()=>document.getElementById('stages').setAttribute('aria-orientation',innerWidth<=720?'horizontal':'vertical'));
select(VIEWS[location.hash.slice(1)]?location.hash.slice(1):'failure');
