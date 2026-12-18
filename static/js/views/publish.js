import {sites,showAssistant} from '/static/js/views/assist.js';
import {api} from '/static/js/api.js';
import {esc,formatBytes,toast} from '/static/js/utils.js';

const labels={assisted:'待辅助投稿',manual_done:'已手动投稿',cancelled:'已取消',submitted:'已投稿 · 待平台审核',submitting:'正在投稿',draft:'待确认',caching:'缓存中',queued:'等待上传',checking:'校验中',uploading:'上传中',processing:'平台处理中',done:'已完成',duplicate:'已跳过重复',failed:'失败',cached_error:'缓存失败',review:'需人工核对'};
export async function renderPublish(container,{navigate,params}){
  const files=params?.files||[];
  container.innerHTML=`
  <style>
  #pub [hidden]{display:none!important}
  #pub .assist-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,300px),1fr));gap:20px}
  #pub .rowp{display:flex;align-items:center;gap:12px;flex-wrap:wrap}
  #pub .growp{flex:1;min-width:160px;overflow-wrap:anywhere}
  #pub article{padding:16px 0;border-bottom:1px solid var(--border)}
  #pub small{display:block;margin:5px 0;overflow-wrap:anywhere}
  #pub progress{width:100%;accent-color:var(--primary)}
  #pub .card{margin-bottom:16px;padding:20px}
  #pub pre{white-space:pre-wrap;font-size:12px}
  #pub input,#pub textarea{max-width:100%}
  </style>
  <section id="pub">
    <div class="rowp"><h2 class="growp">视频发布中心</h2><button id="picknas" class="btn">从文件管理选择</button>
    <button id="pickpc" class="btn btn-primary">＋ 本地视频</button><input type="file" accept=".mp4,.mov,.mkv,.webm,.avi,.m4v" multiple hidden id="local"></div>
    <div class="card"><div class="rowp"><strong class="growp">视频发布　/　自动上传与辅助投稿</strong><span id="health">正在连接…</span></div>
    <p class="muted">个人账号请先在账号管理添加网页辅助账号。B 站、抖音、小红书由你在官方创作中心确认发布。</p>
    <div id="summary"></div></div>
    <details class="card" id="settings"><summary style="cursor:pointer"><strong>账号管理</strong>　<span class="muted" id="accountCount"></span></summary>
    <div id="accounts"></div>
    <form id="newaccount" class="rowp" style="margin-top:18px">
      <select name="platform" aria-label="平台"><option value="bilibili-web">B 站 · 网页辅助</option><option value="douyin-web">抖音 · 网页辅助</option><option value="xiaohongshu-web">小红书 · 网页辅助</option><option value="youtube">YouTube</option><option value="bilibili">B 站 · 开放 API</option></select>
      <input required name="label" maxlength="60" placeholder="账号备注">
      <input class="growp" required name="identity" placeholder="账号标识，如 UID 或自定义英文代号">
      <label hidden>每天 <input required type="number" name="cap" min="1" max="10" value="10" style="width:70px"> 部</label>
      <button class="btn btn-primary">添加账号</button>
    </form>
    <p class="muted">网页辅助使用浏览器登录，无需密钥，账号标识仅用于区分任务。API 账号需按绑定 ID 在飞牛配置授权。请勿在备注里填写密钥。停用仅暂停本中心的新投稿，不会终止在途上传或旧猫盘任务。</p></details>
    <div class="card" id="helper" hidden></div>
    <div class="card" id="compose" hidden></div>
    <div class="card"><div class="rowp"><strong class="growp">发布队列</strong>
    <select id="filter"><option value="">全部任务</option><option value="assisted">待辅助投稿</option><option value="manual_done">已手动投稿</option><option value="active">进行中</option><option value="draft">待确认</option><option value="queued">等待上传</option><option value="submitted">已投稿</option><option value="done">已完成</option><option value="error">异常</option></select></div>
    <div id="jobs"></div></div>
    <details class="card"><summary>运行日志与异常</summary><pre id="events"></pre></details>
  </section>`;
  const root=container.querySelector('#pub'),q=id=>root.querySelector('#'+id);
  let busy=false,data=null,key='';
  const headers=()=>{
    key=key||prompt('输入飞牛发布码，限本页使用')||'';
    if(!key)throw Error('已取消');
    return {'X-Publish-Key':key};
  };
  const fail=e=>{key='';toast(e.message,'error')};
  const network=a=>sites[a.platform]?sites[a.platform][0]+' 网页':a.platform==='bilibili'?'B 站 API':'YouTube';
  const lookup=id=>data?.accounts?.find(a=>a.id===id);
  const accountName=id=>lookup(id)?network(lookup(id))+' · '+lookup(id).label:id;
  const chosen=j=>(j.targets||[j.account||'primary']).map(accountName).join('、');
  async function configure(form){
    try{
      await api('/api/publish/accounts',{method:'POST',headers:headers(),body:form});
      await refresh();return true;
    }catch(err){fail(err)}
  }
  const accountForm=q('newaccount');
  accountForm.elements.platform.onchange=()=>{
    const web=!!sites[accountForm.elements.platform.value];
    accountForm.elements.cap.parentElement.hidden=web;
    accountForm.elements.identity.placeholder=web?'账号标识，如 UID 或自定义英文代号':'频道 ID 或 B 站 OpenID';
  };
  q('newaccount').onsubmit=async e=>{
    e.preventDefault();
    const form=e.currentTarget;
    if(await configure(Object.fromEntries(new FormData(form)))){form.reset();form.elements.platform.onchange();toast('已添加账号，请重新选择视频')}
  };
  q('accounts').onclick=async e=>{
    const a=lookup(e.target.dataset.id);
    if(!a)return;
    const {id,identity,platform,label,cap,enabled}=a;
    const form={id,identity,platform,label,cap,enabled:!!enabled};
    if(e.target.dataset.action==='toggle')form.enabled=!enabled;
    else{
      form.label=prompt('账号备注',label)?.trim();
      if(!form.label)return;
      if(id!=='primary'&&!sites[platform]){
        form.cap=Number(prompt('每日上限（1 至 10）',cap));
        if(!Number.isInteger(form.cap)||form.cap<1||form.cap>10)return;
      }
    }
    await configure(form);
  };
  function compose(items){
    if(!items.length)return;
    const box=q('compose');
    box.hidden=false;
    box.innerHTML=`<strong>选择发布账号</strong>
    <div class="rowp" style="margin:14px 0">${(data?.accounts||[]).map(a=>`<label><input type="checkbox" value="${esc(a.id)}" data-target ${a.enabled&&a.configured?'':'disabled'}> ${esc(accountName(a.id))} · ${!a.enabled?'停用':!a.configured?'待授权':sites[a.platform]?'手动确认':a.platform==='youtube'?'自动上传 · 不公开':'自动投稿 · 可能公开'}</label>`).join('')}</div>`+items.map((f,i)=>`
    <article><small>${esc(f.path||f.name)}</small><input style="width:100%" aria-label="视频标题" maxlength="100" value="${esc((f.name||f.path.split('/').pop()).replace(/\.[^.]+$/,'').slice(0,100))}">
    <textarea style="width:100%;margin-top:8px" aria-label="视频简介" placeholder="视频简介（可选）"></textarea><div class="bili" hidden>
    <p><b>B 站投稿</b>　标题、简介留空时沿用上方内容</p>
    <div class="rowp"><input class="growp" data-title maxlength="80" placeholder="B 站标题">
    <input type="number" min="1" data-tid placeholder="分区 ID"><input data-tag placeholder="标签，英文逗号分隔"></div>
    <textarea data-desc placeholder="B 站简介" style="width:100%"></textarea>
    <label>封面（≤ 2 MB） <input type="file" data-cover accept="image/jpeg,image/png"></label>
    <p><label><input type="checkbox" data-original> 我确认这是自制视频，允许在 B 站公开投稿</label></p></div>
    <small class="note"></small></article>`).join('')+
    '<p class="muted">本地文件缓存完成前请保持页面打开。请只选择成片。</p><button class="btn btn-primary">确认加入队列</button>';
    const selected=()=>Array.from(box.querySelectorAll('[data-target]:checked'),el=>el.value);
    const hasBili=ids=>ids.some(id=>lookup(id)?.platform==='bilibili');
    box.onchange=()=>box.querySelectorAll('.bili').forEach(el=>el.hidden=!hasBili(selected()));
    box.querySelector('button').onclick=async e=>{
      if(busy)return;
      busy=true;e.target.disabled=true;
      try{
        const targets=selected();
        if(!targets.length)throw Error('请选择已绑定的发布账号');
        const auto=targets.filter(id=>!sites[lookup(id)?.platform]);
        if(auto.length&&!confirm('将自动上传到 '+auto.map(accountName).join('、')+(hasBili(auto)?'，包含 B 站公开投稿':'，YouTube 不公开')+'。确认继续？'))return;
        const h=headers();
        for(const [i,f] of items.entries()){
          const row=box.querySelectorAll('article')[i],note=row.querySelector('.note');
          if(row.dataset.sent)continue;
          const title=row.querySelector('input').value,description=row.querySelector('textarea').value;
          let bili=null;
          if(hasBili(targets)){
            const cover=row.querySelector('[data-cover]').files[0];
            const original=row.querySelector('[data-original]').checked;
            const tid=Number(row.querySelector('[data-tid]').value),tag=row.querySelector('[data-tag]').value.trim();
            if(!cover||!original||!tid||!tag)throw Error('请补全 B 站分区、标签、封面及自制确认');
            const r=await fetch('/api/publish/cover',{method:'POST',headers:h,body:cover});
            if(!r.ok)throw Error('封面上传失败，请核对发布码和图片大小');
            bili={original,tid,tag,cover:(await r.json()).id,title:row.querySelector('[data-title]').value||title,description:row.querySelector('[data-desc]').value||description};
          }
          if(f.node_id)await api('/api/publish/nas',{method:'POST',headers:h,body:{...f,title,description,targets,bili}});
          else await new Promise((ok,no)=>{
            const x=new XMLHttpRequest();
            x.open('POST','/api/publish/local?'+new URLSearchParams({name:f.name}));
            x.setRequestHeader('X-Publish-Key',key);
            x.setRequestHeader('X-Publish-Options',encodeURIComponent(JSON.stringify({title,description,targets,bili})));
            x.upload.onprogress=p=>note.textContent='传至飞牛 '+Math.round(100*p.loaded/f.size)+'%';
            x.onerror=()=>no(Error('连接中断'));
            x.onload=()=>x.status===200?ok():no(Error(x.status===403?'发布码错误':'缓存失败，请检查空间及文件'));
            x.send(f);
          });
          row.dataset.sent='1';note.textContent='已提交';
        }
        box.hidden=true;await refresh();
      }catch(err){fail(err)}finally{busy=false;e.target.disabled=false}
    };
  }
  await refresh();
  if(!root.isConnected)return;
  if(!data?.accounts?.some(a=>sites[a.platform]))q('settings').open=true;
  compose(files);
  q('picknas').onclick=()=>{if(!busy)navigate('files')};
  q('pickpc').onclick=()=>{if(!busy)q('local').click()};
  q('local').onchange=e=>compose([...e.target.files]);
  function draw(){
    if(!data)return;
    const {jobs,online,used,limit,logs,errors,connected}=data;
    q('accountCount').textContent=(data.accounts||[]).length+' 个账号';
    q('accounts').innerHTML=(data.accounts||[]).map(a=>`<article class="rowp"><div class="growp"><strong>${esc(accountName(a.id))}</strong>
        <small class="muted">${esc(a.identity)}　·　${sites[a.platform]?'网页登录 · 今日手动记录 '+Number(a.used):(a.configured?'已配置凭据':'等待绑定')+' · 今日 '+Number(a.used)+' / '+Number(a.cap)}</small>
        ${a.id!=='primary'&&!sites[a.platform]?'绑定 ID　<code>'+esc(a.id)+'</code>':''}</div>
        <button class="btn btn-sm" data-id="${esc(a.id)}">编辑</button>
        <button class="btn btn-sm" data-action="toggle" data-id="${esc(a.id)}">${a.enabled?'停用':'启用'}</button></article>`).join('');
    q('health').textContent=online?(connected?'飞牛在线 · 主账号已配置':'飞牛在线 · 主账号待绑定'):'飞牛服务离线';
    q('summary').textContent='主账号今日计数 '+used+' / 10　·　完成 '+jobs.filter(j=>j.state==='done').length+'　·　等待 '+jobs.filter(j=>j.state==='queued').length+(limit?'　·　'+limit+' 触发平台限额，次日 12:30 后重试':'');
    q('events').textContent=[...(logs||[]),...errors.map(e=>e.time+' '+e.category+' #'+e.item),...jobs.filter(j=>j.error).map(j=>j.title+' '+j.error)].join('\n');
    const filter=q('filter').value,active=['uploading','caching','processing','checking'];
    const rank=j=>j.state==='assisted'?-1:active.includes(j.state)?0:j.state==='draft'?1:j.state==='done'?3:2;
    q('jobs').innerHTML=jobs.filter(j=>!filter||filter===j.state||(filter==='active'&&active.includes(j.state))||(filter==='error'&&(j.error||j.state==='review'))).sort((a,b)=>rank(a)-rank(b)).map(j=>`
      <article class="rowp"><div class="growp"><b>${esc(j.title)}</b>
      <small>${esc(chosen(j))} ${j.resource?' · 稿件 '+esc(j.resource):''}</small><small class="muted">${j.id.startsWith('cat-')?'猫盘 #'+esc(j.id.slice(4)):esc(j.path)}　·　${formatBytes(j.size)}</small>
      ${j.state==='draft'?'<small>来源 '+esc(j.node)+' · 简介 '+esc(j.description)+'</small>':''}
      ${['uploading','caching'].includes(j.state)?`<progress max="100" value="${Number(j.percent||0)}"></progress><small>${Number(j.percent||0)}%　${esc(j.speed)}　${j.eta?'剩余 '+esc(j.eta):''}</small>`:''}
      ${j.error?'<small class="error-text">'+esc(j.error)+'</small>':''}</div>
      <span>${esc(labels[j.state])}</span>
      ${j.state==='assisted'?`<button class="btn btn-sm btn-primary" data-assist="${esc(j.id)}">打开辅助投稿</button>`:''}
      ${j.manual_url?`<a class="btn btn-sm" target="_blank" rel="noreferrer" href="${esc(j.manual_url)}">查看作品 ↗</a>`:''}
      ${j.video?`<a class="btn btn-sm" target="_blank" rel="noreferrer" href="https://youtu.be/${encodeURIComponent(j.video)}">查看视频 ↗</a>`:''}
      ${j.state==='draft'||j.state==='failed'||(j.state==='cached_error'&&j.node)?`<button class="btn btn-sm" data-id="${esc(j.id)}">${j.state==='draft'?'确认发布':'重试'}</button>`:''}</article>`).join('')||'<p class="muted">没有匹配的任务</p>';
  }
  q('filter').onchange=draw;
  q('jobs').onclick=async e=>{
    const help=e.target.dataset.assist;
    if(help){
      const j=data.jobs.find(x=>x.id===help);
      try{await showAssistant(q('helper'),j,lookup(j.account),headers,refresh,fail)}catch(err){fail(err)}
      return;
    }
    const id=e.target.dataset.id;
    const task=data.jobs.find(j=>j.id===id);
    if(!task)return;
    const auto=(task.targets||[task.account]).filter(key=>!sites[lookup(key)?.platform]);
    if(!confirm('确认准备 '+chosen(task)+' 的视频？'+(auto.length?'将自动投稿到 '+auto.map(accountName).join('、')+(auto.some(id=>lookup(id)?.platform==='bilibili')?'（含公开投稿）':'（不公开）'):'仅备料，需本人在官方页面发布。')))return;
    try{await api('/api/publish/'+id+'/approve',{method:'POST',headers:headers()});await refresh()}catch(err){fail(err)}
  };
  async function refresh(){
    try{data=await api('/api/publish');draw()}catch(e){q('health').textContent=e.message}
  }
  async function poll(){if(!root.isConnected)return;await refresh();setTimeout(poll,5000)}
  await poll();
}
