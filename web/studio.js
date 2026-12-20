'use strict';
const $ = q => document.querySelector(q);
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const money = n => '¥' + (n / 100).toFixed(2).replace(/\.00$/, '');
const icon = name => '<svg aria-hidden="true"><use href="#'+name+'"/></svg>';
const img = name => 'assets/'+name+'.webp';
const serviceImg = id => img(['','svc-solid-1','svc-cateye-2','svc-french-1','svc-art-2','svc-extension-1','svc-care-1'][id] || 'look-3');
const face = id => img('st-'+(['','azhi','linguo','xiaoman','suye','jiangyue','chenshi','gunan','wenyan','bailu'][id] || 'suye'));
const looks = [['hero-nails','裸粉丝缎','#ce9385',1],['look-1','极细法式','#f8ede3',3],['look-2','酒红猫眼','#772437',2],['look-3','奶白微透','#e7d5c6',1]];
const statuses = {pending:'待确认',confirmed:'已确认',completed:'已完成',cancelled:'已取消'};
const modal = $('dialog');
let services=[], artists=[], session={}, slide=0, draft={}, version=0, sending=false, messageTimer, ready=false;
let returnTo, afterLogin, orders=[], orderFilter='all';
const day = (date,n=0) => new Date(Date.parse(date+'T00:00:00Z')+n*86400000).toISOString().slice(0,10);
const shortDate = s => Number(s.slice(5,7))+'月'+Number(s.slice(8,10))+'日';
const today = () => session.time.slice(0,10);
const uuid = () => Array.from(crypto.getRandomValues(new Uint8Array(16)), n=>n.toString(16).padStart(2,'0')).join('');
const action = (id,label,cls='primary',value='') => '<button class="'+cls+'" data-action="'+id+'" data-id="'+value+'">'+label+'</button>';
const line = (a,b) => '<div class="line"><span>'+a+'</span><b>'+b+'</b></div>';
const section = (name,content) => '<h3>'+name+'</h3>'+content;

async function api(path, body, key) {
  const url='/api/'+path;
  if(window.experienceRequest) return window.experienceRequest(url,body,key);
  const headers={'Accept':'application/json'};
  if(body) headers['Content-Type']='application/json';
  if(key) headers['Idempotency-Key']=key;
  const res=await fetch(url,{method:body?'POST':'GET',body:body && JSON.stringify(body),headers});
  if(res.status===204) return null;
  const json=await res.json();
  if(!res.ok) throw Object.assign(new Error(json.error?.message||'操作失败，请重试'),json.error);
  return json.data;
}
function feedback(msg) {
  const el=modal.open?$('.alert'):$('#notice');
  el.textContent=msg; el.hidden=false;
  if(el.id){ clearTimeout(messageTimer);messageTimer=setTimeout(()=>el.hidden=true,4100); }
}
function report(err) {
  if(err.code==='NOT_LOGGED_IN'){session.user=null;profile();modal.close();}
  feedback(err.code ? err.message : '连接中断，请检查网络后重试。');
}
function renderPanel(title,body,foot='',back=null) {
  version++; returnTo=back;
  $('#panel-title').textContent=title;
  $('[data-action=back]').hidden=!back;
  $('.alert').hidden=true;
  $('.panel').innerHTML=body; $('.panel-foot').innerHTML=foot;
  $('.panel').scrollTop=0;
  if(!modal.open)modal.showModal();
  $('#panel-title').setAttribute('tabindex','-1');
  $('#panel-title').focus({preventScroll:true});
}
function profile() {
  $('#account').textContent=session.user?.display_name || (session.demo?'体验账户':'登录 / 注册');
  if(session.demo) {
    $('#mode').textContent='作品体验 · 模拟余额 ¥1,000，无需手机号';
    $('#signature').textContent='周佳鑫的个人作品 · 款式和门店均为示例';
    $('#payment').textContent='体验账户提供 1,000 元模拟赠金，仅用于试约。退出后可重新体验，不涉及真实扣款或门店订单。';
  }
}
async function init() {
  [session,services,artists]=await Promise.all(['session','services','stylists'].map(s=>api(s)));
  profile(); catalog();
  $('#team').innerHTML=artists.map(a=>'<button class="artist" data-action="artist" data-id="'+a.id+'"><img loading="lazy" alt="" src="'+face(a.id)+'"><span><strong>'+esc(a.name)+'</strong><small>'+esc(a.title)+'</small><span class="sub">'+esc(a.intro)+'</span></span></button>').join('');
  ready=true;
}
function catalog(filter=0) {
  const groups=['全部',...new Set(services.map(s=>s.category))];
  $('#categories').innerHTML=groups.map((g,i)=>action('filter',esc(g).replace('基础美甲','基础').replace('进阶美甲','进阶').replace('艺术美甲','艺术'),i===filter?'current':'',i)).join('');
  $('#catalog').innerHTML=services.filter(s=>!filter||s.category===groups[filter]).map(s=>action('service',
    '<span class="photo"><img loading="lazy" alt="" src="'+serviceImg(s.id)+'"></span><span class="item-meta">'+esc(s.name)+'<b>'+money(s.price_cents)+'</b></span><span class="sub">'+s.duration_minutes+' 分钟<span>预约此款</span></span>','tile',s.id)).join('')||'暂无可预约项目';
}
function changeLook(delta) {
  slide=(slide+delta+looks.length)%looks.length;
  const [photo,name,tone]=looks[slide];
  $('.feature').src=img(photo); $('.feature').alt=name+'美甲';
  $('#look').textContent=name; $('#look').style.setProperty('--chip',tone);
}
const summary = s => '<img src="'+serviceImg(s.id)+'" alt=""><span>'+esc(s.name)+'<small>'+s.duration_minutes+' 分钟</small></span><b>'+money(s.price_cents)+'</b>';
function chooseService(artist) {
  draft={artist:artist||artists[0]};
  const list=services.map(s=>action('select',summary(s)+icon('next'),'row',s.id)).join('');
  renderPanel('选择服务',list || '暂时没有上架的项目。');
}
async function selectService(id,keep=false) {
  const s=services.find(x=>x.id===id);
  if(!s) { chooseService();return; }
  if(!keep)draft={artist:artists[0]};
  if(!draft.artist){feedback('暂无美甲师可预约');return;}
  session=await api('session');profile();
  Object.assign(draft,{service:s,date:day(today(),2),start:null,note:'',key:uuid()});
  await timetable();
}
async function timetable() {
  const d=draft, s=d.service;
  renderPanel('预约时间','<button class="row" data-action="change">'+summary(s)+icon('next')+'</button>'+
    section('美甲师','<div class="choices">'+artists.map(a=>'<button data-action="pickArtist" data-id="'+a.id+'" aria-pressed="'+(a.id===d.artist.id)+'"><img alt="" src="'+face(a.id)+'">'+esc(a.name)+'<small>'+esc(a.title)+'</small></button>').join('')+'</div>')+
    '<div class="pair"><h3>到店日期</h3><input id="date" type="date" aria-label="自选日期" min="'+today()+'" value="'+d.date+'"></div><div class="dates"></div>'+
    section('选择时段','<div id="slots" aria-live="polite"></div>')+'<p class="sub">北京时间 · 划线时段不可选</p>',
    '<div id="quote"></div><button disabled class="primary" data-action="continue">下一步</button>',()=>chooseService(d.artist));
  await availability();
}
async function availability() {
  const v=++version, d=draft;
  const offset=Math.round((Date.parse(d.date)-Date.parse(today()))/86400000);
  $('#date').value=d.date;
  $('.dates').innerHTML=Array.from({length:7},(_,i)=>{
    const n=i+Math.max(0,offset-5), date=day(today(),n);
    const weekday='周'+'日一二三四五六'[new Date(date).getUTCDay()];
    return '<button aria-pressed="'+(date===d.date)+'" data-action="day" data-date="'+date+'"><small>'+(['今天','明天','后天'][n]||weekday)+'</small>'+date.slice(5).replace('-','/')+'</button>';
  }).join('');
  $('.alert').hidden=true;
  $('#slots').textContent='正在查询空档…';
  $('#quote').textContent=money(d.service.price_cents);
  $('[data-action=continue]').disabled=true;
  const query=new URLSearchParams({date:d.date,stylist_id:d.artist.id,service_id:d.service.id});
  try{
    const result=await api('availability?'+query);
    if(v!==version)return;
    d.quote=result;
    const free=result.slots.some(x=>x.status==='available');
    if(!result.slots.some(x=>x.start_at===d.start && x.status==='available'))d.start=null;
    $('#slots').innerHTML=(free?'':'<p class="sub">当天已无空档，请换一天或换位美甲师。</p>')+
      '<div class="times">'+result.slots.map(t=>'<button data-action="time" data-at="'+esc(t.start_at)+'" aria-pressed="'+(t.start_at===d.start)+'" '+(t.status==='available'?'':'disabled title="'+({past:'已过',outside_hours:'服务超出营业时间',booked:'已约'}[t.reason]||'不可约')+'"')+'>'+esc(t.label)+'</button>').join('')+'</div>';
    updateQuote();
  } catch(e){if(v===version){$('#slots').innerHTML=action('retry','重新查询','text-action');report(e);}}
}
function updateQuote(){
  const d=draft;
  $('[data-action=continue]').disabled=!d.start;
  $('#quote').innerHTML='<b>'+money(d.quote.payable_cents)+'</b><small class="sub">'+(d.start?shortDate(d.date)+' '+d.start.slice(11,16):'请选择开始时间')+'</small>';
}
async function signedIn(callback) {
  session=await api('session');
  if(!session.user && session.demo)session.user=await api('experience',{});
  profile();
  if(!session.user){afterLogin=callback;login(false);return;}
  if(session.user.role!=='customer'){renderPanel('当前为门店账号','请退出后再使用顾客账号预约。',action('logout','退出账号'));return;}
  return callback();
}
function login(register) {
  const fields=(register?'<label>昵称<input name="display_name" maxlength="30" autocomplete="nickname" required></label>':'')+
    '<label>手机号<input name="phone" type="tel" autocomplete="tel" pattern="1[3-9][0-9]{9}" maxlength="11" placeholder="11 位手机号" required></label>'+
    '<label>密码<input name="password" type="password" autocomplete="'+(register?'new-password':'current-password')+'" minlength="8" maxlength="72" placeholder="至少 8 位" required></label>';
  renderPanel('会员账户','<div class="tabs">'+action('login','登录',register?'':'current')+action('register','注册',register?'current':'')+'</div><form id="auth" data-mode="'+(register?'register':'login')+'">'+fields+'<button class="primary" type="submit">'+(register?'注册并登录':'登录')+'</button></form>','',afterLogin===review?timetable:null);
}
document.addEventListener('submit',async e=>{
  if(e.target.id!=='auth')return;
  e.preventDefault();
  const button=e.target.querySelector('button');
  button.disabled=true;
  try{
    session.user=await api('auth/'+e.target.dataset.mode,Object.fromEntries(new FormData(e.target)));
    profile();
    if(session.user.role==='customer')await afterLogin();else await account();
  }catch(error){report(error);}finally{button.disabled=false;}
});
async function review() {
  const d=draft;
  const [wallet,q]=await Promise.all([api('wallet'),api('availability?'+new URLSearchParams({date:d.date,stylist_id:d.artist.id,service_id:d.service.id}))]);
  if(!q.slots.some(s=>s.start_at===d.start && s.status==='available')){await timetable();feedback('这个时段已不可约，请换个时间。');return;}
  d.quote=q;
  const insufficient=wallet.balance_cents<q.payable_cents;
  const cancellable=Date.parse(d.start+'+08:00')-Date.parse(session.time+'+08:00')>=86400000;
  renderPanel('确认预约','<div class="row">'+summary(d.service)+'</div>'+
    line('美甲师',esc(d.artist.name))+line('到店时间',shortDate(d.date)+' '+d.start.slice(11,16))+
    (q.discount_cents?line(esc(wallet.vip.name)+'优惠','−'+money(q.discount_cents)):'')+
    line(session.demo?'模拟余额':'会员余额',money(wallet.balance_cents))+
    '<label>款式备注（选填）<textarea id="note" rows="2" maxlength="300" placeholder="'+(session.demo?'仅填写款式偏好，请勿填写个人信息':'例如，喜欢奶茶色和短圆甲')+'">'+esc(d.note)+'</textarea></label>'+
    '<p class="sub">'+(session.demo?'作品体验，使用模拟余额，不产生真实订单。':'确认后将从会员余额扣款。')+(cancellable?'开始前至少 24 小时可自助取消并全额退回。':'已不足 24 小时，提交后无法自助取消。')+'</p>',
    '<div>合计 <b>'+money(q.payable_cents)+'</b></div>'+(insufficient?action('wallet','查看钱包'):action('confirm','确认预约')),timetable);
  if(insufficient)feedback('余额不足，尚差 '+money(q.payable_cents-wallet.balance_cents)+(session.demo?'。可取消其他预约或退出后重试。':'。请到店充值。'));
}
const when = order => esc(order.start_at.slice(0,16).replace('T',' '))+' – '+esc(order.end_at.slice(11,16));
async function confirmBooking() {
  const d=draft;
  const result=await api('bookings',{stylist_id:d.artist.id,service_id:d.service.id,start_at:d.start,note:d.note},d.key);
  renderPanel('预约结果','<div class="success">'+icon('done')+'<h3>'+(session.demo?'模拟预约成功':'预约已提交')+'</h3><p>'+esc(result.service.name)+' · '+esc(result.stylist.name)+'</p><p>'+when(result)+'</p><p class="sub">预约 #'+result.id+'　已扣除'+(session.demo?'模拟余额 ':' ')+money(result.payable_cents)+'</p></div>',action('orders','查看我的预约'));
}
async function listOrders(filter='all') {
  orderFilter=filter;
  orders=await api('bookings/mine?status=all');
  const selected=orders.filter(o=>filter==='all'||(filter==='upcoming'?['pending','confirmed'].includes(o.status):o.status===filter));
  const tabs=Object.entries({all:'全部',upcoming:'待到店',completed:'已完成',cancelled:'已取消'}).map(([id,title])=>action('orderFilter',title,id===filter?'current':'',id)).join('');
  const list=selected.map(o=>'<article class="order"><div class="pair"><b>'+esc(o.service.name)+'</b><strong>'+statuses[o.status]+'</strong></div><p>'+when(o)+'</p><p class="sub">#'+o.id+' · '+esc(o.stylist.name)+' · '+(o.refunded?'已退回 ':'已支付 ')+money(o.payable_cents)+'</p>'+
    (o.note?'<p class="sub">'+esc(o.note)+'</p>':'')+
    (o.can_cancel?action('cancel','取消预约','text-action',o.id):['pending','confirmed'].includes(o.status)?'<p class="sub">已过自助取消时间</p>':'')+'</article>').join('');
  renderPanel('我的预约','<div class="tabs">'+tabs+'</div>'+(list||'<p class="empty">还没有'+(filter==='all'?'':'这类')+'预约</p>'),action('wallet','查看钱包','text-action')+action('book','预约新款式'));
}
function cancelPrompt(id){
  const o=orders.find(x=>x.id===id);
  renderPanel('取消这次预约？','<p>'+esc(o.service.name)+' · '+esc(o.stylist.name)+'</p><p>'+when(o)+'</p><p class="sub">确认后将释放时段，'+money(o.payable_cents)+' 会全额退回'+(session.demo?'模拟':'会员')+'余额。</p>',action('back','保留预约','secondary')+action('refund','确认取消','primary',id),()=>listOrders(orderFilter));
}
async function wallet(){
  const [w,tx]=await Promise.all([api('wallet'),api('wallet/transactions?limit=100')]);
  const list=tx.map(t=>{
    const n=t.cash_delta_cents+t.bonus_delta_cents;
    return '<div class="order"><div class="pair"><b>'+esc(t.kind_text)+'</b><strong>'+(n<0?'−':'+')+money(Math.abs(n))+'</strong></div><p class="sub">'+esc(t.note)+'</p><p class="sub">'+esc(t.created_at.replace('T',' '))+'　余额 '+money(t.balance_after_cents)+'</p></div>';
  }).join('');
  renderPanel('会员钱包','<div class="balance"><div class="pair"><span>'+(session.demo?'模拟余额':esc(w.vip.name))+'</span>'+action('vip','会员权益','')+'</div><h3>'+money(w.balance_cents)+'</h3><small>本金 '+money(w.cash_cents)+'　赠金 '+money(w.bonus_cents)+'</small></div>'+
    (session.demo?'<p class="sub">仅供体验，记录将在 24 小时后失效。退出可重新领取模拟余额。</p>':'<p class="sub">'+(w.vip.next_gap_cents?'再充值 '+money(w.vip.next_gap_cents)+' 升至'+esc(w.vip.next_name):'已达最高等级')+'</p>')+
    section('近期明细',list||'<p class="empty">暂无收支记录</p>'),action('orders','我的预约','text-action')+action('book','立即预约'));
}
async function benefits(){
  const [vip,plans]=await Promise.all([api('vip'),api('recharge-plans')]);
  renderPanel('会员权益',section('累计充值等级',vip.tiers.map(t=>'<div class="row"><img alt="" style="width:36px;height:36px" src="'+img('tier-'+(t.tier+1))+'"><span>'+esc(t.name)+'<small>'+(t.threshold_cents?'累计充值 '+money(t.threshold_cents):'注册即享')+'</small></span><b>'+(t.discount_bps===10000?'原价':t.discount_bps/1000+' 折')+'</b></div>').join(''))+
    section('门店储值方案',plans.map(p=>line('充 '+money(p.recharge_cents),'赠 '+money(p.bonus_cents))).join(''))+
    '<p class="sub">'+(session.demo?'示例方案，体验账户不支持真实充值。':'到店办理充值，赠金不计入等级。')+'</p>',action('wallet','查看会员钱包'));
}
async function account(){
  if(!session.user)return signedIn(account);
  renderPanel('我的账户','<h3>'+esc(session.user.display_name)+'</h3><p class="sub">'+(session.demo?'体验记录保留 24 小时。退出后将无法再查看本次记录。':esc(session.user.phone))+'</p>'+
     (session.user.role==='customer'?action('orders','我的预约'+icon('next'),'row')+action('wallet','会员钱包'+icon('next'),'row'):''),action('logout',session.demo?'退出本次体验':'退出登录','secondary'));
}
function nav(open){
  $('nav').classList.toggle('open',open);
  $('[data-action=menu]').setAttribute('aria-expanded',open);
}
function chooseTime(start){
  draft.start=start; draft.key=uuid();
  document.querySelectorAll('[data-at]').forEach(t=>t.setAttribute('aria-pressed',t.dataset.at===start));
  updateQuote();
}
async function perform(el){
  const {action:a,id,at,date}=el.dataset;
  if(a==='menu')return nav(!$('nav').classList.contains('open'));
  nav(false);
  if(a==='close'){modal.close();return;}
  if(a==='back')return returnTo?.();
  if(!ready){feedback('正在读取服务信息，请稍后再试。');return;}
  switch(a){
    case 'filter':return catalog(+id);
    case 'prev':return changeLook(-1);
    case 'next':return changeLook(1);
    case 'look':return selectService(looks[slide][3]);
    case 'book':return chooseService();
    case 'service':return selectService(+id);
    case 'artist':return chooseService(artists.find(x=>x.id===+id));
    case 'select':return selectService(+id,true);
    case 'change':return chooseService(draft.artist);
    case 'pickArtist':
      draft.artist=artists.find(x=>x.id===+id);draft.start=null;
      document.querySelectorAll('[data-action=pickArtist]').forEach(t=>t.setAttribute('aria-pressed',t===el));
      return availability();
    case 'day':draft.date=date;draft.start=null;return availability();
    case 'retry':return availability();
    case 'time':return chooseTime(at);
    case 'continue':return signedIn(review);
    case 'confirm':return confirmBooking();
    case 'orders':return signedIn(()=>listOrders());
    case 'orderFilter':return listOrders(id);
    case 'cancel':return cancelPrompt(+id);
    case 'refund':
      await api('bookings/'+id+'/cancel',{reason:'顾客自助取消'});
      await listOrders('all');feedback('预约已取消，费用已全额退回。');return;
    case 'wallet':return signedIn(wallet);
    case 'vip':return benefits();
    case 'account':return account();
    case 'login':return login(false);
    case 'register':return login(true);
    case 'logout':
      await api('auth/logout',{});session.user=null;draft={};orders=[];profile();modal.close();feedback('已退出');return;
  }
}
document.addEventListener('input',e=>{if(e.target.id==='note')draft.note=e.target.value;});
document.addEventListener('change',e=>{
  if(e.target.id!=='date')return;
  if(!e.target.checkValidity()||!e.target.value){e.target.value=draft.date;feedback('请选择今天或以后的日期。');return;}
  draft.date=e.target.value;draft.start=null;availability().catch(report);
});
document.addEventListener('click',async e=>{
  if(sending)return;
  if(e.target===modal && !$('.shell').contains(e.target)){modal.close();return;}
  const el=e.target.closest('[data-action]');
  if(!el){if(!e.target.closest('#auth'))nav(false);return;}
  const saving=['confirm','refund','logout','continue'].includes(el.dataset.action);
  if(saving){sending=true;el.disabled=true;}
  try{await perform(el);}
  catch(err){
    if(err.code==='SLOT_TAKEN'){draft.start=null;await timetable();}
    report(err);
  }finally{if(saving){sending=false;el.disabled=false;}}
});
document.addEventListener('keydown',e=>{if(e.key==='Escape')nav(false);});
modal.addEventListener('cancel',e=>{if(sending)e.preventDefault();});
modal.addEventListener('close',()=>{version++;});
init().catch(()=>{$('#catalog').innerHTML='<p>暂时无法读取价目表，请检查网络后 <a href="">重新加载</a></p>';});
