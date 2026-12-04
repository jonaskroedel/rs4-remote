import sys, datetime as dt
from pklg_att import *
data=open(sys.argv[1],'rb').read()
def T(ts): return dt.datetime.fromtimestamp(ts).strftime('%H:%M:%S.%f')[:-3]
prev=None
for ts,d,h,att in att_packets(data):
    if d!="TX" or att[0]!=0x52: continue
    for kind,f in split_frames(att[3:]):
        if kind!="DUML": continue
        p=parse_duml(f)
        if (p['src'],p['dst'],p['cset'],p['cid'])==(0,4,4,1):
            dtms = 0 if prev is None else int((ts-prev)*1000)
            prev=ts
            print(T(ts), f"+{dtms:4d}ms seq={p['seq']:5d} payload={p['payload'].hex(' ')}")
