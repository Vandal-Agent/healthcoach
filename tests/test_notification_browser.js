const assert = require('node:assert/strict');
const {JSDOM} = require('jsdom');
const fs = require('node:fs');
const vm = require('node:vm');
const flush = () => new Promise(resolve=>setTimeout(resolve,0));
(async () => {
  const handlers = {};
  const notifications = [], opened=[];
  const self = {location:{origin:'https://healthcoach.example'},
    registration:{showNotification:(...args)=>{notifications.push(args);return Promise.resolve();}},
    clients:{matchAll:()=>Promise.resolve([]),openWindow:url=>{opened.push(url);return Promise.resolve();}},
    addEventListener:(name,fn)=>handlers[name]=fn};
  vm.runInNewContext(fs.readFileSync('web_static/notification_worker.js','utf8'),{self,URL});
  let work;
  handlers.push({data:{json:()=>({title:'private health data',url:'https://outside.example/'})},waitUntil:p=>work=p});
  await work;
  assert.equal(notifications[0][0],'HealthCoach');
  assert.equal(notifications[0][1].body,'Test notification received.');
  handlers.notificationclick({notification:{close(){}},waitUntil:p=>work=p});
  await work;
  assert.deepEqual(opened,['/']);
  handlers.push({data:{json:()=>({kind:'meals-lunch',body:'SECRET',url:'https://outside.example/'})},waitUntil:p=>work=p});
  await work;
  assert.match(notifications[1][1].body,/lunch/i);
  assert.equal(notifications[1][1].data.url,'/log-food');
  assert.doesNotMatch(notifications[1][1].body,/SECRET/);
  handlers.notificationclick({notification:{data:notifications[1][1].data,close(){}},waitUntil:p=>work=p});
  await work;
  assert.equal(opened.at(-1),'/log-food');
  handlers.notificationclick({notification:{data:{url:'https://outside.example/'},close(){}},waitUntil:p=>work=p});
  await work;
  assert.equal(opened.at(-1),'/');


  const dom = new JSDOM('<section id="notification-settings" data-public-key="Ag" data-csrf="csrf"><p id="notification-status"></p><button id="notification-enable" disabled>Enable</button><button id="notification-test" disabled>Test</button><button id="notification-disable" disabled>Disable</button></section>',{url:'https://healthcoach.example/settings/notifications',runScripts:'outside-only'});
  const w=dom.window, calls=[];
  let current=null, server=false, count=0;
  const sub={endpoint:'https://web.push.apple.com/device',toJSON(){return{endpoint:this.endpoint,keys:{p256dh:'a',auth:'b'}};},unsubscribe(){current=null;return Promise.resolve(true);}};
  const manager={getSubscription:async()=>current,subscribe:options=>{count++; assert.equal(options.userVisibleOnly,true); current=sub; return Promise.resolve(sub);}};
  const reg={pushManager:manager};
  Object.defineProperty(w.navigator,'serviceWorker',{value:{register:async()=>reg,ready:Promise.resolve(reg)}});
  w.PushManager=function(){};w.Notification={permission:'default'};
  w.fetch=async (url,opt)=>{
    const action=url.split('/').pop(), data=new URLSearchParams(opt.body);
    assert.equal(data.get('csrf'),'csrf');
    assert.equal(JSON.parse(data.get('subscription')).endpoint, sub.endpoint);
    calls.push(action);
    if(action==='enable')server=true;
    if(action==='disable')server=false;
    return {ok:true,status:200,json:async()=>action==='test'?{accepted:true}:{enabled:server}};
  };
  w.eval(fs.readFileSync('web_static/notification_settings.js','utf8'));
  await flush();
  const btn=id=>w.document.getElementById('notification-'+id);
  assert.equal(count,0,'must not prompt on page load');
  assert.equal(btn('enable').disabled,false);
  btn('enable').click(); await flush();
  assert.equal(count,1);assert.equal(server,true);assert.equal(btn('test').disabled,false);
  btn('test').click();await flush();
  assert.match(btn('status').textContent,/accepted.*device/i);
  btn('disable').click();await flush();
  assert.equal(server,false);assert.equal(current,null);assert.equal(btn('test').disabled,true);
  assert.deepEqual(calls,['enable','test','disable']);
  dom.window.close();
  console.log('notification browser tests passed');
})().catch(err=>{console.error(err);process.exitCode=1;});
