import {api} from '/static/js/api.js';
import {esc,formatBytes,toast} from '/static/js/utils.js';
import {names,logo,icon,dialog,picker} from './studio.js?v=4';

const states={draft:'待确认',queued:'等待上传',checking:'校验中',uploading:'上传中',processing:'YouTube 处理中',done:'已完成',duplicate:'重复已跳过',failed:'失败',review:'需核对'};
const group=j=>['uploading','checking','processing'].includes(j.state)?'active':j.state==='draft'?'action':['review','failed'].includes(j.state)?'error':j.state==='queued'?'waiting':'history';
const filters={all:'全部',active:'进行中',action:'待操作',waiting:'等待中',history:'历史',error:'异常'};
const mode=()=>'不公开 · 获得链接的人可看';
async function digest(file,progress){
  await import('/static/vendor/sha256/build/sha256.min.js');
  const hash=window.sha256.create(),chunk=4194304;
  for(let i=0;i<file.size;i+=chunk){
    progress.textContent='本机校验 '+Math.floor(i*100/file.size)+'%';
    hash.update(await file.slice(i,i+chunk).arrayBuffer());
  }
  progress.textContent='正在连接上传通道，请保持页面打开';
  return hash.hex();
}
const rowName=f=>f.name||f.path.split('/').pop();

export async function renderPublish(container,{params}){
  container.innerHTML=`<section id="pub">
    <header class="line"><div class="line"><h2>YouTube 发布中心</h2><span id="health">连接中</span></div>
      <button class="btn" id="manage">${icon('user')}账号管理</button></header>
    <section class="panel" id="composer">
      <div class="line"><h3><i>1</i>选择频道</h3><small>可多选</small></div>
      <div id="platforms"></div><div id="targets"></div>
      <div class="line"><h3><i>2</i>添加视频</h3><small id="count"></small></div>
      <div id="drop">
        <div class="line"><button class="btn" id="nas">${icon('folder')}从存储节点选择</button><button class="btn" id="localBtn">${icon('upload')}本地视频</button></div>
        <small>存储节点可后台上传。本地视频可拖入，直传期间请保持页面打开。</small>
        <input type="file" accept=".mp4,.mov,.mkv,.avi,.webm,.m4v" hidden multiple id="local">
      </div>
      <div id="clips"></div>
      <footer class="line"><span id="explain" aria-live="polite"></span><button class="btn btn-primary" id="next" disabled>下一步 ${icon('arrow')}</button></footer>
    </section>
    <section class="panel" id="queue">
      <div class="line"><div class="line"><h3>发布任务</h3><small id="budget"></small></div><div class="line"><button class="bare" id="logs">运行日志</button><button class="bare" id="refresh" aria-label="刷新任务">${icon('refresh')}</button></div></div>
      <div class="line filterbar"><div id="tabs"></div><input type="search" id="search" aria-label="搜索任务" placeholder="搜索视频或账号"></div>
      <div id="jobs"></div><div class="line" id="pages"></div>
    </section></section>`;
  const root=container.querySelector('#pub'),q=id=>root.querySelector('#'+id);
  let data={accounts:[],jobs:[]},items=[],filter='all',page=0,busy=false,signature='',seq=0;
  const selected=new Set();
  const account=id=>data.accounts.find(a=>a.id===id);
  const title=id=>account(id)?names[account(id).platform]+' · '+account(id).label:id;
  const ids=j=>j.targets||[j.account||'primary'];
  function confirmAction(label,summary,ok,fn){
    return dialog(root,label,'<div class="summary">'+summary+'</div>',ok,async(_,d)=>{
      const cancel=d.querySelector('footer .btn:not(.btn-primary)'),x=d.querySelector('header button');
      cancel.disabled=x.disabled=true;d.oncancel=e=>e.preventDefault();
      try{await fn(d)}
      finally{cancel.disabled=x.disabled=false;d.oncancel=null}
    });
  }
  let initial=true;
  function waitReason(id){
    const a=account(id);
    if(!data.online)return '上传服务离线';
    if(!a?.enabled||!a.configured)return '频道未启用或未授权';
    if(id==='primary'&&data.limit)return 'YouTube 已限制上传，等待后台重试';
    if(a.used>=a.cap)return '今日额度已用完，次日 00:00（北京时间）恢复';
    if(data.busy)return '上传通道正在使用或已暂停';
    return '';
  }
  function choose(){
    const total=items.length*selected.size;
    q('count').textContent=items.length?items.length+' 个视频':'';
    const reason=[...selected].map(waitReason).find(Boolean);
    const local=items.some(f=>!f.node_id);
    q('next').disabled=busy||!total||!!(local&&reason);
    q('next').innerHTML='核对发布 '+icon('arrow');
    q('explain').textContent=!selected.size?'请选择频道':!items.length?'请添加视频':total+' 项任务 · '+mode();
    if(reason)q('explain').textContent=reason+(local?'。本地直传请稍后再试，或从存储节点选择文件排队。':'。存储节点视频可先排队。');
    q('platforms').querySelectorAll('button').forEach(b=>{
      const on=selected.has(b.dataset.id);
      b.setAttribute('aria-pressed',String(on));
      b.querySelector('.mark').innerHTML=on?icon('check'):'';
    });
  }
  function platforms(){
    const list=data.accounts.filter(a=>a.enabled&&a.configured);
    for(const id of selected)if(!list.some(a=>a.id===id))selected.delete(id);
    if(initial&&list.length){selected.add(list[0].id);initial=false}
    q('platforms').innerHTML=list.map(a=>`<button class="platform" data-id="${a.id}">${logo('youtube')}<span><b>${esc(a.label)}</b><small>今日 ${a.used} / ${a.cap}</small></span><span class="mark"></span></button>`).join('')||'暂无可用频道';
    choose();
  }
  q('platforms').onclick=e=>{
    const id=e.target.closest('button')?.dataset.id;
    if(!id||busy)return;
    if(selected.has(id))selected.delete(id);else selected.add(id);
    choose();
  };
  function manage(p='youtube',edit=null){
    const d=dialog(root,edit?'编辑频道':'账号管理',`
      ${edit?'':data.accounts.map(a=>`<div class="line acct">${logo(a.platform)}<div class="growp"><b>${esc(a.label)}</b><small>${!a.enabled?'已停用':a.configured?'今日 '+a.used+' / '+a.cap:'等待绑定'} ${a.id!=='primary'?esc(a.id):''}</small></div><button class="btn" type="button" data-edit="${a.id}">编辑</button></div>`).join('')}
      <label>账号名称<input required name="label" maxlength="60" value="${esc(edit?.label)}" placeholder="例如：骑行日记"></label>
      <label>账号标识<input required name="identity" ${edit?'readonly':''} pattern="[A-Za-z0-9_.\\-]{1,128}" value="${esc(edit?.identity)}"></label>
      <label>每日上限<input name="cap" type="number" min="1" max="10" ${edit?.id==='primary'?'readonly':''} value="${edit?.cap||10}"></label>
      <label class="check"><input type="checkbox" name="enabled" ${!edit||edit.enabled?'checked':''}>启用本中心的新任务</label>
      <small id="accountInfo"></small>
`,edit?'保存修改':'添加账号',async f=>{
      await api('/api/publish/accounts',{method:'POST',body:{...f,enabled:!!f.enabled,platform:f.platform||p,id:edit?.id}});
      await refresh();toast('账号已保存');
    });
    d.querySelector('#accountInfo').textContent='请填写 YouTube 频道 ID。新增账号需在飞牛绑定授权。';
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
        <small class="note"></small>`;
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
    const targets=[...selected],box=q('clips');
    if(!items.length||!targets.length||busy)return;
    const waiting=targets.map(waitReason).find(Boolean);
    confirmAction('核对发布任务',summary(targets)+(waiting?`<p>${esc(waiting)}。提交后自动排队。</p>`:'')+`<p>${items.length} 个视频 · ${items.length*targets.length} 项任务</p><small>保留原片，飞牛不保存视频副本。${items.some(f=>!f.node_id)?'本地直传时请保持页面打开。':'后台上传完成前请勿移动原片。'}</small><p class="transfer" aria-live="polite"></p>`,waiting?'确认排队':'确认上传',async d=>{
      busy=true;root.dataset.uploading='1';
      try{
        for(const [i,f] of items.entries()){
          const row=box.querySelectorAll('article')[i],note=row.querySelector('.note');
          if(row.dataset.sent)continue;
          const progress=d.querySelector('.transfer');progress.textContent=(i+1)+' / '+items.length+' · '+rowName(f);
          const title=row.querySelector('input').value,description=row.querySelector('textarea').value;
          if(f.node_id)await api('/api/publish/nas',{method:'POST',body:{...f,title,description,targets}});
          else {
            const sha=await digest(f,progress);
            for(const id of targets)await new Promise((ok,no)=>{
            const x=new XMLHttpRequest();
            x.open('POST','/api/publish/local?'+new URLSearchParams({name:f.name}));
            x.setRequestHeader('X-Publish-Options',encodeURIComponent(JSON.stringify({title,description,targets:[id],sha})));
            x.upload.onprogress=p=>progress.textContent=note.textContent='直传中 '+Math.round(100*p.loaded/f.size)+'%';
            x.onerror=()=>no(Error('连接中断'));
            x.onload=()=>{
              let result={};
              try{result=JSON.parse(x.responseText)}catch{}
              if(x.status!==200)return no(Error(result.detail||'直传失败，请检查任务列表'));
              ok();
            };
            x.send(f);
            });
          }
          row.dataset.sent='1';note.textContent='已提交';
        }

        items=[];box.replaceChildren();filter='all';page=0;q('search').value='';
        await refresh();q('queue').scrollIntoView({behavior:'smooth'});toast(waiting?'已加入队列，'+waiting:'请在任务列表查看上传结果');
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
    const rank=j=>['action','active','error','waiting','history'].indexOf(group(j));
    const list=found.filter(j=>filter==='all'||filter===group(j)).sort((a,b)=>rank(a)-rank(b)||(b.created||0)-(a.created||0));
    const pages=Math.max(1,Math.ceil(list.length/8));
    page=Math.max(0,Math.min(page,pages-1));
    q('jobs').innerHTML=list.slice(page*8,page*8+8).map(j=>{
      const link=(j.video?'https://youtu.be/'+encodeURIComponent(j.video):'');
      const status=group(j);
      const reason=j.state==='queued'?waitReason(j.account||'primary'):'';
      const action=j.state==='draft'?'核对任务':j.state==='failed'&&j.transfer==='nas'?'重试':'';
      const progress=j.state==='uploading';
      return `<div class="job">${logo(j.platform)}
        <div class="growp"><b>${esc(j.title)}</b>
        <small>${esc(label(j))}　·　${formatBytes(j.size)} ${j.id.startsWith('cat-')?' · 猫盘 #'+esc(j.id.slice(4)):''}</small>
        ${reason?`<small>${esc(reason)} · 已排队，无需重复提交</small>`:''}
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
    confirmAction('确认任务',info,'确认继续',async()=>{
      await api('/api/publish/'+j.id+'/approve',{method:'POST'});await refresh();
    });
  };
  q('logs').onclick=()=>dialog(root,'运行日志',`<pre>${esc([...(data.logs||[]),...(data.errors||[]).map(e=>e.time+' '+e.category+' #'+e.item),...data.jobs.filter(j=>j.error).map(j=>j.title+' '+j.error)].join('\n')||'暂无运行记录')}</pre>`,'确定',()=>{});
  async function refresh(){
    const ticket=++seq;
    try{
      const next=await api('/api/publish');
      if(ticket!==seq||!root.isConnected)return;
      data={...next,accounts:next.accounts||[]};
      const sig=JSON.stringify([data.accounts,data.busy,data.limit,data.online]);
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
