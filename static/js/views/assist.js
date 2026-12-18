import {dialog} from './studio.js?v=3';
import {api} from '/static/js/api.js';
import {esc,toast,formatBytes} from '/static/js/utils.js';

export const sites={
  'bilibili-web':['B 站','https://member.bilibili.com/platform/upload/video/frame'],
  'douyin-web':['抖音','https://creator.douyin.com/creator-micro/content/upload'],
  'xiaohongshu-web':['小红书','https://creator.xiaohongshu.com/publish/publish']
};

export function suggestions(title){
  const clean=title.replace(/\.[a-z0-9]{2,5}$/i,'').replace(/[_|｜]+/g,' ').trim();
  const tags=['骑行','旅行','登山','徒步','黄山','露营','摄影','航拍','美食','自驾','风景'].filter(x=>clean.includes(x));
  return {title:clean,description:clean+' · 影像记录',tags:tags.length?tags:['生活记录']};
}

export async function showAssistant(box,job,account,headers,refresh,fail){
  const [site,url]=sites[job.platform];
  const base='/api/publish/assist/'+job.id;
  const info=await api(base,{method:'POST',headers:headers()});
  const text=suggestions(job.title);
  const tags=text.tags.map(x=>site==='B 站'?x:'#'+x).join(site==='B 站'?',':' ');
  const fields=[['标题',text.title],['简介',job.description||text.description],['标签',tags]];
  box.hidden=false;
  box.innerHTML=`<div class="rowp"><h3 class="growp">${site} · 辅助投稿</h3><button class="btn" data-close>收起</button></div>
    <p>请先在官方页面核对账号 <strong>${esc(account.label)}</strong>（${esc(account.identity)}）。本页不会读取登录信息或自动发布。</p>
    <div class="assist-grid"><div>
      <video controls playsinline preload="metadata" style="width:100%;max-height:310px;background:#111;border-radius:10px"></video>
      <small>${esc(info.name)} · ${formatBytes(job.size)}</small>
      <div class="rowp"><a class="btn btn-sm" href="${base}/media?download=true" download>下载视频</a>
      <button class="btn btn-sm" data-grab>选当前帧做封面</button></div>
      <canvas hidden style="width:100%;max-height:200px;object-fit:contain"></canvas>
      <button hidden class="btn btn-sm" data-save>下载 JPG 封面</button>
      <small data-hint>预览后自动截取封面，也可以拖动进度条换一帧。</small>
    </div><div>
      ${fields.map(([name,value],i)=>`<div class="rowp"><b class="growp">${name}</b><button class="btn btn-xs" data-copy="${i}">复制${name}</button></div>
      <textarea rows="${i===1?4:2}" aria-label="${name}" style="width:100%;margin:6px 0 12px">${esc(value)}</textarea>`).join('')}
      <a class="btn btn-primary" href="${url}" target="_blank" rel="noopener noreferrer">打开${site}创作中心 ↗</a>
      <small>在官方页面扫码登录，选择原视频或下载的文件，粘贴文案并核对可见性。不同账号请使用各自的浏览器配置文件。文案编辑仅用于本次复制。</small>
    </div></div>
    <div class="rowp" style="margin-top:16px"><input class="growp" type="url" placeholder="作品链接（选填）">
    <button class="btn" data-record>我已在${site}投稿</button><button class="btn btn-danger" data-cancel>取消任务</button></div>`;
  const q=sel=>box.querySelector(sel);
  const video=q('video'),canvas=q('canvas'),hint=q('[data-hint]');
  function close(){
    video.pause();video.onerror=null;video.removeAttribute('src');video.load();
    box.hidden=true;box.replaceChildren();
  }
  q('[data-close]').onclick=close;
  function capture(){
    if(video.readyState<2||!video.videoWidth)return;
    const scale=Math.min(1,1920/Math.max(video.videoWidth,video.videoHeight));
    canvas.width=Math.round(video.videoWidth*scale);canvas.height=Math.round(video.videoHeight*scale);
    canvas.getContext('2d').drawImage(video,0,0,canvas.width,canvas.height);
    canvas.hidden=false;q('[data-save]').hidden=false;
    hint.textContent='封面取自 '+video.currentTime.toFixed(1)+' 秒，可重新选帧。';
  }
  video.onloadedmetadata=()=>{if(Number.isFinite(video.duration))video.currentTime=Math.min(video.duration*.12,15)};
  video.addEventListener('seeked',capture,{once:true});
  video.onerror=()=>hint.textContent='浏览器无法预览或链接已过期。可重新打开任务，或下载视频后在平台选封面。';
  video.src=base+'/media';
  q('[data-grab]').onclick=capture;
  q('[data-save]').onclick=()=>canvas.toBlob(blob=>{
    if(!blob)return;
    const a=document.createElement('a');a.href=URL.createObjectURL(blob);
    a.download='cover-'+job.id.slice(0,8)+'.jpg';a.click();setTimeout(()=>URL.revokeObjectURL(a.href),5000);
  },'image/jpeg',.9);
  box.querySelectorAll('[data-copy]').forEach(btn=>btn.onclick=async()=>{
    const field=box.querySelectorAll('textarea')[Number(btn.dataset.copy)];
    try{await navigator.clipboard.writeText(field.value);toast('已复制')}
    catch{field.focus();field.select();toast(document.execCommand('copy')?'已复制':'请手动复制选中的文案')}
  });
  async function finish(action){
    const record=action==='record';
    dialog(box.closest('#pub'),record?'记录手动投稿':'取消辅助任务',
      `<b>${esc(job.title)}</b><p>${record?'请确认你已在'+site+'提交视频，此操作只更新本地记录。':'这会取消本条辅助任务。'}将清理此任务的缓存并保留源文件。</p>`,
      record?'确认已投稿':'确认取消',async()=>{
        await api(base+'/result',{method:'POST',headers:headers(),body:{action,url:q('[type=url]').value}});
        close();await refresh();
      });
  }
  q('[data-record]').onclick=()=>finish('record');
  q('[data-cancel]').onclick=()=>finish('cancel');
  box.scrollIntoView({block:'start',behavior:'smooth'});
}
