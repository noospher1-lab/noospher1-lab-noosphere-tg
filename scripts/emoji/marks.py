"""Знаки и лица поверх планеты. Координаты — в радиусах планеты, y вниз; t — доля круга, всё сходится в начало."""
import numpy as np, cv2
TAU=2*np.pi
CREAM,GREEN,RED,BLUE,GOLD,PINK,TEAR=(1.,.97,.88),(.55,1.,.72),(1.,.42,.36),(.62,.80,1.),(1.,.84,.45),(1.,.50,.62),(.50,.78,1.)
sn=lambda x:np.sin(TAU*x)
class Pen:
    def __init__(s,S,R):
        s.Q=4 if S<=200 else 2; n=S*s.Q; s.S=S; s.M=np.zeros((n,n),np.uint8); s.C=np.zeros((n,n,3),np.uint8); s.u=R*s.Q; s.c=n/2; s.k=1.; s.a=0.; s.d=(0.,0.)
    def pt(s,p):
        x,y=p; x,y=x*s.k,y*s.k; ca,sa=np.cos(s.a),np.sin(s.a); x,y=ca*x-sa*y+s.d[0],sa*x+ca*y+s.d[1]; return [int(round((s.c+x*s.u)*16)),int(round((s.c+y*s.u)*16))]
    def _p(s,ps): return np.int32([[s.pt(p) for p in ps]])
    def th(s,w): return max(1,int(round(w*s.u*s.k)))
    def line(s,ps,w,col,close=False):
        q=s._p(ps); cv2.polylines(s.M,q,close,0 if col is None else 255,s.th(w),cv2.LINE_AA,4)
        if col is not None: cv2.polylines(s.C,q,close,[int(255*c) for c in col],s.th(w)+3,cv2.LINE_8,4)
    def fill(s,ps,col,r=0):
        q=s._p(ps); cv2.fillPoly(s.M,q,0 if col is None else 255,cv2.LINE_AA,4)
        if col is not None: cv2.fillPoly(s.C,q,[int(255*c) for c in col],cv2.LINE_8,4); cv2.polylines(s.C,q,True,[int(255*c) for c in col],3,cv2.LINE_8,4)
        if r: s.line(ps,r,col,True)
    def ell(s,x,y,a,b,col,rot=0.):
        q=np.linspace(0,TAU,48,endpoint=False); cr,sr=np.cos(rot),np.sin(rot); s.fill([(x+a*np.cos(v)*cr-b*np.sin(v)*sr,y+a*np.cos(v)*sr+b*np.sin(v)*cr) for v in q],col)
    def arc(s,x,y,a,b,f,t,w,col): s.line([(x+a*np.cos(v*np.pi),y+b*np.sin(v*np.pi)) for v in np.linspace(f,t,40)],w,col)
    def out(s):
        a=s.M.astype(np.float32)/255; c=s.C.astype(np.float32)/255*a[...,None]; z=(s.S,s.S); a=cv2.resize(a,z,interpolation=cv2.INTER_AREA); c=cv2.resize(c,z,interpolation=cv2.INTER_AREA)
        return a,c/np.maximum(a,.002)[...,None]
heart=lambda x,y,r:[(x+r*np.sin(v)**3,y-r*(13*np.cos(v)-5*np.cos(2*v)-2*np.cos(3*v)-np.cos(4*v))/16) for v in np.linspace(0,TAU,60)]
star=lambda x,y,r,rot=0.:[(x+(r if i%2==0 else r*.45)*np.sin(i*np.pi/5+rot),y-(r if i%2==0 else r*.45)*np.cos(i*np.pi/5+rot)) for i in range(10)]
drop=lambda x,y,r:[(x,y-1.7*r)]+[(x+r*np.cos(v),y+r*np.sin(v)) for v in np.linspace(-.15*np.pi,1.15*np.pi,30)]
def blink(t,at=.55): return 1-.92*np.exp(-((t-at)/.022)**2)
def eyes(p,t,col=CREAM,dx=0,dy=0,at=.55,h=.17,w=.105,only=(-1,1)):
    for s in only: p.ell(s*.33+dx,-.18+dy,w,max(.012,h*blink(t,at)),col)
def happy(p,col=CREAM,only=(-1,1),dy=0):
    for s in only: p.arc(s*.34,-.10+dy,.16,.17,1.08,1.92,.11,col)
def shut(p,col=CREAM):
    for s in (-1,1): p.arc(s*.34,-.24,.16,.14,.1,.9,.10,col)
def smile(p,col=CREAM,k=1.,y=.05,a=.56,b=.50): p.arc(0,y,a,b*k,.12,.88,.13,col)
def frown(p,col=CREAM,k=1.,y=.62): p.arc(0,y,.38,.30*k,1.12,1.88,.13,col)
def grin(p,col=CREAM,y=.08,k=1.): p.fill([(.50*np.cos(v),y+.48*k*np.sin(v)) for v in np.linspace(0,np.pi,40)],col,.08)
def draw(kind,p,t):
    pulse=1+.05*sn(2*t); P=p
    # ── лица
    if kind=="laugh":
        p.d=(0,.03*abs(sn(3*t))); happy(p); grin(p,k=1+.10*sn(6*t))
        for s in (-1,1): p.fill(drop(s*.66,.10+.05*sn(3*t),.10),TEAR)
    elif kind=="wink":
        eyes(p,.2,only=(-1,)); b=.5-.5*np.cos(TAU*min(1,max(0,(t-.15)/.6)))
        if b>.5: p.arc(.34,-.10,.16,.15,1.08,1.92,.11,CREAM)
        else: p.ell(.33,-.18,.105,.17*(1-1.7*b)+.012,CREAM)
        p.a=-.06*b; smile(p)
    elif kind=="sad":
        eyes(p,t,dy=.03,h=.14); frown(p,k=1+.12*sn(t)); [p.line([(s*.50,-.36),(s*.20,-.50)],.09,CREAM) for s in (-1,1)]
    elif kind=="cry":
        shut(p); frown(p,k=1+.1*sn(4*t))
        for s,o in ((-1,0),(1,.5)):
            q=(2*t+o)%1; p.fill(drop(s*.36,.06+.55*q,.115*min(1,6*q,6*(1-q))+.002),TEAR)
    elif kind=="angry":
        c=(1.,.55,.40); p.d=(.025*sn(8*t),0); eyes(p,t,c,dy=.06,h=.13); frown(p,c); [p.line([(s*.54,-.46),(s*.16,-.26)],.13,c) for s in (-1,1)]
    elif kind=="wow":
        k=1+.12*sn(2*t); eyes(p,t,h=.19*k,w=.125*k,dy=-.05); p.ell(0,.36,.17*k,.22*k,CREAM); p.ell(0,.36,.07*k,.11*k,None)
    elif kind=="think":
        x=.10*np.tanh(3*sn(t)); eyes(p,t,dx=x,dy=-.10,h=.15,at=.5); p.line([(-.20+x,.36),(.24+x,.28)],.13,CREAM); p.arc(-.33+x,-.40,.17,.10,1.1,1.9,.08,CREAM); p.arc(.33+x,-.44-.04*sn(t),.17,.12,1.1,1.9,.08,CREAM)
    elif kind=="doubt":
        up=.10*(.5+.5*np.tanh(3*sn(t))); eyes(p,t,h=.13); p.line([(-.52,-.40),(-.16,-.36)],.11,CREAM); p.arc(.34,-.38-up,.19,.16,1.08,1.92,.11,CREAM); p.line([(-.26,.40),(.26,.32)],.13,CREAM)
    elif kind=="cool":
        p.d=(0,.02*sn(2*t)); smile(p)
        for s in (-1,1): p.fill([(s*.10,-.30),(s*.58,-.30),(s*.52,-.02),(s*.20,-.02)],GOLD,.08)
        p.line([(-.62,-.32),(.62,-.32)],.09,GOLD); g=-.9+2.6*t
        for s in (-1,1):
            x=g; 
            if s*.34-.18<x<s*.34+.14: p.line([(x+.06,-.27),(x-.04,-.04)],.06,None)
    elif kind=="sleep":
        shut(p); k=1+.35*sn(t); p.ell(-.04,.36,.11*k,.12*k,CREAM)
        for o in (0,.5):
            q=(t+o)%1; r=(.06+.07*q)*min(1,8*(1-q),8*q); x,y=.16+.32*q,-.48-.16*q; p.line([(x-r,y-r),(x+r,y-r),(x-r,y+r),(x+r,y+r)],.075*min(1,8*(1-q),8*q)+.004,BLUE)
    elif kind=="love":
        k=1+.14*max(0,sn(2*t)); [p.fill(heart(s*.34,-.16,.25*k),RED) for s in (-1,1)]; smile(p,y=.10,b=.46)
    elif kind=="meh": eyes(p,t); p.line([(-.32,.36),(.32,.36)],.13,CREAM)
    elif kind=="irony": p.a=np.pi+.16*sn(t); eyes(p,t); smile(p)
    elif kind=="calm": p.d=(0,.02*sn(t)); shut(p); smile(p,a=.40,b=.36,y=.14)
    elif kind=="oops":
        happy(p); grin(p); q=(t*1.)%1; p.fill(drop(.60,-.42+.34*q,.125*min(1,6*q,6*(1-q))+.002),TEAR)
    elif kind=="puzzled":
        eyes(p,t); p.line([(x,.36+.07*np.sin(x*15+TAU*t)) for x in np.linspace(-.36,.36,40)],.12,CREAM); p.arc(.34,-.42,.17,.11,1.1,1.9,.08,CREAM)
    elif kind=="joke":
        eyes(p,.2,only=(-1,)); p.arc(.34,-.10,.16,.15,1.08,1.92,.11,CREAM); p.line([(-.44,.16),(.44,.16)],.12,CREAM); k=.30+.06*sn(3*t); p.fill([(-.02,.18)]+[(.13+.15*np.cos(v),.18+k*.55+.15*np.sin(v)) for v in np.linspace(np.pi,0,20)]+[(.28,.18)],PINK,.03)
    elif kind=="delight":
        k=1+.12*sn(2*t); [p.fill(star(s*.35,-.17,.27*k,.18*sn(t)),GOLD,.03) for s in (-1,1)]; grin(p,y=.14,k=.9)
    # ── знаки
    elif kind=="half":
        r=.50; p.a=-.25+.12*sn(t); p.line([(r*np.cos(v),r*np.sin(v)) for v in np.linspace(0,TAU,60)],.11,GREEN); p.fill([(r*np.cos(v),r*np.sin(v)) for v in np.linspace(np.pi/2,1.5*np.pi,40)],GREEN)
    elif kind=="got":
        p.k=pulse; p.fill([(-.46,-.38),(.46,-.38),(.46,.22),(-.02,.22),(-.26,.50),(-.26,.22),(-.46,.22)],CREAM,.16); p.line([(-.26,-.07),(-.06,.12),(.28,-.24)],.13,None)
    elif kind=="bulb":
        on=.5+.5*np.tanh(4*sn(t)); c=tuple(np.float32(GOLD)*(.55+.45*on)); p.ell(0,-.14,.34,.34,c); p.fill([(-.20,.10),(.20,.10),(.14,.30),(-.14,.30)],c,.03); p.line([(-.13,.42),(.13,.42)],.08,CREAM); p.line([(-.07,.54),(.07,.54)],.08,CREAM)
        for a in (-150,-120,-90,-60,-30):
            v=np.radians(a); p.line([(.48*np.cos(v),-.14+.48*np.sin(v)),((.48+.13*on)*np.cos(v),-.14+(.48+.13*on)*np.sin(v))],.07*on+.004,GOLD)
    elif kind=="dots":
        for i in range(3): p.ell(-.40+.40*i,-.12*max(0,sn(2*t-i*.15)),.135,.135,CREAM)
    elif kind=="bang":
        p.a=.10*sn(2*t); p.fill([(-.10,-.56),(.10,-.56),(.05,.14),(-.05,.14)],GOLD,.10); p.ell(0,.48,.13,.13,GOLD)
    elif kind=="plus": p.k=1+.14*max(0,sn(2*t)); p.line([(-.46,0),(.46,0)],.21,GREEN); p.line([(0,-.46),(0,.46)],.21,GREEN)
    elif kind=="star": p.k=pulse; p.fill(star(0,.03,.62,.12*sn(t)),GOLD,.08)
    elif kind=="heart": p.k=1+.10*(max(0,sn(2*t))**2); p.fill(heart(0,.02,.56),RED,.04)
    elif kind=="fire":
        def fl(k,dy,w): return [(k*(x+w*np.sin(TAU*2*t+y*4)*max(0,-y+.3)),dy+k*y) for x,y in [(0,-.72),(.16,-.46),(.34,-.22),(.46,.08),(.40,.36),(.20,.54),(0,.58),(-.20,.54),(-.40,.36),(-.46,.10),(-.36,-.14),(-.24,-.02),(-.16,-.30),(-.08,-.52)]]
        p.fill(fl(1,0,.10),(1.,.52,.25),.05); p.fill(fl(.52,.26,.10),(1.,.88,.45),.03)
    elif kind=="bolt": p.k=1+.09*max(0,sn(3*t)); p.fill([(.12,-.62),(-.36,.10),(-.06,.10),(-.14,.62),(.36,-.14),(.05,-.14)],GOLD,.05)
    elif kind=="target":
        for r,c in ((.56,RED),(.40,CREAM),(.24,RED)): p.ell(0,0,r,r,c)
        q=min(1,t/.22); e=1-(1-q)**3; o=.9*(1-e)+(0 if t<.85 else .9*((t-.85)/.15)**2); p.line([(o,-o),(.52+o,-.52-o)],.09,GOLD); p.fill([(.44+o,-.44-o),(.50+o,-.66-o),(.70+o,-.50-o)],GOLD,.03)
    elif kind=="link":
        g=.05*sn(2*t); p.a=-np.pi/4
        for s in (-1,1): p.line([(s*(.27+g)+.25*np.cos(v)*1.25,.20*np.sin(v)) for v in np.linspace(0,TAU,50)],.12,BLUE if s<0 else GOLD)
    elif kind=="search":
        p.d=(.08*sn(t),.08*np.cos(TAU*t)-.02); p.line([(.24,.22),(.50,.48)],.17,BLUE); p.line([(-.10+.33*np.cos(v),-.12+.33*np.sin(v)) for v in np.linspace(0,TAU,50)],.12,BLUE); p.arc(-.10,-.12,.18,.18,1.1,1.45,.06,CREAM)
    elif kind=="scales":
        a=.20*sn(t); ca,sa=np.cos(a),np.sin(a); p.line([(0,-.46),(0,.48)],.09,GOLD); p.line([(-.24,.50),(.24,.50)],.11,GOLD); p.line([(-.46*ca,-.34-.46*sa),(.46*ca,-.34+.46*sa)],.10,GOLD)
        for s in (-1,1):
            x,y=s*.46*ca,-.34+s*.46*sa; p.line([(x-.19,y+.38),(x,y),(x+.19,y+.38)],.05,GOLD); p.fill([(x+.23*np.cos(v),y+.38+.18*np.sin(v)) for v in np.linspace(0,np.pi,20)],GOLD,.03)
    elif kind=="off":
        q=.06*sn(2*t); p.d=(q,-q); p.line([(-.40,.40),(.30,-.30)],.18,CREAM); p.line([(-.12,-.42),(.42,-.42),(.42,.12)],.18,CREAM)
    elif kind in("up","down"):
        if kind=="down": p.a=np.pi
        c=GREEN if kind=="up" else RED; m=-1 if kind=="down" else 1; X=lambda q:[(m*x,y) for x,y in q]; p.d=(0,.05*sn(2*t))
        p.fill(X([(-.10,-.02),(.40,-.02),(.34,.44),(-.10,.44)]),c,.14); p.fill(X([(-.10,.10),(-.02,-.10),(.06,-.50),(.20,-.46),(.20,0)]),c,.10); p.fill(X([(-.50,.0),(-.36,.0),(-.36,.46),(-.50,.46)]),c,.08)
        for y in (.13,.29): p.line(X([(.24,y),(.50,y)]),.035,None)
    elif kind=="hand":
        p.a=.12*sn(2*t); p.fill([(-.28,.02),(.28,.02),(.24,.42),(-.16,.46)],CREAM,.12)
        for x,y in ((-.27,-.36),(-.09,-.50),(.09,-.48),(.27,-.32)): p.line([(x,.10),(x*1.12,y)],.135,CREAM)
        p.line([(.22,.36),(.52,.02)],.14,CREAM)
    elif kind=="deal":
        g=.03*sn(2*t); q=np.linspace(0,TAU,60); R1=[(-.22-g+.31*np.cos(v),.31*np.sin(v)) for v in q]; R2=[(.22+g+.31*np.cos(v),.31*np.sin(v)) for v in q]
        p.line(R1,.12,BLUE); p.line(R2,.20,None); p.line(R2,.12,GOLD); f=[(-.22-g+.31*np.cos(v),.31*np.sin(v)) for v in np.linspace(-1.25,-.35,20)]; p.line(f,.20,None); p.line(R2[34:46],.004,GOLD); p.line(f,.12,BLUE)
    elif kind=="eyes":
        x=.10*np.tanh(3*sn(t)); b=blink(t,.5)
        for s in (-1,1): p.ell(s*.30,0,.25,max(.02,.36*b),CREAM); p.ell(s*.30+x,.04,.12,max(.001,.17*b),None)
    elif kind=="wait":
        p.a=np.pi*(lambda q:q*q*(3-2*q))(min(1,max(0,(t-.8)/.2))); q=min(1,t/.8); p.line([(-.36,-.52),(.36,-.52)],.10,GOLD); p.line([(-.36,.52),(.36,.52)],.10,GOLD)
        for s in (-1,1): p.line([(s*.28,-.50),(s*.28,-.30),(s*.04,0),(s*.28,.30),(s*.28,.50)],.065,GOLD)
        h=.34*(1-q); 
        if h>.02: w=.20*min(1,h/.3); p.fill([(-w,-.06-h),(w,-.06-h),(0,-.04)],CREAM)
        if q>.03: p.fill([(-.21*min(1,q*1.6),.46),(.21*min(1,q*1.6),.46),(0,.46-.34*q)],CREAM)
        if q<1: p.line([(0,0),(0,.44)],.03,CREAM)
    elif kind=="loop":
        f=lambda v:(.56*np.cos(v),.30*np.sin(2*v)); p.line([f(v) for v in np.linspace(0,TAU,90)],.12,BLUE); x,y=f(TAU*t); p.ell(x,y,.15,.15,None); p.ell(x,y,.115,.115,GOLD)
    else: return False
    return True
