// Exercise the actual UI handlers over loopback. Minimal DOM substitutes, not a rendering test.
import assert from 'node:assert/strict';
import {createHmac, randomBytes} from 'node:crypto';
import {spawn} from 'node:child_process';
import {once} from 'node:events';
import {mkdtemp, rm} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {setTimeout as wait} from 'node:timers/promises';

const root=await mkdtemp(join(tmpdir(),'pilot-'));
const password=randomBytes(22).toString('hex');
const env=Object.fromEntries(Object.entries(process.env).filter(([k])=>!k.startsWith('VOICE_')));
env.VOICE_DB=join(root,'test.db');
env.VOICE_SETUP_CODE=randomBytes(24).toString('hex');
env.VOICE_CALLING_HOURS='0-24'; // the flow runs a campaign at any time of day
const server=spawn(env.PYTHON||'python',['-m','uvicorn','app:app','--port','0','--no-access-log'],{env});
try {
    const origin=await new Promise((resolve,reject)=>{
        const timeout=setTimeout(()=>reject(Error('Server timed out')),10000);
        server.once('error',reject);
        server.stderr.on('data',buf=>{
            const match=buf.toString().match(/http:\/\/127\.0\.0\.1:\d+/);
            if(match){clearTimeout(timeout);resolve(match[0])}
        });
    });
    const http=globalThis.fetch;
    const source=await (await http(origin+'/app.js')).text();
    let cookie='',form,listener;
    const jar={};  // like a browser: keep every cookie by name
    const elements={};
    let tamper;  // {path, edit}: changes a JSON reply, for data only a live Control Plane call can create
    let fake=null;  // W2: (path,init) => a canned Response for the browser to see, or nothing
    const fetch=async(path,init)=>{
        assert(path.startsWith('/api/'));
        const canned=fake?.(path,init);
        if(canned)return canned;
        const reply=await http(origin+path,{...init,headers:{...init.headers,origin,cookie}});
        for(const c of reply.headers.getSetCookie()){const pair=c.split(';')[0];jar[pair.split('=')[0]]=pair}
        cookie=Object.values(jar).join('; ');
        if(tamper&&path.includes(tamper.path))return new Response(JSON.stringify(tamper.edit(await reply.json())),{status:reply.status});
        return reply;
    };
    const formNode=()=>form={};
    const el=id=>elements[id]??={focus(){},querySelector:q=>q==='form'?formNode():el(q)};
    const document={getElementById:el,querySelector:formNode,
        addEventListener:(k,v)=>{if(k==='click')listener=v}};
    const formData=class extends URLSearchParams{constructor(f){super(f.payload)}};
    // The source is the local application's own module from this test's isolated process.
    const app=new Function('document','fetch','FormData','location','setTimeout',
        '"use strict";\n'+source+'\nreturn {state:()=>t, busy:()=>busy, handlers};')
        (document,fetch,formData,{search:''},()=>0);
    const by=(list,id)=>list.find(v=>v.id===id);
    async function settle(){
        for(let i=0;i<500&&app.busy();i++)await wait(10);
        assert(!app.busy());
        for(const id of ['workspace','box','inboxtabs','inboxrows','reportrange','reportbody','quality']){
            for(const [,action] of (el(id).innerHTML??'').matchAll(/data-action="([^":]+).*?"/g)){
                assert(Object.hasOwn(app.handlers,action),'Unknown action '+action);
            }
        }
    }
    async function click(action){
        assert(['workspace','box','inboxtabs','inboxrows','reportrange','reportbody','quality'].map(id=>el(id).innerHTML??'').join('').includes('data-action="'+action+'"'),action);
        listener({target:{closest:()=>({dataset:{action}})}});
        await settle();
    }
    async function send(payload={}){
        form.payload=payload;
        form.onsubmit({preventDefault(){}});
        await settle();
    }
    await settle();
    await click('signup');
    await send({email:'owner@example.test',name:'Sample',password,code:env.VOICE_SETUP_CODE});
    await click('newSpace');
    await send({name:'Pilot',plan:'1'});
    assert.equal(app.state().balance.remaining,15000);
    await click('go:1');
    await click('agent:'+app.state().agents[0].id);
    await send({name:'Agent',greeting:'Hello',answer:'Nine to five',provider:'0',model:'0',active:'on',
        'q:0':'Fees','a:0':'Fees are on the website.','k:0':'fee, फीस',escalate:'complaint',unanswered:'on'});
    assert.deepEqual(app.state().agents[0].knowledge.map(e=>e.keywords),[['fee','फीस']]);
    assert(app.state().agents[0].escalation.on_unanswered);
    // Live transfer: the staff number is kept in full on the server and only ever shown masked.
    await click('agent:'+app.state().agents[0].id);
    assert(el('box').innerHTML.includes('Live transfer to staff') && el('box').innerHTML.includes('placeholder="No number saved"'));
    const edited={name:'Agent',greeting:'Hello',answer:'Nine to five',provider:'0',model:'0',active:'on',
        'q:0':'Fees','a:0':'Fees are on the website.','k:0':'fee, फीस',escalate:'complaint',unanswered:'on',transfer:'+91 00000 00777',announce:'on'};
    await send({...edited,tstart:'9',tend:''});
    assert.equal(el('toast').textContent,'Give both transfer hours, or leave both blank for calling hours');
    await send({...edited,tstart:'9',tend:'18'});
    assert.deepEqual(app.state().agents[0].transfer,{number:'+91••••••0777',announce:true,hours:{start:9,end:18}});
    assert(el('workspace').innerHTML.includes('Live transfer to +91••••••0777') && !JSON.stringify(app.state()).includes('0000000777'));
    await click('agent:'+app.state().agents[0].id);
    assert(el('box').innerHTML.includes('placeholder="+91••••••0777"') && el('box').innerHTML.includes('name="notransfer"') && el('box').innerHTML.includes('value="18"'));
    await send({...edited,transfer:'',tstart:'',tend:''});  // a blank number keeps the saved one
    assert.deepEqual(app.state().agents[0].transfer,{number:'+91••••••0777',announce:true,hours:null});
    // Live agent profile (W1): edit the draft, preview, publish, roll back; staff read only.
    const agentId=app.state().agents[0].id, box=()=>el('box').innerHTML;
    await click('profile:'+agentId);
    assert(box().includes('Live agent profile') && box().includes('Not live yet. Draft revision 1.') && box().includes('data-action="profileslot:lead_name"'));
    assert(box().includes('role="switch"') && /name="tool:end_call" type="checkbox" role="switch" checked\s+disabled/.test(box()) && box().includes('never sent with the profile'));
    assert(!box().includes('0000000777') && box().includes('Nothing published yet.'));
    await click('profileslot:programme');
    const profileForm={static:'You are the assistant for Pilot.',dynamic:'Caller {{lead_name}} asked about {{programme}}.',
        'lang:0':'on','greet:0':'Hello from Pilot','voice:0':'sarvam:bulbul-v2:anushka','lang:2':'on','greet:2':'नमस्ते','voice:2':'sarvam:bulbul-v2:anushka',
        stt:'sarvam:saarika-v2',tts:'sarvam',llm:'gemini:flash-lite, openai:gpt-mini',cache:'on','tool:next_batches':'on','tool:end_call':'',
        'tool:reserve_seat':'on',handoff:'on',hstart:'10',hend:'19',announce:'on',max_seconds:'480',wrap_up_seconds:'40',silence_seconds:'7',
        no_voice_seconds:'12',reply_tokens:'160',facts:'Next batch starts 5 January.\n\nFee ₹40,000.','out:0':'on','out:3':'on'};
    await send({...profileForm,dynamic:'Hi {{phone}}'});
    assert(el('toast').textContent.startsWith('Unknown slot {{phone}}'));
    await send({...profileForm,'lang:0':'','lang:2':''});
    assert.equal(el('toast').textContent,'Choose at least one language');
    await send(profileForm);
    assert.equal(el('toast').textContent,'Draft saved');
    assert(box().includes('Draft revision 2.') && box().includes('Caller {{lead_name}} asked about {{programme}}.') && box().includes('value="10"'));
    await click('profilepreview:'+agentId);
    await send({business:'Pilot',lead_name:'<Asha>',programme:'Data analytics',language:''});
    assert(el('profileout').innerHTML.includes('Caller &lt;Asha&gt; asked about Data analytics.'));
    await click('profile:'+agentId);
    await click('profilepublish:'+agentId);
    assert(box().includes('Draft revision 2 goes live as revision 1'));
    await send();
    assert.equal(el('toast').textContent,'Revision 1 is live');
    assert(box().includes('Live revision 1') && box().includes('Revision 1') && box().includes('<span class="pill green">Live</span>'));
    await send({...profileForm,facts:'Next batch starts 12 January.'});
    await click('profilepublish:'+agentId);
    await send();
    assert.equal(el('toast').textContent,'Revision 2 is live');
    await click('profileback:'+agentId+':1');
    assert(box().includes('published as revision 3'));
    await send();
    assert.equal(el('toast').textContent,'Revision 3 is live');
    assert(box().includes('copy of revision 1') && box().includes('Draft revision 3.'));
    const exported=await (await fetch('/api/spaces/'+app.state().workspace.id+'/agents/'+agentId+'/profile',{headers:{}})).json();
    assert.deepEqual([exported.live.revision,exported.live.profile.facts,exported.live.profile.tools.reserve_seat,exported.live.profile.tools.end_call,exported.live.profile.languages],
        [3,['Next batch starts 5 January.','Fee ₹40,000.'],false,true,['English','Hindi']]);
    await click('close');
    app.state().role='staff';  // the same page as staff sees it: read only
    await click('go:1');
    await click('profile:'+agentId);
    assert(box().includes('Only an owner can change or publish the profile.') && box().includes('<fieldset disabled>') && !box().includes('Save draft') && !box().includes('profilepublish') && !box().includes('Roll back'));
    await click('close');
    app.state().role='owner';
    await click('go:1');
    // W2: set up from documents. Drafting and web pages are off on this server.
    await click('agent:'+agentId);
    await click('sources:'+agentId);
    assert(el('box').innerHTML.includes('No documents yet') && el('box').innerHTML.includes('AI drafting is not set up') && !el('box').innerHTML.includes('srcurl'));
    await click('srcadd');
    await send({title:'',text:'Fees'});
    assert.equal(el('toast').textContent,'Give the pasted text a title');
    await send({title:'Brochure',text:'Sample Institute. Data Science batch starts 5 January. Fee 40000 rupees.'});
    assert(el('box').innerHTML.includes('Brochure') && el('box').innerHTML.includes('1 of 20 documents'));
    await click('srcfind');
    await send({q:'When does the batch start?'});
    assert(el('box').innerHTML.includes('5 January'));
    await send({q:'zebra'});
    assert(el('box').innerHTML.includes('Nothing found'));
    // The AI draft, with a canned suggestion at the browser boundary: no model is called.
    const suggestion={prompt_static:'You answer for Sample Institute.',prompt_dynamic:'Caller {{lead_name}}.',facts:['Batch starts 5 January.'],
        greeting:{English:'Hello from Sample Institute.',Hindi:'नमस्ते, Sample Institute.'},
        knowledge:[{question:'When does the batch start?',answer:'On 5 January.',keywords:['batch']},{question:'Skip me',answer:'No.',keywords:[]}]};
    fake=(path,init)=>path.endsWith('/draft-from-sources')?new Response(JSON.stringify({suggestion,truncated:false,notice:'AI suggestion — check before using'})):
        path.endsWith('/sources')&&init.method==='GET'?http(origin+path,{headers:{cookie}}).then(async r=>new Response(JSON.stringify({...await r.json(),drafting:true}))):null;
    await click('srcback');
    await click('srcdraft');
    assert(el('box').innerHTML.includes('AI suggestion — check before using') && el('box').innerHTML.includes('name="kb:1"'));
    await send({greet:'Hindi','kb:0':'on',profile:'on'});
    fake=null;
    const filled=el('box').innerHTML;
    assert(filled.includes('Agent settings') && filled.includes('>नमस्ते, Sample Institute.</textarea>') && filled.includes('value="When does the batch start?"'));
    assert(!filled.includes('Skip me') && !filled.includes('The live profile editor is not available yet'));
    // The ticked prompt and facts went to the profile DRAFT only; live is untouched.
    const prof=await (await fetch('/api/spaces/'+app.state().workspace.id+'/agents/'+agentId+'/profile',{headers:{}})).json();
    assert.deepEqual([prof.draft.profile.prompt.static,prof.draft.profile.prompt.dynamic,prof.draft.profile.facts],
        ['You answer for Sample Institute.','Caller {{lead_name}}.',['Batch starts 5 January.']]);
    assert.equal(app.state().agents[0].greeting,'Hello');  // nothing saved until the owner saves the form
    await send({...edited,greeting:'नमस्ते, Sample Institute.',transfer:'',tstart:'',tend:'','q:1':'When does the batch start?','a:1':'On 5 January.','k:1':'batch'});
    assert.deepEqual(app.state().agents[0].knowledge.map(e=>e.question),['Fees','When does the batch start?']);
    assert.equal(app.state().agents[0].greeting,'नमस्ते, Sample Institute.');
    await click('agent:'+agentId);
    await click('sources:'+agentId);
    await click('srcdel:'+el('box').innerHTML.match(/srcdel:([0-9a-f]{24})/)[1]);
    await send({});
    assert(el('box').innerHTML.includes('No documents yet'));
    await click('close');
    await click('go:3');
    await click('lead');
    await send({name:'<Sample>',reference:'sample',voice:'on',whatsapp:'on',evidence:'Test form',note:''});
    assert(el('workspace').innerHTML.includes('&lt;Sample&gt;'));
    await click('go:2');
    await click('test');
    await send({agent:'0',lead:'0',outcome:'0',language:'1'});
    assert(el('box').innerHTML.includes('Marathi'));
    await click('task:'+app.state().tasks[0].id);
    await send({note:'Done',due:'2028-02-01T11:30',owner:'0',closed:'on'});
    assert.equal(app.state().tasks[0].closed,1);
    await click('test');
    await send({agent:'0',lead:'0',outcome:'2',language:'1',question:'मला फीसबद्दल माहिती हवी'});
    assert(el('box').innerHTML.includes('Approved answer · Fees'));
    await click('go:4');
    await click('campaign');
    await send({agent:'0',language:'1',name:'Batch',audience:'0'});
    await click('batch:'+app.state().campaigns[0].id+':run');
    await send();
    assert.equal(app.state().campaigns[0].done,1);
    await click('go:8');
    const open=app.state().tasks.find(v=>!v.closed);
    assert(el('inboxrows').innerHTML.includes('&lt;Sample&gt;'));
    // W3: callbacks the live agent scheduled show under the follow-ups, escaped; none, no block.
    assert.equal(el('inboxcallbacks').innerHTML,'');
    tamper={path:'/inbox?',edit:d=>({...d,callbacks:[{id:'b1',lead:'l',lead_name:'<Cb>',reference:'r-1',at:1765790000,who:'human'}]})};
    await click('tab:open');
    tamper=undefined;
    assert(el('inboxcallbacks').innerHTML.includes('&lt;Cb&gt;') && el('inboxcallbacks').innerHTML.includes('Staff to call'));
    await click('resolve:'+open.id);
    assert(app.state().tasks.every(v=>v.closed));
    await click('tab:resolved');
    assert(el('inboxrows').innerHTML.includes('Reopen'));
    await click('resolve:'+open.id);
    assert(!by(app.state().tasks,open.id).closed);
    await click('tab:open');
    await click('task:'+open.id);
    await click('draft:'+open.id);
    assert(el('box').innerHTML.includes('Nothing is sent'));
    await click('copy');
    await click('close');
    // A filter value that is not an option here is dropped on render, so rows are not hidden.
    await el('inboxowner').onchange({target:{value:'nobody'}});
    assert(!el('inboxrows').innerHTML.includes('&lt;Sample&gt;'));
    await click('go:8');
    assert(el('inboxrows').innerHTML.includes('&lt;Sample&gt;'));
    // Overlapping filter changes: the latest wins and the CSV link matches it.
    await Promise.all([el('inboxowner').onchange({target:{value:'nobody'}}),el('inboxowner').onchange({target:{value:''}})]);
    assert(el('inboxrows').innerHTML.includes('&lt;Sample&gt;') && !el('inboxcsv').href.includes('owner='));
    // A follow-up created after the page loaded opens from the inbox.
    await fetch('/api/spaces/'+app.state().workspace.id+'/calls',{method:'POST',body:JSON.stringify({agent:app.state().agents[0].id,
        lead:app.state().leads[0].id,language:'English',outcome:'Escalated'}),headers:{'Content-Type':'application/json','X-Voice-Client':'web','Idempotency-Key':'late'}});
    await click('tab:open');
    const fresh=[...el('inboxrows').innerHTML.matchAll(/data-action="task:([0-9a-f]+)"/g)].map(m=>m[1]).find(id=>!by(app.state().tasks,id));
    assert(fresh);
    await click('task:'+fresh);
    assert(el('box').innerHTML.includes('Follow-up'));
    await click('close');
    // A follow-up owned by someone who joined after the page loaded keeps its owner in the editor.
    const space=app.state().workspace.id, json={'Content-Type':'application/json','X-Voice-Client':'web'};
    const {code}=await (await fetch('/api/spaces/'+space+'/invitations',{method:'POST',headers:json,body:JSON.stringify({email:'late@example.test'})})).json();
    const joined=await http(origin+'/api/signup',{method:'POST',headers:{...json,origin},
        body:JSON.stringify({name:'Late Helper',email:'late@example.test',password,code})});
    const helper=(await joined.json()).id;
    const row=(await (await fetch('/api/spaces/'+space+'/inbox?state=open',{headers:{}})).json()).rows.find(r=>r.id===fresh);
    await fetch('/api/spaces/'+space+'/tasks/'+fresh,{method:'PUT',headers:json,
        body:JSON.stringify({owner:helper,note:row.note,due:row.due,closed:false,version:row.version})});
    await click('tab:open');
    await click('task:'+fresh);
    assert(/selected>Late Helper</.test(el('box').innerHTML));
    await click('close');
    await click('go:5');
    const job=app.state().jobs[0].id;
    for(const action of ['fail','ok']){await click('job:'+job);await click('deliver:'+job+':'+action)}
    assert.equal(by(app.state().jobs,job).status,'delivered');
    await click('rule');
    await click('chip:name');
    assert(el('box').innerHTML.includes('Live WhatsApp template'));
    await send({name:'Callback note',outcome:'1',action:'0',template:'Hi {name}, we will call back.',delay:'10',active:'on',
        wa_template:'callback_note',wa_language:'mr',wa_params:'name, due'});
    assert.deepEqual([app.state().rules[0].outcome,app.state().rules[0].delay],['Callback',600]);
    assert.deepEqual([app.state().rules[0].wa_template,app.state().rules[0].wa_language,app.state().rules[0].wa_params],['callback_note','mr',['name','due']]);
    assert(el('workspace').innerHTML.includes('Callback note'));
    await click('rule:'+app.state().rules[0].id);
    await click('delrule:'+app.state().rules[0].id);
    await send();
    assert.equal(app.state().rules.length,0);
    // Review items from the live adapters, set up in the database as the adapters would leave them.
    const sql=async(statement,...args)=>{
        const child=spawn(env.PYTHON||'python',['-c','import sqlite3,sys;db=sqlite3.connect(sys.argv[1]);db.execute(sys.argv[2],sys.argv[3:]);db.commit()',
            env.VOICE_DB,statement,...args]);
        assert.equal((await once(child,'exit'))[0],0);
    };
    const waJob=app.state().jobs.find(j=>j.action==='whatsapp').id;
    await sql("UPDATE jobs SET status='review' WHERE id=?",waJob);
    await click('go:5');
    await click('refresh');
    await click('wareview:'+waJob);
    assert(el('box').innerHTML.includes('Allow resend'));
    await click('waresolve:'+waJob+':resend');
    assert.equal(by(app.state().jobs,waJob).status,'queued');
    const batch=app.state().campaigns.find(c=>c.name==='Batch'), contact=app.state().leads[0].id;
    await sql("UPDATE audience SET state='review' WHERE campaign=? AND lead=?",batch.id,contact);
    await sql("INSERT INTO live_audience VALUES(?,?,?,?,'review',NULL,NULL,strftime('%s'))",space,batch.id,contact,randomBytes(12).toString('hex'));
    await click('go:4');
    await click('refresh');
    await click('callreview:'+batch.id);
    assert(el('box').innerHTML.includes('Mark not called') && el('box').innerHTML.includes('voice:'+space+':'+batch.id));
    await click('callresolve:'+batch.id+':'+contact+':not_called');
    assert.deepEqual([by(app.state().campaigns,batch.id).excluded,app.state().live_review.length],[1,0]);
    // Call detail of a live call that was handed to staff, as the Control Plane event would leave it.
    const handed=app.state().calls[0].id;
    await sql("INSERT INTO live_calls VALUES(?,?,'sandbox','c_t1','outbound',strftime('%s'))",space,handed);
    await sql("INSERT INTO live_transfers VALUES(?,?,1,1,65)",space,handed);
    await sql("INSERT INTO call_recordings VALUES(?,?,'sandbox/c_t1.wav',strftime('%s'))",space,handed);
    await click('go:2');
    await click('detail:'+handed);
    assert(el('box').innerHTML.includes('Transferred to staff (1:05)') && el('box').innerHTML.includes('Live call'));
    assert(el('box').innerHTML.includes('Recording playback is not set up') && !el('box').innerHTML.includes('<audio'));  // no S3 in this run
    await sql("UPDATE live_transfers SET connected=0,seconds=0 WHERE call_id=?",handed);
    await click('close');
    await click('detail:'+handed);
    assert(el('box').innerHTML.includes('Transfer not answered') && !el('box').innerHTML.includes('Transferred to staff'));
    await click('close');
    // The contact's own STOP reply: shown as such, and an owner clears it only with evidence.
    await sql("INSERT INTO do_not_contact VALUES(?,?,NULL,strftime('%s'))",space,contact);
    await click('go:3');
    await click('refresh');
    await click('lead:'+contact);
    assert(el('box').innerHTML.includes('Set by the contact’s STOP reply') && el('box').innerHTML.includes('name="dnc"'));
    const stopped={name:'<Sample>',reference:'sample',voice:'on',whatsapp:'on',note:''};
    await send({...stopped,evidence:''});
    assert.equal(el('toast').textContent,'Record the contact\'s renewed consent: source and date');
    await send({...stopped,evidence:'Asked to hear from us again, 14 Dec'});
    assert.equal(by(app.state().leads,contact).dnc,0);
    await click('go:6');
    await click('buy:Pack');
    await send();
    await click('pay:'+app.state().orders[0].id+':ok');
    assert.equal(app.state().balance.remaining,17636);
    await click('go:6');
    await click('go:7');
    assert(el('workspace').innerHTML.includes('Live WhatsApp') && el('workspace').innerHTML.includes('practice delivery only'));
    await click('solution');
    await send({languages:'English\nMarathi\nHindi\n<Tamil>','next:0':'Return the call','due:0':'1','next:1':'Confirm visit','due:1':'1',
        'next:2':'','due:2':'0','next:3':'Human handoff','due:3':'0','priority:3':'on',newname:'Quote sent','next:new':'Send quote','due:new':'2'});
    assert(app.state().solution.languages.includes('<Tamil>'));
    assert.equal(app.state().solution.outcomes['Quote sent'].due,7200);
    assert(el('workspace').innerHTML.includes('Quote sent'));
    await click('go:4');
    await click('campaign');
    await send({agent:'0',language:'3',name:'Batch 2',audience:'0'});
    assert(el('workspace').innerHTML.includes('&lt;Tamil&gt;') && !el('workspace').innerHTML.includes('<Tamil>'));
    // Reports: presets, a custom range, a refused range, escaped names and a CSV link that follows the dates.
    await click('go:9');
    const report=()=>el('reportbody').innerHTML;
    assert(report().includes('Calls per day') && report().includes('role="img"') && report().includes('Show daily numbers'));
    assert(report().includes('Purchases') && report().includes('₹399'));  // owner: the paid pack
    assert(report().includes('&lt;Tamil&gt;') && !report().includes('<Tamil>'));
    assert(el('reportcsv').href.includes('/reports.csv?from='));
    // Quality card (owners): answer rate, delay against the gate, and no provider cost or margin.
    assert(el('quality').innerHTML.includes('Answer rate') && el('quality').innerHTML.includes('Go-live gate 900 ms') && !el('quality').innerHTML.includes('Cost per minute'));
    await click('quality:30');
    assert(el('quality').innerHTML.includes('aria-pressed="true" data-action="quality:30"') && el('quality').innerHTML.includes('last 30 days'));
    await click('range:30');
    assert(el('reportrange').innerHTML.includes('aria-pressed="true" data-action="range:30"'));
    el('repfrom').value='2026-01-01'; el('repto').value='2026-01-02';
    await click('range:custom');
    assert(el('reportcsv').href.endsWith('/reports.csv?from=2026-01-01&to=2026-01-02'));
    assert(report().includes('No campaigns created in this range') && el('reportnote').textContent.includes('2 days'));
    el('repto').value='2026-06-01';
    await click('range:custom');
    assert.equal(el('toast').textContent,'Choose at most 92 days');
    await click('range:month');
    assert(el('reportrange').innerHTML.includes('aria-pressed="true" data-action="range:month"'));
    // Checkout links: the owner's store addresses, then a lead's link checked against them and escaped in the form.
    await click('go:7');
    assert(el('workspace').innerHTML.includes('Store web addresses') && el('workspace').innerHTML.includes('None set') && el('workspace').innerHTML.includes('never a shared platform domain'));
    await click('go:3');
    await click('lead:'+contact);
    assert(el('box').innerHTML.includes('Checkout link · optional, needs the store’s web address'));
    await click('close');
    await click('go:7');
    await click('storehosts');
    assert(el('box').innerHTML.includes('Allowed addresses') && el('box').innerHTML.includes('a shared platform domain that hosts many shops would allow links to every shop on it'));
    await send({hosts:'shop.example.test\nhttps://evil.example.test'});
    assert.equal(el('toast').textContent,'Use web addresses like shop.example.test, without https:// or a path');
    await send({hosts:' Shop.Example.test \n'});
    assert.deepEqual(app.state().store_hosts,['shop.example.test']);
    assert(el('workspace').innerHTML.includes('<span class="pill blue">shop.example.test</span>'));
    await click('go:3');
    await click('lead:'+contact);
    assert(el('box').innerHTML.includes('Checkout link · optional, https:// on shop.example.test or a subdomain<input name="checkout_link" type="url"'));
    const linked={name:'<Sample>',reference:'sample',voice:'on',whatsapp:'on',note:'',evidence:''};
    await send({...linked,checkout_link:'http://shop.example.test/c/1'});
    assert.equal(el('toast').textContent,'The checkout link must start with https://');
    await send({...linked,checkout_link:'https://shop.example.test.evil.test/c/1'});
    assert.equal(el('toast').textContent,'The checkout link must be on shop.example.test');
    const cart='https://pay.shop.example.test/c?n="x"&b=<b>';
    await send({...linked,checkout_link:' '+cart+' '});
    assert.equal(by(app.state().leads,contact).checkout_link,cart);
    await click('lead:'+contact);
    assert(el('box').innerHTML.includes('value="https://pay.shop.example.test/c?n=&quot;x&quot;&amp;b=&lt;b&gt;"') && !el('box').innerHTML.includes('<b>"'));
    await send({...linked,checkout_link:''});
    assert.equal(by(app.state().leads,contact).checkout_link,null);
    await click('go:5');
    await click('rule');
    assert(el('box').innerHTML.includes('data-action="chip:checkout_link"') && el('box').innerHTML.includes('from name, business, agent, next_step, due, checkout_link'));
    await click('chip:checkout_link');
    await click('close');
    await click('go:7');
    await click('admin');
    // Platform admin ops: no rates by default, the operator enters them; a low balance shows the banner.
    assert(el('box').innerHTML.includes('Provider balances') && el('box').innerHTML.includes('No rate set') && !el('box').innerHTML.includes('Low provider balance'));
    await click('opsrates');
    assert(el('box').innerHTML.includes('Telephony · per second · millipaise<input name="telephony_second"') && el('box').innerHTML.includes('Language model input · per 1,000 tokens · millipaise<input name="llm_input_1k_tokens"'));
    await send({telephony_second:'700',stt_second:'1.5'});
    assert.equal(el('toast').textContent,'Invalid input');
    await send({telephony_second:'700',llm_input_1k_tokens:'600'});
    assert.equal(el('toast').textContent,'Cost rates saved');
    assert(el('box').innerHTML.includes('Scorecard · all workspaces') && el('box').innerHTML.includes('<span class="pill blue">700</span>') && el('box').innerHTML.includes('<span class="pill blue">600</span>'));
    await click('opsbalance:telephony');
    await send({rupees:'400'});
    assert(el('box').innerHTML.includes('role="alert">Low provider balance: Telephony about ₹400'));
    await click('opsdays:30');
    assert(el('box').innerHTML.includes('aria-pressed="true" data-action="opsdays:30"') && el('box').innerHTML.includes('Price per minute · Pack'));
    await click('hold:'+app.state().workspace.id+':pause');
    await send({reason:'Practice suspension'});
    assert(app.state().workspace.held);
    await click('hold:'+app.state().workspace.id+':restore');
    await send({reason:'Practice resumed'});
    assert(!app.state().workspace.held);
    await click('close');
    await click('invite');
    await send({email:'staff@example.test'});
    assert(el('box').innerHTML.includes('Invitation ready'));
    await click('close');
    // Security: forgot password, two-factor on, sign in with a recovery code, sessions, password change, two-factor off.
    const totp=(key,step)=>{const b=Buffer.alloc(8);b.writeBigUInt64BE(BigInt(step));const h=createHmac('sha1',key).update(b).digest(),o=h[19]&15;
        return String((h.readUInt32BE(o)&0x7fffffff)%1e6).padStart(6,'0')};
    const b32=s=>Buffer.from([...s].map(c=>'ABCDEFGHIJKLMNOPQRSTUVWXYZ234567'.indexOf(c).toString(2).padStart(5,'0')).join('').match(/.{8}/g).map(x=>parseInt(x,2)));
    await click('go:7');
    assert(el('workspace').innerHTML.includes('Two-factor off') && el('workspace').innerHTML.includes('Turn on two-factor sign-in to protect it'));
    await click('mfaOn');
    await send({password});
    const key=b32(el('box').innerHTML.match(/Setup key<input readonly value="([A-Z2-7 ]+)"/)[1].replaceAll(' ',''));
    const step=Math.floor(Date.now()/30000);
    await send({code:totp(key,step)});
    const recovery=el('box').innerHTML.match(/<code>([a-z2-7]{4}-[a-z2-7]{4})<\/code>/)[1];
    await click('close');
    assert(el('workspace').innerHTML.includes('Two-factor on'));
    await click('devices');
    assert(el('box').innerHTML.includes('This device'));
    await click('close');
    await click('spaces');
    await click('logout');
    await click('forgot');
    await send({email:'owner@example.test'});
    assert(el('workspace').innerHTML.includes('server log'));
    await click('login');
    await send({email:'owner@example.test',password});
    assert(el('workspace').innerHTML.includes('Two-factor sign-in') && !app.state());
    await send({code:'000000'});
    assert.equal(el('toast').textContent,'Invalid code');
    await send({code:recovery});
    assert.equal(app.state().balance.remaining,17636);
    await click('go:7');
    await click('password');
    await send({current:password,password:'a-different-password',again:'not-the-same-password'});
    assert.equal(el('toast').textContent,'The new passwords do not match');
    await send({current:password,password:'a-different-password',again:'a-different-password'});
    await click('password');
    await send({current:'a-different-password',password,again:password});
    assert(el('toast').textContent.startsWith('Password changed'));
    await click('mfaOff');
    await send({code:totp(key,step+1)});
    assert(el('workspace').innerHTML.includes('Two-factor off'));
    await click('spaces');
    await click('logout');
    await send({email:'owner@example.test',password});
    assert.equal(app.state().balance.remaining,17636);
    // Calling rules: protected staff numbers only ever shown masked, and a deletion request marked done by hand.
    await click('go:7');
    assert(el('workspace').innerHTML.includes('Protected staff numbers') && el('workspace').innerHTML.includes('Live calls stay off until at least one is listed'));
    await click('protectedNumbers');
    assert(el('box').innerHTML.includes('No protected numbers yet'));
    await send({phone:'0000088888'});
    assert.equal(el('toast').textContent,'Enter the number with its country code, like +91 and 10 digits');
    await send({phone:'+91 00000 88888',newlabel:'<Desk>'});
    assert.equal(el('toast').textContent,'Protected numbers saved');
    await click('protectedNumbers');
    assert(el('box').innerHTML.includes('<legend>+91••••••8888</legend>') && el('box').innerHTML.includes('value="&lt;Desk&gt;"') && !el('box').innerHTML.includes('0000088888'));
    await send({'label:0':'Desk'});  // the saved number is kept by its id
    await click('protectedNumbers');
    assert(el('box').innerHTML.includes('value="Desk"') && el('box').innerHTML.includes('Remove +91••••••8888'));
    await click('close');
    await click('go:2');
    await click('test');
    await send({agent:'0',lead:'0',language:'0',outcome:String(Object.keys(app.state().solution.outcomes).indexOf('Data deletion'))});
    assert.equal(app.state().leads[0].dnc,1);
    await click('go:7');
    await click('deletionRequests');
    assert(el('box').innerHTML.includes('The app does not delete data for you') && el('box').innerHTML.includes('&lt;Sample&gt;'));
    const request=el('box').innerHTML.match(/data-action="deletionDone:([0-9a-f]{24})"/)[1];
    await click('deletionDone:'+request);
    assert(el('box').innerHTML.includes('this only records that the request is complete'));
    await send();
    assert.equal(el('toast').textContent,'Deletion request marked done');
    assert(el('box').innerHTML.includes('No open requests') && el('box').innerHTML.includes('Marked done'));
    console.log('All eight views, forms, campaign, task, job retry, payment, two-factor, password and session persistence passed');
}finally{
    if(server.exitCode===null&&server.pid){const finished=once(server,'exit'); server.kill(); await finished}
    await rm(root,{recursive:true,force:true});
}

