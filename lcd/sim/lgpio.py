# Fake screen: weak pull-ups on data, decodes what is written. RW=1 simulates a floating R/W pin.
import os
SET_PULL_UP,SET_PULL_DOWN,SET_PULL_NONE=1,2,3
MISSING=int(os.environ.get("MISSING","0")); RW=int(os.environ.get("RW","0")); D=[19,13,6,5]; out={}; pull={}; nib=[]; four=False; hi=None; row={0:[" "]*16,64:[" "]*16}; ac=0; ram={}; cg=[0]*64; incg=False
def gpiochip_open(n): return 0
def gpiochip_close(h): print("|"+"".join(row[0])+"|\n|"+"".join(row[64])+"|")
def gpio_claim_output(h,g,v): out[g]=v
def gpio_read(h,g):
    if g in out: return out[g]
    if g in D and g!=MISSING: return 0 if RW and out.get(26) else 1
    if g==21: return int(os.environ.get("RSV","1"))
    return 1 if pull.get(g)=="pu" else 0
def gpio_write(h,g,v):
    global four,hi,ac
    old=out.get(g); assert g in out,g; out[g]=v
    if g==26 and old==1 and v==0:
        assert not(RW and any(d in out for d in D)),"contention"
        n=sum(gpio_read(h,d)<<i for i,d in enumerate(D)); rs=out[21]
        if not four:
            if n==2: four=True
            return
        if hi is None: hi=n; return
        b=hi<<4|n; hi=None
        global incg
        if rs and incg: cg[ac]=b; ac+=1
        elif rs:
            ram[ac]=b
            if ac&63<16: row[ac&64][ac&63]=chr(b)
            ac+=1
        elif b&128: ac=b&127; incg=False
        elif b&64: ac=b&63; incg=True
        elif b==1: ac=0; ram.clear(); incg=False
def glyph(c,S):
    if c<8: return cg[c*8:c*8+8]
    F=dict(S.FONT); f=lambda t:[int(x,2) for x in t.split()]
    F.update({" ":[0]*7,"\xff":[31]*8,"H":f("10001 10001 10001 11111 10001 10001 10001"),"I":f("01110 00100 00100 00100 00100 00100 01110"),"N":f("10001 10001 11001 10101 10011 10001 10001"),"O":f("01110 10001 10001 10001 10001 10001 01110"),"S":f("01111 10000 10000 01110 00001 00001 11110"),"X":f("10001 10001 01010 00100 01010 10001 10001"),"Z":f("11111 00001 00010 00100 01000 10000 11111"),"0":f("01110 10001 10011 10101 11001 10001 01110"),"8":f("01110 10001 10001 01110 10001 10001 01110"),"6":f("00110 01000 10000 11110 10001 10001 01110"),"9":f("01110 10001 10001 01111 00001 00010 01100"),"-":f("0 0 0 11111 0 0 0"),"d":f("00001 00001 01101 10011 10001 10001 01111"),"%":f("11000 11001 00010 00100 01000 10011 00011"),":":f("0 01100 01100 0 01100 01100 0")})
    return F[chr(c)]

# stand-in for the pinctrl command
import subprocess
class R: stdout=""
def run(cmd,**k):
    r=R(); g=int(cmd[2])
    if cmd[1]=="set": out.pop(g,None); pull[g]=cmd[4]
    else: r.stdout=str(gpio_read(0,g))
    return r
subprocess.run=run
