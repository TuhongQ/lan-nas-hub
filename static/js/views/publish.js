import {api} from '/static/js/api.js';
import {esc,formatBytes,toast} from '/static/js/utils.js';

const labels={draft:'待确认',caching:'缓存中',queued:'等待上传',checking:'校验中',uploading:'上传中',processing:'平台处理中',done:'已完成',duplicate:'已跳过重复',failed:'失败',cached_error:'缓存失败',review:'需人工核对'};
export async function renderPublish(container,{navigate,params}){
  const files=params?.files||[];
  container.innerHTML=`
  <style>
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
    <div class="card"><div class="rowp"><strong class="growp">YouTube　·　阿Q日記_JournalTV</strong><span id="health">正在连接…</span></div>
    <p class="muted">不公开，有链接即可观看。新任务保留源文件，与猫盘共用每日 10 部额度。</p>
    <div id="summary"></div></div>
    <div class="card" id="compose" hidden></div>
    <div class="card"><div class="rowp"><strong class="growp">发布队列</strong>
    <select id="filter"><option value="">全部任务</option><option value="active">进行中</option><option value="draft">待确认</option><option value="queued">等待上传</option><option value="done">已完成</option><option value="error">异常</option></select></div>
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
  function compose(items){
    if(!items.length)return;
    const box=q('compose');
    box.hidden=false;
    box.innerHTML='<strong>新建不公开视频</strong>'+items.map((f,i)=>`
    <article><small>${esc(f.path||f.name)}</small><input style="width:100%" aria-label="视频标题" maxlength="100" value="${esc((f.name||f.path.split('/').pop()).replace(/\.[^.]+$/,'').slice(0,100))}">
    <textarea style="width:100%;margin-top:8px" aria-label="视频简介" placeholder="视频简介（可选）"></textarea><small class="note"></small></article>`).join('')+
    '<p class="muted">本地文件缓存完成前请保持页面打开。请只选择成片。</p><button class="btn btn-primary">确认加入队列</button>';
    box.querySelector('button').onclick=async e=>{
      if(busy)return;
      busy=true;e.target.disabled=true;
      try{
        const h=headers();
        for(const [i,f] of items.entries()){
          const row=box.querySelectorAll('article')[i],note=row.querySelector('.note');
          if(row.dataset.sent)continue;
          const title=row.querySelector('input').value,description=row.querySelector('textarea').value;
          if(f.node_id)await api('/api/publish/nas',{method:'POST',headers:h,body:{...f,title,description}});
          else await new Promise((ok,no)=>{
            const x=new XMLHttpRequest();
            x.open('POST','/api/publish/local?'+new URLSearchParams({name:f.name,title,description}));
            x.setRequestHeader('X-Publish-Key',key);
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
  compose(files);
  q('picknas').onclick=()=>{if(!busy)navigate('files')};
  q('pickpc').onclick=()=>{if(!busy)q('local').click()};
  q('local').onchange=e=>compose([...e.target.files]);
  function draw(){
    if(!data)return;
    const {jobs,online,used,limit,logs,errors,connected}=data;
    q('health').textContent=online?(connected?'飞牛在线 · 已配置授权':'缺少授权'):'飞牛服务离线';
    q('summary').textContent='今日计数 '+used+' / 10　·　完成 '+jobs.filter(j=>j.state==='done').length+'　·　等待 '+jobs.filter(j=>j.state==='queued').length+(limit?'　·　'+limit+' 触发平台限额，次日 12:30 后重试':'');
    q('events').textContent=[...(logs||[]),...errors.map(e=>e.time+' '+e.category+' #'+e.item),...jobs.filter(j=>j.error).map(j=>j.title+' '+j.error)].join('\n');
    const filter=q('filter').value,active=['uploading','caching','processing','checking'];
    const rank=j=>active.includes(j.state)?0:j.state==='draft'?1:j.state==='done'?3:2;
    q('jobs').innerHTML=jobs.filter(j=>!filter||filter===j.state||(filter==='active'&&active.includes(j.state))||(filter==='error'&&(j.error||j.state==='review'))).sort((a,b)=>rank(a)-rank(b)).map(j=>`
      <article class="rowp"><div class="growp"><b>${esc(j.title)}</b>
      <small class="muted">${j.id.startsWith('cat-')?'猫盘 #'+esc(j.id.slice(4)):esc(j.path)}　·　${formatBytes(j.size)}</small>
      ${j.state==='draft'?'<small>来源 '+esc(j.node)+' · 简介 '+esc(j.description)+'</small>':''}
      ${['uploading','caching'].includes(j.state)?`<progress max="100" value="${Number(j.percent||0)}"></progress><small>${Number(j.percent||0)}%　${esc(j.speed)}　${j.eta?'剩余 '+esc(j.eta):''}</small>`:''}
      ${j.error?'<small class="error-text">'+esc(j.error)+'</small>':''}</div>
      <span>${esc(labels[j.state])}</span>
      ${j.video?`<a class="btn btn-sm" target="_blank" rel="noreferrer" href="https://youtu.be/${encodeURIComponent(j.video)}">查看视频 ↗</a>`:''}
      ${j.state==='draft'||j.state==='failed'||(j.state==='cached_error'&&j.node)?`<button class="btn btn-sm" data-id="${esc(j.id)}">${j.state==='draft'?'确认发布':'重试'}</button>`:''}</article>`).join('')||'<p class="muted">没有匹配的任务</p>';
  }
  q('filter').onchange=draw;
  q('jobs').onclick=async e=>{
    const id=e.target.dataset.id;
    if(!id||!confirm('确认将这部视频以不公开方式上传至 YouTube？'))return;
    try{await api('/api/publish/'+id+'/approve',{method:'POST',headers:headers()});await refresh()}catch(err){fail(err)}
  };
  async function refresh(){
    try{data=await api('/api/publish');draw()}catch(e){q('health').textContent=e.message}
  }
  async function poll(){if(!root.isConnected)return;await refresh();setTimeout(poll,5000)}
  await poll();
}
