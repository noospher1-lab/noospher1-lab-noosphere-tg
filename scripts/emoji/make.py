"""Смайлики и стикеры Noosphere: та же планета, что на сайте, круг ровно за три секунды."""
import numpy as np, cv2, subprocess, os, sys
from marks import Pen,draw
W="/home/claude/noospher1-lab/noosphere-web/"; N=90; FPS=30; TAU=2*np.pi
from PIL import Image
day=np.asarray(Image.open(W+"earth-day.webp").convert("RGB"),np.float32)/255; data=np.asarray(Image.open(W+"earth-data.webp").convert("L"),np.float32)/255
light,rel=data[:1024],data[1024:]
BLUE,GOLD=np.float32([.36,.60,1.]),np.float32([1.,.80,.50])
ss=lambda a,b,x:(lambda t:t*t*(3-2*t))(np.clip((x-a)/(b-a),0,1))
def world(S,R,boost):
    """Всё, что от поворота не зависит, — один раз."""
    y,x=np.mgrid[0:S,0:S].astype(np.float32); X=(x+.5-S/2)/R; Y=-(y+.5-S/2)/R; r=np.hypot(X,Y); q=np.maximum(1,r+.001); x_,y_=X/q,Y/q; z=np.sqrt(np.maximum(0,1-x_**2-y_**2))
    ca,sa,cb,sb=np.cos(-.30),np.sin(-.30),np.cos(.52),np.sin(.52); mx=ca*x_-sa*y_; m=sa*x_+ca*y_; my=cb*m+sb*z; mz=-sb*m+cb*z
    side=ss(-.9,.9,X/np.maximum(r,.001)); tint=BLUE+(GOLD-BLUE)*side[...,None]
    d1=x_*.80+y_*.36-z*.62; d2=-x_*.86-y_*.2-z*.46
    d=np.maximum(r-1,0); edge=1-ss(.80,1.0,np.maximum(np.abs((x+.5)/S*2-1),np.abs((y+.5)/S*2-1)))
    halo=(tint*.55+.45)*np.exp(-d*30)[...,None]*1.1+tint*np.exp(-d*7)[...,None]*.75
    return dict(S=S,R=R,lon=np.arctan2(mx,mz),v=np.clip(.5-np.arcsin(np.clip(my,-1,1))/np.pi,.002,.998)*1023,z=z,day=ss(-.04,.62,d1),cold=ss(0,.6,d2),tint=tint,disc=np.clip((1-r)*R+.5,0,1),halo=halo*edge[...,None],moon=.6+.75*np.maximum(0,x_*-.45+y_*.5+z*.75),b=boost)
def tex(im,u,v): return cv2.remap(im,u.astype(np.float32),v.astype(np.float32),cv2.INTER_LINEAR,borderMode=cv2.BORDER_WRAP)
def planet(w,rot):
    k=max(1,int(1024/(w["R"]*np.pi)));  u=((w["lon"]+rot)/TAU+.5)%1*2047
    key=k
    if key not in planet.c:
        f=(lambda im:cv2.GaussianBlur(im,(0,0),k*.55) if k>1 else im); planet.c[key]=(f(day),f(light),f(rel))
    D,L,H=planet.c[key]; dc=tex(D,u,w["v"]); li=tex(L,u,w["v"]); land=ss(.08,.2,tex(H,u,w["v"]))[...,None]; b=w["b"]
    dc=dc*(dc*.45+dc*dc*.75+.12); lu=dc@np.float32([.3,.55,.15]); g=lu[...,None]*.6+dc*.4
    base=(np.float32([.010,.022,.062])*b+dc*np.float32([.08,.11,.14]))*(1-land)+(np.float32([.03,.05,.10])*b+g*np.float32([.26,.33,.52])*b)*land
    c=base*w["moon"][...,None]; alb=dc*np.float32([1.15,1.05,1])+np.float32([.02,.035,.06])
    c=c+alb*np.float32([1,.8,.56])*w["day"][...,None]*2.1+alb*np.float32([.45,.66,1])*w["cold"][...,None]*.8
    li=li*ss(.02,.35,w["z"])*(1-w["day"]); c=c+(np.float32([1,.70,.34])*li[...,None]*1.0+np.float32([1,.92,.74])*(li*li)[...,None]*.9)*b
    c=c+w["tint"]*((1-w["z"])**3)[...,None]*.85+np.float32([1,.97,.9])*((1-w["z"])**10)[...,None]*.6
    return 1-np.exp(-c*1.3)
planet.c={}
ORB=[(.35,.2,0,1),(-.55,1.6,.33,1),(1.15,2.6,.62,1),(-.95,4.1,.15,1),(.1,5.2,.8,1)]
def blob(im,x,y,rad,col,a):
    S=im.shape[0]; e=rad*3; x0,x1,y0,y1=[int(v) for v in (max(0,x-e),min(S,x+e+1),max(0,y-e),min(S,y+e+1))]
    if x1<=x0 or y1<=y0: return
    Y,X=np.mgrid[y0:y1,x0:x1]; d=np.hypot(X+.5-x,Y+.5-y)/rad; g=np.exp(-d*d*2.2); core=np.exp(-d*d*14)
    im[y0:y1,x0:x1]+=(np.float32(col)*g[...,None]*.9+core[...,None])*a
def orbit(front,back,w,f,emo,thin=1.):
    S,R=w["S"],w["R"]
    for i,(inc,node,ph,cyc) in enumerate(ORB[:4 if emo else 5]):
        rr=1.17 if emo else 1.22+.05*(i%2)
        for s in range(26 if not emo else 16):
            a=TAU*(f/N*cyc+ph)-s*.045; p=np.float32([np.cos(a),np.sin(a)*np.sin(inc),np.sin(a)*np.cos(inc)]); cn,sn=np.cos(node),np.sin(node)
            x,y,z=cn*p[0]-sn*p[1]*.6,sn*p[0]*.8+cn*p[1],p[2]; X,Y=S/2+x*R*rr,S/2-y*R*rr; k=np.clip(x*.6+.5,0,1); col=BLUE+(GOLD-BLUE)*k
            blob(front if z>0 else back,X,Y,R*(.13 if s==0 else .05)*(1.5 if emo else 1)*(1-s*.02),col,(1. if s==0 else .30*np.exp(-s*.13))*(.75+.25*z))
def mark(kind,S,R,f):
    """Знак поверх планеты: рисуем вчетверо крупнее, потом уменьшаем. Возвращает маску 0..1 и цвет."""
    if kind=="sphere": return None
    pen=Pen(S,R)
    if draw(kind,pen,f/N): return pen.out()
    Q=4 if S<=200 else 2; M=np.zeros((S*Q,S*Q),np.uint8); c=S*Q/2; u=R*Q; t=f/N; A=cv2.LINE_AA
    P=lambda x,y:(int(round(c+x*u)),int(round(c+y*u))); th=lambda k:max(1,int(round(k*u)))
    pulse=1+.05*np.sin(TAU*t*2); col=(1.,.97,.88)
    if kind=="smile":
        bl=1-.92*np.exp(-((t-.55)/.022)**2)          # моргает раз за круг
        for s in (-1,1): cv2.ellipse(M,P(s*.33,-.18),(th(.105),max(1,th(.17*bl))),0,0,360,255,-1,A)
        n=60; a=np.linspace(.12*np.pi,.88*np.pi,n); pts=np.int32([[P(.56*np.cos(q),.05+.50*np.sin(q)*pulse) for q in a]]); cv2.polylines(M,pts,False,255,th(.13),A)
    if kind=="yes":
        col=(.55,1.,.72); pts=np.float32([[-.46,.04],[-.13,.38],[.50,-.36]])*pulse; cv2.polylines(M,np.int32([[P(*p) for p in pts]]),False,255,th(.20),A)
    if kind=="no":
        col=(1.,.42,.36)
        for s in (-1,1): cv2.line(M,P(-.37*pulse,-.37*s*pulse),P(.37*pulse,.37*s*pulse),255,th(.20),A)
    if kind=="ask":
        col=(.62,.80,1.); a=np.linspace(-1.05*np.pi,.38*np.pi,60); dy=-.03*np.sin(TAU*t*2)
        pts=[P(.29*np.cos(q),-.22+dy+.29*np.sin(q)) for q in a]+[P(0,.13+dy),P(0,.24+dy)]; cv2.polylines(M,np.int32([pts]),False,255,th(.17),A); cv2.circle(M,P(0,.52+dy),th(.12),255,-1,A)
    if kind=="turn":
        col=(1.,.84,.45); r0=.46; o=TAU*(ss(.08,.62,np.float32(t)))
        for k in (0,np.pi):
            a=np.linspace(k+o+.25,k+o+2.55,50); cv2.polylines(M,np.int32([[P(r0*np.cos(q),r0*np.sin(q)) for q in a]]),False,255,th(.15),A)
            e=k+o+2.62; tip=(r0*np.cos(e+.42),r0*np.sin(e+.42)); cv2.fillPoly(M,np.int32([[P(*tip),P((r0+.24)*np.cos(e),(r0+.24)*np.sin(e)),P((r0-.24)*np.cos(e),(r0-.24)*np.sin(e))]]),255,A)
    m=cv2.resize(M,(S,S),interpolation=cv2.INTER_AREA).astype(np.float32)/255
    return m,np.float32(col)
def frame(w,f,kind,emo):
    S,R=w["S"],w["R"]; back=np.zeros((S,S,3),np.float32); front=back.copy(); orbit(front,back,w,f,emo)
    P=planet(w,-TAU*f/N+.42); mk=mark(kind,S,R,f)
    if mk:
        m,col=mk; P=P*.62; sh=cv2.GaussianBlur(m,(0,0),R*.07)[...,None]; P=P*(1-.75*np.clip(sh*1.6,0,1)); gl=cv2.GaussianBlur(m,(0,0),R*.13)[...,None]; P=P+gl*col*.55; P=P*(1-m[...,None])+(col*.80+.20)*m[...,None]
        front*=(1-np.clip(sh*2,0,1))
    glow=w["halo"]*(1+.10*np.sin(TAU*f/N))+back; d=w["disc"][...,None]
    ga=np.clip(glow.max(2,keepdims=True),0,1); pm=np.minimum(glow,1)*(1-d)+np.clip(P,0,1)*d; a=ga*(1-d)+d
    fa=np.clip(front.max(2,keepdims=True),0,1); pm=np.minimum(front,1)+pm*(1-fa); a=fa+a*(1-fa)
    pm=np.minimum(pm,a); rgb=np.where(a>.003,pm/np.maximum(a,.003),0)
    return (np.clip(np.concatenate([rgb,a],2),0,1)*255+.5).astype(np.uint8)
KINDS="sphere smile yes no ask turn half got up down plus bang bulb dots star target bolt fire heart deal scales search link loop wait hand eyes off laugh wink joke irony delight love cool calm oops think doubt puzzled meh wow sad cry angry sleep".split()
def make(kind,S,out,limit,emo):
    k=2 if S<200 else 1; w=world(S*k,S*k*(.385 if emo else .355),1.7 if emo else 1.15)
    raw=b"".join((cv2.resize(fr,(S,S),interpolation=cv2.INTER_AREA) if k>1 else fr).tobytes() for fr in (frame(w,f,kind,emo) for f in range(N)))
    for br in ([100,85,70,55] if S<200 else [480,420,350,290]):
        for ps in (1,2):
            subprocess.run(["ffmpeg","-y","-loglevel","error","-f","rawvideo","-pix_fmt","rgba","-s",f"{S}x{S}","-r",str(FPS),"-i","-","-c:v","libvpx-vp9","-pix_fmt","yuva420p","-b:v",f"{br}k","-pass",str(ps),"-passlogfile","/tmp/vp"+kind+str(S)+str(emo),"-auto-alt-ref","0","-an","-t","3",out],input=raw,check=True)
        if os.path.getsize(out)<=limit: break
    print(kind,S,os.path.getsize(out)//1024,"KB",br)
if __name__=="__main__":
    os.makedirs("o",exist_ok=True)
    if sys.argv[1]=="test":
        rows=[]; C=8
        w=world(300,300*.385,1.7)
        for bg in ((24,34,45),(255,255,255)):
            for r0 in range(0,len(KINDS),C):
                r=np.full((190,C*190,3),bg,np.uint8)
                for i,k in enumerate(KINDS[r0:r0+C]):
                    im=frame(w,int(sys.argv[2]),k,True)
                    for z,x,y in ((150,2,2),(28,155,120)):
                        q=cv2.resize(im,(z,z),interpolation=cv2.INTER_AREA).astype(np.float32); a=q[...,3:]/255; X=i*190+x; r[y:y+z,X:X+z]=(q[...,:3]*a+np.float32(bg)*(1-a)).astype(np.uint8)
                rows.append(r)
        Image.fromarray(np.vstack(rows)).save(sys.argv[3])
    else:
        from multiprocessing import Pool
        todo=[(k,S,f"o/{p}_{k}.webm",l*1024,e) for k in KINDS for p,S,l,e in (("e",100,62,True),("s",512,250,False)) if not os.path.exists(f"o/{p}_{k}.webm")]
        with Pool(os.cpu_count()) as pool: pool.starmap(make,todo,chunksize=1)
