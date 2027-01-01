"""The cursor's reports, with a pretend screen: python tests/test_cursor.py"""
import os,pathlib,sys,tempfile; os.environ["JARVIS_HOME"]=tempfile.mkdtemp(); sys.path.insert(0,str(pathlib.Path(__file__).parent.parent/"core"))
import computer; from link import HUD,ToolError
n=[0]; page=[["field","Search",""],["button","Go",""]]; sent=[]
def el(r,nm,v): return dict(role=r,name=nm,value=v,x=100,y=100,enabled=True,focused=False,on=False)
def req(cmd,timeout=0,**a):
    if cmd=="snapshot": n[0]+=1; return dict(app="Shop",window="Home",elements=[el(*p) for p in page],snap=n[0],width=1400,height=900)
    sent.append(a)
    if a["kind"]=="type": page[0][2]=a["text"]
    if a["kind"]=="press": page[:]=[["text","3 results",""],["button","Buy now",""]]
    return {}
HUD.request=req; bad=0
def check(t,ok,x=""): global_(ok); print("PASS" if ok else "FAIL",t,x)
def global_(ok):
    global bad; bad+=not ok
r=computer.act("type",label="Search",text="lamp",then_press="return"); check("types, presses return, and shows the new screen",[s["kind"] for s in sent]==["type","press"] and '[1] button "Buy now"' in r,r.replace("\n"," | ")[:230])
asked=[]; computer.confirm=lambda q:asked.append(q)
try: computer.act("click",element=1); check("asks before buying",False)
except ToolError as e: check("asks before buying",asked and "Buy now" in asked[0],asked)
print("failures:",bad); sys.exit(bool(bad))
