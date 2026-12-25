"""Minimal fake MAX! Cube (TCP) used by the tests."""
import asyncio
import base64

DEV={"0A0001":(1,"KEQ0000001","Valv1"),"0A0002":(1,"KEQ0000002","Valv2"),"0A0003":(3,"KEQ0000003","Muro")}
st={rf:{"mode":0,"t":40,"until":b"\x00\x00\x00"} for rf in DEV}
ctl={"duty_full":0,"sent":[]}
def M():
    d=bytes([0,1,1, 1,4])+b"Sala"+bytes.fromhex("0A0003")+bytes([len(DEV)])
    for rf,(ty,sn,nm) in DEV.items(): d+=bytes([ty])+bytes.fromhex(rf)+sn.encode()+bytes([len(nm)])+nm.encode()+bytes([1])
    return "M:00,01,"+base64.b64encode(d+b"\x01").decode()
def Lmsg():
    out=b""
    for rf,(ty,_,_) in DEV.items():
        s=st[rf]; tail=s["until"] if s["mode"]==2 else bytes([0,205,0])
        c=bytes.fromhex(rf)+bytes([0,0x12,0x18|s["mode"],30,s["t"]])+tail+bytes([215])
        out+=bytes([len(c)])+c
    return "L:"+base64.b64encode(out).decode()
def C(rf):
    cfg=bytearray(29+182); cfg[18]=42;cfg[19]=34;cfg[20]=61;cfg[21]=9;cfg[22]=7;cfg[23]=24;cfg[24]=3;cfg[25]=(3<<5)|16;cfg[26]=(2<<5)|11;cfg[27]=255
    for j in range(7): w=(34<<9)|288; cfg[29+j*26:31+j*26]=bytes([w>>8,w&255])
    return "C:"+rf.lower()+","+base64.b64encode(bytes(cfg)).decode()
async def handle(r,w):
    for line in ["H:KEQ9999999,0ABCDE,0113,00000000,1,00,32,0d0c09,1404,03,0000",M()]+[C(x) for x in DEV]+[Lmsg()]:
        w.write((line+"\r\n").encode())
    await w.drain()
    while True:
        line=await r.readline()
        if not line: break
        cmd,_,arg=line.decode().strip().partition(":")
        if cmd=="l": w.write((Lmsg()+"\r\n").encode())
        elif cmd=="c": w.write((C(arg.upper())+"\r\n").encode())
        elif cmd=="s":
            p=base64.b64decode(arg); ctl["sent"].append(p.hex())
            if ctl["duty_full"]>0:
                ctl["duty_full"]-=1; w.write(b"S:64,1,0\r\n")
            else:
                if p[2]==0x40:
                    b=p[10]; flag=p[1]; room=p[9]; tgt=[x for x in DEV] if (flag==4) else [p[6:9].hex().upper()]
                    async def later(b=b,tgt=tgt,tail=p[11:14]):
                        await asyncio.sleep(0.8)
                        for x in tgt: st[x]["mode"]=b>>6; st[x]["t"]=(b&0x3F) or 34; st[x]["until"]=tail or b"\x00\x00\x00"
                    asyncio.create_task(later())
                w.write(b"S:05,0,31\r\n")
        elif cmd=="q": break
        await w.drain()
    w.close()


async def start():
    srv = await asyncio.start_server(handle, "127.0.0.1", 0)
    return srv, srv.sockets[0].getsockname()[1]
