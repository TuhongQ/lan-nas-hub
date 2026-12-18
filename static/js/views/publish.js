import {api} from '/static/js/api.js';
import {esc,formatBytes,toast} from '/static/js/utils.js';
import {sites,showAssistant} from './assist.js?v=4';
import {names,logo,icon,dialog,picker} from './studio.js?v=3';

const states={assisted:'待辅助投稿',manual_done:'已手动投稿',cancelled:'已取消',submitted:'待平台审核',submitting:'正在投稿',draft:'待确认',caching:'缓存中',queued:'等待上传',checking:'校验中',uploading:'上传中',processing:'平台处理中',done:'已完成',duplicate:'重复已跳过',failed:'失败',cached_error:'缓存失败',review:'需核对'};
const active=['uploading','checking','caching','processing','submitting'];
const group=j=>active.includes(j.state)?'active':['draft','assisted'].includes(j.state)?'action':['review','failed','cached_error'].includes(j.state)?'error':['queued','submitted'].includes(j.state)?'waiting':'history';
const filters={all:'全部',active:'进行中',action:'待操作',waiting:'等待中',history:'历史',error:'异常'};
const mode=p=>sites[p]?'网页辅助':p==='youtube'?'自动上传 · 不公开':'API 投稿 · 可能公开';
const rowName=f=>f.name||f.path.split('/').pop();

export async function renderPublish(container,{params}){
  container.innerHTML=`<section id="pub">
    <header class="line"><div class="line"><h2>视频发布中心</h2><span id="health">连接中</span></div>
      <button class="btn" id="manage">${icon('user')}账号管理</button></header>
    <section class="panel" id="composer">
      <div class="line"><h3><i>1</i>选择平台</h3><small>可多选</small></div>
      <div id="platforms"></div><div id="targets"></div>
      <div class="line"><h3><i>2</i>添加视频</h3><small id="count"></small></div>
      <div id="drop">
        <div class="line"><button class="btn" id="nas">${icon('folder')}从 NAS 选择</button><button class="btn" id="localBtn">${icon('upload')}本地视频</button></div>
        <small>也可拖入视频 · 支持 MP4、MOV、MKV 等格式</small>
        <input type="file" accept=".mp4,.mov,.mkv,.avi,.webm,.m4v" hidden multiple id="local">
      </div>
      <div id="clips"></div>
      <footer class="line"><span id="explain" aria-live="polite"></span><button class="btn btn-primary" id="next" disabled>下一步 ${icon('arrow')}</button></footer>
    </section>
    <section class="panel" id="helper" hidden></section>
    <section class="panel" id="queue">
      <div class="line"><div class="line"><h3>发布任务</h3><small id="budget"></small></div><div class="line"><button class="bare" id="logs">运行日志</button><button class="bare" id="refresh" aria-label="刷新任务">${icon('refresh')}</button></div></div>
      <div class="line filterbar"><div id="tabs"></div><input type="search" id="search" aria-label="搜索任务" placeholder="搜索视频或账号"></div>
      <div id="jobs"></div><div class="line" id="pages"></div>
    </section></section>`;
  const root=container.querySelector('#pub'),q=id=>root.querySelector('#'+id);
  let data={accounts:[],jobs:[]},items=[],key='',filter='all',page=0,busy=false,signature='',seq=0;
  const selected=new Set();
  const account=id=>data.accounts.find(a=>a.id===id);
  const title=id=>account(id)?names[account(id).platform]+' · '+account(id).label:id;
  const ids=j=>j.targets||[j.account||'primary'];
  const auto=targets=>targets.filter(id=>!sites[account(id)?.platform]);
  const auth=()=>({'X-Publish-Key':key});
  const fail=err=>{if(err.message.includes('发布码'))key='';toast(err.message,'error')};
  function confirmAction(label,summary,ok,fn){
    return dialog(root,label,`<div class="summary">${summary}</div>
      <label>发布码<input type="password" name="code" autocomplete="off" required placeholder="输入飞牛发布码"></label>
      <details><summary>如何获取发布码？</summary><small>在已配置飞牛 SSH 的 Windows 电脑打开 PowerShell，执行以下命令后粘贴发布码。请勿分享。</small><pre>ssh fnos cat /vol1/.hub-publish/access | Set-Clipboard</pre></details>`,ok,async(values,d)=>{
      key=values.code.trim();
      const cancel=d.querySelector('footer .btn:not(.btn-primary)'),x=d.querySelector('header button');
      cancel.disabled=x.disabled=true;d.oncancel=e=>e.preventDefault();
      try{await fn(d)}catch(err){if(err.message.includes('发布码'))key='';throw err}
      finally{cancel.disabled=x.disabled=false;d.oncancel=null}
    });
  }
  function authorize(...args){
    const d=confirmAction(...args);
    d.querySelector('input').value=key;
  }
  function choose(){
    const list=data.accounts.filter(a=>selected.has(a.id));
    q('targets').innerHTML=list.length?list.map(a=>`<button type="button" class="chip" data-remove="${a.id}">${esc(title(a.id))} ${icon('close')}</button>`).join(''):'';
    q('platforms').querySelectorAll('[data-platform]').forEach(b=>{
      const on=list.some(a=>a.platform===b.dataset.platform);
      b.setAttribute('aria-pressed',String(on));
      b.querySelector('.mark').innerHTML=on?icon('check'):'';
    });
    const automatic=auto([...selected]),total=items.length*selected.size;
    q('count').textContent=items.length?items.length+' 个视频':'';
    q('next').disabled=busy||!total;
    q('next').innerHTML=(!total?'下一步':automatic.length?'核对发布':'准备投稿')+' '+icon('arrow');
    q('explain').textContent=!selected.size?'请选择要发布的平台。':!items.length?'已选 '+selected.size+' 个账号，请添加视频。':
      total+' 项任务 · '+(automatic.length?'含自动上传，下一步核对账号和可见性。':'仅准备素材，由你在官方页面发布。');
    root.querySelectorAll('.bili').forEach(el=>el.hidden=!list.some(a=>a.platform==='bilibili'));
  }
  function platforms(){
    const platforms=['youtube',...Object.keys(sites)];
    if(data.accounts.some(a=>a.platform==='bilibili'))platforms.push('bilibili');
    q('platforms').innerHTML=platforms.map(p=>{
      const available=data.accounts.filter(a=>a.platform===p&&a.configured&&a.enabled);
      return `<button class="platform" data-platform="${p}" aria-pressed="false">${logo(p)}<span><b>${names[p]}</b><small>${available.length?mode(p):'配置账号'}</small></span><span class="mark"></span></button>`;
    }).join('');
    for(const id of selected)if(!account(id)?.enabled||!account(id).configured)selected.delete(id);
    choose();
  }
  q('platforms').onclick=e=>{
    const p=e.target.closest('[data-platform]')?.dataset.platform;
    if(!p)return;
    const accounts=data.accounts.filter(a=>a.platform===p&&a.enabled&&a.configured);
    if(!accounts.length)return manage(p);
    if(accounts.length===1){
      const id=accounts[0].id;
      if(selected.has(id))selected.delete(id);else selected.add(id);
      choose();return;
    }
    dialog(root,'选择 '+names[p]+' 账号',accounts.map(a=>`<label class="check"><input type="checkbox" name="${a.id}" ${selected.has(a.id)?'checked':''}>${esc(a.label)} · ${esc(a.identity)}</label>`).join(''),'确定',form=>{
      for(const a of accounts)if(form[a.id])selected.add(a.id);else selected.delete(a.id);
      choose();
    });
  };
  q('targets').onclick=e=>{selected.delete(e.target.closest('[data-remove]')?.dataset.remove);choose()};
  function manage(p='bilibili-web',edit=null){
    const d=dialog(root,edit?'编辑账号':'账号管理',`
      ${edit?'':data.accounts.map(a=>`<div class="line acct">${logo(a.platform)}<div class="growp"><b>${esc(title(a.id))}</b><small>${!a.enabled?'已停用':sites[a.platform]?'网页辅助 · 登录后核对账号':a.configured?'今日 '+a.used+' / '+a.cap:'等待绑定'} ${!sites[a.platform]&&a.id!=='primary'?esc(a.id):''}</small></div><button class="btn" type="button" data-edit="${a.id}">编辑</button></div>`).join('')}
      <h4>${edit?'账号信息':'添加其他账号'}</h4>
      <label>平台<select name="platform" ${edit?'disabled':''}>${Object.entries(names).map(([k,n])=>`<option value="${k}" ${p===k?'selected':''}>${n} · ${mode(k)}</option>`).join('')}</select></label>
      <label>账号名称<input required name="label" maxlength="60" value="${esc(edit?.label)}" placeholder="例如：骑行日记"></label>
      <label>账号标识<input required name="identity" ${edit?'readonly':''} pattern="[A-Za-z0-9_.\\-]{1,128}" value="${esc(edit?.identity)}"></label>
      <label>每日上限<input name="cap" type="number" min="1" max="10" ${edit?.id==='primary'?'readonly':''} value="${edit?.cap||10}"></label>
      <label class="check"><input type="checkbox" name="enabled" ${!edit||edit.enabled?'checked':''}>启用本中心的新任务</label>
      <small id="accountInfo"></small>
      <label>发布码<input type="password" name="code" required autocomplete="off"></label>`,edit?'保存修改':'添加账号',async f=>{
      key=f.code.trim();delete f.code;
      await api('/api/publish/accounts',{method:'POST',headers:auth(),body:{...f,enabled:!!f.enabled,platform:f.platform||p,id:edit?.id}});
      await refresh();toast('账号已保存');
    });
    const fields=d.querySelector('form').elements;
    fields.code.value=key;
    fields.platform.onchange=()=>{
      const web=!!sites[fields.platform.value];
      fields.cap.parentElement.hidden=web;
      fields.identity.placeholder=web?'UID 或英文代号':'频道 ID 或 B 站 OpenID';
      d.querySelector('#accountInfo').textContent=web?'仅作账号区分。请在对应浏览器中登录，不需要开发者密钥。':'新增账号需在飞牛绑定凭据。停用不会中断正在上传的视频或猫盘旧队列。';
    };
    fields.platform.onchange();
    d.querySelectorAll('[data-edit]').forEach(b=>b.onclick=()=>{const a=account(b.dataset.edit);d.close();manage(a.platform,a)});
  }
  q('manage').onclick=()=>manage();
  function add(files){
    for(const f of files){
      if(!/\.(mp4|mov|avi|m4v|webm|mkv)$/i.test(rowName(f))){toast('已跳过不支持的文件');continue}
      if(items.some(x=>f.node_id?x.node_id===f.node_id&&x.path===f.path:x.name===f.name&&x.size===f.size&&x.lastModified===f.lastModified))continue;
      items.push(f);
      const row=document.createElement('article');
      row.innerHTML=`<div class="line">${icon('film')}<b class="growp">${esc(rowName(f))}</b><small>${f.size?formatBytes(f.size):''}</small><button class="bare" aria-label="移除视频">${icon('close')}</button></div>
        <label>标题<input maxlength="100" value="${esc(rowName(f).replace(/\.[^.]+$/,'').slice(0,100))}"></label>
        <textarea rows="2" aria-label="简介" placeholder="填写简介（可选）"></textarea>
        <div class="bili" hidden><h4>哔哩哔哩 API · 公开投稿</h4>
          <input data-title placeholder="B 站标题，留空沿用上方标题" maxlength="80">
          <textarea data-desc placeholder="B 站简介"></textarea>
          <input data-tid type="number" min="1" placeholder="分区 ID"><input data-tag placeholder="标签，以英文逗号分隔">
          <label>封面（不超过 2 MB）<input type="file" data-cover accept="image/png,image/jpeg"></label>
          <label class="check"><input type="checkbox" data-original>确认自制并允许公开投稿</label></div><small class="note"></small>`;
      row.querySelector('button').onclick=()=>{row.remove();items=items.filter(x=>x!==f);choose()};
      q('clips').append(row);
    }
    choose();
  }
  q('nas').onclick=()=>picker(root,add);
  q('localBtn').onclick=()=>q('local').click();
  q('local').onchange=e=>{add([...e.target.files]);e.target.value=''};
  q('drop').ondragover=e=>{e.preventDefault();q('drop').classList.add('over')};
  q('drop').ondragleave=()=>q('drop').classList.remove('over');
  q('drop').ondrop=e=>{e.preventDefault();q('drop').classList.remove('over');add([...e.dataTransfer.files])};
  function summary(targets){
    return targets.map(id=>`<div class="line acct">${logo(account(id).platform)}<div class="growp"><b>${esc(title(id))}</b><small>${mode(account(id).platform)}</small></div></div>`).join('');
  }
  q('next').onclick=()=>{
    const targets=[...selected],box=q('clips'),manual=!auto(targets).length;
    if(!items.length||!targets.length||busy)return;
    authorize(manual?'准备辅助投稿':'核对发布任务',summary(targets)+`<p>${items.length} 个视频 · ${items.length*targets.length} 项任务</p><small>${manual?'视频会先缓存到飞牛。你需要在官方创作中心完成投稿。':'自动上传账号将在后台执行。网页辅助账号只准备素材。'} 保留源文件。</small><p class="transfer" aria-live="polite"></p>`,manual?'确认备料':'确认加入队列',async d=>{
      busy=true;root.dataset.uploading='1';
      try{
        const h=auth();
        for(const [i,f] of items.entries()){
          const row=box.querySelectorAll('article')[i],note=row.querySelector('.note');
          if(row.dataset.sent)continue;
          const progress=d.querySelector('.transfer');progress.textContent=(i+1)+' / '+items.length+' · '+rowName(f);
          const title=row.querySelector('input').value,description=row.querySelector('textarea').value;
          let bili=null;
          if(targets.some(id=>account(id).platform==='bilibili')){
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
            x.upload.onprogress=p=>progress.textContent=note.textContent='传至飞牛 '+Math.round(100*p.loaded/f.size)+'%';
            x.onerror=()=>no(Error('连接中断'));
            x.onload=()=>x.status===200?ok():no(Error(x.status===403?'发布码错误':'缓存失败，请检查空间及文件'));
            x.send(f);
          });
          row.dataset.sent='1';note.textContent='已提交';
        }

        items=[];selected.clear();box.replaceChildren();filter='all';page=0;q('search').value='';
        await refresh();q('queue').scrollIntoView({behavior:'smooth'});toast(manual?'缓存完成后，点击任务右侧的「辅助投稿」':'任务已创建');
      }finally{busy=false;delete root.dataset.uploading;choose()}
    });
  };

  function jobs(){
    const all=data.jobs,match=q('search').value.trim().toLowerCase();
    const label=j=>ids(j).map(title).join('、');
    const found=all.filter(j=>(j.title+' '+label(j)).toLowerCase().includes(match));
    q('tabs').innerHTML=Object.keys(filters).map(k=>{
      const n=k==='all'?found.length:found.filter(j=>group(j)===k).length;
      return `<button class="bare" data-tab="${k}" aria-pressed="${filter===k}">${filters[k]} <small>${n}</small></button>`;
    }).join('');
    const rank=j=>j.state==='caching'?-1:['action','active','error','waiting','history'].indexOf(group(j));
    const list=found.filter(j=>filter==='all'||filter===group(j)).sort((a,b)=>rank(a)-rank(b)||(b.created||0)-(a.created||0));
    const pages=Math.max(1,Math.ceil(list.length/8));
    page=Math.max(0,Math.min(page,pages-1));
    q('jobs').innerHTML=list.slice(page*8,page*8+8).map(j=>{
      const link=j.manual_url||(j.video?'https://youtu.be/'+encodeURIComponent(j.video):'');
      const status=group(j);
      const action=j.state==='assisted'?'辅助投稿':j.state==='draft'?'核对任务':j.state==='failed'||(j.state==='cached_error'&&j.node)?'重试':'';
      const progress=['uploading','caching'].includes(j.state);
      return `<div class="job">${logo(j.platform)}
        <div class="growp"><b>${esc(j.title)}</b>
        <small>${esc(label(j))}　·　${formatBytes(j.size)} ${j.id.startsWith('cat-')?' · 猫盘 #'+esc(j.id.slice(4)):''}</small>
        ${progress?`<progress max="100" value="${Number(j.percent||0)}"></progress><small>${Number(j.percent||0)}%　${esc(j.speed)}　${j.eta?'预计剩余 '+esc(j.eta):''}</small>`:''}
        ${j.error?'<small class="error-text">'+esc(j.error)+'</small>':''}
        ${j.resource?'<small>稿件 '+esc(j.resource)+'</small>':''}</div>
        <span class="status ${status}">${esc(states[j.state]||j.state)}</span>
        <div class="actions">${action?`<button class="btn btn-sm btn-primary" data-go="${esc(j.id)}">${action}</button>`:link?`<a class="btn btn-sm" target="_blank" rel="noreferrer" href="${esc(link)}">查看作品 ↗</a>`:`<button class="bare" data-detail="${esc(j.id)}">详情</button>`}</div></div>`;
    }).join('')||'<div class="empty">没有匹配的任务</div>';
    q('pages').hidden=pages===1;
    q('pages').innerHTML=`<small>第 ${page+1} / ${pages} 页 · 共 ${list.length} 项</small><div><button class="bare" data-page="-1" ${page?'':'disabled'}>上一页</button><button class="bare" data-page="1" ${page+1<pages?'':'disabled'}>下一页</button></div>`;
  }
  q('tabs').onclick=e=>{const f=e.target.closest('[data-tab]');if(f){filter=f.dataset.tab;page=0;jobs()}};
  q('search').oninput=()=>{page=0;jobs()};
  q('pages').onclick=e=>{page+=Number(e.target.dataset.page||0);jobs()};
  q('jobs').onclick=async e=>{
    const {go,detail}=e.target.dataset;
    const j=data.jobs.find(x=>x.id===(go||detail));
    if(!j)return;
    const info=`<b>${esc(j.title)}</b><p>${esc(j.path||j.id)}</p><p>${esc(j.description)}</p>`+summary(ids(j));
    if(detail)return dialog(root,'任务详情',info+`<p>${esc(states[j.state])} · ${formatBytes(j.size)}</p><small>${esc(j.error)}</small>`,'知道了',()=>{});
    if(j.state==='assisted'){
      const open=()=>showAssistant(q('helper'),j,account(j.account),auth,refresh,fail);
      if(!key)return authorize('打开辅助投稿',info,'查看素材',open);
      try{await open()}catch(err){fail(err)}
    }else authorize('确认任务',info,'确认继续',async()=>{
      await api('/api/publish/'+j.id+'/approve',{method:'POST',headers:auth()});await refresh();
    });
  };
  q('logs').onclick=()=>dialog(root,'运行日志',`<pre>${esc([...(data.logs||[]),...(data.errors||[]).map(e=>e.time+' '+e.category+' #'+e.item),...data.jobs.filter(j=>j.error).map(j=>j.title+' '+j.error)].join('\n')||'暂无运行记录')}</pre>`,'确定',()=>{});
  async function refresh(){
    const ticket=++seq;
    try{
      const next=await api('/api/publish');
      if(ticket!==seq||!root.isConnected)return;
      data={...next,accounts:next.accounts||[]};
      const sig=JSON.stringify(data.accounts);
      if(signature!==sig){signature=sig;platforms()}
      q('health').textContent=data.online?'飞牛在线':'服务离线';
      q('health').classList.toggle('online',!!data.online);
      q('budget').textContent='YouTube 主账号今日 '+(data.used||0)+' / 10'+(data.limit?' · 已触发限额':'');
      jobs();
    }catch(err){q('health').textContent='连接失败';q('health').classList.remove('online');q('budget').textContent=err.message}
  }
  q('refresh').onclick=refresh;
  platforms();
  add(params?.files||[]);
  async function poll(){if(!root.isConnected)return;await refresh();setTimeout(poll,5000)}
  await poll();
}
