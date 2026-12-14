
// Markup helpers. Only generated IDs and fixed action names are used for data-action.
const $=s=>document.getElementById(s), esc=x=>String(x??'').replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;').replaceAll("'","&#39;"),
paths=['M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z','M4 10v4m4-9v14m4-17v20m4-15v10m4-8v6','M7 3H4q-2 0-1 5 3 10 13 13 5 1 5-1v-4l-5-2-2 2q-5-2-6-6l2-2z','M15 21v-2a6 4 0 0 0-12 0v2 M13 7a4 4 0 1 0-8 0 4 4 0 0 0 8 0M17 4q6 3 0 7m1 4q4 1 3 6','M3 9l6-1 11-5v16L9 14l-6-1zM7 14l2 7h4l-2-6M9 8v6','M3 4h7v6H3z M14 14h7v6h-7z M10 7h5q3 0 3 3v4M6 10v5q0 2 3 2h5','M2 5h20v14H2zM2 10h20M6 15h4','M4 7h5m4 0h7M4 17h9m4 0h3M9 4v6h4V4zM13 14v6h4v-6z','M3 21h18M5 21V3h10v18m0-13h5v13M9 7h2M9 11h2m-2 4h2','M9 6l6 6-6 6','M6 9l6 6 6-6','M12 5v14M5 12h14','M6 6l12 12M6 18 18 6','M9 3h6q2 0 2 2v14q0 2-2 2H9q-2 0-2-2V5q0-2 2-2M11 18h2','M5 16h14l-1-3V9a6 6 0 0 0-12 0v4zM10 20h4','M12 2a10 10 0 1 1-.1 0M12 7v5l4 2','M5 12l5 5 9-10','M4 5h16v16H4zM4 10h16M8 3v4m8-4v4M8 15h3','M4 5h16v12H9l-5 4zM8 9h8M8 13h5','M5 6h14M5 12h14M5 18h14','M5 12h14m-6-6 6 6-6 6','M4 5h16v14H4zM4 10h16M10 5v14','M3 3v18h18M7 16v-5m5 5V7m5 9v-8'],
ic=i=>`<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${paths[i]}"/></svg>`,
brand=`<svg viewBox="0 0 36 36"><rect width="36" height="36" rx="11" fill="#3555d9"/><path d="M7 12v5m5-8v14m6-9v14m6-18v12m5-14v7" stroke="white" stroke-width="3" stroke-linecap="round"/></svg>`,
btn=(name,fn,c='',i)=>`<button type="button" class="${c}" data-action="${fn}">${i==null?'':ic(i)}${name}</button>`,
pill=(name,c='blue')=>`<span class="pill ${c}">${esc(name)}</span>`,tile=(i,c='blue')=>`<span class="tile ${c}">${ic(i)}</span>`,
initial=n=>esc(n.split(' ').map(x=>x[0]).join('').slice(0,2).toUpperCase()),
av=(n,i=0)=>`<span class="avatar ${['violet','aqua','blue','amber'][i%4]}">${initial(n)}</span>`,
field=(title,key,value='',type='text')=>`<label>${title}<input required maxlength="100" name="${key}" type="${type}" value="${esc(value)}" pattern=".*\\S.*"></label>`,
sel=(title,key,list,v)=>`<label>${title}<select name="${key}">${list.map((x,i)=>`<option value="${i}" ${v===i?'selected':''}>${esc(x)}</option>`).join('')}</select></label>`,
check=(label,k,v)=>`<label><input name="${k}" type="checkbox" ${v?'checked':''}>${label}</label>`,
info=(s,c='')=>`<div class="feature ${c}">${s}</div>`,card=s=>`<section class="card inner">${s}</section>`,empty=s=>`<div class="empty">${s}</div>`,head=(s,p,b='')=>`<div class="row pagehead"><div><h1>${s}</h1><p class="sub">${p}</p></div>${b}</div>`,

titles=['Overview','AI agents','Calls','Leads','Campaigns','Automations','Billing','Settings','Inbox','Reports'],
// Sidebar order and icons by page number. Inbox (page 8) sits under Overview; Reports (page 9) opens Operations.
order=[0,8,1,2,3,9,4,5,6,7], icons=[0,1,2,3,4,5,6,7,17,22],
mobileTabs=[['Home',0,0],['Inbox',8,17],['Calls',2,2],['Leads',3,3]],
// Languages, outcomes, actions and templates come from the workspace's solution catalog.
outcomes=()=>Object.keys(t.solution.outcomes), languages=()=>t.solution.languages, actions=()=>t.solution.actions,
providers=['LiveKit','Bolna','OmniDimension'], models=['Gemini','OpenAI'],
dur=s=>Math.floor(s/60)+':'+String(s%60).padStart(2,'0'),
money=n=>'₹'+(n/100).toLocaleString('en-IN'),
stamp=t=>new Date(t*1000).toLocaleString('en-IN',{day:'numeric',month:'short',hour:'numeric',minute:'2-digit',timeZone:'Asia/Kolkata'}),
area=(label,key,v='',required=true)=>`<label>${label}<textarea name="${key}" maxlength="800" ${required?'required':''}>${esc(v)}</textarea></label>`,
by=(list,id)=>list.find(a=>a.id===id), person=id=>by(t.leads,id),
nameOf=id=>esc(person(id)?.name), owner=()=>t.role==='owner',
post=(path,data,key)=>api(base()+path,'POST',data,key),
base=()=>'/api/spaces/'+sid, getKey=()=>Array.from(crypto.getRandomValues(new Uint8Array(16)),v=>v.toString(16).padStart(2,'0')).join(''),
badge=s=>pill(s,['paid','done','delivered','read','Booked','active'].includes(s)?'green':['failed','dead','review','Escalated'].includes(s)?'red':['Callback','paused','queued','pending'].includes(s)?'amber':'blue'),
entry=(title,note,tag,act)=>btn(`<span><b>${esc(title)}</b><small>${esc(note)}</small></span>${tag}`,act,'entry'),
item=(title,note,control)=>`<div class="item"><div class="grow"><h4>${esc(title)}</h4><p class="sub">${esc(note)}</p></div>${control}</div>`,
submit=title=>`<button type="submit" class="primary">${title}</button>`;

let account,t,sid='',page=0,toastTimeout,filter='',busy=false,returnFocus;
function notify(msg){
    clearTimeout(toastTimeout); $('toast').textContent=msg; $('toast').hidden=false;
    toastTimeout=setTimeout(()=>$('toast').hidden=true,4200);
}
function close(){
    $('shade').hidden=true; $('workspace').inert=false; $('box').innerHTML='';
    returnFocus?.focus(); returnFocus=null;
}
function panel(title,body,label,save){
    if($('shade').hidden) returnFocus=document.activeElement;
    $('workspace').inert=true; $('shade').hidden=false;
    $('box').innerHTML=`<div class="row"><h2 id="dialog-title">${title}</h2>${btn('<span class="sr">Close</span>','close','icon',12)}</div>`+
        (label?`<form>${body}${submit(label)}</form>`:`<div class="stack">${body}</div>`);
    $('box').scrollTop=0;
    $('box').querySelector('button').focus();
    if(save) formHandler($('box').querySelector('form'),save);
}
async function safely(fn){
    if(busy)return;
    busy=true;
    try{await fn()}catch(error){notify(error.message)}finally{busy=false}
}
function formHandler(form,fn){
    const key=getKey();
    form.onsubmit=e=>{
        e.preventDefault();
        const data=new FormData(form);
        safely(()=>fn(Object.fromEntries(data),key,data));
    };
}
async function api(path,method='GET',body,key){
    const response=await fetch(path,{method,headers:{'Content-Type':'application/json','X-Voice-Client':'web',
        ...(key?{'Idempotency-Key':key}:{})},body:body===undefined?undefined:JSON.stringify(body)});
    const data=await response.json().catch(()=>({}));
    if(!response.ok){
        if(response.status===401&&!path.startsWith('/api/login')){login();if(path==='/api/me')return null}
        const err=new Error(typeof data.detail==='string'?data.detail:'Could not complete request. Refresh and check the record.');
        err.status=response.status;throw err;
    }
    return data;
}
function access(body){
    close();
    $('workspace').innerHTML=`<div class="access"><section class="card stack"><div class="brand">${brand}Your Brand</div>${body}</section></div>`;
}
// Identity and workspace access
function login(newUser=false){
    account=null; t=null; sid=''; page=0;
    access(`<div><h1>${newUser?'Create your account':'Welcome back'}</h1><p class="sub">${newUser?'Use the setup code for the first account, or a team invitation.':'Sign in to your voice workspace.'}</p></div>
        <form class="stack">${newUser?field('Your name','name'):''}${field('Email','email','','email')}
        <label>Password<input type="password" name="password" autocomplete="${newUser?'new-password':'current-password'}" required minlength="12" maxlength="128" placeholder="At least 12 characters"></label>
        ${newUser?field('Setup or invitation code','code','','password'):''}
        ${submit(newUser?'Create account':'Sign in')}</form>
        ${btn(newUser?'Already registered? Sign in':'Create an account',newUser?'login':'signup','link')}
        ${newUser?'':btn('Forgot password?','forgot','link')}
        <p class="tiny">Pilot environment · Use sample contacts. Calls and payment flows are for testing.</p>`);
    formHandler(document.querySelector('.access form'),async data=>{
        if((await api(newUser?'/api/signup':'/api/login','POST',data)).mfa)return mfaStep();
        await boot();
    });
}
// Two-factor sign-in, password reset and sessions
const codeField=()=>'<label>Authentication code · 6 digits, or a recovery code<input name="code" required maxlength="20" autocomplete="one-time-code" autocapitalize="none" spellcheck="false"></label>',
    secret=(title,key,auto='new-password')=>`<label>${title}<input type="password" name="${key}" autocomplete="${auto}" required minlength="12" maxlength="128"></label>`;
function mfaStep(){
    access(`<div><h1>Two-factor sign-in</h1><p class="sub">Enter the code from your authenticator app. Lost your phone? Use one of your recovery codes.</p></div>
        <form class="stack">${codeField()}${submit('Verify')}</form>${btn('Back to sign in','login','link')}`);
    formHandler(document.querySelector('.access form'),async data=>{await api('/api/login/mfa','POST',data);await boot()});
}
function forgot(){
    access(`<div><h1>Reset your password</h1><p class="sub">Enter your account email. We send a link that works once, for 30 minutes.</p></div>
        <form class="stack">${field('Email','email','','email')}${submit('Send reset link')}</form>${btn('Back to sign in','login','link')}`);
    formHandler(document.querySelector('.access form'),async data=>{
        const r=await api('/api/password/forgot','POST',data);
        access(`<div><h1>Check your email</h1><p class="sub">${esc(r.detail)}</p></div>`+(r.delivery==='log'?
            info('Email is not set up on this pilot server, so the link is written to the server log only. Ask your operator for it.','amber'):'')+
            btn('Back to sign in','login','primary'));
    });
}
function resetForm(token){
    access(`<div><h1>Choose a new password</h1><p class="sub">At least 12 characters. Every device signed in to this account will be signed out.</p></div>
        <form class="stack">${secret('New password','password')}${secret('Repeat new password','again')}${submit('Set password')}</form>${btn('Back to sign in','login','link')}`);
    formHandler(document.querySelector('.access form'),async data=>{
        if(data.password!==data.again)throw Error('The passwords do not match');
        await api('/api/password/reset','POST',{token,password:data.password});
        login(); notify('Password changed. Sign in with your new password.');
    });
}
function mfaOn(){
    panel('Turn on two-factor sign-in',info('Confirm your password to start. This stops anyone using a signed-in device from locking you out.','blue')+
        '<label>Current password<input name="password" type="password" required minlength="12" maxlength="128" autocomplete="current-password"></label>',
        'Continue',async x=>mfaSetup(await api('/api/mfa/setup','POST',{password:x.password})));
}
function mfaSetup(s){
    panel('Turn on two-factor sign-in',info('Add this account to an authenticator app: type the setup key, or paste the setup link. They are shown only now.','blue')+
        `<label>Setup key<input readonly value="${esc(s.secret.match(/.{1,4}/g).join(' '))}"></label><label>Setup link<input readonly value="${esc(s.uri)}"></label>`+
        '<label>6-digit code from the app<input name="code" required inputmode="numeric" pattern="[0-9]{6}" maxlength="6" autocomplete="one-time-code"></label>',
        'Turn on',async x=>{
            const {codes}=await api('/api/mfa/confirm','POST',x);
            account=await api('/api/me'); await refresh(7);
            panel('Save your recovery codes',info('Each code signs you in once if you lose your phone. They are shown only now, so store them somewhere safe. Your other sessions were signed out.','amber')+
                `<ul class="codes">${codes.map(c=>`<li><code>${esc(c)}</code></li>`).join('')}</ul>`+btn('I have saved them','close','primary'));
        });
}
async function devices(){
    const list=await api('/api/sessions');
    panel('Active sessions',list.map(s=>item(s.device,'Signed in '+stamp(s.created)+' IST',s.current?pill('This device','green'):btn('Sign out','endsession:'+s.id,'link'))).join('')+
        (list.length>1?btn('Sign out all other sessions','endothers','primary'):info('No other sessions.')));
}
async function boot(target=sid){
    account=await api('/api/me');
    if(!account)return;
    const before=sid;
    sid=by(account.spaces,target)?.id||account.spaces[0]?.id;
    if(sid!==before) view={tab:'open',owner:'',language:'',q:'',shown:50};
    if(!sid){
        t=null;access(`<h1>Set up your workspace</h1><p class="sub">Choose a business name and a trial plan. You can invite staff after setup.</p>
            ${btn('Create workspace','newSpace','primary',11)}${btn('Join with invitation','join')}${btn('Sign out','logout','link')}`);
        return;
    }
    await refresh(0);
}
async function refresh(next=page,message=''){
    try { t=await api(base()) } catch(error) {
        if(error.status===404){ t=null; sid=''; return boot() }
        throw error;
    }
    await go(next); if(message) notify(message);
}
async function newSpace(){
    const {packs,plans}=await api('/api/solutions'), names=Object.keys(plans);
    panel('Business setup',field('Business name','name')+
        sel('Industry','pack',['General',...packs.map(p=>p.name)],0)+
        sel('Trial plan','plan',names.map(n=>n+' · '+plans[n].seconds/60+' min'),Math.min(1,names.length-1))+
        info('30 days of practice minutes. You’ll start with one editable agent. No payment required.','blue'),
        'Create workspace',async x=>{
            const pack=+x.pack?packs[x.pack-1].id:'default';
            const space=await api('/api/spaces','POST',{name:x.name,plan:names[+x.plan||0],pack});
            await boot(space.id);
        });
}
function spaces(){
    panel('Your workspaces',account.spaces.map(s=>entry(s.name,s.role,ic(s.id===sid?16:9),'switch:'+s.id)).join('')+
        btn('Create workspace','newSpace','primary',11)+btn('Join with invitation','join')+btn('Sign out','logout','link'));
}
// Shared shell with desktop and phone navigation
function nav(){
    const admin=account.operator?btn('Platform admin','admin','navbtn',8):'';
    return order.map(i=>!owner()&&[4,5,6].includes(i)?'':(i===9||i===7?`<div class="section eyebrow">${i===9?'Operations':'Manage'}</div>`:'')+
        btn(titles[i],'go:'+i,'navbtn '+(page===i?'on':''),icons[i])).join('')+admin;
}
async function go(i){
    close(); page=+i; filter='';
    const ws=t.workspace;
    $('workspace').innerHTML=`<aside><div class="brand">${brand}Your Brand</div>
        ${btn(tile(8,'violet')+`<span class="grow"><b>${esc(ws.name)}</b><small>${esc(t.role)}</small></span>`+ic(10),'spaces','switch')}
        <div>${nav()}</div>
        <div class="push"><div class="budget"><h4>Voice balance</h4><h2 class="sm number">${dur(t.balance.remaining)} <small>min</small></h2>
        ${owner()?btn('Manage plan','go:6','link'):''}</div></div></aside>
        <main><header><div class="line desktop crumb"><span class="muted">Workspace</span>${ic(9)}<b>${titles[page]}</b></div>
        <div class="mob">${btn(`<span class="brand">${brand}<span class="mobname">${esc(ws.name)}</span></span>`+ic(10),'spaces','ghost')}</div>
        <div class="line">${pill('Pilot','amber')}${btn('Refresh','refresh','ghost desktop')}${btn(initial(account.name),'spaces','avatar')}</div></header>
        <div class="content">${ws.held?'<div class="notice">Practice suspended by the platform operator.</div>':ws.paused?'<div class="notice">Workspace paused. An owner can resume calls in Settings.</div>':''}
        ${[overview,agents,calls,leads,campaigns,automations,billing,settings,inbox,reports][page]()}</div></main>
        <div class="mobilebar mob">${mobileTabs.map(([n,p,i])=>btn(n,'go:'+p,page===p?'on':'',i)).join('')+
            btn('More','more',mobileTabs.some(([,p])=>p===page)?'':'on',19)}</div>`;
    if($('search')) $('search').oninput=e=>{
        filter=e.target.value.toLowerCase();
        $('rows').innerHTML=page===3?leadRows():callRows(t.calls);
    };
    if(page===8) await loadInbox();
    if(page===9) await loadReports();
}
// Call activity, tasks and CRM
function overview(){
    const open=t.tasks.filter(v=>!v.closed), dates=Array.from({length:7},(_,i)=>Math.floor((Date.now()/1000+19800)/86400)-6+i);
    const counts=dates.map(d=>t.calls.filter(c=>Math.floor((c.created+19800)/86400)===d).length);
    const max=Math.max(4,Math.ceil(Math.max(...counts)/4)*4);
    const week=`<div class="chart sp"><div class="axis">${[4,3,2,1,0].map(j=>`<span>${max*j/4}</span>`).join('')}</div>
        <div><div class="barzone">${counts.map(n=>`<div class="bar" title="${n} calls" style="height:${100*n/max}%"></div>`).join('')}</div>
        <div class="days sm">${dates.map(d=>`<span>${new Date(d*86400000).toLocaleDateString('en-IN',{weekday:'short',timeZone:'UTC'})}</span>`).join('')}</div></div></div>`;
    return head('Overview',esc(t.workspace.name)+' · '+t.agents.filter(a=>a.active).length+' active agents',btn('Test call','test','primary',2))+
        (!t.calls.length?`<div class="hero"><h2>Run your first practice call</h2><p class="sub">Review your agent, add a sample contact and see how a call becomes a follow-up task.</p><div class="actions sp">${btn('1 · Review agent','go:1')}${btn('2 · Add lead','lead')}${btn('3 · Test call','test')}</div></div>`:'')+
        `<div class="metrics">${['Calls','Bookings','Leads','Minutes left'].map((n,j)=>`<div class="card metric">
        <div class="line">${tile([2,17,3,15][j],['blue','green','violet','amber'][j])}<span class="muted">${n}</span></div>
        <div class="row big number">${[t.calls.length,t.calls.filter(c=>c.outcome==='Booked').length,t.leads.length,dur(t.balance.remaining)][j]}</div></div>`).join('')}</div>
        <div class="split sp">${card('<h2>Call activity</h2><p class="sub">Last seven days · IST</p>'+week)}
        ${card(`<div class="row"><h2>Follow-ups ${pill(open.length)}</h2>${btn('Open inbox','go:8','link')}</div>`+tasksHTML(open.slice(0,4)))}</div>
        <div class="card inner sp"><div class="row"><h2>Recent calls</h2>${btn('View all','go:2','link')}</div>${callRows(t.calls.slice(0,5))}</div>`;
}
function tasksHTML(list){
    return list.map(v=>{
        const c=by(t.calls,v.call);
        return entry(person(c.lead).name,v.note+' · '+by(t.members,v.owner).name,pill(v.closed?'Done':stamp(v.due),v.closed?'green':'amber'),'task:'+v.id);
    }).join('')||empty('No follow-ups here yet.');
}
async function editTask(id){
    const find=()=>(page===8&&by(inboxData.rows,id))||by(t.tasks,id);
    let task=find();
    // The owner may have joined after this page loaded. Refresh rather than show someone else as owner.
    if(task&&!by(t.members,task.owner)){await refresh(page);task=find()}
    if(!task||!by(t.members,task.owner))throw Error('This follow-up changed. Refresh and try again.');
    const inputTime=new Date((task.due+19800)*1000).toISOString().slice(0,16);
    panel('Follow-up',`<div class="line">${btn('View conversation','detail:'+task.call,'link',2)}${btn('Message draft','draft:'+id,'link',18)}</div>`+field('Next action','note',task.note)+
        sel('Owner','owner',t.members.map(u=>u.name),t.members.findIndex(u=>u.id===task.owner))+
        field('Due in India','due',inputTime,'datetime-local')+check('Completed','closed',task.closed),
        'Save task',async x=>{
            await api(base()+'/tasks/'+id,'PUT',{...x,owner:t.members[+x.owner].id,closed:!!x.closed,
                version:task.version,due:Date.parse(x.due+':00+05:30')/1000});
            await refresh(page,'Task saved');
        });
}


function agents(){
    return head('AI agents','Customise the practice transcript and routing preferences.',owner()?btn('New agent','templates','primary',11):'')+
        `<div class="three">${t.agents.map(a=>card(`<div class="row">${tile(1,'violet lg')}${badge(a.active?'active':'paused')}</div>
        <h2 class="sp">${esc(a.name)}</h2><p class="sub">Revision ${a.version} · ${esc(a.provider)}${a.transfer?' · Live transfer to '+esc(a.transfer.number):''}</p>
        <div class="feature sp">${esc(a.greeting)}</div>
        <div class="actions sp">${owner()?btn('Configure','agent:'+a.id):''}${btn('Live profile','profile:'+a.id,'link')}${btn('Test call','test:'+a.id,'link',2)}</div>`)).join('')}</div>
        <div class="sp">${info('All calls are scripted practice. Provider choices are saved as preferences. The sandbox bridge uses the draft profile configured on the server.','blue')}</div>`;
}
function editAgent(id,template=0,draft={}){
    const tpl=t.solution.templates[template]||t.solution.templates[0];
    const a={...(by(t.agents,id)||{name:tpl.name,greeting:tpl.greeting.replaceAll('{business}',t.workspace.name),
        answer:tpl.answer,provider:'LiveKit',model:'Gemini',active:true,version:0}),...draft}; // W2: draft = applied AI suggestion
    const kb=a.knowledge||[], rules=a.escalation||{keywords:[],on_unanswered:false}, rowsFor=[...kb,{},{}], tr=a.transfer;
    panel('Agent settings',(a.draftNote||'')+(id?btn('Set up from your documents','sources:'+id,'',11):'')+field('Agent name','name',a.name)+area('Opening line','greeting',a.greeting)+area('Fallback answer · used when no approved answer matches','answer',a.answer)+
        sel('Provider preference','provider',providers,providers.indexOf(a.provider))+sel('LiveKit model','model',models,models.indexOf(a.model))+
        check('Active for campaigns','active',a.active)+
        (id?btn('Live agent profile · prompt, voices, tools and limits','profile:'+id,'link'):'')+  // W1
        '<h3>Approved answers</h3><p class="sub">Practice calls answer with the entry whose keywords the caller uses most. Up to 50.</p>'+
        rowsFor.map((e,i)=>`<fieldset class="cut"><legend>${e.question?esc(e.question):'New answer'}</legend>
            <label>Question<input name="q:${i}" maxlength="100" value="${esc(e.question)}"></label>
            <label>Answer<textarea name="a:${i}" maxlength="800">${esc(e.answer)}</textarea></label>
            <label>Keywords · comma separated<input name="k:${i}" maxlength="420" value="${esc((e.keywords||[]).join(', '))}"></label>
            ${e.question?check('Remove this answer','rm:'+i,false):''}</fieldset>`).join('')+
        '<h3>Hand over to a person</h3>'+
        `<label>Escalation keywords · comma separated<input name="escalate" maxlength="860" value="${esc(rules.keywords.join(', '))}"></label>`+
        check('Escalate when no approved answer matches','unanswered',rules.on_unanswered)+
        '<h3>Live transfer to staff</h3><p class="sub">Live calls only. When a call is handed to a person inside these hours, the assistant says it is connecting the caller and rings this number; if nobody answers, it promises a call back. Practice calls never transfer.</p>'+
        `<label>Staff number · international format, e.g. +91 98765 43210<input name="transfer" type="tel" maxlength="20" autocomplete="off" placeholder="${esc(tr?.number||'No number saved')}"></label>`+
        (tr?check('Remove the transfer number','notransfer',false):'')+
        `<div class="two"><label>From hour · IST, blank for calling hours<input name="tstart" type="number" min="0" max="23" value="${esc(tr?.hours?.start)}"></label>
        <label>Until hour · IST<input name="tend" type="number" min="1" max="24" value="${esc(tr?.hours?.end)}"></label></div>`+
        check('Brief the staff member with a short summary before connecting','announce',tr?tr.announce:true),'Save agent',async x=>{
            const list=s=>(s||'').split(',').map(v=>v.trim()).filter(Boolean);
            const knowledge=rowsFor.flatMap((e,i)=>{
                const question=(x['q:'+i]||'').trim(), answer=(x['a:'+i]||'').trim();
                if(!question||x['rm:'+i])return [];
                if(!answer)throw Error('Add an answer for “'+question+'”');
                return [{id:e.id||'',question,answer,keywords:list(x['k:'+i])}];
            });
            const staff=(x.transfer||'').replace(/[\s-]/g,''), from=x.tstart??'', until=x.tend??'';
            if((from==='')!==(until===''))throw Error('Give both transfer hours, or leave both blank for calling hours');
            if(!staff&&!tr&&from!=='')throw Error('Add the staff number, or leave the transfer hours blank');
            // Omitted keeps the saved transfer, null removes it; a blank number keeps the saved one.
            const transfer=x.notransfer?null:staff||tr?{...(staff?{number:staff}:{}),hours:from===''?null:{start:+from,end:+until},announce:!!x.announce}:undefined;
            await api(base()+'/agents'+(id?'/'+id:''),id?'PUT':'POST',
                {name:x.name,greeting:x.greeting,answer:x.answer,version:a.version,active:!!x.active,model:models[x.model],provider:providers[x.provider],
                 knowledge,escalation:{keywords:list(x.escalate),on_unanswered:!!x.unanswered},transfer});
            await refresh(1,'Agent saved');
        });
}
// --- W1 agent profile ---
// The profile the Control Plane fetches at every call start. Owners edit a draft and publish it; staff read it.
// The staff number stays in Agent settings and is never part of the profile.
const toolNotes={next_batches:'Tell callers the next batches, dates and fees from the facts below',
    search_knowledge:'Look up your approved knowledge before answering a question',
    save_lead_details:'Save what the caller shares: profession, experience, goal, interest',
    reserve_seat:'Hold a seat. Stays off until seat payments are approved',
    send_whatsapp_details:'Send details on WhatsApp once per call, only with WhatsApp opt-in',
    schedule_callback:'Book a call back inside calling hours',
    transfer_to_human:'Pass the caller to staff when they are available, else book a call back',
    note_unanswered:'Note questions it could not answer for your team',
    opt_out:'Stop calls, or all contact, when the caller asks',
    data_deletion_request:'Record a request to delete the caller’s data',
    machine_answered:'Mark calls that reach voicemail or a screening assistant',
    end_call:'End the call with an outcome. Always on'},
    sampleCaller={lead_name:'Asha Sample',lead_reference:'sample-1',programme:'Data analytics',call_script:'Follow up on the enquiry',last_calls_summary:'2 Dec: Callback.'},
    num=(title,k,v,min,max)=>`<label>${title}<input name="${k}" type="number" required min="${min}" max="${max}" value="${esc(v)}"></label>`,
    toggle=(title,note,k,v,fixed)=>`<label><input name="${k}" type="checkbox" role="switch" ${v?'checked':''} ${fixed?'disabled':''}>${esc(title)}<small class="sub"> · ${esc(note)}</small></label>`,
    splitList=s=>(s||'').split(/[,\n]/).map(v=>v.trim()).filter(Boolean), defaultVoice='sarvam:bulbul-v2:anushka';
let prof;
async function profile(id){
    const [p,revs]=await Promise.all([api(base()+'/agents/'+id+'/profile'),api(base()+'/agents/'+id+'/profile/revisions')]);
    const d=p.draft.profile, live=p.live, ro=!owner(), off=ro?'disabled':'';
    // The profile's own order first (the first language greets), then the rest of the workspace catalog.
    const langs=[...d.languages,...languages().filter(l=>!d.languages.includes(l))], outs=[...d.outcomes,...outcomes().filter(o=>!d.outcomes.includes(o))];
    prof={id,draft:p.draft,next:(revs[0]?.revision||0)+1};
    const body=info(live?`Live revision ${live.revision} · published ${stamp(live.updated)}. Draft revision ${p.draft.revision}.`:`Not live yet. Draft revision ${p.draft.revision}.`,live?'green':'amber')+
        (ro?info('Only an owner can change or publish the profile.'):'')+
        `<fieldset ${off}><legend>Prompt</legend>
        <label>Fixed part · role, rules and tone, cached for speed<textarea name="static" maxlength="8000" required>${esc(d.prompt.static)}</textarea></label>
        <label>Per-call part · filled in for each caller<textarea id="profiledynamic" name="dynamic" maxlength="2000">${esc(d.prompt.dynamic)}</textarea></label>
        <div class="line wrap" role="group" aria-label="Insert a per-call slot">${p.slots.map(s=>btn('{{'+s+'}}','profileslot:'+s,'chip')).join('')}</div></fieldset>`+
        `<fieldset ${off}><legend>Languages, greetings and voices</legend><p class="sub">The first language ticked greets the caller. Voices are tried in order.</p>`+
        langs.map((l,i)=>`<div class="cut">${check('Speak '+esc(l),'lang:'+i,d.languages.includes(l))}
            <label>Greeting in ${esc(l)}${i?' · optional':''}<input name="greet:${i}" maxlength="300" value="${esc(d.greeting[l])}"></label>
            <label>Voices for ${esc(l)} · comma separated<input name="voice:${i}" maxlength="340" value="${esc((d.voices[l]||[defaultVoice]).join(', '))}"></label></div>`).join('')+'</fieldset>'+
        `<fieldset ${off}><legend>Models</legend><div class="two">
        <label>Speech to text<input name="stt" required maxlength="64" value="${esc(d.models.stt)}"></label>
        <label>Text to speech<input name="tts" required maxlength="64" value="${esc(d.models.tts)}"></label></div>
        <label>Language models · primary first, then backups, comma separated<input name="llm" required maxlength="200" value="${esc(d.models.llm.join(', '))}"></label>
        ${check('Cache the fixed part of the prompt','cache',d.models.cache)}</fieldset>`+
        `<fieldset ${off}><legend>Tools during calls</legend>${Object.keys(toolNotes).map(k=>toggle(k.replaceAll('_',' '),toolNotes[k],'tool:'+k,d.tools[k],k==='end_call'||k==='reserve_seat')).join('')}</fieldset>`+
        `<fieldset ${off}><legend>Hand-off to staff</legend><p class="sub">The staff number is set in Agent settings and never sent with the profile.</p>
        ${check('Offer a live hand-off to staff','handoff',d.handoff.enabled)}
        <div class="two">${num('From hour · IST','hstart',d.handoff.hours.start,0,23)}${num('Until hour · IST','hend',d.handoff.hours.end,1,24)}</div>
        ${check('Brief the staff member before connecting','announce',d.handoff.announce)}</fieldset>`+
        `<fieldset ${off}><legend>Limits</legend><div class="two">${num('Longest call · seconds, 60–900','max_seconds',d.limits.max_seconds,60,900)}
        ${num('Wrap-up warning · seconds before the end, 10–120','wrap_up_seconds',d.limits.wrap_up_seconds,10,120)}
        ${num('Caller silent · seconds, 3–30','silence_seconds',d.limits.silence_seconds,3,30)}
        ${num('No voice after greeting · seconds, 5–30','no_voice_seconds',d.limits.no_voice_seconds,5,30)}
        ${num('Longest reply · tokens, 40–400','reply_tokens',d.limits.reply_tokens,40,400)}</div></fieldset>`+
        `<fieldset ${off}><legend>Facts and outcomes</legend>
        <label>Facts the agent may say · one per line, up to 20, 300 characters each<textarea name="facts" maxlength="6100">${esc(d.facts.join('\n'))}</textarea></label>
        <div role="group" aria-label="Call outcomes the agent may report">${outs.map((o,i)=>check(esc(o),'out:'+i,d.outcomes.includes(o))).join('')}</div></fieldset>`+
        `<div class="actions">${btn('Preview with a sample caller','profilepreview:'+id)}${ro?'':btn('Publish to live','profilepublish:'+id)}</div>`+
        '<h3>Published revisions</h3>'+(revs.length?revs.map(r=>item('Revision '+r.revision,[r.actor,stamp(r.published),r.source?'copy of revision '+r.source:''].filter(Boolean).join(' · '),
            live&&r.revision===live.revision?pill('Live','green'):ro?'':btn('Roll back','profileback:'+id+':'+r.revision,'link'))).join(''):empty('Nothing published yet.'));
    panel('Live agent profile',body,ro?'':'Save draft',async x=>{
        const chosen=langs.filter((l,i)=>x['lang:'+i]), at=l=>langs.indexOf(l);
        if(!chosen.length)throw Error('Choose at least one language');
        const facts=(x.facts||'').split('\n').map(v=>v.trim()).filter(Boolean);
        const data={languages:chosen,
            greeting:Object.fromEntries(chosen.map(l=>[l,(x['greet:'+at(l)]||'').trim()]).filter(([,v])=>v)),
            prompt:{static:x.static,dynamic:x.dynamic||''},
            voices:Object.fromEntries(chosen.map(l=>[l,splitList(x['voice:'+at(l)])])),
            models:{stt:(x.stt||'').trim(),llm:splitList(x.llm),tts:(x.tts||'').trim(),cache:!!x.cache},
            tools:Object.fromEntries(Object.keys(toolNotes).map(k=>[k,k==='end_call'||(k!=='reserve_seat'&&!!x['tool:'+k])])),
            handoff:{enabled:!!x.handoff,hours:{start:+x.hstart,end:+x.hend},announce:!!x.announce},
            limits:Object.fromEntries(['max_seconds','wrap_up_seconds','silence_seconds','no_voice_seconds','reply_tokens'].map(k=>[k,+x[k]])),
            facts,outcomes:outs.filter((o,i)=>x['out:'+i])};
        await api(base()+'/agents/'+id+'/profile/draft','PUT',{profile:data,revision:p.draft.revision});
        await profileSaved(id,'Draft saved');
    });
}
const profileSaved=async(id,message)=>{await profile(id);notify(message)},
profileHandlers={profile,
    profileslot:s=>{const box=$('profiledynamic');box.setRangeText?.('{{'+s+'}}',box.selectionStart,box.selectionEnd,'end');box.focus()},
    profilepreview:id=>panel('Preview with a sample caller',info('Fills the saved draft’s prompt with these sample values. Plain text only: no AI runs and nothing is saved.')+
        Object.entries({business:t.workspace.name,language:languages()[0],...sampleCaller}).map(([k,v])=>`<label>${esc(k.replaceAll('_',' '))}<input name="${k}" maxlength="300" value="${esc(v)}"></label>`).join('')+
        '<div class="feature" id="profileout" aria-live="polite">The filled prompt shows here.</div>'+btn('Back to the profile','profile:'+id,'link'),'Fill the prompt',async x=>{
            const r=await post('/agents/'+id+'/profile/preview',{slots:Object.fromEntries(Object.entries(x).filter(([,v])=>v.trim()))});
            $('profileout').innerHTML=`<h4>Fixed part</h4><p>${esc(r.static)}</p><h4>Per-call part</h4><p>${esc(r.dynamic)}</p>`;
        }),
    profilepublish:id=>panel('Publish to live',info(`Draft revision ${prof.draft.revision} goes live as revision ${prof.next}. The Control Plane uses it from the next call. Save your changes first: only the saved draft is published.`,'amber')+
        btn('Back to the profile','profile:'+id,'link'),'Publish revision '+prof.next,async(x,key)=>{
            const r=await post('/agents/'+id+'/profile/publish',{revision:prof.draft.revision},key);
            await profileSaved(id,'Revision '+r.revision+' is live');
        }),
    profileback:(id,n)=>panel('Roll back to revision '+esc(n),info(`Live becomes a copy of revision ${esc(n)}, published as revision ${prof.next}. Your draft is not changed.`,'amber')+
        btn('Back to the profile','profile:'+id,'link'),'Roll back',async(x,key)=>{
            const r=await post('/agents/'+id+'/profile/rollback/'+encodeURIComponent(n),undefined,key);
            await profileSaved(id,'Revision '+r.revision+' is live');
        })};
// --- end W1 ---
// --- W2 set up from documents ---
const docs={agent:'',suggestion:null}, kinds={text:'Pasted text',file:'File',url:'Web page'};
async function sourcesPanel(id=docs.agent){
    docs.agent=id;
    const r=await api(base()+'/agents/'+id+'/sources');
    panel('Set up from your documents',info('Add your own material: brochures, fee sheets, FAQs, or a course catalog exported from your LMS as CSV or text. The agent can search it, and AI can draft the agent from it for you to check. Save any changes to the agent first.','blue')+
        (r.sources.length?r.sources.map(s=>item(s.title,kinds[s.kind]+' · '+s.chars.toLocaleString('en-IN')+' characters',btn('<span class="sr">Delete '+esc(s.title)+'</span>','srcdel:'+s.id,'icon',12))).join(''):empty('No documents yet.'))+
        `<p class="sub">${r.sources.length} of ${r.limit} documents</p><div class="actions">${btn('Add text or a file','srcadd','',11)}${r.fetch_urls?btn('Add a web page','srcurl','',11):''}${btn('Test what the agent finds','srcfind')}</div>`+
        (r.drafting?btn('Draft with AI','srcdraft','primary'):'<button type="button" class="primary" disabled aria-describedby="draft-off">Draft with AI</button><p class="sub" id="draft-off">AI drafting is not set up on this server. Ask your operator to turn it on.</p>')+
        btn('Back to agent settings','agent:'+id,'link'));
}
function sourceAdd(){
    panel('Add text or a file',`<label>File · .txt, .md, .csv or .html, up to 200 KB<input name="file" type="file" accept=".txt,.md,.csv,.html,.htm,text/plain,text/markdown,text/csv,text/html"></label>
        <label>Or paste text<textarea name="text" maxlength="204800"></textarea></label>
        <label>Title · blank uses the file name<input name="title" maxlength="100"></label>`,'Add document',async(x,key)=>{
        const file=x.file&&typeof x.file==='object'&&x.file.size?x.file:null, title=(x.title||'').trim()||file?.name.slice(0,100);
        if(file&&file.size>204800)throw Error('A document can be up to 200 KB. Split it into parts.');
        const text=file?await file.text():x.text||'';
        if(!text.trim())throw Error('Choose a file or paste some text');
        if(!title)throw Error('Give the pasted text a title');
        await post('/agents/'+docs.agent+'/sources',{kind:file?'file':'text',title,text},key);
        await sourcesPanel(); notify('Document added');
    });
}
function sourceUrl(){
    panel('Add a web page',info('Public https pages only. The page is read once now; add it again to pick up changes.')+
        '<label>Web address<input name="url" type="url" required maxlength="2000" placeholder="https://www.example.test/courses"></label><label>Title · optional<input name="title" maxlength="100"></label>',
        'Add page',async(x,key)=>{
            await post('/agents/'+docs.agent+'/sources/url',{url:x.url.trim(),...(x.title?.trim()?{title:x.title.trim()}:{})},key);
            await sourcesPanel(); notify('Web page added');
        });
}
function sourceFind(q='',found){
    panel('Test what the agent finds',`<label>A caller's question<input name="q" required maxlength="300" value="${esc(q)}"></label>`+
        (found?found.length?found.map(r=>item(r.title,r.text,'')).join(''):empty('Nothing found. The agent would say a counsellor will confirm.'):'')+btn('Back to documents','srcback','link'),
        'Search',async x=>sourceFind(x.q,(await api(base()+'/agents/'+docs.agent+'/sources/search?q='+encodeURIComponent(x.q))).results));
}
function sourceDelete(source){
    panel('Delete document',info('The document and its search entries are removed. Answers already saved on the agent stay.','amber'),'Delete document',async()=>{
        await api(base()+'/agents/'+docs.agent+'/sources/'+source,'DELETE');
        await sourcesPanel(); notify('Document deleted');
    });
}
async function sourceDraft(){
    const r=await post('/agents/'+docs.agent+'/draft-from-sources'), s=docs.suggestion=r.suggestion;
    const langs=Object.keys(s.greeting), profile=s.prompt_static||s.prompt_dynamic||s.facts.length;
    panel(esc(r.notice),info('AI drafted this from your documents. It can be wrong: read each part and tick only what is correct. Nothing changes until you apply it and then save the agent.','amber')+
        (r.truncated?info('Your documents are longer than the AI reads at once, so only the first part was used.','amber'):'')+
        (langs.length?'<fieldset><legend>Opening line</legend>'+langs.map(l=>`<label><input type="radio" name="greet" value="${esc(l)}">${esc(l)}: ${esc(s.greeting[l])}</label>`).join('')+
            '<label><input type="radio" name="greet" value="" checked>Keep the current opening line</label></fieldset>':'')+
        (s.knowledge.length?'<fieldset><legend>Approved answers</legend>'+s.knowledge.map((e,i)=>check(`<span><b>${esc(e.question)}</b> ${esc(e.answer)}</span>`,'kb:'+i,false)).join('')+'</fieldset>':'')+
        (profile?'<fieldset><legend>Live profile</legend>'+check('Prompt and facts','profile',false)+`<p class="sub">${esc(s.facts.length+' facts')}${s.prompt_static?' · prompt drafted':''}</p></fieldset>`:''),
        'Apply',applyDraft);
}
async function applyDraft(x){
    const s=docs.suggestion, kb=[...(by(t.agents,docs.agent)?.knowledge||[])], seen=new Set(kb.map(e=>e.question.toLowerCase()));
    s.knowledge.forEach((e,i)=>{if(x['kb:'+i]&&kb.length<50&&!seen.has(e.question.toLowerCase())){seen.add(e.question.toLowerCase());kb.push({...e,id:''})}});
    const draft={knowledge:kb,...(x.greet?{greeting:s.greeting[x.greet]}:{})};
    if(x.profile&&!await applyDraftToProfile(s))draft.draftNote=info('The live profile editor is not available yet. Copy the prompt and facts below and keep them for it.','amber')+
        `<label>Prompt and facts · AI suggestion, copy to keep<textarea readonly>${esc(profileText(s))}</textarea></label>`;
    editAgent(docs.agent,0,draft); notify(x.profile&&!draft.draftNote?'Prompt and facts saved to the profile draft. Check the form, then save the agent.':'Applied to the form. Check it, then save the agent.');
}
const profileText=s=>['Static prompt:',s.prompt_static,'','Per-call prompt:',s.prompt_dynamic,'','Facts:',...s.facts.map(f=>'- '+f)].join('\n');
// Stores the ticked prompt and facts in the agent's profile DRAFT (never live): the owner still reviews and publishes it.
async function applyDraftToProfile(s){
    const p=await api(base()+'/agents/'+docs.agent+'/profile'), d=p.draft.profile;
    await api(base()+'/agents/'+docs.agent+'/profile/draft','PUT',{revision:p.draft.revision,profile:{...d,
        prompt:{static:s.prompt_static||d.prompt.static,dynamic:s.prompt_dynamic||d.prompt.dynamic},facts:s.facts.length?s.facts:d.facts}});
    return true;
}
// --- end W2 ---
const search=()=>'<div class="filter"><input id="search" aria-label="Search" placeholder="Search name, reference or status"></div>';
function leads(){
    return head('Leads','Contact records and consent',btn('Add lead','lead','primary',11))+
        `<div class="filter">${btn('Follow-ups','tasks','',17)}</div>`+search()+card(`<div id="rows">${leadRows()}</div>`);
}
function leadRows(){
    return t.leads.filter(l=>(l.name+' '+l.reference).toLowerCase().includes(filter)).map(l=>
        entry(l.name,l.reference+(l.phone?' · '+l.phone:'')+' · '+(l.note||'No notes'),l.dnc?pill('Do not contact','red'):l.voice?pill('Voice opt-in','green'):pill('Inbound only',''),'lead:'+l.id)
    ).join('')||empty('No matching contacts. Add a sample lead to get started.');
}
function editLead(id){
    const l=by(t.leads,id)||{version:0};
    const history=t.calls.filter(c=>c.lead===id);
    // The contact's own STOP reply can only be cleared by an owner, with evidence. Staff see it but cannot change it.
    const stop=l.dnc&&l.dnc_by==='contact', shared=l.dnc&&l.dnc_by==='number', locked=(stop&&!owner())||shared;
    const hosts=t.store_hosts||[];
    panel(id?'Lead details':'New lead',field('Contact name','name',l.name)+field('Unique contact reference','reference',l.reference)+
        // Only an owner, with evidence, may move the number of a contact who replied STOP.
        (stop&&!owner()?item('Phone',(l.phone||'No number saved')+' · locked: the contact replied STOP',''):
        `<label>Phone · international format, e.g. +91 98765 43210<input name="phone" type="tel" maxlength="20" autocomplete="off" placeholder="${esc(l.phone||'No number saved')}"></label>`+
        (l.phone?check('Remove the saved number','clearphone',false):''))+
        // Checked on the server against the owner's store addresses, and again before any message goes out.
        `<label>Checkout link · optional, ${hosts.length?'https:// on '+esc(hosts.join(' or '))+' or a subdomain':'needs the store’s web address, which an owner sets in Settings'}<input name="checkout_link" type="url" maxlength="500" autocomplete="off" value="${esc(l.checkout_link)}"></label>`+
        area('Notes','note',l.note,false)+check('Opted in to outbound calls','voice',l.voice)+check('Opted in to WhatsApp','whatsapp',l.whatsapp)+
        (locked?'':check('Do not contact · no campaign calls or WhatsApp, whatever the opt-ins say','dnc',l.dnc))+
        (shared?info('Do not contact · Another lead with this number asked not to be contacted. Clear it on that lead.','red'):
         l.dnc?info(stop?'Do not contact · Set by the contact’s STOP reply. '+(locked?'Only an owner can clear it.':'To clear it, untick it and record evidence of their renewed consent below.'):'Do not contact · Set by staff.',stop?'red':''):'')+
        area('Opt-in evidence · source and date','evidence','',false)+info('Use fictional contacts. Record evidence when granting or changing consent, or when changing the number of an opted-in contact.')+
        (history.length?`<div class="cut"><h3>Call history</h3>${callRows(history)}</div>`:''),
        'Save lead',async x=>{
            const {phone,clearphone,checkout_link,...rest}=x, typed=(phone||'').replace(/[\s-]/g,''), link=(checkout_link||'').trim();
            // Leave the number alone unless a new one is typed or removal is ticked; send the link only when it changed.
            await api(base()+'/leads'+(id?'/'+id:''),id?'PUT':'POST',{...rest,voice:!!x.voice,whatsapp:!!x.whatsapp,...(locked?{}:{dnc:!!x.dnc}),version:l.version,
                ...(typed?{phone:typed}:clearphone?{phone:''}:{}),...(link!==(l.checkout_link||'')?{checkout_link:link}:{})});
            await refresh(3,'Lead saved');
        });
}
function calls(){
    return head('Calls','Practice history · IST',btn('Test call','test','primary',2))+search()+card(`<div id="rows">${callRows(t.calls)}</div>`);
}
function callRows(list){
    return list.filter(c=>(person(c.lead).name+' '+person(c.lead).reference+' '+c.outcome+' '+c.agent_name).toLowerCase().includes(filter))
        .map(c=>entry(person(c.lead).name,[stamp(c.created),c.agent_name,c.language,dur(c.seconds)].join(' · '),badge(c.outcome),'detail:'+c.id))
        .join('')||empty('No calls to show.');
}
function test(id){
    if(!t.leads.length)return panel('Add a sample caller',info('Add a contact first. Each test is linked to a lead.')+btn('Add lead','lead','primary',11));
    panel('Test call',info('Scripted test · 91 seconds of practice credit. No dialling or messages.','blue')+
        sel('Agent','agent',t.agents.map(a=>a.name),Math.max(0,t.agents.findIndex(a=>a.id===id)))+
        sel('Lead','lead',t.leads.map(l=>l.name+' · '+l.reference),0)+sel('Caller language','language',languages(),Math.min(1,languages().length-1))+
        sel('Example outcome','outcome',outcomes(),0)+
        `<label>Caller says · optional<input name="question" maxlength="300" placeholder="Try a question your callers ask"></label>`+
        info('With caller words, the agent replies from its approved answers and may hand the call to a person.'),'Run simulation',async (x,key)=>{
            const question=(x.question||'').trim();
            const c=await post('/calls',{lead:t.leads[x.lead].id,agent:t.agents[x.agent].id,language:languages()[x.language],outcome:outcomes()[x.outcome],
                ...(question?{question}:{})},key);
            await refresh(2);await detail(c.id);
        });
}
async function detail(id){
    const c=await api(base()+'/calls/'+id),task=t.tasks.find(v=>v.call===id),a=c.snapshot,rec=await recordingPlayer(c);
    panel('Call details',`<div class="row"><h2>${nameOf(c.lead)}</h2>${badge(c.outcome)}</div><p class="sub">${stamp(c.created)} · ${esc(c.language)} · ${dur(c.seconds)}</p>
        ${info(`<b>${esc(a.name)} · v${c.revision}</b><br>${c.live?'Live call · '+esc(c.live.direction)+' · Control Plane':'Practice · '+esc(a.provider)+(a.provider==='LiveKit'?' / Sarvam / '+esc(a.model):'')}`,c.live?'green':'')}
        ${c.simulation?info('Control Plane simulator · '+esc(c.simulation.state)+' · '+stamp(c.simulation.checked),'blue'):''}
        ${c.transfer?.attempted?info(c.transfer.connected?'Transferred to staff ('+dur(c.transfer.seconds)+')':'Transfer not answered',c.transfer.connected?'green':'amber'):''}
        ${c.insight?info(c.insight.reason?'Handed to a person · '+esc(c.insight.reason):c.insight.matched?'Approved answer · '+esc(c.insight.matched):'No approved answer matched · fallback used',c.insight.reason?'amber':'green'):''}
        ${rec}<h3>${c.live?'Transcript':'Sample transcript'}</h3>${c.transcript.map((v,i)=>{const caller=c.live?v.speaker==='caller':i===1;
            return `<div class="chat ${caller?'':'ai'}"><small>${caller?'Caller':'AI assistant'}</small>${esc(c.live?v.text:v)}</div>`}).join('')}
        ${task?btn(task.closed?'View completed task':'Manage follow-up','task:'+task.id,'primary',17):''}
        ${btn('Open lead','lead:'+c.lead,'',3)}
        ${owner()?`<div><h3>After the call</h3>${t.jobs.filter(j=>j.call===id).map(jobRow).join('')||'<p class="sub">No actions queued.</p>'}</div>`:''}
        <small>${c.live?'Call':'Practice call'} ID · ${esc(id)}</small>`);
}
// Outreach and automation queue
function campaigns(){
    return head('Campaigns','Practice outbound calling with consent checks.',btn('New campaign','campaign','primary',11))+
        card(`<div class="line">${tile(3,'green')}<div><h2>${t.leads.filter(l=>l.voice&&!l.dnc).length} eligible contacts</h2><p class="sub">Only leads with voice opt-in and no do-not-contact request can be included.</p></div></div>`)+
        `<div class="two sp">${t.campaigns.map(c=>card(`<div class="row"><h2>${esc(c.name)}</h2>${badge(c.status)}</div>
            <p class="sub">${esc(c.language)} · ${c.total} contacts</p><div class="feature sp">${c.done} complete · ${c.excluded} excluded · ${c.pending} remaining${c.dialing?' · '+c.dialing+' dialing':''}${c.no_phone?' · '+c.no_phone+' excluded without phone':''}${c.unreached?' · '+c.unreached+' not reached':''}${c.review?' · '+c.review+' to review':''}</div>
            <div class="actions sp">${['cancelled','done'].includes(c.status)?'':btn((t.live_calls?'Call ':'Run ')+Math.min(c.pending,10)+(t.live_calls?'':' tests'),'batch:'+c.id+':run','primary')+
                (c.status==='running'?btn('Pause','batch:'+c.id+':pause'):'')+btn('Cancel','batch:'+c.id+':cancel','link')}
            ${c.review?btn('Resolve '+c.review,'callreview:'+c.id,'link'):''}${btn('Results','results:'+c.id,'link')}</div>`)).join('')||empty('Create a draft to review your audience.')}</div>`;
}
// Live dial results with no clear answer. The owner checks the Control Plane, then records what happened.
function callReview(id){
    const list=t.live_review.filter(r=>r.campaign===id);
    panel('Calls to review',info('The Control Plane gave no clear answer for these calls, so they may have been placed. Look each one up there by its key, then record what happened. Nothing is dialled again.','amber')+
        (list.map(r=>item(person(r.lead)?.name??'Contact','Key voice:'+sid+':'+id+':'+r.lead+' · unclear since '+stamp(r.updated)+' IST',
            `<div class="line">${btn('Mark called','callresolve:'+id+':'+r.lead+':called','link')}${btn('Mark not called','callresolve:'+id+':'+r.lead+':not_called','link')}</div>`)).join('')||empty('Nothing left to review.')));
}
async function callResolve(id,lead,resolution){
    await post('/campaigns/'+id+'/review/'+lead,{resolution},getKey());
    await refresh(4,resolution==='called'?'Marked called':'Marked not called');
    if(t.live_review.some(r=>r.campaign===id))callReview(id);
}
function campaign(){
    const eligible=t.leads.filter(l=>l.voice&&!l.dnc), active=t.agents.filter(a=>a.active);
    if(!active.length||!eligible.length)return panel('Before you start',info('An active agent and at least one voice opt-in are required.')+btn('Review agents','go:1')+btn('Review leads','go:3'));
    panel('New campaign',field('Campaign name','name')+sel('Active agent','agent',active.map(a=>a.name),0)+sel('Language','language',languages(),0)+
        '<h3>Audience · up to 100</h3><div class="ticklist">'+eligible.map((l,i)=>`<label><input name="audience" type="checkbox" value="${i}">${esc(l.name)} · ${esc(l.reference)}</label>`).join('')+'</div>',
        'Save draft',async (x,key,form)=>{
            const leads=form.getAll('audience').map(i=>eligible[i].id);
            if(!leads.length)throw Error('Choose at least one contact');
            await post('/campaigns',{name:x.name,leads,language:languages()[x.language],agent:active[x.agent].id},key);
            await refresh(4);
        });
}
function batch(id,action){
    const c=by(t.campaigns,id);
    panel(action==='run'?(t.live_calls?'Place live calls':'Run practice batch'):action==='pause'?'Pause campaign':'Cancel campaign',
        info(action!=='run'?'This changes the status of this campaign.':t.live_calls?`Up to ${Math.min(10,c.pending)} real calls through the Control Plane. Contacts without opt-in or a phone number, protected staff numbers and contacts at their attempt limit are skipped. Minutes are charged as calls complete.`:`Up to ${dur(Math.min(10,c.pending)*91)} min of practice credit. Each eligible contact gets a sample callback task.`,t.live_calls&&action==='run'?'amber':''),
        'Confirm',async (_,key)=>{
            const r=await post('/campaigns/'+id+'/'+action,undefined,key);
            await refresh(4,'Campaign updated'+(r.spacing?' · '+r.spacing+' '+reasons.spacing:''));
        });
}
function jobRow(j){
    const live=j.action==='whatsapp'&&t.whatsapp?.live;
    return item(actions()[j.action]||j.action,j.status+' · '+j.attempts+' attempts'+(j.reason?' · '+j.reason:'')+(j.message?' · “'+j.message+'”':''),
        j.status==='review'?`<div class="line">${badge(j.status)}${btn('Resolve','wareview:'+j.id,'link')}</div>`:
        !live&&['queued','failed'].includes(j.status)?btn('Review','job:'+j.id,'link'):badge(j.status));
}
function automations(){
    return head('Automations','Choose what to queue after a completed call.',btn('Edit rules','rules','primary',7))+
        `<div class="three">${Object.entries(actions()).map(([k,n],i)=>card(`<div class="row">${tile([18,21,3][i%3],['green','blue','violet'][i%3])}${pill(t.workspace.actions.includes(k)?'On':'Off')}</div><h3 class="sp">${n}</h3>`)).join('')}</div>
        <div class="card inner sp"><div class="row"><h2>Message rules</h2>${btn('New rule','rule','link',11)}</div>
        <p class="sub">After a call ends with an outcome, queue an action with your message. Once an action has a rule, only active matching rules queue it. Pausing a rule sends fewer messages.</p>
        ${t.rules.map(r=>item(r.name,(r.outcome==='*'?'Any outcome':r.outcome)+' → '+(actions()[r.action]||r.action)+' · '+(r.delay?'after '+r.delay/60+' min':'right away')+(r.wa_template?' · template '+r.wa_template:''),
            `<div class="line">${badge(r.active?'active':'paused')}${btn('Edit','rule:'+r.id,'link')}</div>`)).join('')||empty('No rules yet. Calls queue a plain action for each enabled automation.')}</div>
        <div class="card inner sp"><h2>Practice queue</h2><p class="sub">${t.whatsapp.live?'WhatsApp jobs are sent live through Meta. Other delivery outcomes here are simulations.':'Delivery outcomes here are simulations.'} n8n staging runs separately.</p>
        ${t.jobs.map(j=>`<div class="cut sm">${btn('Open call · '+nameOf(by(t.calls,j.call).lead),'detail:'+j.call,'link')}${jobRow(j)}</div>`).join('')||empty('No actions yet.')}</div>`;
}
function rules(){
    panel('Workspace controls',check('Pause all practice calls','paused',t.workspace.paused)+
        '<h3>Queue these actions</h3>'+Object.entries(actions()).map(([k,n])=>check(n,k,t.workspace.actions.includes(k))).join('')+
        info('WhatsApp also needs a separate opt-in. Disabled actions will be suppressed at delivery.'),
        'Save settings',async x=>{
            await api(base()+'/settings','PUT',{paused:!!x.paused,actions:Object.keys(actions()).filter(k=>x[k])});
            await refresh(page,'Settings saved');
        });
}


// Plans, checkout and team management
function billing(){
    const b=t.balance;
    return head('Billing','Test environment · no real payments.',btn('Refresh','refresh','',15))+
        `<div class="two"><section class="focus"><h3>Available time</h3><div class="big sp">${dur(b.remaining)} <small>min</small></div>
        <p class="muted sm">${b.active?'Connected practice seconds only. No auto-renewal.':'Renew a base plan to activate any packs.'}</p>
        ${btn('View ledger','ledger','sp')}</section>
        ${card('<h2>Allowances</h2>'+ (b.grants.map(g=>item(g.item,'Expires '+stamp(g.expires),pill(dur(g.remaining)+' min'))).join('')||empty('No active grants.')))}</div>
        <h2 class="sp">Plans & packs</h2><div class="three sp">${Object.entries(t.catalog).map(([name,[paise,seconds,days]])=>card(
            `<h3>${esc(name)}</h3><div class="big sp">${money(paise)}</div><p class="sub">${seconds/60} minutes · ${days} days</p>${btn(name==='Pack'?'Add minutes':'Choose '+name,'buy:'+name,'large sp')}`)).join('')}</div>
        <div class="card inner sp"><h2>Orders</h2>${t.orders.map(o=>entry(o.item+' · '+money(o.paise),stamp(o.created)+' · '+o.gateway,badge(o.status),'order:'+o.id)).join('')||empty('Your orders will appear here.')}</div>`;
}
function buy(name){
    const [paise,s,days]=t.catalog[name];
    panel('Review test order',info(`<h2>${name} · ${money(paise)}</h2>${s/60} minutes · ${days} days`,'blue')+
        info(name==='Pack'?'Packs need an active base plan.':'This replaces the remaining base minutes immediately on test payment. Active packs carry over.','amber'),
        'Create test order',async (_,key)=>{
            const order=await post('/orders',{item:name},key);
            await refresh(6);showOrder(order.id);
        });
}
function showOrder(id){
    const o=by(t.orders,id), paid=o.status==='paid';
    panel(paid?'Practice receipt':'Test checkout',info(`<h2>${money(o.paise)} · ${esc(o.item)}</h2>${o.seconds/60} minutes · ${esc(o.gateway)}<br>${badge(o.status)}`)+
        `<p class="tiny">Order ${id}<br>${stamp(o.paid_at||o.created)} IST</p>`+
        (paid?info('Credit applied once. This is a test receipt.','green'):
        o.gateway==='practice'?btn('Simulate success','pay:'+id+':ok','primary')+btn('Simulate failure','pay:'+id+':fail'):
        ['pending','failed'].includes(o.status)?`<a class="link" href="/checkout.html?space=${sid}&order=${id}">Open Razorpay test checkout</a>`:info('Check the receipt with the test gateway before trying again.','amber'))+
        btn('Back to billing','go:6'));
}
function settings(){
    return head('Settings','Workspace and team')+`<div class="two">${card(`<h2>${esc(t.workspace.name)}</h2><p class="sub">Workspace ID · ${sid}</p>
        <div class="item">Timezone <b>Asia/Kolkata</b></div>
        <div class="item">Your role ${badge(t.role)}</div>
        ${owner()?item('Live WhatsApp',t.whatsapp.live?'Meta Cloud API · '+t.whatsapp.inbound+' inbound messages counted':'Off · practice delivery only. Set by the operator in the server environment.',pill(t.whatsapp.live?'On':'Off',t.whatsapp.live?'green':'blue')):''}
        <div class="actions sp">${btn('Switch business','spaces')}${owner()?btn('Workspace controls','rules','link'):''}</div>`)}
        ${card(`<div class="row"><h2>Languages and outcomes</h2>${owner()?btn('Edit','solution','link'):''}</div>
        <p class="sub">Industry · ${esc(t.solution.pack_name)}</p>
        <div class="line sp">${languages().map(l=>pill(l)).join('')}</div>
        ${item('Live calling',t.live_calls?'On · campaigns place real calls through the Control Plane':'Off · practice calls only','')}
        ${item('Campaign calling hours',t.solution.calling_hours.start+':00–'+t.solution.calling_hours.end+':00 IST','')}
        ${Object.entries(t.solution.outcomes).map(([n,o])=>item(n,o.next?o.next+' · '+(o.due?'due in '+o.due/3600+' h':'due now'):'No follow-up task',o.priority?pill('Priority','red'):'')).join('')}`)}
        ${owner()?card(`<div class="row"><h2>Store web addresses</h2>${btn('Edit','storehosts','link')}</div>
        <p class="sub">Checkout links can be saved and sent on WhatsApp only if they are https:// on one of these addresses or a subdomain of one. This keeps lookalike links away from your customers. An address also allows all its subdomains, so enter your own shop domain, never a shared platform domain that hosts other stores.</p>
        <div class="line sp">${t.store_hosts.map(h=>pill(h)).join('')||'<span class="sub">None set · no checkout link can be saved</span>'}</div>`):''}
        ${owner()?w4Settings():''}
        ${card(`<div class="row"><h2>Security</h2>${pill(account.mfa?'Two-factor on':'Two-factor off',account.mfa?'green':'amber')}</div>
        <p class="sub">Two-factor sign-in asks for a code from an authenticator app after your password.</p>
        ${!account.mfa&&(owner()||account.operator)?info('You '+(account.operator?'operate this platform':'own this business')+'. Turn on two-factor sign-in to protect it.','amber'):''}
        <div class="actions sp">${account.mfa?btn('Turn off two-factor','mfaOff'):btn('Turn on two-factor','mfaOn','primary')}${btn('Change password','password')}${btn('Active sessions','devices','link')}</div>`)}
        ${card(`<div class="row"><h2>Members</h2>${owner()?btn('Invite staff','invite','link',11):''}</div>`+t.members.map(m=>
            item(m.name,m.role,owner()&&m.role==='staff'?btn('Revoke','revoke:'+m.id,'link'):av(m.name))).join(''))}</div>
        ${owner()?`<div class="card inner sp"><h2>Recent activity</h2>${t.audit.map(a=>item(a.event,stamp(a.at),pill(by(t.members,a.actor)?.name||'System'))).join('')}</div>`:''}`;
}
// Owner edit of the workspace's languages and outcomes. Built-in outcomes stay because calls reference them.
const builtIn=['Callback','Booked','Answered','Escalated','Voicemail','Opted out','Data deletion'];
function outcomeRow(key,o,label){
    return `<fieldset class="cut"><legend>${label}</legend>
        <label>Next step · leave empty for no task<input name="next:${key}" maxlength="100" value="${esc(o.next)}"></label>
        <label>Due in hours<input name="due:${key}" type="number" min="0" max="720" step="any" value="${o.due/3600}"></label>
        ${check('Counts as priority','priority:'+key,o.priority)}</fieldset>`;
}
function solution(){
    const list=Object.entries(t.solution.outcomes);
    panel('Languages and outcomes',area('Languages · one per line','languages',languages().join('\n'))+
        '<h3>Call outcomes</h3>'+list.map(([n,o],i)=>outcomeRow(i,o,esc(n))+
            (builtIn.includes(n)?'':check('Remove '+esc(n),'remove:'+i,false))).join('')+
        '<h3>Add an outcome</h3><label>Outcome name<input name="newname" maxlength="40"></label>'+
        outcomeRow('new',{next:'',due:3600,priority:false},'New outcome')+
        info('Existing calls keep their recorded outcome. Prompts for new languages use a generic practice line.'),
        'Save',async x=>{
            const result={}, hours=k=>Math.round(Number(x['due:'+k]||0)*3600);
            const spec=k=>({next:(x['next:'+k]||'').trim(),due:hours(k),priority:!!x['priority:'+k]});
            list.forEach(([n],i)=>{if(!x['remove:'+i])result[n]=spec(i)});
            const name=(x.newname||'').trim();
            if(name){if(result[name])throw Error('That outcome already exists');result[name]=spec('new')}
            const langs=[...new Set(x.languages.split('\n').map(s=>s.trim()).filter(Boolean))];
            await api(base()+'/solution','PUT',{languages:langs,outcomes:result,version:t.solution.version});
            await refresh(7,'Languages and outcomes saved');
        });
}
// Follow-up inbox. Filters run on the server so the CSV export matches the list.
let view={tab:'open',owner:'',language:'',q:'',shown:50},inboxData={rows:[],total:0,counts:{open:0,priority:0,resolved:0}},searchTimer,inboxLoads=0;
const tabs={open:'Open',priority:'Priority',resolved:'Resolved'};
function inboxQuery(){
    const p=new URLSearchParams({state:view.tab==='resolved'?'resolved':'open',priority:view.tab==='priority'?'1':'0'});
    for(const k of ['owner','language','q'])if(view[k])p.set(k,view[k]);
    return p.toString();
}
function inbox(){
    if(!by(t.members,view.owner)) view.owner='';
    if(!languages().includes(view.language)) view.language='';
    const opt=(list,v,all)=>`<option value="">${all}</option>`+list.map(([id,n])=>`<option value="${esc(id)}" ${v===id?'selected':''}>${esc(n)}</option>`).join('');
    return head('Inbox','Follow-ups from every call · due times in IST',`<a class="link" id="inboxcsv" href="${base()}/inbox.csv?${inboxQuery()}" download>Export CSV</a>`)+
        `<div class="filter" id="inboxtabs"></div><div class="filter">
        <select id="inboxowner" aria-label="Owner">${opt(t.members.map(m=>[m.id,m.name]),view.owner,'All owners')}</select>
        <select id="inboxlanguage" aria-label="Language">${opt(languages().map(l=>[l,l]),view.language,'All languages')}</select>
        <input id="inboxq" aria-label="Search inbox" maxlength="100" placeholder="Search caller, reference or next step" value="${esc(view.q)}"></div>`+
        card('<div id="inboxrows"><p class="sub">Loading follow-ups…</p></div>')+'<div id="inboxcallbacks"></div>';
}
function inboxRows(){
    return inboxData.rows.map(r=>item(r.lead_name,[r.outcome,r.note,r.owner_name||'Unassigned',(r.closed?'Resolved':'Due '+stamp(r.due)),r.language].join(' · '),
        `<div class="line">${r.priority?pill('Priority','red'):''}${btn('Open','task:'+r.id,'link')}${btn(r.closed?'Reopen':'Resolve','resolve:'+r.id,r.closed?'':'primary')}</div>`
    )).join('')+(inboxData.total<=inboxData.rows.length?'':view.shown<200?`<div class="actions sp">${btn('Show more · '+inboxData.rows.length+' of '+inboxData.total,'inboxmore','')}</div>`:
        `<p class="sub sp">Showing ${inboxData.rows.length} of ${inboxData.total}. Narrow the filters, or export CSV for every row.</p>`)
    ||empty(view.tab==='resolved'?'No resolved follow-ups match.':'Nothing waiting here. New follow-ups appear after each call.');
}
async function loadInbox(){
    const query=inboxQuery(), mine=++inboxLoads, data=await api(base()+'/inbox?'+query+'&limit='+view.shown);
    if(mine!==inboxLoads||page!==8)return;  // a newer filter change has its own load
    inboxData=data;
    $('inboxtabs').innerHTML=Object.entries(tabs).map(([k,n])=>btn(n+' '+pill(inboxData.counts[k],k==='priority'?'red':''),'tab:'+k,view.tab===k?'primary':'')).join('');
    $('inboxrows').innerHTML=inboxRows();
    $('inboxcallbacks').innerHTML=callbacksHTML(inboxData.callbacks||[]);
    $('inboxcsv').href=base()+'/inbox.csv?'+query;
    const update=(k,v)=>{view[k]=v;view.shown=50;return loadInbox().catch(error=>notify(error.message))};
    $('inboxowner').onchange=e=>update('owner',e.target.value);
    $('inboxlanguage').onchange=e=>update('language',e.target.value);
    $('inboxq').oninput=e=>{clearTimeout(searchTimer);searchTimer=setTimeout(()=>update('q',e.target.value.trim()),250)};
}
// --- W3 callbacks ---
// Callbacks the live agent scheduled during calls, already moved inside calling hours (IST). Read-only here.
function callbacksHTML(list){
    return list.length?card('<h2>Callbacks '+pill(list.length)+'</h2>'+list.map(c=>item(c.lead_name,
        [c.reference,stamp(c.at),c.who==='human'?'Staff to call':'AI to call'].join(' · '),'')).join('')):'';
}
// --- end W3 ---
async function resolve(id){
    const r=by(inboxData.rows,id);
    await api(base()+'/tasks/'+id,'PUT',{owner:r.owner,note:r.note,due:r.due,closed:!r.closed,version:r.version});
    await refresh(8,r.closed?'Follow-up reopened':'Follow-up resolved');
}
async function draft(id){
    const d=await api(base()+'/tasks/'+id+'/draft');
    panel('Message draft',info('Copy this message into your own WhatsApp or SMS app. Nothing is sent from here.','blue')+
        (d.dnc?info('This contact asked not to be contacted. Do not send this message.','red'):
         d.whatsapp_opt_in?'':info('This contact has not opted in to WhatsApp. Use another approved channel.','amber'))+
        `<label>Message · ${esc(d.language)}<textarea id="draft" class="draft" maxlength="1000">${esc(d.text)}</textarea></label>`+
        btn('Copy message','copy','primary')+btn('Back to follow-up','task:'+id));
}
async function copy(){
    const box=$('draft');
    try{await navigator.clipboard.writeText(box.value);notify('Message copied')}
    catch{box.select?.();notify('Copy is unavailable here. The message is selected for copying.')}
}
// Reports. Every number comes from /reports, which counts stored records; this page only draws them.
let report={preset:'7',from:'',to:''},reportLoads=0;
const istDay=(d=0)=>new Date(Date.now()+19800000+d*86400000).toISOString().slice(0,10),
    presets={'7':'7 days','30':'30 days',month:'This month'},
    reasons={no_opt_in:'no opt-in',do_not_contact:'do not contact',no_phone:'no phone',paused:'paused',campaign_stopped:'campaign stopped',
        phone_changed:'phone changed',outside_hours:'outside calling hours',not_recorded:'reason not recorded',
        protected:'protected staff number',attempts:'3 attempts in 7 days',spacing:'waiting 4 hours since the last attempt'},
    dayName=d=>new Date(d+'T00:00:00Z').toLocaleDateString('en-IN',{day:'numeric',month:'short',timeZone:'UTC'}),
    pct=x=>x==null?'—':(100*x).toFixed(1).replace(/\.0$/,'')+'%',
    span=s=>s==null?'—':s<60?Math.round(s)+' s':s<3600?Math.round(s/60)+' min':s<86400?(s/3600).toFixed(1)+' h':(s/86400).toFixed(1)+' days',
    reportQuery=()=>new URLSearchParams({from:report.from,to:report.to}).toString(),
    numbers=(caption,cols,list)=>`<details class="sm"><summary class="tiny">Show daily numbers</summary><div class="scrollx" tabindex="0" role="region" aria-label="${caption}">
        <table class="numbers"><caption class="sr">${caption}</caption><thead><tr><th scope="col">Day</th>${cols.map(c=>`<th scope="col">${c}</th>`).join('')}</tr></thead>
        <tbody>${list.map(([d,...v])=>`<tr><th scope="row">${esc(dayName(d))}</th>${v.map(x=>`<td>${esc(x)}</td>`).join('')}</tr>`).join('')}</tbody></table></div></details>`,
    frame=(max,svg,daily)=>`<div class="chart"><div class="axis" aria-hidden="true">${[4,3,2,1,0].map(j=>`<span>${max*j/4}</span>`).join('')}</div>
        <div><div class="barzone">${svg}</div><div class="row tiny sm" aria-hidden="true">${[...new Set([daily[0],daily[daily.length>>1],daily.at(-1)].map(d=>d.day))]
        .map(d=>`<span>${esc(dayName(d))}</span>`).join('')}</div></div></div>`;
function setRange(k){
    const before=report;
    if(k==='custom'){
        const from=$('repfrom').value,to=$('repto').value;
        if(!from||!to)throw Error('Choose a start and an end date');
        if(from>to)throw Error('The start date is after the end date');
        report={preset:'custom',from,to};
    }else report={preset:k,from:k==='month'?istDay().slice(0,8)+'01':istDay(k==='30'?-29:-6),to:istDay()};
    return loadReports(true).catch(error=>{report=before;throw error});
}
function reports(){
    if(!report.from)report={preset:'7',from:istDay(-6),to:istDay()};
    return head('Reports','Counted from recorded calls, follow-ups and the minutes ledger · IST days',`<a class="link" id="reportcsv" href="${base()}/reports.csv?${reportQuery()}" download>Export CSV</a>`)+
        `<div class="filter" id="reportrange" role="group" aria-label="Date range"></div>
        <div class="filter range"><label>From<input id="repfrom" type="date" value="${esc(report.from)}"></label>
        <label>To<input id="repto" type="date" value="${esc(report.to)}"></label>${btn('Apply dates','range:custom')}</div>
        <p class="sub" id="reportnote" aria-live="polite">Loading reports…</p><div id="reportbody"></div>`;
}
async function loadReports(moved){
    const query=reportQuery(), mine=++reportLoads, r=await api(base()+'/reports?'+query);
    if(mine!==reportLoads||page!==9)return;  // a newer range has its own load
    $('reportrange').innerHTML=Object.entries(presets).map(([k,n])=>
        `<button type="button" class="${report.preset===k?'primary':''}" aria-pressed="${report.preset===k}" data-action="range:${k}">${n}</button>`).join('');
    $('repfrom').value=r.range.from; $('repto').value=r.range.to;
    $('reportcsv').href=base()+'/reports.csv?'+query;
    $('reportnote').textContent=`${dayName(r.range.from)} – ${dayName(r.range.to)} ${r.range.to.slice(0,4)} · ${r.range.days} ${r.range.days===1?'day':'days'} · Asia/Kolkata`;
    $('reportbody').innerHTML=reportBody(r)+'<div id="quality"></div>';
    await loadQuality();
    if(moved)$('reportrange').querySelector('[aria-pressed="true"]')?.focus();
}
function reportBody(r){
    const c=r.calls,f=r.followups,m=r.money,jobs=Object.entries(r.whatsapp||{}).map(([name,calls])=>({name,calls}));
    const tiles=[['Calls',c.total,`${c.practice} practice · ${c.live} live`,2,'blue'],['Escalated',pct(c.escalation_rate),`${c.escalated} of ${c.total} calls`,14,'red'],
        ['Follow-ups resolved',`${f.resolved} of ${f.created}`,`${f.open} open · ${f.overdue} overdue`,16,'green'],['Minutes used',dur(r.minutes.used_seconds)+' min','Debited for calls, min:sec',15,'amber']];
    const measured=f.measured<f.resolved?` ${f.resolved-f.measured} resolved before times were recorded are left out.`:'';
    return `<div class="metrics">${tiles.map(([n,v,note,i,col])=>`<div class="card metric"><div class="line">${tile(i,col)}<span class="muted">${n}</span></div>
        <div class="row big number">${esc(v)}</div><p class="tiny">${esc(note)}</p></div>`).join('')}</div>
        <div class="two sp">${card('<h2>Calls per day</h2><p class="sub">Practice and live calls by the IST day they were recorded</p>'+callChart(c.daily))}
        ${card('<h2>Minutes used per day</h2><p class="sub">Call debits from the minutes ledger</p>'+minuteChart(r.minutes.daily))}</div>
        <div class="two sp">${card('<h2>Calls by outcome</h2><p class="sub">Count and share of calls</p>'+hbars(c.outcomes,c.total))}
        ${card('<h2>Calls by language</h2><p class="sub">Count and share of calls</p>'+hbars(c.languages,c.total))}</div>
        <div class="two sp">${card(`<h2>Follow-up response</h2><p class="sub">Follow-ups from calls in this range, as they stand now</p>
            ${item('Created','One per call whose outcome has a next step',pill(f.created))}${item('Resolved','Marked completed',pill(f.resolved,'green'))}
            ${item('Still open','Not completed yet',pill(f.open,'amber'))}${item('Overdue','Open and past the due time',pill(f.overdue,'red'))}
            ${item('Median time to resolve','From the call to the follow-up being completed',pill(span(f.median_seconds)))}
            ${item('90th percentile','Nine in ten were resolved within this time',pill(span(f.p90_seconds)))}
            <p class="tiny sm">Measured on ${f.measured} resolved follow-ups.${measured}</p>`)}
        ${!r.whatsapp?'':card('<h2>WhatsApp jobs</h2><p class="sub">Status of WhatsApp actions queued after calls in this range</p>'+hbars(jobs,jobs.reduce((a,j)=>a+j.calls,0)))}</div>
        ${m?`<div class="card inner sp"><h2>Purchases</h2><p class="sub">Paid orders in this range · owners only</p>
            ${item('Minutes bought','Credited by paid orders; trial minutes are not included',pill(dur(m.seconds_bought)+' min'))}
            ${item('Paid orders','Test or practice payments',pill(m.paid_orders))}${item('Order total','Sum of paid orders',pill(money(m.paid_paise)))}</div>`:''}
        ${r.campaigns?`<div class="card inner sp"><h2>Campaigns</h2><p class="sub">Campaigns created in this range · each contact as it stands now</p>${campaignTable(r.campaigns)}</div>`:''}`;
}
function hbars(list,total){
    if(!list.length)return empty('Nothing recorded in this range.');
    return '<ul class="hbars">'+list.map(x=>`<li><div class="row"><span>${esc(x.name)}${x.current===false?' '+pill('Removed',''):''}</span>
        <b class="number">${x.calls} · ${pct(x.calls/total)}</b></div><span class="track" aria-hidden="true"><i style="width:${(100*x.calls/total).toFixed(1)}%"></i></span></li>`).join('')+'</ul>';
}
function callChart(daily){
    const total=daily.map(d=>d.practice+d.live), max=Math.max(4,Math.ceil(Math.max(...total)/4)*4), w=100/daily.length;
    const svg=`<svg class="plot" viewBox="0 0 100 100" preserveAspectRatio="none" role="img" aria-label="Bar chart of calls per day: ${total.reduce((a,b)=>a+b,0)} calls in ${daily.length} days. The daily numbers are in the table below.">`+
        daily.map((d,i)=>{const x=(i*w+w*.15).toFixed(3),bw=(w*.7).toFixed(3),hp=100*d.practice/max,hl=100*d.live/max,
            bar=(y,h,color)=>h?`<rect x="${x}" y="${(100-y-h).toFixed(3)}" width="${bw}" height="${h.toFixed(3)}" fill="${color}" stroke="#fff" vector-effect="non-scaling-stroke"/>`:'';
            return `<g><title>${esc(dayName(d.day))}: ${d.practice} practice, ${d.live} live</title>${bar(0,hp,'#4662dc')}${bar(hp,hl,'#067555')}</g>`}).join('')+'</svg>';
    return frame(max,svg,daily)+`<div class="legend tiny"><span><i class="key" style="background:#4662dc"></i>Practice</span><span><i class="key" style="background:#067555"></i>Live</span></div>`+
        numbers('Calls per day',['Practice','Live'],daily.map(d=>[d.day,d.practice,d.live]));
}
function minuteChart(daily){
    const mins=daily.map(d=>d.seconds/60), max=Math.max(4,Math.ceil(Math.max(...mins)/4)*4), n=daily.length;
    const pts=(n===1?[[0,mins[0]],[100,mins[0]]]:mins.map((v,i)=>[100*i/(n-1),v])).map(([x,v])=>x.toFixed(3)+','+(100-100*v/max).toFixed(3)).join(' ');
    const svg=`<svg class="plot" viewBox="0 0 100 100" preserveAspectRatio="none" role="img" aria-label="Line chart of minutes used per day: ${dur(daily.reduce((a,d)=>a+d.seconds,0))} minutes in ${n} days. The daily numbers are in the table below.">
        <polygon points="0,100 ${pts} 100,100" fill="#edf1ff"/><polyline points="${pts}" fill="none" stroke="#3555d9" stroke-width="2.5" stroke-linejoin="round" vector-effect="non-scaling-stroke"/></svg>`;
    return frame(max,svg,daily)+numbers('Minutes used per day',['Minutes (min:sec)'],daily.map(d=>[d.day,dur(d.seconds)]));
}
function campaignTable(list){
    if(!list.length)return empty('No campaigns created in this range.');
    const cols=['Contacts','Dialed','Completed','Not reached','Queued','Excluded'];
    return `<div class="scrollx" tabindex="0" role="region" aria-label="Campaign results"><table class="numbers stacked"><caption class="sr">Campaign results</caption>
        <thead><tr><th scope="col">Campaign</th>${cols.map(h=>`<th scope="col">${h}</th>`).join('')}</tr></thead><tbody>`+
        list.map(c=>`<tr><th scope="row">${esc(c.name)}<small>${badge(c.status)} ${esc(c.language)}</small></th>${[c.audience,c.dialed,c.done,c.unreached,c.queued].map((v,i)=>`<td data-label="${cols[i]}">${esc(v)}</td>`).join('')}
            <td data-label="Excluded">${esc(c.excluded)}${c.excluded?`<small>${Object.entries(c.excluded_by).map(([k,n])=>esc(Object.hasOwn(reasons,k)?reasons[k]:k)+' '+esc(n)).join(', ')}</small>`:''}</td></tr>`).join('')+
        '</tbody></table></div>';
}
// Message rules. The preview comes from the server so it renders exactly like queued messages.
const fields=['name','business','agent','next_step','due','checkout_link'];
function editRule(id){
    const r=by(t.rules,id)||{name:'',outcome:'Callback',action:'whatsapp',template:'Hi {name}, thanks for calling {business}. Next step: {next_step} by {due}.',delay:600,active:true,version:0,wa_params:[]};
    // Keep a rule's own outcome selectable even if it was removed from the list, so saving never widens it.
    const outs=['*',...outcomes(),...(r.outcome==='*'||outcomes().includes(r.outcome)?[]:[r.outcome])], acts=Object.keys(actions());
    panel(id?'Edit rule':'New rule',field('Rule name','name',r.name)+
        sel('When a call ends as','outcome',outs.map(o=>o==='*'?'Any outcome':outcomes().includes(o)?o:o+' · removed outcome'),Math.max(0,outs.indexOf(r.outcome)))+
        sel('Queue this action','action',acts.map(a=>actions()[a]),Math.max(0,acts.indexOf(r.action)))+
        `<label>Message<textarea id="ruletemplate" name="template" maxlength="1000" required>${esc(r.template)}</textarea></label>`+
        `<div class="line wrap">${fields.map(f=>btn('{'+f+'}','chip:'+f,'chip')).join('')}</div>`+
        `<div class="feature green" id="rulepreview" aria-live="polite">Preview loads here.</div>`+
        `<div id="rulewa" ${r.action==='whatsapp'?'':'hidden'}><h3>Live WhatsApp template</h3>`+
        info('Live WhatsApp sends an approved Meta template, not the message above, which stays as the preview. Approve the template in WhatsApp Manager first, then enter its exact name and language.')+
        `<label>Template name · optional<input name="wa_template" maxlength="512" pattern="[a-z0-9_]+" value="${esc(r.wa_template)}"></label>`+
        `<label>Template language code<input name="wa_language" maxlength="6" pattern="[a-z]{2,3}(_[A-Z]{2})?" value="${esc(r.wa_language||'en')}"></label>`+
        `<label>Body values in order · comma separated, from ${fields.join(', ')}<input name="wa_params" maxlength="120" value="${esc((r.wa_params||[]).join(', '))}"></label></div>`+
        `<label>Wait before sending · minutes<input name="delay" type="number" min="0" max="10080" step="any" value="${r.delay/60}"></label>`+
        check('Active','active',r.active)+info('WhatsApp messages still need the contact’s WhatsApp opt-in. Nothing leaves the app in practice mode. {checkout_link} works in WhatsApp rules only: a lead without a checkout link on the store’s addresses gets no message, and the follow-up task stays.')+
        (id?btn('Delete this rule','delrule:'+id,'link'):''),
        'Save rule',async x=>{
            const wa=acts[x.action]==='whatsapp'&&(x.wa_template||'').trim();
            await api(base()+'/rules'+(id?'/'+id:''),id?'PUT':'POST',{name:x.name,outcome:outs[x.outcome],action:acts[x.action],
                template:x.template,delay:Math.round(Number(x.delay||0)*60),active:!!x.active,version:r.version,
                ...(wa?{wa_template:wa,wa_language:(x.wa_language||'').trim(),wa_params:(x.wa_params||'').split(',').map(v=>v.trim()).filter(Boolean)}:{})});
            await refresh(5,'Rule saved');
        });
    $('ruletemplate').oninput=()=>{clearTimeout(searchTimer);searchTimer=setTimeout(()=>safely(preview),300)};
    $('box').querySelector('select[name="action"]').onchange=e=>{$('rulewa').hidden=acts[e.target.value]!=='whatsapp'};
    return preview();
}
function deleteRule(id){
    const r=by(t.rules,id);
    const last=!t.rules.some(x=>x.id!==id&&x.action===r.action), label=esc(actions()[r.action]||r.action);
    panel('Delete rule',info('Delete “'+esc(r.name)+'”? Messages it already queued will not be delivered.','amber')+
        (last?info('This is the only rule for '+label+'. After deleting it, every call queues a plain '+label+' job again, still only with opt-in. To stop messages, pause the rule instead.','red'):''),
        'Delete rule',async()=>{
        await api(base()+'/rules/'+id+'?version='+r.version,'DELETE');
        await refresh(5,'Rule deleted');
    });
}
async function preview(){
    const box=$('ruletemplate'), out=$('rulepreview');
    try{out.textContent=(await api(base()+'/rules/preview','POST',{template:box.value})).text;out.className='feature green'}
    catch(error){out.textContent=error.message;out.className='feature red'}
}
function chip(f){
    const box=$('ruletemplate');
    box.setRangeText?.('{'+f+'}',box.selectionStart,box.selectionEnd,'end');
    box.focus();
    return preview();
}
// --- W5 ops ---
// Recording player, the owners' Quality card in Reports and the operator's costs, balances and margin.
// Every number comes from the server; provider costs and margin are only ever fetched by operators.
const opsItems={stt_second:'Speech to text · per second',llm_input_1k_tokens:'Language model input · per 1,000 tokens',llm_output_1k_tokens:'Language model output · per 1,000 tokens',
    tts_character:'Text to speech · per character',telephony_second:'Telephony · per second',whatsapp_utility:'WhatsApp utility message · each',whatsapp_marketing:'WhatsApp marketing message · each'},
    opsProviders={telephony:'Telephony',stt_tts:'Speech (STT and TTS)',llm:'Language model',whatsapp:'WhatsApp'},
    perMinute=mp=>mp==null?'—':'₹'+(mp/100000).toFixed(2)+' / min', ms=v=>v==null?'—':v+' ms',
    passPill=(v,ok)=>pill(ms(v),ok==null?'blue':ok?'green':'red'),
    daysFilter=(label,action,current)=>`<div class="filter" role="group" aria-label="${label}">${[7,30,90].map(d=>
        `<button type="button" class="${current===d?'primary':''}" aria-pressed="${current===d}" data-action="${action}:${d}">${d} days</button>`).join('')}</div>`;
let qualityDays=7,opsDays=7,opsCosts;
async function recordingPlayer(c){
    if(!c.live)return '';
    try{
        const r=await api(base()+'/calls/'+c.id+'/recording');
        return `<div><h3>Recording</h3><audio controls preload="none" src="${esc(r.url)}" aria-label="Call recording"></audio><p class="tiny">Link valid until ${stamp(r.expires)}</p></div>`;
    }catch(error){return error.status===409?'<p class="tiny">Recording playback is not set up on this server.</p>':''}
}
function delayRows(d){
    return item('Reply delay, typical (p50)',`Go-live gate ${d.gate.p50_ms} ms · measured on ${d.calls} calls`,passPill(d.p50_ms,d.p50_pass))+
        item('Reply delay, slow turns (p95)',`Go-live gate ${d.gate.p95_ms} ms`,passPill(d.p95_ms,d.p95_pass))+
        item('Reply delay gate',d.pass==null?'No live calls with timing yet':d.pass?'Both limits met':'Above the go-live target',pill(d.pass==null?'Not measured':d.pass?'Pass':'Fail',d.pass==null?'blue':d.pass?'green':'red'));
}
function qualityRows(q){
    const l=q.live,tried=l.outbound+l.unreached;
    return item('Answer rate',`${l.outbound} answered of ${tried} outbound attempts`,pill(pct(l.answer_rate)))+
        item('Live calls',`${l.inbound} inbound · ${l.outbound} outbound`,pill(l.calls))+
        item('Practice calls','Test calls in the app, not counted above',pill(q.practice.calls))+delayRows(q.delay);
}
async function loadQuality(){
    if(!owner()||!$('quality'))return;
    const q=await api(base()+'/scorecard?days='+qualityDays), l=q.live;
    $('quality').innerHTML=`<div class="card inner sp"><h2>Quality</h2><p class="sub">Live calls in the last ${q.days} days · practice calls listed separately</p>
        ${daysFilter('Quality period','quality',qualityDays)}${qualityRows(q)}<h3 class="sm">Live call outcomes</h3>
        ${hbars(Object.entries(l.outcomes).map(([name,calls])=>({name,calls})),l.calls)}</div>`;
}
async function opsAdmin(){
    const [c,s]=await Promise.all([api('/api/operator/costs'),api('/api/operator/scorecard?days='+opsDays)]), m=s.money;
    opsCosts=c;
    const low=c.balances.filter(b=>b.low), bal=Object.fromEntries(c.balances.map(b=>[b.provider,b]));
    const banner=low.length?`<div class="notice" role="alert">Low provider balance: ${low.map(b=>esc(opsProviders[b.provider])+' about '+money(b.estimate_paise)).join(', ')}. Below the ${money(c.alert_paise)} alert. Top up before calls start failing.</div>`:'';
    return {banner,body:`<h3>Provider balances</h3><p class="sub">Estimate: the balance you recorded less ledger costs since then. Unpriced usage is not included.</p>
        ${c.providers.map(p=>{const b=bal[p];return item(opsProviders[p],b?`${money(b.balance_paise)} recorded ${stamp(b.set_at)} · estimate ${money(b.estimate_paise)}`:'Not recorded',
            (b?pill(b.low?'Low':'OK',b.low?'red':'green'):'')+btn('Record balance','opsbalance:'+p))}).join('')}
        <h3>Cost rates</h3><p class="sub">Millipaise per unit (1,000 millipaise = 1 paisa); language model tokens per 1,000 tokens. Calls using an item with no rate count as unpriced.</p>
        ${c.rates.map(r=>item(opsItems[r.item],r.updated?'Updated '+stamp(r.updated):'No rate set',pill(r.millipaise==null?'None':r.millipaise.toLocaleString('en-IN'),r.millipaise==null?'amber':'blue'))).join('')}
        ${btn('Edit cost rates','opsrates')}
        <h3>Scorecard · all workspaces</h3>${daysFilter('Scorecard period','opsdays',opsDays)}${qualityRows(s)}
        ${item('Cost per minute',`Ledger ${money(m.cost_millipaise/1000)} over ${dur(m.billed_seconds)} billed min`,pill(perMinute(m.cost_millipaise_per_minute)))}
        ${item('Unpriced calls','Usage with no cost rate, so the cost above is low',pill(m.unpriced_calls,m.unpriced_calls?'amber':'green'))}
        ${m.plans.map(p=>item('Price per minute · '+p.plan,`${p.orders} paid orders · margin ${perMinute(p.margin_millipaise_per_minute)}`,pill(perMinute(p.price_millipaise_per_minute)))).join('')||'<p class="sub">No paid orders in this period.</p>'}
        ${s.workspaces.map(w=>item(w.name,`${w.live.calls} live calls · answer rate ${pct(w.live.answer_rate)} · ${w.money.unpriced_calls} unpriced`,pill(perMinute(w.money.cost_millipaise_per_minute)))).join('')}`};
}
const opsHandlers={
    quality:d=>{qualityDays=+d;return loadQuality()},
    opsdays:d=>{opsDays=+d;return admin()},
    opsrates:()=>panel('Cost rates',info('Rates are money: enter them from the provider’s current price list. Leave a box empty to remove a rate.','amber')+
        opsCosts.rates.map(r=>`<label>${opsItems[r.item]} · millipaise<input name="${r.item}" type="number" min="0" step="1" inputmode="numeric" value="${r.millipaise??''}"></label>`).join(''),
        'Save rates',async x=>{
            await api('/api/operator/costs/rates','PUT',{rates:Object.fromEntries(opsCosts.rates.map(r=>[r.item,(x[r.item]??'')===''?null:Number(x[r.item])]))});
            await admin(); notify('Cost rates saved');
        }),
    opsbalance:p=>panel('Record balance · '+esc(opsProviders[p]),info('Enter the balance shown in the provider’s console now, after any top-up.')+
        '<label>Balance in rupees<input name="rupees" type="number" min="0" step="0.01" required inputmode="decimal"></label>','Save balance',async x=>{
            await api('/api/operator/costs/balances/'+p,'PUT',{balance_paise:Math.round(Number(x.rupees)*100)});
            await admin(); notify('Balance recorded');
        })
};
// --- end W5 ---
// --- W4 calling rules ---
// Protected staff numbers (campaigns never dial them; live calls need one) and data deletion requests the owner
// completes by hand. Numbers come back masked; a saved one is kept by its id.
const w4Settings=()=>card(`<div class="row"><h2>Protected staff numbers</h2>${btn('Manage','protectedNumbers','link')}</div>
        <p class="sub">Campaigns never dial these numbers, such as your own staff phones. Live calls stay off until at least one is listed, so a wrong contact list cannot ring your team.</p>`)+
    card(`<div class="row"><h2>Deletion requests</h2>${btn('Review','deletionRequests','link')}</div>
        <p class="sub">When a caller asks for their data to be deleted, the contact is set to do not contact and a request is listed here. The app does not delete data for you: delete it by hand, then mark the request done.</p>`);
async function protectedNumbers(){
    const {numbers,limit}=await api(base()+'/protected-numbers');
    panel('Protected staff numbers',info('Campaigns skip these numbers. Live calls need at least one. Numbers are shown masked.','blue')+
        (numbers.map((n,i)=>`<fieldset class="cut"><legend>${esc(n.phone)}</legend>
            <label>Label · optional<input name="label:${i}" maxlength="40" value="${esc(n.label)}"></label>${check('Remove '+esc(n.phone),'remove:'+i,false)}</fieldset>`).join('')||empty('No protected numbers yet.'))+
        (numbers.length<limit?`<h3>Add a number</h3><label>Phone number with country code, e.g. +91 00000 00000<input name="phone" type="tel" maxlength="20" autocomplete="off"></label>
            <label>Label · optional<input name="newlabel" maxlength="40"></label>`:info('You have listed the most numbers allowed ('+limit+').')),
        'Save numbers',async(x,key)=>{
            const list=numbers.flatMap((n,i)=>x['remove:'+i]?[]:[{id:n.id,label:(x['label:'+i]||'').trim()}]),phone=(x.phone||'').replace(/[\s-]/g,'');
            if(phone&&!/^\+[1-9][0-9]{7,14}$/.test(phone))throw Error('Enter the number with its country code, like +91 and 10 digits');
            if(phone)list.push({phone,label:(x.newlabel||'').trim()});
            await api(base()+'/protected-numbers','PUT',{numbers:list},key);
            await refresh(7,'Protected numbers saved');
        });
}
async function deletionRequests(){
    const {requests}=await api(base()+'/deletion-requests'),open=requests.filter(r=>r.status==='open'),done=requests.filter(r=>r.status==='done');
    panel('Deletion requests',info('The app does not delete data for you. Delete the contact’s details by hand wherever you keep them, then mark the request done.','amber')+
        (open.map(r=>item(r.name+' · '+r.reference,'Requested '+stamp(r.created)+' IST',btn('Mark done','deletionDone:'+r.id,'link'))).join('')||empty('No open requests.'))+
        (done.length?'<h3>Done</h3>'+done.map(r=>item(r.name+' · '+r.reference,'Marked done '+stamp(r.closed)+' IST',pill('Done','green'))).join(''):''));
}
function deletionDone(id){
    panel('Mark deletion request done',info('Have you deleted this contact’s data by hand? The app does not delete data for you; this only records that the request is complete.','amber'),
        'Mark done',async(_,key)=>{
            await post('/deletion-requests/'+id+'/done',undefined,key);
            await deletionRequests(); notify('Deletion request marked done');
        });
}
const w4Handlers={protectedNumbers,deletionRequests,deletionDone};
// --- end W4 ---
// Explicit handler map keeps user content out of executable code.
const handlers={
    ...w4Handlers,
    admin,hold,...opsHandlers,
    close,login:()=>login(),signup:()=>login(true),forgot,mfaOn,devices,
    mfaOff:()=>panel('Turn off two-factor sign-in',info('Your account will need only a password. Your other sessions will be signed out.','amber')+codeField(),'Turn off',async x=>{
        await api('/api/mfa/disable','POST',x); account=await api('/api/me'); await refresh(7,'Two-factor sign-in is off');
    }),
    password:()=>panel('Change password',secret('Current password','current','current-password')+secret('New password','password')+secret('Repeat new password','again')+
        info('Your other sessions will be signed out.'),'Change password',async x=>{
        if(x.password!==x.again)throw Error('The new passwords do not match');
        await api('/api/password/change','POST',{current:x.current,password:x.password});
        close(); notify('Password changed. Your other sessions were signed out.');
    }),
    endsession:async id=>{await api('/api/sessions/'+id+'/revoke','POST');await devices();notify('Session signed out')},
    endothers:async()=>{const r=await api('/api/sessions/revoke-others','POST');await devices();notify(r.revoked+' other sessions signed out')},logout:async()=>{await api('/api/logout','POST');login()},
    join:()=>panel('Join workspace',field('Invitation code','code','','password'),'Join',async x=>await boot((await api('/api/join','POST',x)).id)),
    go,spaces,newSpace,switch:id=>boot(id),refresh:()=>refresh(page,'Updated'),
    more:()=>panel('Workspace menu','<div>'+nav()+'</div>'+btn('Refresh','refresh')+btn('Switch workspace','spaces')+btn('Sign out','logout')),
    templates:()=>panel('Choose a template',t.solution.templates.map((v,i)=>btn(`<span><b>${esc(v.name)}</b><small>${esc(v.description)}</small></span>`,'template:'+i,'entry',1)).join('')),
    solution,
    storehosts:()=>panel('Store web addresses',area('Allowed addresses · one per line, at most 5, e.g. shop.example.test','hosts',t.store_hosts.join('\n'),false)+
        info('Give only the address, without https:// or a path. Every subdomain of it is allowed too, so use your own shop domain: a shared platform domain that hosts many shops would allow links to every shop on it. Removing an address stops links on it from being saved or sent.','amber'),
        'Save addresses',async x=>{
            await api(base()+'/store-hosts','PUT',{hosts:(x.hosts||'').split('\n').map(v=>v.trim()).filter(Boolean)});
            await refresh(7,'Store addresses saved');
        }),
    template:i=>editAgent('',i),agent:editAgent,lead:editLead,test,detail,task:editTask,
    tasks:()=>panel('Follow-ups',tasksHTML(t.tasks)),campaign,batch,
    results:id=>panel('Campaign results',callRows(t.calls.filter(c=>c.campaign===id))),
    range:setRange,
    sources:sourcesPanel,srcadd:sourceAdd,srcurl:sourceUrl,srcfind:()=>sourceFind(),srcback:()=>sourcesPanel(),srcdel:sourceDelete,srcdraft:sourceDraft, // W2
    rules,rule:editRule,delrule:deleteRule,chip,preview,resolve,draft,copy,tab:k=>{view.tab=k;view.shown=50;return loadInbox()},inboxmore:()=>{view.shown=Math.min(200,view.shown+50);return loadInbox()},job:id=>panel('Practice delivery',info('Simulate an acknowledgement or retryable failure. No message will leave the app.')+
        btn('Simulate delivery','deliver:'+id+':ok','primary')+btn('Simulate failure','deliver:'+id+':fail')),
    callreview:callReview,callresolve:callResolve,
    ...profileHandlers,  // W1
    wareview:id=>panel('WhatsApp message to review',info('Meta gave no clear answer, so this message may have gone out. Check WhatsApp Manager first and allow a resend only if it did not arrive. Nothing is sent again automatically.','amber')+
        btn('Mark sent','waresolve:'+id+':sent','primary')+btn('Allow resend','waresolve:'+id+':resend')),
    waresolve:async(id,resolution)=>{await post('/jobs/'+id+'/review',{resolution},getKey());await refresh(page,resolution==='sent'?'Marked sent':'Back in the queue for one more send')},
    deliver:async(id,result)=>{const j=await post('/jobs/'+id+'/practice',{success:result==='ok'});await refresh(5,'Action '+j.status)},
    ledger:()=>panel('Latest 100 entries',t.ledger.map(l=>item(l.event.split('/')[0],stamp(l.at),pill((l.delta>=0?'+':'−')+dur(Math.abs(l.delta))))).join('')),
    buy,order:showOrder,pay:async(id,result)=>{await post('/orders/'+id+'/practice',{success:result==='ok'});await refresh(6);showOrder(id)},
    invite:()=>panel('Invite staff',field('Email','email','','email')+info('Staff can access all CRM records within this business. Send the one-time code privately.'),
        'Generate code',async x=>{
            const v=await post('/invitations',x);
            panel('Invitation ready',info('Valid for 24 hours. No email has been sent.')+`<code>${esc(v.code)}</code>`+btn('Done','close'));
        }),
    revoke:id=>panel('Revoke access',info('Tasks for '+esc(by(t.members,id).name)+' will be reassigned to you.','amber'),'Revoke access',async()=>{
        await post('/members/'+id+'/revoke');await refresh(7,'Access revoked');
    })
};
document.addEventListener('click',e=>{
    const el=e.target.closest('[data-action]');
    if(el){const [name,...args]=el.dataset.action.split(':');safely(()=>handlers[name](...args))}
    else if(e.target===$('shade')&&!busy)close();
});
document.addEventListener('keydown',e=>{if(e.key==='Escape'&&!busy)close()});
safely(async()=>{
    const params=new URLSearchParams(location.search), reset=params.get('reset');
    // Keep the reset token out of browser history once it has been read.
    if(reset){globalThis.history?.replaceState(null,'','/');return resetForm(reset)}
    await boot(params.get('space')||'');
    if(t&&owner()&&location.search.includes('billing'))go(6);
});


async function admin(){
    const all=await api('/api/operator'),ops=await opsAdmin();
    panel('Platform admin',ops.banner+info('Service status only. A platform hold blocks practice calls and staging dispatch independently of business settings.')+
        all.map(s=>item(s.name,`${s.members} members · ${s.calls} calls · ${s.errors} failed actions${s.paused?' · owner paused':''}`,
            btn(s.held?'Restore':'Suspend','hold:'+s.id+':'+(s.held?'restore':'pause')))).join('')+ops.body);
}
function hold(id,action){
    panel(action==='pause'?'Suspend practice':'Restore practice',field('Reason for the audit log','reason'),'Confirm',async x=>{
        await api('/api/operator/'+id,'PUT',{reason:x.reason,paused:action==='pause'});
        await refresh(page);
        await admin();
    });
}
