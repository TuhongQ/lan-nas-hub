import {esc,formatBytes} from '/static/js/utils.js';
import {api} from '/static/js/api.js';

export const names={youtube:'YouTube','bilibili-web':'哔哩哔哩','douyin-web':'抖音','xiaohongshu-web':'小红书',bilibili:'哔哩哔哩 API'};
const logos={
 youtube:'<rect width="36" height="25" y="5.5" rx="7" fill="#f02"/><path fill="white" d="M14 12v12l11-6z"/>',
 'bilibili-web':'<rect width="36" height="36" rx="10" fill="#fc6699"/><g fill="none" stroke="white" stroke-linecap="round" stroke-width="2.2"><rect x="6" y="11" width="24" height="17" rx="4"/><path d="M11 6l5 5m9-5-5 5m-7 7v4m10-4v4"/></g>',
 'douyin-web':'<rect width="36" height="36" rx="10" fill="#101119"/>'+['#27f6ed','#fe315b','white'].map((c,i)=>`<path transform="translate(${[-1,1,0][i]} ${[-1,1,0][i]})" fill="${c}" d="M19 6h4q.8 6 6 6v4q-4 0-6-2v8a7.5 7.5 0 1 1-9-7.4v4.5a3.2 3.2 0 1 0 5 3z"/>`).join(''),
 'xiaohongshu-web':'<rect width="36" height="36" rx="10" fill="#ff2442"/><text x="18" y="22" fill="white" font-size="10.6" font-weight="bold" text-anchor="middle">小红书</text>'
};
export const logo=p=>`<svg class="logo" width="36" height="36" viewBox="0 0 36 36" aria-hidden="true">${logos[p==='bilibili'?'bilibili-web':p]||''}</svg>`;
const paths={folder:'M3 6a2 2 0 0 1 2-2h5l3 3h6a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2Z',upload:'M12 16V3m-5 5 5-5 5 5M4 15v4a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-4',user:'M16 8a4 4 0 1 1-8 0 4 4 0 1 1 8 0M4 21v-2a5 5 0 0 1 5-5h6a5 5 0 0 1 5 5v2',film:'M3 6q0-2 2-2h14q2 0 2 2v12q0 2-2 2H5q-2 0-2-2ZM10 9l5 3-5 3z',close:'M6 6l12 12M6 18 18 6',arrow:'M4 12h16m-6-6 6 6-6 6',check:'M5 12l5 5 9-10',back:'M20 12H4m6-6-6 6 6 6',refresh:'M20 11a8 8 0 1 0-1 5m1-12v7h-7'};
export const icon=k=>`<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round" stroke-linecap="round" aria-hidden="true"><path d="${paths[k]}"/></svg>`;
export function dialog(root,title,body,ok,onSubmit){
  const d=document.createElement('dialog');
  d.innerHTML=`<form><header><h3>${esc(title)}</h3><button class="bare" type="button" aria-label="关闭">${icon('close')}</button></header>
  <section>${body}</section><div class="error-text" role="alert"></div>
  <footer><button type="button" class="btn">取消</button><button class="btn btn-primary">${esc(ok)}</button></footer></form>`;
  root.append(d);
  const form=d.querySelector('form'),submit=d.querySelector('footer .btn-primary');
  const error=d.querySelector('[role=alert]');
  d.querySelector('header button').onclick=d.querySelector('footer .btn').onclick=()=>d.close();
  d.onclose=()=>d.remove();
  form.onsubmit=async e=>{
    e.preventDefault();submit.disabled=true;error.textContent='';
    try{if(await onSubmit(Object.fromEntries(new FormData(form)),d)!==false)d.close()}
    catch(err){error.textContent=err.message}
    finally{submit.disabled=false}
  };
  d.showModal();
  return d;
}

export async function picker(root,add){
  const selected=new Map();
  const d=dialog(root,'从 NAS 选择视频',`<select aria-label="存储设备"></select>
    <div class="folderbar"><button type="button" class="bare" aria-label="上一级">${icon('back')}</button><span>根目录</span></div>
    <input type="search" placeholder="筛选文件夹或视频"><div class="listing"></div>`,'添加视频',()=>{
      if(!selected.size)throw Error('请勾选视频');
      add([...selected.values()]);
    });
  const q=s=>d.querySelector(s),select=q('select'),list=q('.listing'),filter=q('input');
  let items=[],path='',seq=0;
  const token=item=>select.value+'|'+item.path;
  function draw(){
    const results=items.filter(it=>it.name.toLowerCase().includes(filter.value.toLowerCase()));
    list.innerHTML=results.map(it=>it.is_dir?
      `<button type="button" data-folder="${esc(it.path)}">${icon('folder')}<span>${esc(it.name)}</span>${icon('arrow')}</button>`:
      `<label><input type="checkbox" data-file="${esc(it.path)}" ${selected.has(token(it))?'checked':''}> <span>${esc(it.name)}</span><small>${formatBytes(it.size)}</small></label>`).join('')||'<p>没有找到视频或文件夹</p>';
  }
  async function load(next){
    const ticket=++seq;
    path=next;filter.value='';items=[];q('.folderbar span').textContent='/'+path;
    q('.folderbar button').disabled=!path;
    list.innerHTML='<p>读取目录中…</p>';
    try{
      const r=await api('/api/files/'+encodeURIComponent(select.value)+'/list?path='+encodeURIComponent(path));
      if(ticket!==seq)return;
      items=r.items.filter(x=>x.is_dir||/\.(mp4|m4v|mkv|webm|mov|avi)$/i.test(x.name));
      draw();
    }catch(e){if(ticket===seq)list.textContent=e.message}
  }
  filter.oninput=draw;select.onchange=()=>load('');
  q('.folderbar button').onclick=()=>load(path.split('/').slice(0,-1).join('/'));
  list.onclick=e=>{const b=e.target.closest('[data-folder]');if(b)load(b.dataset.folder)};
  list.onchange=e=>{
    const it=items.find(x=>x.path===e.target.dataset.file);
    if(!it)return;
    if(e.target.checked)selected.set(token(it),{node_id:select.value,path:it.path,size:it.size});
    else selected.delete(token(it));
    q('footer .btn-primary').textContent='添加视频 ('+selected.size+')';
  };
  try{
    const {nodes}=await api('/api/nodes');
    select.innerHTML=nodes.map(n=>`<option value="${esc(n.id)}">${esc(n.name)}</option>`).join('');
    if(nodes.length)await load('');else list.textContent='尚未连接存储';
  }catch(e){list.textContent=e.message}
}
