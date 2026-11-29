import type { GlowEvent, MsgEvent, NodeEvent, ScriptItem, UpdateEvent } from "./types";

/**
 * Built-in demo: a product-analytics agent team investigating a drop in app
 * sign-ups after a release. Fictional data. Exercises everything the UI can
 * show: waiting steps, parallel agents, peer-to-peer messages, a failing tool
 * call and a retry, and a critic → revision loop.
 */
export const DEMO: ScriptItem[] = (() => {
  const D: ScriptItem[] = [];
  const at = (t: number, ev: GlowEvent) => D.push({ t, ev });
  const node = (t: number, o: Omit<NodeEvent, "type">) => at(t, { type: "node", ...o });
  const upd = (t: number, id: string, o: Omit<UpdateEvent, "type" | "id">) => at(t, { type: "update", id, ...o });
  const msg = (t: number, from: string, to: string, content: string, o: Partial<Omit<MsgEvent, "type">> = {}) =>
    at(t, { type: "message", from, to, content, ...o });

  node(0, {id:'orch', kind:'session', title:'Orchestrator', model:'claude-sonnet', role:'orchestrator',
    system:'You are the orchestrator of a product-analytics agent team.\n- Break the request into steps and delegate each to a specialist.\n- Keep an evidence ledger (ctx:// ids) and pass ids, not raw data.\n- Finish only when the critic returns APPROVE.',
    input:'Sign-up conversion in our mobile app fell from 4.1% to 2.6% after the v5.2 release. Find the most likely causes and draft a one-page summary for Monday\'s product review.'});
  node(.7, {id:'s1', kind:'step', parent:'orch', title:'Plan the investigation'});
  node(1.0, {id:'plan', kind:'agent', parent:'s1', title:'planner', role:'planning', model:'claude-sonnet',
    system:'You are a planning agent. Return a JSON plan of 3–6 steps. Each step: goal, owner_role, inputs, done_when. Prefer parallel steps when inputs are independent.',
    input:'Plan an investigation for:\n"Sign-up conversion fell from 4.1% to 2.6% after v5.2…"\n\nSpecialists: retriever, data-analyst, eng-analyst, writer, critic.\nTools: sql_query, vector_search, release_api, python_exec, kb_lookup.'});
  msg(1.1, 'orch', 'plan', 'Plan an investigation for the sign-up drop after v5.2. Specialists: retriever, data-analyst, eng-analyst, writer, critic. Tools: sql_query, vector_search, release_api, python_exec, kb_lookup.', {label:'plan request', tokens:412});
  upd(3.2, 'plan', {status:'done', tokens:1830, output:JSON.stringify({steps:[
    {goal:'Collect funnel events, support tickets, release notes', owner_role:'retriever', done_when:'evidence pack stored'},
    {goal:'Locate change point + suspect changes (parallel)', owner_role:'data-analyst, eng-analyst', done_when:'ranked causes with effect sizes'},
    {goal:'Draft one-page summary', owner_role:'writer', done_when:'draft v1'},
    {goal:'Review, fix, approve', owner_role:'critic → writer', done_when:'APPROVE'}]}, null, 2)});
  msg(3.3, 'plan', 'orch', 'Plan ready: 4 steps — retrieve → analyze (2 agents in parallel) → draft → review/fix loop.', {label:'plan', tokens:640});
  upd(3.5, 's1', {status:'done'});
  node(3.7, {id:'s2', kind:'step', parent:'orch', title:'Retrieve funnel & release data', status:'waiting'});
  node(3.85, {id:'s3', kind:'step', parent:'orch', title:'Analyze causes', status:'waiting'});
  node(4.0, {id:'s4', kind:'step', parent:'orch', title:'Draft summary', status:'waiting'});
  node(4.15, {id:'s5', kind:'step', parent:'orch', title:'Review & fix', status:'waiting'});

  upd(4.8, 's2', {status:'running'});
  node(5.0, {id:'ret', kind:'agent', parent:'s2', title:'retriever', role:'evidence collection', model:'claude-haiku',
    system:'You fetch evidence. Prefer structured data first, then documents. Always return row counts and source ids. Never summarise away numbers.',
    input:'Step 2/5 — collect:\n1. daily sign-up funnel events, 4 weeks before and after v5.2\n2. support tickets mentioning sign-up or login\n3. release notes and feature flags shipped in v5.2'});
  msg(5.1, 'orch', 'ret', 'Step 2/5 — collect funnel events (±4 weeks around v5.2), sign-up related support tickets, and the v5.2 release notes. Store as an evidence pack and return its id.', {tokens:380});
  node(5.9, {id:'t1', kind:'tool', parent:'ret', title:'sql_query', args:"SELECT date, platform, step, COUNT(DISTINCT user_id) AS users\nFROM analytics.funnel_events\nWHERE funnel = 'signup'\n  AND date BETWEEN '2026-09-01' AND '2026-10-31'\nGROUP BY 1,2,3;"});
  msg(5.95, 'ret', 't1', 'call sql_query(analytics.funnel_events, funnel=signup)');
  upd(7.4, 't1', {status:'done', result:'1,284 rows\nbiggest drop: "verify email" step, 71% → 48% completion'});
  msg(7.45, 't1', 'ret', '1,284 rows · drop concentrated at "verify email" (71% → 48%)');
  node(7.8, {id:'t2', kind:'tool', parent:'ret', title:'vector_search', args:{query:'sign up verification email not received', index:'support-tickets', k:8}});
  msg(7.85, 'ret', 't2', 'call vector_search("sign up verification email not received", k=8)');
  upd(9.1, 't2', {status:'done', result:'8 tickets: T-2291, T-2304, … · postmortem PM-112 (email deliverability)'});
  msg(9.15, 't2', 'ret', '8 tickets incl. T-2304 and postmortem PM-112');
  node(9.4, {id:'t3', kind:'tool', parent:'ret', title:'release_api.get_changes', args:{release:'v5.2', include:['commits','flags','config']}});
  msg(9.45, 'ret', 't3', 'call release_api.get_changes(v5.2)');
  upd(11.6, 't3', {status:'error', note:'504 timeout', result:'504 Gateway Timeout after 5.0s'});
  msg(11.65, 't3', 'ret', 'ERROR 504 Gateway Timeout after 5.0s');
  node(12.0, {id:'t3b', kind:'tool', parent:'ret', title:'release_api.get_changes', note:'retry · paged', args:{release:'v5.2', include:['commits','flags','config'], page_size:200}});
  msg(12.05, 'ret', 't3b', 'retry with paging (page_size=200)');
  upd(13.6, 't3b', {status:'done', result:'412 commits · 6 feature flags · 3 config changes'});
  msg(13.65, 't3b', 'ret', '412 commits, 6 flags, 3 config changes');
  upd(14.1, 'ret', {status:'done', tokens:4210, output:'Evidence pack ctx://signup/evidence-v1\n- 1,284 funnel rows\n- 8 support tickets + PM-112\n- v5.2: 412 commits, 6 flags, 3 config changes\nNote: release API timed out once; retried with paging.'});
  msg(14.2, 'ret', 'orch', 'Evidence ready → ctx://signup/evidence-v1 (1,284 rows · 8 tickets · v5.2 changes).', {tokens:220});
  upd(14.4, 's2', {status:'done'});

  upd(14.9, 's3', {status:'running'});
  node(15.1, {id:'sta', kind:'agent', parent:'s3', title:'data-analyst', role:'statistics', model:'claude-sonnet',
    system:'You are a data analyst. Quantify, don\'t speculate. Report effect sizes with confidence intervals and say what the data cannot show.',
    input:'Using ctx://signup/evidence-v1: when did the drop start, which funnel step drives it, which platforms?'});
  node(15.25, {id:'pro', kind:'agent', parent:'s3', title:'eng-analyst', role:'engineering review', model:'claude-sonnet',
    system:'You are a senior engineer. Link the drop to concrete changes in the release using commits, flags, config and past postmortems. Cite ids.',
    input:'Using ctx://signup/evidence-v1: which v5.2 changes touch sign-up or email verification? Check past postmortems.'});
  msg(15.2, 'orch', 'sta', 'Using ctx://signup/evidence-v1: when did the drop start, which funnel step drives it, which platforms?', {tokens:310});
  msg(15.35, 'orch', 'pro', 'Using ctx://signup/evidence-v1: which v5.2 changes touch sign-up or email verification? Check past postmortems.', {tokens:305});
  node(16.2, {id:'t4', kind:'tool', parent:'sta', title:'python_exec', args:"df = load('ctx://signup/evidence-v1/funnel')\nrate = df[df.step == 'completed'].groupby('date').users.sum() / df[df.step == 'start'].groupby('date').users.sum()\ncp = changepoint(rate, method='pelt')\ndf[df.date >= cp].pivot_table('users', 'platform', 'step', aggfunc='sum')"});
  msg(16.25, 'sta', 't4', 'run python_exec (change-point + platform split)');
  node(16.6, {id:'t5', kind:'tool', parent:'pro', title:'kb_lookup', args:{ids:['PM-112','FLAG-new_email_provider','CFG-email_rate_limit']}});
  msg(16.65, 'pro', 't5', 'kb_lookup(PM-112, FLAG-new_email_provider, CFG-email_rate_limit)');
  upd(18.2, 't5', {status:'done', result:'PM-112: new email providers need domain warm-up; inbox placement drops for ~2 weeks.\nFLAG-new_email_provider: enabled at 100% in v5.2.\nCFG-email_rate_limit: lowered from 50/s to 10/s.'});
  msg(18.25, 't5', 'pro', 'PM-112: provider switch → deliverability dip · new provider at 100% · rate limit lowered to 10/s');
  upd(19.0, 't4', {status:'done', result:'change point: 2026-10-06 (release day, p < 0.01)\nAndroid share of the drop: 63%'});
  msg(19.05, 't4', 'sta', 'change point 2026-10-06 · Android = 63% of the drop');
  msg(19.6, 'pro', 'sta', 'The email rate limit was lowered in v5.2. Can you check whether verification emails arrive later at peak hours, and whether late emails predict drop-off?', {label:'peer request', tokens:140});
  upd(19.7, 'sta', {note:'checking email delay'});
  msg(21.4, 'sta', 'pro', 'Median email delay at peak went from 4 s to 3 min. Delay vs drop-off: r = 0.71 (95% CI 0.58–0.80). The Android gap is separate: it follows a new keyboard bug on the email field.', {label:'peer reply', tokens:160});
  upd(22.2, 'sta', {status:'done', note:null, tokens:5120, output:'- Drop starts 2026-10-06, release day (p<0.01)\n- "Verify email" step carries most of it\n- Email delay ~ drop-off: r=0.71 (0.58–0.80)\n- Android carries 63%, linked to an input bug, not email delay'});
  upd(22.5, 'pro', {status:'done', tokens:3980, output:'Ranked causes:\n1. Lower email rate limit + new provider without warm-up (PM-112 pattern) → late or missing verification emails\n2. Android email field bug in v5.2 → users cannot finish the form'});
  msg(22.6, 'sta', 'orch', 'Data findings ready (change point, platform split, r=0.71).', {tokens:260});
  msg(22.8, 'pro', 'orch', 'Engineering findings ready: email delivery + Android form bug.', {tokens:240});
  upd(23.1, 's3', {status:'done'});

  upd(23.6, 's4', {status:'running'});
  node(23.8, {id:'wr', kind:'agent', parent:'s4', title:'writer', role:'report writing', model:'claude-sonnet',
    system:'You write one-page summaries for product reviews: summary, evidence, ranked causes, actions with owners and dates. No filler.',
    input:'Draft the summary from the data + engineering findings. Audience: Monday product review.'});
  msg(23.9, 'orch', 'wr', 'Draft a one-page summary from the data-analyst and eng-analyst findings. Audience: Monday product review.', {tokens:1450});
  upd(27.6, 'wr', {status:'done', tokens:2870, output:'# Sign-up drop after v5.2\n**Summary.** Conversion fell 4.1% → 2.6% from release day, mostly at email verification.\n**Causes.** (1) Verification emails delayed — new provider not warmed up, rate limit lowered. (2) Android email-field bug.\n**Actions.** Restore rate limit; fix Android bug.'});
  msg(27.7, 'wr', 'orch', 'Draft v1 ready.', {tokens:90});
  upd(27.9, 's4', {status:'done'});

  upd(28.4, 's5', {status:'running'});
  node(28.6, {id:'cr', kind:'agent', parent:'s5', title:'critic', role:'review', model:'claude-sonnet',
    system:'You review reports. Every claim must cite an evidence id. Return APPROVE, or a numbered list of issues.',
    input:'Review draft v1 against ctx://signup/evidence-v1.'});
  msg(28.7, 'orch', 'cr', 'Review draft v1 against ctx://signup/evidence-v1.', {tokens:1900});
  upd(30.6, 'cr', {note:'2 issues'});
  node(30.9, {id:'wr2', kind:'agent', parent:'s5', title:'writer · revision', role:'report writing', model:'claude-sonnet',
    system:'You write one-page summaries for product reviews: summary, evidence, ranked causes, actions with owners and dates. No filler.',
    input:'Revise draft v1 to fix the critic\'s issues.'});
  msg(30.95, 'cr', 'wr2', '1) "Android email-field bug" has no source — cite the bug ticket or soften the claim.\n2) Actions have no owners or dates.', {label:'2 issues', tokens:180});
  node(31.6, {id:'t6', kind:'tool', parent:'wr2', title:'sql_query', args:"SELECT issue_id, title, platform, status\nFROM tracker.issues\nWHERE component = 'signup-form'\n  AND created >= '2026-10-01';"});
  msg(31.65, 'wr2', 't6', 'call sql_query(tracker.issues, component=signup-form)');
  upd(32.9, 't6', {status:'done', result:'APP-5581 · Android: keyboard hides "Continue" on email field · OPEN'});
  msg(32.95, 't6', 'wr2', 'APP-5581 open since 7 Oct (one day after release)');
  upd(34.6, 'wr2', {status:'done', tokens:2440, output:'Draft v2\n- Cites APP-5581 for the Android form bug\n- Actions: restore email rate limit to 50/s (platform team, 2 Nov); warm up the new email domain (growth eng., 6 Nov); fix APP-5581 (mobile team, 4 Nov)'});
  msg(34.7, 'wr2', 'cr', 'v2 attached — source added (APP-5581), owners and dates assigned.', {tokens:1520});
  upd(36.0, 'cr', {status:'done', note:'APPROVE', tokens:2210, output:'APPROVE — every claim cites an evidence id; actions have owners and dates.'});
  msg(36.1, 'cr', 'orch', 'APPROVE ✔', {tokens:40});
  upd(36.3, 's5', {status:'done'});
  upd(36.8, 'orch', {status:'done', tokens:3100, output:'Summary v2 approved and ready for Monday.\nTop cause: verification emails delayed (new provider not warmed up + lower rate limit).\nSecond: Android email-field bug (APP-5581).'});
  return D.sort((a, b) => a.t - b.t);
})();
