// Нос — наш герой. Единица длины — радиус головы. t — доля круга 0..1, всё сходится в начало.
const TAU=Math.PI*2, sn=x=>Math.sin(TAU*x), cs=x=>Math.cos(TAU*x), mix=(a,b,k)=>a+(b-a)*k, cl=x=>Math.max(0,Math.min(1,x));
const ez=x=>{x=cl(x);return x*x*(3-2*x)}; const rnd=i=>{const s=Math.sin(i*127.1+311.7)*43758.5453;return s-Math.floor(s)};
const V={d:'#2c1259',m:'#5b2bb0',b:'#7d45e0',l:'#a678ff',h:'#cfb2ff',face:'#9a66f5'}; let X,PL=[];
const at=(x,y,f,r=0,sx=1,sy=sx)=>{X.save();X.translate(x,y);X.rotate(r);X.scale(sx,sy);f();X.restore()};
const path=(ps,close)=>{X.beginPath();ps.forEach((p,i)=>i?X.lineTo(...p):X.moveTo(...p));if(close)X.closePath()};
const oval=(x,y,a,b,r=0)=>{X.beginPath();X.ellipse(x,y,a,b,r,0,TAU)};
function planet(x,y,r,f,a=0){const s=512*r/181.8,im=PL[((Math.round(f)%90)+90)%90];at(x,y,()=>X.drawImage(im,-s/2,-s/2,s,s),a)}
function spike(a,r0,len,w,bend,c1,c2){const ca=Math.cos(a),sa=Math.sin(a),px=-sa,py=ca,tx=ca*(r0+len)+px*bend,ty=sa*(r0+len)+py*bend;
  const g=X.createLinearGradient(ca*r0*.7,sa*r0*.7,tx,ty);g.addColorStop(0,c1);g.addColorStop(1,c2);X.fillStyle=g;
  X.beginPath();X.moveTo(ca*r0*.75+px*w,sa*r0*.75+py*w);X.quadraticCurveTo(ca*(r0+len*.4)+px*w*.7,sa*(r0+len*.4)+py*w*.7,tx,ty);X.quadraticCurveTo(ca*(r0+len*.4)-px*w*.7,sa*(r0+len*.4)-py*w*.7,ca*r0*.75-px*w,sa*r0*.75-py*w);X.fill()}
function quills(o,t){const br=o.bristle||0;
  for(const [n,r0,L,w,c1,c2,sd] of [[30,.80,.46,.15,V.d,'#4a2196',0],[27,.76,.36,.14,'#4a2196',V.b,50],[23,.70,.27,.13,V.m,V.l,99]])
    for(let i=0;i<n;i++){const u=(i+.5*(sd?1:0))/n, a=u*TAU+Math.PI/2; const low=Math.max(0,Math.sin(a)); // снизу иголки короче: там шея
      spike(a+(rnd(i+sd)-.5)*.12,r0,L*(1-.62*low*low)*(.8+.45*rnd(i*3+sd))*(1+br)*(o.q||1),w,(.05*sn(t+rnd(i+sd+7))+(rnd(i+9+sd)-.5)*.14)*(1-br*.6),c1,c2)}}
function eye(x,y,r,o,side){ // o: lid 0 открыт..1 закрыт, px,py зрачок, kind
  const k=o.kind||'', lid=o.lid??0;
  if(k=='happy'||k=='shut'){X.strokeStyle='#1c0a3d';X.lineWidth=.105;X.lineCap='round';X.beginPath();k=='happy'?X.arc(x,y+.10,r*.78,Math.PI*1.08,Math.PI*1.92):X.arc(x,y-.12,r*.78,Math.PI*.08,Math.PI*.92);X.stroke();
    if(k=='shut')lash(x,y-.12,r*.78,1);return}
  oval(x,y+.03,r*1.10,r*1.12);X.fillStyle='rgba(44,18,89,.55)';X.fill();
  oval(x,y,r,r*1.04);const g=X.createRadialGradient(x-r*.3,y-r*.4,0,x,y,r*1.1);g.addColorStop(0,'#fff');g.addColorStop(1,'#d9d2ee');X.fillStyle=g;X.fill();
  X.save();oval(x,y,r,r*1.04);X.clip();const pr=r*(o.pupil||.52),qx=x+(o.px||0)*r*.42,qy=y+(o.py||0)*r*.42;
  if(k=='heart'){heart(x,y+.02,r*.80,'#ff5a78')}else{oval(qx,qy,pr,pr);X.fillStyle='#2a1050';X.fill();oval(qx,qy,pr*.72,pr*.72);X.fillStyle='#0b0418';X.fill();
    oval(qx-pr*.34,qy-pr*.38,pr*.30,pr*.30);X.fillStyle='#fff';X.fill();oval(qx+pr*.36,qy+pr*.34,pr*.15,pr*.15);X.fill();
    if(o.wet){oval(qx+pr*.1,qy+pr*.55,pr*.55,pr*.25);X.fillStyle='rgba(170,205,255,.85)';X.fill();oval(qx-pr*.05,qy-pr*.15,pr*.24,pr*.24);X.fillStyle='#fff';X.fill()}}
  if(lid>0){X.fillStyle='#8450e2';X.fillRect(x-r*1.2,y-r*1.2,r*2.4,r*2.2*lid+r*.1);X.fillStyle='#1c0a3d';X.fillRect(x-r*1.2,y-r*1.1+r*2.2*lid,r*2.4,.045)}
  if(o.low){X.fillStyle='#8450e2';X.beginPath();X.ellipse(x,y+r*(2.05-1.1*o.low),r*1.4,r*1.1,0,0,TAU);X.fill()}
  X.restore();X.strokeStyle='#1c0a3d';X.lineWidth=.05;oval(x,y,r,r*1.04);X.stroke();lash(x,y,r*1.02,0,side,lid)}
function lash(x,y,r,down,side=0,lid=0){X.strokeStyle='#1c0a3d';X.lineWidth=.055;X.lineCap='round';for(let i=0;i<4;i++){const a=down?Math.PI*(.22+.19*i):Math.PI*(1.20+.20*i),q=down?.13:.15;X.beginPath();X.moveTo(x+r*Math.cos(a),y+r*Math.sin(a));X.quadraticCurveTo(x+(r+q*.6)*Math.cos(a),y+(r+q*.6)*Math.sin(a),x+(r+q)*Math.cos(a)+(i-1.5)*.03,y+(r+q)*Math.sin(a)+(down?.02:-.03));X.stroke()}}
function heart(x,y,r,c){X.beginPath();for(let i=0;i<=60;i++){const v=i/60*TAU,px=x+r*Math.sin(v)**3,py=y-r*(13*Math.cos(v)-5*Math.cos(2*v)-2*Math.cos(3*v)-Math.cos(4*v))/16;i?X.lineTo(px,py):X.moveTo(px,py)}X.fillStyle=c;X.fill()}
function brow(x,y,w,a,lift){at(x,y-lift,()=>{X.fillStyle='#35166b';X.beginPath();X.moveTo(-w,.05);X.quadraticCurveTo(0,-.15,w,.0);X.quadraticCurveTo(w*.2,.07,-w,.05);X.fill();for(let i=0;i<5;i++){const u=-w+.1+i*w*.4;X.beginPath();X.moveTo(u,-.0);X.lineTo(u+.06,-.17+.02*(i%2));X.lineTo(u+.10,0);X.fill()}},a)}
function tooth(x,y,w,h,r,c='#fff6df'){at(x,y,()=>{X.fillStyle=c;X.beginPath();X.moveTo(-w,0);X.lineTo(w,0);X.quadraticCurveTo(w*.9,h,w*.15,h);X.quadraticCurveTo(-w*.9,h,-w,0);X.fill()},r)}
function mouth(k,o){const q=o.open??1;X.lineCap='round';X.lineJoin='round';const D='#23093f';
  if(k=='smirk'){X.strokeStyle=D;X.lineWidth=.085;X.beginPath();X.moveTo(-.30,.50);X.quadraticCurveTo(.08,.66,.42,.33);X.stroke();X.beginPath();X.moveTo(.35,.27);X.quadraticCurveTo(.46,.30,.47,.40);X.stroke();tooth(.17,.515,.055,.13,-.15)}
  if(k=='grin'||k=='laugh'){const h=(k=='laugh'?.56:.38)*q,y=.36;X.beginPath();X.moveTo(-.46,y);X.quadraticCurveTo(0,y+.10,.46,y-.03);X.quadraticCurveTo(.40,y+h,.02,y+h);X.quadraticCurveTo(-.40,y+h,-.46,y);X.fillStyle=D;X.fill();X.save();X.clip();oval(.05,y+h*1.02,.28,h*.42);X.fillStyle='#ff6f8f';X.fill();tooth(-.24,y+.03,.075,.13,.12);tooth(-.05,y+.055,.09,.17,-.06);tooth(.17,y+.04,.07,.11,.1);tooth(.32,y+.0,.06,.12,-.2);X.restore();X.strokeStyle=D;X.lineWidth=.06;X.stroke()}
  if(k=='teeth'){const y=.40,h=.27;X.beginPath();X.moveTo(-.50,y+.14);X.quadraticCurveTo(-.2,y-.10,.05,y-.02);X.quadraticCurveTo(.32,y-.10,.50,y+.10);X.quadraticCurveTo(.46,y+h+.06,.05,y+h);X.quadraticCurveTo(-.44,y+h+.09,-.50,y+.14);X.closePath();X.fillStyle=D;X.fill();X.save();X.clip();
    [[-.36,.075,.17,.1],[-.19,.085,.15,-.12],[0,.09,.19,.08],[.19,.075,.13,-.15],[.35,.07,.17,.12]].forEach(([x,w,hh,r])=>tooth(x,y-.03+Math.abs(x)*.12,w,hh,r));[[-.30,.07,-.14,.1],[-.10,.08,-.12,-.1],[.11,.07,-.15,.12],[.29,.08,-.12,-.05]].forEach(([x,w,hh,r])=>tooth(x,y+h+.05,w,hh,r));X.restore();X.strokeStyle=D;X.lineWidth=.06;X.stroke()}
  if(k=='o'){oval(.02,.52,.17*q,.23*q);X.fillStyle=D;X.fill();oval(.02,.62*1,.10*q,.08*q);X.fillStyle='#ff6f8f';X.fill()}
  if(k=='small'){X.strokeStyle=D;X.lineWidth=.08;X.beginPath();X.arc(.02,.38,.15,Math.PI*.12,Math.PI*.88);X.stroke()}
  if(k=='flat'){X.strokeStyle=D;X.lineWidth=.085;X.beginPath();X.moveTo(-.20+(o.mx||0),.50);X.quadraticCurveTo(.05,.46,.26+(o.mx||0),.43);X.stroke()}
  if(k=='frown'){X.strokeStyle=D;X.lineWidth=.085;X.beginPath();X.moveTo(-.30,.58);X.quadraticCurveTo(0,.36,.32,.56);X.stroke()}
  if(k=='chew'){at(.05,.48,()=>{X.fillStyle=D;oval(0,0,.13,.05+.06*q);X.fill()});seed(.17,.47-.02*q,.10,.6)}}
function seed(x,y,r,a){at(x,y,()=>{X.beginPath();X.moveTo(0,-r);X.quadraticCurveTo(r*.75,r*.2,0,r);X.quadraticCurveTo(-r*.75,r*.2,0,-r);X.fillStyle='#2b2433';X.fill();X.strokeStyle='#e9e2d0';X.lineWidth=r*.16;X.beginPath();X.moveTo(-r*.12,-r*.5);X.lineTo(-r*.16,r*.6);X.moveTo(r*.14,-r*.5);X.lineTo(r*.18,r*.6);X.stroke()},a)}
function plaster(x,y,s){for(const a of [.72,-.72])at(x,y,()=>{X.fillStyle='#f0c79a';X.beginPath();X.roundRect(-.25,-.075,.5,.15,.07);X.fill();X.strokeStyle='#c99763';X.lineWidth=.014;X.stroke();X.fillStyle='#fbe5c8';X.fillRect(-.085,-.07,.17,.14);X.fillStyle='#c99763';for(const u of [-.19,-.14,.14,.19])for(const v of [-.03,.03]){oval(u,v,.012,.012);X.fill()}},a,s)}
function antenna(o,t){const w=o.ant??(.12*sn(t)),k=o.antUp||0, p=[[.10,-.78],[.02+w*.3,-1.12-.1*k],[mix(.34,.12,k)+w*.6,mix(-1.22,-1.34,k)],[mix(.42,.10,k)+w,mix(-1.50,-1.68,k)]];
  X.lineCap='round';X.lineJoin='round';for(const [lw,c] of [[.115,'#2c1259'],[.06,'#8d8aa8']]){X.strokeStyle=c;X.lineWidth=lw;path(p);X.stroke()}
  const [x,y]=p[3],g0=o.glow??.6; if(o.tip){o.tip(x,y);return}
  const g=X.createRadialGradient(x,y,0,x,y,.42);g.addColorStop(0,`rgba(255,214,140,${.75*g0})`);g.addColorStop(1,'rgba(255,214,140,0)');X.fillStyle=g;oval(x,y,.42,.42);X.fill();
  const h=X.createRadialGradient(x-.05,y-.05,0,x,y,.15);h.addColorStop(0,'#fff');h.addColorStop(.5,g0>.3?'#ffd98a':'#b9a7d8');h.addColorStop(1,g0>.3?'#e59a3a':'#6d5a94');X.fillStyle=h;oval(x,y,.145,.145);X.fill()}
let NOISE; // папье-маше: мазки и крапинки, одни и те же в каждом кадре
function head(o,t){
  if(!o.noant)antenna(o,t);quills(o,t);
  const g=X.createRadialGradient(-.22,-.30,.05,0,.05,1.0);g.addColorStop(0,'#bb92ff');g.addColorStop(.45,V.face);g.addColorStop(1,'#5f2fba');X.fillStyle=g;
  X.beginPath();for(let i=0;i<=80;i++){const a=i/80*TAU,r=.765+.012*Math.sin(a*7+1)+.008*Math.sin(a*13);const x=r*Math.cos(a)*1.02,y=r*Math.sin(a)+.05;i?X.lineTo(x,y):X.moveTo(x,y)}X.closePath();X.fill();
  X.save();X.clip();for(let i=0;i<46;i++){const x=(rnd(i)-.5)*1.6,y=(rnd(i+60)-.5)*1.6,a=rnd(i+90)*3;at(x,y,()=>{X.fillStyle=rnd(i+30)>.5?'rgba(255,255,255,.055)':'rgba(40,10,90,.075)';X.beginPath();X.roundRect(-.16,-.06,.32,.12,.03);X.fill()},a)}
  let l=X.createLinearGradient(-.85,0,-.45,0);l.addColorStop(0,'rgba(120,170,255,.75)');l.addColorStop(1,'rgba(120,170,255,0)');X.fillStyle=l;X.fillRect(-1,-1,2,2);l=X.createLinearGradient(.85,0,.5,0);l.addColorStop(0,'rgba(255,205,130,.7)');l.addColorStop(1,'rgba(255,205,130,0)');X.fillStyle=l;X.fillRect(-1,-1,2,2);
  if(o.red){X.fillStyle=`rgba(255,40,70,${o.red*.34})`;X.fillRect(-1,-1,2,2)} X.restore();
  // чёлка поверх лба
  for(let i=0;i<7;i++)spike(-Math.PI/2+(i-3)*.27,.62,.30*(1+(o.bristle||0)*.6)*(.8+.4*rnd(i+5)),.12,(i-3)*-.03+.03*sn(t+i*.13),'#6a36c9',V.l);
  for(const s of [-1,1]){oval(s*.50,.33,.15,.09);X.fillStyle=`rgba(255,90,170,${o.blush??.30})`;X.fill()}
  const L=o.eL||o.eye||{},R=o.eR||o.eye||{};eye(-.30,-.03,.285,L,-1);eye(.32,-.01,.225,R,1);
  const bw=o.brow||{};brow(-.31,-.36,.25,(bw.l??-.08),(bw.ll??0));brow(.33,-.30,.21,(bw.r??.10),(bw.rl??.05));
  plaster(.06,-.50,.92);
  mouth(o.mouth||'smirk',o);
  if(!o.noseed){seed(-.72,-.52,.10,.8);seed(.80,.10,.09,-.5);seed(-.55,.62,.085,2.1)}
  if(o.tears!=null)for(const [s,p] of [[-1,0],[1,.5]]){const q=(o.tears+p)%1,r=.10*Math.min(1,6*q,6*(1-q));drop(s*.60,-.02+.12*q,r)}}
function drop(x,y,r,c='#8fd0ff'){if(r<.004)return;X.fillStyle=c;X.beginPath();X.moveTo(x,y-1.8*r);X.quadraticCurveTo(x+1.25*r,y+.2*r,x,y+r);X.quadraticCurveTo(x-1.25*r,y+.2*r,x,y-1.8*r);X.fill()}
function body(o={}){ // перчатка куклы
  const w=o.w||.62,h=o.h||1.0;const g=X.createLinearGradient(-w,0,w,0);g.addColorStop(0,'#5d7bea');g.addColorStop(.18,V.m);g.addColorStop(.6,'#6b38c6');g.addColorStop(.92,V.m);g.addColorStop(1,'#d49a5c');X.fillStyle=g;
  X.beginPath();X.moveTo(-.34,.55);X.quadraticCurveTo(-w*.95,.95,-w,.6+h);X.quadraticCurveTo(0,.74+h,w,.6+h);X.quadraticCurveTo(w*.95,.95,.34,.55);X.fill();
  X.strokeStyle='rgba(30,8,70,.45)';X.lineWidth=.03;for(const u of [-.3,.05,.34]){X.beginPath();X.moveTo(u*.6,.85);X.quadraticCurveTo(u*w*1.2,1.1,u*w*1.5,.6+h);X.stroke()}
  at(.02,1.12,()=>{X.fillStyle='#8b55e6';X.fillRect(-.15,-.13,.30,.27);X.strokeStyle='#e8d9ff';X.lineWidth=.028;X.setLineDash([.05,.045]);X.strokeRect(-.13,-.11,.26,.23);X.setLineDash([])},.12)}
function arm(x0,y0,x1,y1,b,hand='mitt',ha=null){const mx=(x0+x1)/2-(y1-y0)*b,my=(y0+y1)/2+(x1-x0)*b;X.lineCap='round';
  for(const [lw,c] of [[.36,'#35166b'],[.30,V.m]]){X.strokeStyle=c;X.lineWidth=lw;X.beginPath();X.moveTo(x0,y0);X.quadraticCurveTo(mx,my,x1,y1);X.stroke()}
  X.strokeStyle='rgba(180,140,255,.55)';X.lineWidth=.07;X.beginPath();X.moveTo(x0,y0-.08);X.quadraticCurveTo(mx,my-.08,x1,y1-.06);X.stroke();
  const a=ha??Math.atan2(y1-my,x1-mx);at(x1,y1,()=>paw(hand),a)}
function paw(k){const f=(x,y,a,b,r=0)=>{oval(x,y,a+.03,b+.03,r);X.fillStyle='#35166b';X.fill();const g=X.createRadialGradient(x-a*.3,y-b*.4,0,x,y,a*1.3);g.addColorStop(0,'#c9a8ff');g.addColorStop(1,V.b);oval(x,y,a,b,r);X.fillStyle=g;X.fill()};
  if(k=='mitt'){f(.10,.17,.08,.13,.5);f(.10,0,.21,.19)}
  if(k=='open'){f(.0,.20,.075,.15,.7);f(.31,-.13,.13,.07,-.45);f(.35,.0,.14,.07,0);f(.31,.12,.13,.07,.4);f(.12,0,.20,.19)}
  if(k=='thumb'){f(.06,-.27,.085,.19,.12);f(.10,0,.22,.20);X.strokeStyle='#4a2196';X.lineWidth=.028;for(const v of [-.05,.06]){X.beginPath();X.moveTo(.16,v);X.lineTo(.30,v);X.stroke()}}
  if(k=='point'){f(.36,-.02,.19,.07,0);f(.08,.17,.08,.12,.6);f(.10,0,.20,.19)}
  if(k=='grip'){f(.05,.0,.17,.21);X.strokeStyle='#4a2196';X.lineWidth=.03;for(const v of [-.08,.03,.13]){X.beginPath();X.moveTo(-.02,v);X.lineTo(.16,v);X.stroke()}}}
function leg(x,y,a,sock,len=.42){at(x,y,()=>{X.lineCap='round';for(const [lw,c] of [[.27,'#35166b'],[.21,V.m]]){X.strokeStyle=c;X.lineWidth=lw;path([[0,0],[0,len]]);X.stroke()}
  if(sock){const y0=sock==2?len-.02:len-.24;X.strokeStyle='#fff';X.lineWidth=.25;path([[0,y0+.02],[0,len+.02]]);X.stroke();X.lineCap='butt';X.strokeStyle='#ff5a78';X.lineWidth=.25;for(let i=0;i<(sock==2?1:3);i++){path([[0,y0+.04+i*.10],[0,y0+.085+i*.10]]);X.stroke()}if(sock==2){X.lineCap='round';X.strokeStyle='#fff';X.lineWidth=.08;path([[-.16,len-.06],[.16,len-.02]]);X.stroke()}}
  oval(.08,len+.13,.25,.13);X.fillStyle='#35166b';X.fill();oval(.08,len+.12,.22,.10);X.fillStyle=sock?'#f4efff':V.b;X.fill()},a)}
function sign(x,y,a,k){at(x,y,()=>{X.lineCap='round';X.lineJoin='round';X.strokeStyle='#c99763';X.lineWidth=.09;path([[0,.1],[0,.95]]);X.stroke();X.fillStyle='#0c1530';X.beginPath();X.roundRect(-.52,-.62,1.04,.92,.2);X.fill();X.lineWidth=.05;const g=X.createLinearGradient(-.5,0,.5,0);g.addColorStop(0,'#7fb0ff');g.addColorStop(1,'#ffd08a');X.strokeStyle=g;X.stroke();glyph(k,0,-.16,.33)},a)}
function glyph(k,x,y,s){at(x,y,()=>{X.lineCap='round';X.lineJoin='round';X.lineWidth=.42;const c={yes:'#7dffb0',no:'#ff6b5c',ask:'#a9cbff'}[k];X.strokeStyle=c;X.fillStyle=c;X.shadowColor=c;X.shadowBlur=14;
  if(k=='yes'){path([[-.8,.05],[-.2,.65],[.9,-.65]]);X.stroke()}if(k=='no'){path([[-.65,-.65],[.65,.65]]);X.stroke();path([[-.65,.65],[.65,-.65]]);X.stroke()}
  if(k=='ask'){X.lineWidth=.34;X.beginPath();X.arc(0,-.38,.5,Math.PI*.98,Math.PI*2.35);X.quadraticCurveTo(.0,.15,0,.42);X.stroke();oval(0,.92,.2,.2);X.fill()}},0,s)}
const bk=(t,a=.62)=>Math.exp(-(((t-a)/.022)**2));        // моргание
const zz=(x,y,t)=>{for(const p of [0,.5]){const q=(t+p)%1,r=(9+13*q)*Math.min(1,7*q,7*(1-q)),a=x+44*q,b=y-70*q;if(r<.6)continue;X.lineCap='round';X.lineJoin='round';for(const [w,c] of [[13,'#1d2b57'],[7,'#cfe0ff']]){X.strokeStyle=c;X.lineWidth=w;path([[a-r,b-r],[a+r,b-r],[a-r,b+r],[a+r,b+r]]);X.stroke()}}};

// ── сцены 512×512: герой и сфера вместе
const S={
 hug(t){const b=.03*sn(2*t);planetBack=0;at(256,170,()=>{body({h:.6});head({mouth:'grin',open:.8,eye:{kind:'happy'},brow:{ll:.08,rl:.1},glow:.8},t)},.06*sn(t),118*(1+b*.4),118*(1-b*.4));planet(256,394,122,t*90);
   at(256,170,()=>{arm(-.52,.86,-.60,1.78,.40,'mitt',.5);arm(.52,.86,.60,1.84,-.40,'mitt',2.6)},0,118)},
 spin(t){const h=8*Math.abs(sn(t));at(212,330,()=>{body({h:1.1});arm(-.42,.92,-.72,1.32,.35,'mitt');head({mouth:'smirk',eL:{px:.7,py:-.7,lid:.12},eR:{px:.7,py:-.8,lid:.30},brow:{l:-.12,ll:.12},glow:.7},t);arm(.44,.95,1.46,-.62,.30,'point',-1.5)},.04*sn(t),106);planet(372+4*sn(t),128-h*.4,80,t*180,.15*sn(t))},
 sowhat(t){const u=.5+.5*Math.tanh(3*sn(t));planet(256,404,118,t*90);at(256,196-6*u,()=>{arm(-.45,.86,-1.24,.62-.16*u,-.38,'open',Math.PI+.75);arm(.45,.86,1.24,.62-.16*u,.38,'open',-.75);body({h:.42,w:.58});head({mouth:'smirk',eL:{px:.05,lid:bk(t,.8)},eR:{px:.0,lid:mix(.52,.60,u)},brow:{l:-.20,ll:.12+.10*u,r:.16,rl:-.03}},t)},.07*sn(t),112)},
 yes(t){const n=.05*Math.max(0,sn(2*t));at(226,196+60*n*3,()=>{body({h:.8});arm(-.42,.92,-.95,1.05,.3,'thumb',0);head({mouth:'grin',open:.75,eL:{px:.1,py:.05,lid:bk(t,.4)},eR:{kind:'happy'},brow:{ll:.1,rl:.08},glow:.9},t);},.05*sn(2*t),108);planet(200,412,92,t*90);at(226,196,()=>{sign(1.38,.55,.10+.07*sn(2*t),'yes');arm(.42,1.0,1.34,1.32,-.18,'grip',0)},0,108)},
 no(t){const s=.11*sn(3*t);at(226,196,()=>{body({h:.8});arm(-.42,.92,-1.10,.62,.3,'open',-2.3);head({mouth:'flat',mx:s*.3,eye:{px:s*5,lid:.22},brow:{l:.24,ll:-.05,r:-.24,rl:0},glow:.4},t)},s,108);planet(200,412,92,-t*90);at(226,196,()=>{sign(1.38,.55,.08-.06*sn(3*t),'no');arm(.42,1.0,1.34,1.32,-.18,'grip',0)},0,108)},
 ask(t){const w=.14*sn(t);planet(150,392,98,t*90);at(268,230,()=>{body({h:.95});arm(-.42,.95,-.92,1.02,.2,'point',2.5);arm(.42,.92,.92,.42,.5,'mitt',-2.2);head({mouth:'small',eL:{px:-.5,py:.55*(.5+.5*sn(t))-.1,lid:bk(t,.75)},eR:{px:-.5,py:.3,lid:bk(t,.75)},brow:{l:-.28,ll:.12,r:-.05,rl:.18},antUp:1,ant:w*.5,tip:(x,y)=>{at(x+.02,y-.16,()=>glyph('ask',0,-.10,.33*(1+.08*sn(2*t))),w)}},t)},-.10+.05*sn(t),104)},
 laugh(t){const j=Math.abs(sn(3*t));at(256,206-12*j,()=>{body({h:.7});head({mouth:'laugh',open:.85+.15*j,eye:{kind:'happy'},brow:{ll:.12,rl:.12},tears:(2*t)%1,bristle:.10*j,glow:.8},t)},.10*sn(t),120*(1+.03*j),120*(1-.03*j));planet(256,418+5*j,96,t*90,.12*sn(3*t));at(256,206-12*j,()=>{arm(-.52,.86,-.62,1.55,.45,'mitt',.4);arm(.52,.86,.62,1.55,-.45,'mitt',2.7)},.10*sn(t),120)},
 angry(t){const k=4*sn(9*t),k2=3*sn(7*t);planet(256+k2,414,104,t*180);at(256+k,204+k2*.5,()=>{body({h:.5});head({mouth:'teeth',eL:{pupil:.36,lid:.16},eR:{pupil:.36,lid:.20},brow:{l:.42,ll:-.10,r:-.42,rl:-.06},bristle:.42+.10*sn(4*t),red:.7+.3*sn(2*t),blush:0,antUp:1,ant:.1*sn(8*t),glow:1},t);arm(-.46,.90,-1.34,.42+.07*sn(6*t),-.45,'grip',-1.8);arm(.46,.90,1.34,.42-.07*sn(6*t),.45,'grip',-1.4)},.03*sn(5*t),114);
   for(const p of [0,.33,.66]){const q=(2*t+p)%1,a=.75*Math.min(1,5*q)*(1-q);for(const s of [-1,1]){oval(256+s*(118+70*q),120-70*q,10+20*q,8+14*q);X.fillStyle=`rgba(230,225,245,${a})`;X.fill()}}},
 shock(t){const p=ez(t/.12)*(1-ez((t-.75)/.25));at(256,248+14*(1-p),()=>{body({h:.9});head({mouth:'o',open:.45+.75*p,eL:{pupil:mix(.5,.26,p),py:-.5*p},eR:{pupil:mix(.5,.26,p),py:-.5*p},brow:{ll:.05+.16*p,rl:.05+.18*p,l:-.15,r:.15},bristle:.35*p,antUp:p,noseed:p>.5,tip:()=>{}},t);arm(-.42,.92,-1.26,.30+.4*(1-p),-.4,'open',-2.1);arm(.42,.92,1.26,.30+.4*(1-p),.4,'open',-1.0)},.015*sn(8*t)*p,100);planet(280,92-24*p,54+10*p,t*90)},
 cute(t){const b=.02*sn(2*t);at(256,184,()=>{body({h:.9});head({mouth:'small',eL:{pupil:.74,wet:1,py:-.1,px:.05*sn(t)},eR:{pupil:.76,wet:1,py:-.1,px:.05*sn(t)},brow:{l:-.36,ll:.06,r:.36,rl:.06},blush:.65,glow:.8},t)},.08*sn(t),118*(1+b),118*(1-b));planet(256,382,88,t*90);at(256,184,()=>{arm(-.50,.88,-.55,1.52,.42,'mitt',.35);arm(.50,.88,.55,1.56,-.42,'mitt',2.8)},0,118);
   for(const [x,p,s] of [[84,0,17],[428,.4,20],[404,.8,13]]){const q=(t+p)%1;heart(x+10*sn(2*q),230-120*q,s*Math.min(1,6*q,4*(1-q))+.01,'#ff6b8e')}},
 think(t){const x=.45*Math.tanh(3*sn(t));at(286,232,()=>{body({h:.95});head({mouth:'flat',eL:{px:-.6,py:.25+.2*x,lid:.25+.7*bk(t)},eR:{px:-.6,py:.25+.2*x,lid:.15+.8*bk(t)},brow:{l:-.05,ll:-.02,r:-.18,rl:.18}},t);arm(.42,.95,.24,.72,.8,'mitt',-2.3)},-.08+.03*sn(t),104);planet(112,300+6*sn(t),74,t*90);at(286,232,()=>arm(-.42,1.0,-1.62,1.50,.18,'open',-1.9),0,104);
   for(let i=0;i<3;i++){const a=cl(3.2*((t*1+.0)%1)-i*.55)*cl(6*(1-t));oval(352+i*34,56-i*8,8+3*i,8+3*i);X.fillStyle=`rgba(255,247,225,${a})`;X.fill()}},
 idea(t){const on=ez((t-.15)/.08)*(1-ez((t-.88)/.12)),j=on*10*Math.abs(sn(2*t));planet(256,416,104,t*90);at(256,226-j,()=>{arm(-.45,.86,-.95,.95,-.2,'mitt');body({h:.45});head({mouth:on>.5?'grin':'flat',open:.9,eL:{px:0,py:-.6*on,pupil:.5},eR:{px:0,py:-.6*on,pupil:.5},brow:{ll:.16*on,rl:.18*on},antUp:on,ant:0,bristle:.12*on,glow:.15+1.2*on},t);arm(.45,.90,1.34,mix(1.0,.10,on),.3,'point',mix(0,-1.5,on))},.03*sn(2*t),106);
   if(on>.05)for(let i=0;i<7;i++){const a=-Math.PI/2+(i-3)*.48,x0=266,y0=46-j+ (1-on)*20,r=30+6*sn(3*t);X.strokeStyle=`rgba(255,217,138,${on})`;X.lineWidth=6;X.lineCap='round';path([[x0+r*Math.cos(a),y0+r*Math.sin(a)],[x0+(r+15)*Math.cos(a),y0+(r+15)*Math.sin(a)]]);X.stroke()}},
 turn(t){const f=ez((t-.10)/.30)-0,g=ez((t-.62)/.30),r=f*Math.PI*2,sx=Math.cos(r);planet(256,404,112,-t*90);at(256,204,()=>{body({h:.5});arm(-.45,.86,-1.05,1.02,-.15,'mitt',.6);arm(.45,.86,1.05,1.02,.15,'mitt',2.5)},0,108);
   at(256,204-14*Math.sin(f*Math.PI),()=>{if(sx>=-.02)head({mouth:t<.25||t>.86?'frown':'grin',open:.7,eye:t<.25||t>.86?{px:-.3,lid:.35}:{lid:bk(t,.7)},brow:t<.25||t>.86?{l:.2,r:-.2}:{ll:.1,rl:.1}},t);else{antenna({},t);quills({},t);X.fillStyle=V.m;oval(0,.05,.78,.77);X.fill();for(let i=0;i<34;i++)spike(rnd(i)*TAU,rnd(i+9)*.5,.3,.1,0,V.m,V.l)}},0,108*Math.max(.12,Math.abs(sx)),108);
   const a=TAU*ez((t-.05)/.5),v=Math.sin(Math.PI*cl((t-.02)/.62));if(v>.02){X.strokeStyle=`rgba(255,214,120,${v})`;X.lineWidth=13;X.lineCap='round';for(const k of [0,Math.PI]){X.beginPath();for(let i=0;i<=24;i++){const q=a+k+i/24*1.9,x=256+214*Math.cos(q),y=196+52*Math.sin(q);i?X.lineTo(x,y):X.moveTo(x,y)}X.stroke()}}},
 seeds(t){const c=Math.abs(sn(4*t));planet(150,380,112,t*90);at(318,214,()=>{body({h:1.15});arm(-.42,.95,-1.02,1.20,.25,'mitt',2.6);arm(.42,.95,.52,.62,.9,'grip',-1.9);head({mouth:'chew',open:c,eL:{px:-.6,py:.35,lid:.42},eR:{px:-.6,py:.35,lid:.46},brow:{l:-.05,r:.1,ll:.05*c}},t)},.05,108);
   for(const p of [0,.5]){const q=(t+p)%1,x=300-150*q,y=262-150*q*1.1+330*q*q;if(q>.03&&q<.9)seed(x,y,11*Math.min(1,8*(.9-q)+.2),q*14)}},
 run(t){const s=sn(4*t),b=9*Math.abs(cs(4*t));planet(256,398,118,t*180);at(256,174-b,()=>{leg(-.20+.10*s,1.02,.55*s,2,.34);leg(.20-.10*s,1.02,-.55*s,1,.34);body({h:.52,w:.5});arm(-.42,.80,-1.02,.45+.32*s,-.3,'open',-2.6);arm(.42,.80,1.02,.45-.32*s,.3,'open',-.5);head({mouth:'grin',open:.7+.3*Math.abs(s),eL:{px:.2,pupil:.40,py:.35},eR:{px:.2,pupil:.40,py:.35},brow:{l:-.25,ll:.14,r:.25,rl:.14},ant:-.12+.12*sn(4*t+.2)},t);const q=(2*t)%1;drop(-1.0-.3*q,-.2+.2*q,.10*Math.min(1,6*q,5*(1-q)));drop(1.0+.3*((q+.5)%1),-.3+.2*((q+.5)%1),.10*Math.min(1,6*((q+.5)%1),5*(1-(q+.5)%1)))},.10*sn(t)+.05*s,96)},
 fall(t){const u=t<.5?ez(t/.42):1-ez((t-.80)/.20),y=mix(170,300,u),r=mix(.0,.62,u);planet(200-20*u,392,106,t*90*2);at(mix(250,322,u),y+(t>.42&&t<.55?8*sn((t-.42)*10):0),()=>{leg(-.20,1.0,.9*u+.3*sn(4*t)*(1-u),2,.36);leg(.22,1.0,-.9*u-.3*sn(4*t)*(1-u),1,.36);body({h:.52,w:.5});arm(-.42,.80,-.98,.30,-.3,'open',-2.2);arm(.42,.80,1.0,.42,.3,'open',-.7);head({mouth:'smirk',eL:{px:.05,lid:0},eR:{lid:.58},brow:{l:-.2,ll:.14,r:.14},ant:.35*u+.1*sn(2*t)},t)},r,92);
   if(t>.40&&t<.8){const q=(t-.4)/.4;for(let i=0;i<4;i++){const a=TAU*(q+i/4);star5(330+78*Math.cos(a),150+22*Math.sin(a),13*Math.min(1,5*q,5*(1-q)))}}},
 sleep(t){const b=.03*sn(t);planet(256,366,138,t*90);at(236,216+4*b*30,()=>{arm(-.35,.55,-.98,.78,.2,'mitt',.8);head({mouth:'o',open:.42+.18*sn(t),eye:{kind:'shut'},brow:{l:-.05,r:.05,ll:.02,rl:.0},glow:.15,ant:.25+.05*sn(t)},t);arm(.35,.70,.86,.88,-.2,'mitt',2.2)},-.20+.03*sn(t),108*(1+b),108*(1-b));zz(368,150,t)},
 hi(t){const p=ez(t/.16)*(1-ez((t-.84)/.16)),w=.42*sn(4*t)*p;at(256,mix(330,176,p),()=>{body({h:.9});head({mouth:'grin',open:.85,eL:{px:0,lid:bk(t,.5)},eR:{lid:bk(t,.5)},brow:{ll:.14,rl:.14},glow:.8},t);arm(.45,.9,1.16,.02,.28,'open',-1.5+w)},.06*sn(2*t)*p,112);planet(256,408,128,t*90);at(256,mix(330,176,p),()=>{oval(-.72,.74,.2,.16);paw('mitt')},0,.001);at(178,mix(346,300,p),()=>paw('mitt'),1.4,112)},
 proof(t){const x=26*sn(t),y=14*cs(t);planet(168,350,124,t*90);at(330,200,()=>{body({h:1.15});arm(-.40,.95,-.62,1.12,.2,'mitt',2.4);head({mouth:'flat',eL:{px:-.6,py:.55,lid:.08},eR:{px:-.6,py:.5,lid:.55},brow:{l:-.22,ll:.14,r:-.05,rl:-.02}},t)},-.14+.03*sn(t),104);
   const cx=176+x,cy=300+y;X.save();oval(cx,cy,62,62);X.clip();planet(cx-1.6*(cx-168),cy-1.6*(cy-350),124*1.75,t*90);X.fillStyle='rgba(190,220,255,.13)';X.fillRect(0,0,512,512);X.restore();X.lineWidth=15;X.strokeStyle='#35166b';oval(cx,cy,64,64);X.stroke();X.lineWidth=9;X.strokeStyle='#ffd08a';X.stroke();X.lineCap='round';X.strokeStyle='#35166b';X.lineWidth=22;path([[cx+48,cy+48],[cx+92,cy+86]]);X.stroke();X.strokeStyle='#c99763';X.lineWidth=13;X.stroke();X.lineWidth=7;X.strokeStyle='rgba(255,255,255,.75)';X.beginPath();X.arc(cx,cy,46,Math.PI*1.1,Math.PI*1.42);X.stroke();
   at(330,200,()=>arm(.36,.98,(cx+92-330)/104,(cy+88-200)/104,.35,'grip',2.6),0,104)},
};
function star5(x,y,r){if(r<.5)return;X.beginPath();for(let i=0;i<10;i++){const a=i*Math.PI/5-Math.PI/2,q=i%2?r*.45:r;X.lineTo(x+q*Math.cos(a),y+q*Math.sin(a))}X.fillStyle='#ffd46e';X.fill()}
let planetBack;
// ── смайлики: одно лицо крупно, на антенне сама сфера
const badge=(k,t)=>{const z=1+.07*sn(2*t);at(392,398,()=>{oval(0,0,104,104);X.fillStyle='#0c1530';X.fill();const g=X.createLinearGradient(-100,0,100,0);g.addColorStop(0,'#7fb0ff');g.addColorStop(1,'#ffd08a');X.strokeStyle=g;X.lineWidth=13;X.stroke();glyph(k,0,k=='ask'?-6:0,66)},0,z)};
function em(o,t,m={}){const c=Math.cos,x=m.x||0,y=m.y||0,a=m.a||0;at(238+x,300+y,()=>{const w=.05*sn(t);X.lineCap='round';for(const [lw,k] of [[.15,'#2c1259'],[.08,'#8d8aa8']]){X.strokeStyle=k;X.lineWidth=lw;path([[.12,-.75],[.34,-1.0],[.58+w,-.95]]);X.stroke()}
   head({noant:1,noseed:1,q:.55,...o},t);planet(.80+w,-.90,.34,t*90)},a,192*(m.sx||1),192*(m.sy||1));if(m.top)m.top()}
const E={
 grin(t){em({mouth:'grin',open:.95,eye:{lid:bk(t)},brow:{ll:.08,rl:.08}},t,{a:.07*sn(t)})},
 sowhat(t){const u=.5+.5*Math.tanh(3*sn(t));em({mouth:'smirk',eL:{lid:bk(t,.8)},eR:{lid:.55},brow:{l:-.2,ll:.08+.12*u,r:.16,rl:-.03}},t,{a:.07*sn(t)})},
 yes(t){const n=Math.max(0,sn(2*t));em({mouth:'grin',open:.9,eL:{lid:bk(t,.4)},eR:{kind:'happy'},brow:{ll:.1,rl:.1}},t,{y:14*n,top:()=>badge('yes',t)})},
 no(t){const s=sn(3*t);em({mouth:'frown',eye:{px:s*.5,lid:.25},brow:{l:.26,ll:-.05,r:-.26}},t,{x:9*s,a:.05*s,top:()=>badge('no',t)})},
 ask(t){em({mouth:'small',eL:{py:-.4,px:.3*sn(t)},eR:{py:-.4,px:.3*sn(t)},brow:{l:-.28,ll:.14,r:-.05,rl:.18}},t,{a:-.10+.05*sn(t),top:()=>badge('ask',t)})},
 laugh(t){const j=Math.abs(sn(3*t));em({mouth:'laugh',open:.9+.12*j,eye:{kind:'happy'},brow:{ll:.12,rl:.12},tears:(2*t)%1,bristle:.08*j},t,{y:-10*j,a:.10*sn(t),sy:1-.03*j})},
 angry(t){em({mouth:'teeth',eL:{pupil:.38,lid:.18},eR:{pupil:.38,lid:.22},brow:{l:.42,ll:-.10,r:-.42,rl:-.06},bristle:.25+.08*sn(4*t),red:1,blush:0},t,{x:6*sn(9*t),y:3*sn(7*t)})},
 shock(t){const p=.6+.4*sn(2*t);em({mouth:'o',open:.8+.4*p,eL:{pupil:.30},eR:{pupil:.30},brow:{ll:.2,rl:.2,l:-.15,r:.15},bristle:.22*p},t,{x:3*sn(8*t)})},
 cute(t){em({mouth:'small',eL:{pupil:.76,wet:1,px:.06*sn(t)},eR:{pupil:.78,wet:1,px:.06*sn(t)},brow:{l:-.36,ll:.06,r:.36,rl:.06},blush:.75},t,{a:.08*sn(t)})},
 love(t){const p=Math.max(0,sn(2*t));em({mouth:'grin',open:.8,eye:{kind:'heart'},brow:{ll:.1,rl:.1},blush:.7},t,{sx:1+.03*p,sy:1+.03*p,a:.05*sn(t)})},
 think(t){const x=.5*Math.tanh(3*sn(t));em({mouth:'flat',eL:{px:x,py:-.55,lid:bk(t,.5)},eR:{px:x,py:-.55,lid:bk(t,.5)},brow:{l:.05,ll:.0,r:-.18,rl:.2}},t,{a:-.06,top:()=>at(150,440,()=>paw('mitt'),-.9,190)})},
 idea(t){const on=ez((t-.12)/.08)*(1-ez((t-.88)/.12));em({mouth:on>.5?'grin':'flat',open:.95,eye:{px:.5*on,py:-.6*on},brow:{ll:.16*on,rl:.18*on},bristle:.10*on},t,{y:-10*on*Math.abs(sn(2*t)),top:()=>{if(on>.05)for(let i=0;i<8;i++){const a=i/8*TAU+.2,x=392,y=127-10*on*Math.abs(sn(2*t)),r=80+6*sn(3*t);X.strokeStyle=`rgba(255,217,138,${on})`;X.lineWidth=13;X.lineCap='round';path([[x+r*Math.cos(a),y+r*Math.sin(a)],[x+(r+22)*Math.cos(a),y+(r+22)*Math.sin(a)]]);X.stroke()}}})},
 seeds(t){const c=Math.abs(sn(4*t));em({mouth:'chew',open:c,eL:{px:-.7,lid:.42},eR:{px:-.7,lid:.46},brow:{l:-.05,r:.1,ll:.05*c}},t,{a:.05,top:()=>{const q=(2*t)%1;seed(200-130*q,392+70*q*q-60*q,24*Math.min(1,8*q,6*(1-q))+.01,q*9)}})},
 sad(t){em({mouth:'frown',eL:{pupil:.62,wet:1,py:.3,low:.12},eR:{pupil:.64,wet:1,py:.3},brow:{l:-.42,ll:.02,r:.42,rl:.02},blush:.15},t,{a:.05*sn(t),top:()=>{for(const [x,p] of [[172,0],[312,.5]]){const q=(t+p)%1;drop(x,330+110*q,26*Math.min(1,6*q,6*(1-q)))}}})},
 sleep(t){const b=.025*sn(t);em({mouth:'o',open:.5+.2*sn(t),eye:{kind:'shut'},brow:{l:-.05,r:.05}},t,{a:-.14,sx:1+b,sy:1-b,top:()=>at(0,0,()=>zz(60,72,t),0,1.6)})},
 hi(t){const w=.35*sn(3*t);em({mouth:'grin',open:.95,eL:{lid:bk(t)},eR:{kind:'happy'},brow:{ll:.12,rl:.1}},t,{a:.05*sn(t),top:()=>at(410,404,()=>paw('open'),-1.5+w,250)})},
};
// вписать в кадр: рамка снята со всех кадров сцены заранее
const FIT={};
function drawFit(set,k,f){const r=FIT[set+k];if(r){X.translate(r[0],r[1]);X.scale(r[2],r[2])}(set=='E'?E:S)[k](f/90)}
