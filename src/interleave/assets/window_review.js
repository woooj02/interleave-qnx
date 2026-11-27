'use strict';
const DATA=JSON.parse(document.getElementById('review-data').textContent);
const RESULT=DATA.comparison, INPUTS=DATA.observations, POLICY=INPUTS.contract;
const h=value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const STAGES=[['failure','Inspect the baseline'],['candidate','Check the candidate'],['policy','The product promise']];
let stage='failure';
document.body.classList.add('contract-review','window-review');
document.title='Interleave · Service recovery';
document.getElementById('platform').textContent='FINITE WINDOWS · RECORDED DATA';
document.getElementById('scope-note').textContent='SUPPLIED OBSERVATIONS · NO SCHEDULE COVERAGE';
document.querySelector('.rail-foot > a').href='evidence/recovery-comparison.json';
document.querySelector('.rail-foot > a').textContent='Comparison receipt ↗';
const code=value=>`<pre class="code">${h(JSON.stringify(value,null,2))}</pre>`;
const panel=(title,note,body)=>`<section class="panel"><div class="panel-head"><div><h2>${h(title)}</h2><p>${h(note)}</p></div></div><div class="panel-body">${body}</div></section>`;
const card=(label,value,note,kind='')=>`<div class="card ${kind}"><div class="label">${h(label)}</div><div class="metric">${h(value)}</div><p>${h(note)}</p></div>`;
const hero=(number,title,note,fact='')=>`<div class="eyebrow">${number} / SERVICE RECOVERY CONTRACT</div><div class="hero ${fact?'with-fact':''}"><div><h1 id="stage-title" tabindex="-1">${h(title)}</h1><p class="subtitle">${h(note)}</p></div>${fact||'<span class="tag">Finite observations</span>'}</div>`;
const links=()=>'<div class="evidence-links"><a href="evidence/before.json">Baseline observations ↗</a><a href="evidence/candidate.json">Candidate observations ↗</a><a href="evidence/contract.json">Original contract ↗</a><a href="evidence/recovery-comparison.json">Comparison receipt ↗</a><a href="manifest.json">Evidence hashes ↗</a></div>';
const labels={pre_fence_delivery:'Old data crossed the session boundary',buffered_events_missing:'Required event history is missing',required_event_missing:'A required event was not received',isolated_subscription_fence_changed:'The logical subscription changed',isolated_observable_output_changed:'Recovery changed a required receiver history',payload_changed:'The received value differs from the publisher',duplicate_event:'An event was delivered more than once',recovery_progress_missing:'No required progress was observed'};
const reasons={publisher_inputs_differ:'Publisher traffic changed between windows.',session_context_differs:'The comparison moved the source binding or session boundary.',observation_window_incomplete:'An observer did not cover a complete window.',baseline_contains_no_violation:'The baseline did not establish a contract violation.',candidate_inconclusive:'The candidate evidence cannot decide the contract.',candidate_still_violates_contract:'The candidate still violates the same product promise.',same_contract_and_inputs_pass_in_candidate_window:'The candidate passed the same contract with matching publisher traffic and subscription context.'};
function findings(result) {
 const rows=[...result.violations.map(row=>[row,'Violation']),...result.uncertainties.map(row=>[row,'Uncertain'])];
 return rows.length?rows.map(([row,status])=>`<article class="note"><strong>${h(status)} · ${h(labels[row.rule]??row.rule.replaceAll('_',' '))}</strong><p>${h(row.stream??'')} → ${h(row.consumer??'')}${row.sequence!==undefined?` · sample #${h(row.sequence)}`:''}${row.sequences?` · recorded missing versions ${h(row.sequences.map(v=>'#'+v).join(', '))}${row.count>row.sequences.length?' (partial list)':''}`:''}</p><details><summary>Exact evidence</summary>${code(row)}</details></article>`).join(''):'<p>No contract violations or unresolved observations in this finite window.</p>';
}
function deliveries(window) {
 return `<div class="coverage-wrap"><table class="coverage"><thead><tr><th>Stream → receiver</th><th>Source</th><th>Session</th><th>Sequence</th><th>Observed value</th></tr></thead><tbody>${window.consumer.deliveries.map(row=>`<tr><td>${h(row.stream)} → ${h(row.consumer)}</td><td>${h(row.source_instance)}</td><td>${h(row.session)}</td><td>#${h(row.sequence)}</td><td>${h(JSON.stringify(row.value))}</td></tr>`).join('')}</tbody></table></div>`;
}
function flowResults(result) {
 return `<div class="coverage-wrap"><table class="coverage"><thead><tr><th>Reader</th><th>Data meaning</th><th>Observed contract result</th></tr></thead><tbody>${POLICY.flows.map(row=>{
  const matches=f=>f.stream===row.stream&&f.consumer===row.consumer;
  const failed=result.violations.some(matches),unknown=result.uncertainties.some(f=>matches(f)||f.stream===undefined);
  return `<tr><td>${h(row.stream)} → ${h(row.consumer)}</td><td>${h(row.semantics)}</td><td>${failed?'Violation':unknown?'Uncertain':'Clean in this window'}</td></tr>`;
 }).join('')}</tbody></table></div>`;
}
function origin(window) {
 const p=window.provenance??{};
 return {recorded_system:p.system??'Not supplied',broker:p.broker??'Not supplied',broker_sha256:p.broker_sha256??'Not supplied',publisher_complete:window.publisher.complete,consumer_complete:window.consumer.complete,scope:p.scope??'Supplied finite observation window'};
}
function originPanel(window) {
 const value=origin(window);
 return panel('Recorded origin','Declared provenance and observer completeness; not machine authentication.',`<div class="policy-grid"><div><span class="label">RECORDED SYSTEM</span><p>${h(value.recorded_system)}</p><span class="label">COMPONENT</span><p>${h(value.broker)}</p></div><div><span class="label">PUBLISHER CAPTURE</span><p>${value.publisher_complete?'Complete window':'Incomplete'}</p><span class="label">RECEIVER CAPTURE</span><p>${value.consumer_complete?'Complete window':'Incomplete'}</p></div></div><details><summary>Identity and scope details</summary>${code(value)}</details>`);
}
function failure() {
 const bad=RESULT.before.status==='violation';
 const first=RESULT.before.violations[0],flow=POLICY.flows.find(row=>row.stream===first?.stream&&row.consumer===first?.consumer);
 let fact='';
 if(first?.rule==='pre_fence_delivery'&&first.publisher_fence?.lower!==null&&first.publisher_fence?.lower!==undefined)fact=`<aside class="fact-card"><span class="fact-kicker">THE CONTRACT THAT FAILED</span><div class="fact-relation ${`${first.sequence}${first.publisher_fence.lower}`.length>14?'compact':''}"><span class="fact-number">#${h(first.sequence)}</span> ${flow?.semantics==='latest-state'?'is before':'is not after'} <span class="fact-number">#${h(first.publisher_fence.lower)}</span></div><p>The delivered sample does not meet this session's data requirement.</p><div class="fact-foot">${h(first.stream)} → ${h(first.consumer)}</div></aside>`;
 else if(first?.sequences)fact=`<aside class="fact-card"><span class="fact-kicker">REQUIRED HISTORY MISSING</span><div class="fact-equation">${h(first.count??first.sequences.length)}</div><p>Committed versions ${h(first.sequences.map(v=>'#'+v).join(', '))}${first.count>first.sequences.length?' (partial list)':''} did not reach this reader.</p><div class="fact-foot">${h(first.stream)} → ${h(first.consumer)}</div></aside>`;
 return hero('01',bad?(labels[first?.rule]??'The receiver violated its data contract.'):'The baseline does not establish a violation.','Publisher and receiver records decide the data requirement. Successful process or protocol checks alone do not decide freshness, event history or subscription continuity.',fact)+
 `<div class="cards">${card('Baseline',bad?'Violation':RESULT.before.status==='clean'?'Clean':'Uncertain','Assessment of the original product promise.',bad?'bad':'pending')}${card('Received records',INPUTS.before.consumer.deliveries.length,'Observed deliveries, not scheduler grants.')}${card('Candidate',RESULT.status==='observed_repair'?'Passed':RESULT.status==='candidate_violation'?'Still failing':'Incomplete','Passing applies to one matched observation window.',RESULT.status==='observed_repair'?'good':'pending')}</div>`+
 panel('Each reader has its own promise','One valid state reader cannot establish another reader’s event history or subscription continuity.',flowResults(RESULT.before))+panel('What failed','Specific findings are kept separate from uncertainties.',findings(RESULT.before))+panel('The baseline receiver history','Rows are delivery observations. Their order is not a complete operating-system trace.',deliveries(INPUTS.before))+originPanel(INPUTS.before)+links();
}
function candidate() {
 const passed=RESULT.status==='observed_repair';
 return hero('02',passed?'The candidate passes this observation window.':'This candidate has not established an observed repair.',reasons[RESULT.reason]??RESULT.reason)+
 `<div class="cards">${card('Candidate',passed?'Passed':RESULT.status==='candidate_violation'?'Still failing':'Incomplete','Finite candidate assessment under the original promise.',passed?'good':'pending')}${card('Publisher traffic',RESULT.matching_publisher_inputs?'Matches':'Changed','Source, sequence and payload records compared.',RESULT.matching_publisher_inputs?'good':'bad')}${card('Subscription context',RESULT.matching_session_context?'Matches':'Changed','A fixed cursor or explicit reference may define this boundary.',RESULT.matching_session_context?'good':'bad')}</div>`+
 panel('Each candidate reader','Results include declared isolation relations, rather than only local delivery checks.',flowResults(RESULT.candidate))+panel('Candidate findings','Missing or ambiguous evidence cannot become a passing result.',findings(RESULT.candidate))+panel('The candidate receiver history','Compare actual deliveries with the baseline and the unchanged contract.',deliveries(INPUTS.candidate))+panel(passed?'What this result establishes':'A repair is still unestablished','The result is deliberately limited.',`<p class="contract-explanation">${passed?'The baseline violated the contract and a complete matched candidate window passed. This supports the observed repair in these windows.':'This comparison has not established a repair. A baseline violation, matching traffic and subscription context, and a complete clean candidate are required.'} It does not establish every schedule, future delivery, fault causality or production deadlines. This page performs no new target execution.</p>`)+links();
}
function policy() {
 return hero('03','Keep the product promise fixed.','The same contract is evaluated before and after the change. Changing traffic or moving an unreferenced fresh-event boundary makes the comparison inconclusive.')+
 panel('Declared data requirements','Fresh events, retained state and buffered history are different product promises.',POLICY.flows.map(row=>`<article class="note"><strong>${h(row.stream)} → ${h(row.consumer)}</strong><p>${h({'fresh-events':'Only events after the publisher boundary','latest-state':'The most recent committed state','buffered-events':'Event history after the declared resume cursor'}[row.semantics])}</p><p>${h({'at-most-once':'No duplicate events; intermediate events may be omitted','at-least-once':'Every required event; repeats permitted','exactly-once':'Every required event once'}[row.delivery]??'Intermediate states may be coalesced')}. ${row.ordering==='any-order'?'Any order permitted.':'Preserve version order.'}</p>${row.resume_after?`<p>Resume after source ${h(row.resume_after.source_instance)}, sequence #${h(row.resume_after.sequence)}.</p>`:''}${row.isolated?'<p>The original logical subscription and semantic output must match the supplied reference.</p>':''}</article>`).join(''))+
 panel('Full policy and optional reference','Captured with the original documents and checksums.',`<details><summary>Policy</summary>${code(POLICY)}</details>${INPUTS.reference?`<details><summary>Matched reference</summary>${code(INPUTS.reference)}</details>`:''}`)+links();
}
const views={failure,candidate,policy},scope=document.getElementById('scope-panel'),toggle=document.getElementById('scope-toggle');
function render() {
 document.getElementById('stages').innerHTML=STAGES.map(([id,label],i)=>`<button class="nav-item ${stage===id?'active':''}" role="tab" id="tab-${id}" data-stage="${id}" aria-controls="main" aria-selected="${stage===id}" tabindex="${stage===id?'0':'-1'}"><span class="num">0${i+1}</span>${label}<span class="nav-arrow" aria-hidden="true">→</span></button>`).join('');
 const i=STAGES.findIndex(([id])=>id===stage),nav=document.getElementById('stages');nav.setAttribute('role','tablist');nav.setAttribute('aria-orientation',innerWidth<=720?'horizontal':'vertical');
 document.getElementById('nav-current').textContent=STAGES[i][1];document.getElementById('stage-count').textContent=`0${i+1} / 03`;document.getElementById('stage-progress').style.width=`${(i+1)*100/3}%`;
 const main=document.getElementById('main');main.setAttribute('role','tabpanel');main.setAttribute('aria-labelledby',`tab-${stage}`);main.innerHTML=views[stage]();
}
function select(id,focus=false) {if(!views[id])return;stage=id;history.replaceState(null,'',`#${id}`);render();if(focus)document.getElementById('stage-title').focus();}
function closeScope(){scope.hidden=true;toggle.setAttribute('aria-expanded','false');toggle.focus();}
document.addEventListener('click',event=>{
 const target=event.target.closest('button,a[data-stage]');if(!target)return;
 if(target.dataset.stage){event.preventDefault();select(target.dataset.stage,true);return;}
 if(target.dataset.action==='close-scope'){closeScope();return;}
 if(target.dataset.action==='scope'){scope.hidden=!scope.hidden;toggle.setAttribute('aria-expanded',String(!scope.hidden));if(!scope.hidden){scope.innerHTML=`<div class="scope-head"><h2>Evidence & scope</h2><button class="btn" data-action="close-scope">Close</button></div><p>Two supplied finite windows. This snapshot checks no live target and claims no bounded schedule coverage.</p><p>Raw documents are preserved. Hashes identify their bytes; they do not authenticate their origin.</p><a href="audit.json">Open consistency checks ↗</a>`;scope.querySelector('button').focus();}}
});
document.addEventListener('keydown',event=>{
 if(!scope.hidden){if(event.key==='Escape'){event.preventDefault();closeScope();}if(event.key==='Tab'){const nodes=[...scope.querySelectorAll('button,a')];if(event.shiftKey&&document.activeElement===nodes[0]){event.preventDefault();nodes.at(-1).focus();}else if(!event.shiftKey&&document.activeElement===nodes.at(-1)){event.preventDefault();nodes[0].focus();}}return;}
 const tab=event.target.closest('.nav-item');
 if(tab&&['ArrowLeft','ArrowRight','ArrowUp','ArrowDown','Home','End'].includes(event.key)){event.preventDefault();const i=STAGES.findIndex(([id])=>id===tab.dataset.stage),next=event.key==='Home'?0:event.key==='End'?2:(i+(['ArrowRight','ArrowDown'].includes(event.key)?1:-1)+3)%3;select(STAGES[next][0]);document.getElementById(`tab-${stage}`).focus();}
});
window.addEventListener('hashchange',()=>select(location.hash.slice(1)));
window.addEventListener('resize',()=>document.getElementById('stages').setAttribute('aria-orientation',innerWidth<=720?'horizontal':'vertical'));
select(views[location.hash.slice(1)]?location.hash.slice(1):'failure');
