import sys, datetime as dt
from collections import Counter, defaultdict
from pklg_att import *
data=open(sys.argv[1],'rb').read()
pk=list(att_packets(data))
t0=pk[0][0]
def T(ts): return dt.datetime.fromtimestamp(ts).strftime('%H:%M:%S.%f')[:-3]
print("first/last", T(pk[0][0]), T(pk[-1][0]))
print("\n== WriteReq / WriteRsp (setup) ==")
for ts,d,h,att in pk:
    if att[0] in (0x12,0x13):
        print(T(ts), d, att.hex(' '))
print("\n== TX WriteCmd by (handle, cmdset, cmdid) ==")
c=Counter(); ex={}
for ts,d,h,att in pk:
    if d=="TX" and att[0]==0x52:
        hd=att[1]|att[2]<<8
        for kind,f in split_frames(att[3:]):
            if kind=="DUML":
                p=parse_duml(f); k=(hex(hd),p['src'],p['dst'],p['ctype'],p['cset'],p['cid'])
                c[k]+=1; ex.setdefault(k,f)
            else:
                c[(hex(hd),"RAW")]+=1; ex.setdefault((hex(hd),"RAW"),f)
for k,v in sorted(c.items(), key=lambda x:-x[1]):
    print(v, k, ex[k].hex(' ')[:90])
print("\n== RX Notify by (handle, cmdset, cmdid) ==")
c=Counter(); ex={}
for ts,d,h,att in pk:
    if d=="RX" and att[0]==0x1b:
        hd=att[1]|att[2]<<8
        for kind,f in split_frames(att[3:]):
            if kind=="DUML":
                p=parse_duml(f); k=(hex(hd),p['src'],p['dst'],p['ctype'],p['cset'],p['cid'])
                c[k]+=1; ex.setdefault(k,f)
            else:
                c[(hex(hd),"RAW")]+=1; ex.setdefault((hex(hd),"RAW"),f)
for k,v in sorted(c.items(), key=lambda x:-x[1]):
    print(v, k, ex[k].hex(' ')[:90])
