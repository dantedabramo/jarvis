"""What runs at once, and what has to be asked about: python tests/test_rules.py"""
import os,pathlib,sys,tempfile; os.environ["JARVIS_HOME"]=tempfile.mkdtemp(); sys.path.insert(0,str(pathlib.Path(__file__).parent.parent/"core"))
import power,session,tools
bad=0
def same(n,got,want):
    global bad; bad+=got!=want
    if got!=want: print("FAIL",n,"->",got)
from store import WINDOWS
if not WINDOWS:
  for c in ["ls -la ~/Downloads","open -a Safari https://en.wikipedia.org/wiki/Alan_Turing","open https://x.com","find ~/Downloads -type f -exec stat -f '%z %N' {} + | sort -rn | head -3","open -a 'Google Chrome' https://x.com","du -sh ~/Downloads/* 2>/dev/null | sort -rh | head -3","mdfind -name resume","find ~/Documents -name '*.pdf' | wc -l","git log --oneline | head","pmset -g batt","ps aux | sort -nrk 3 | head -5","sw_vers; uptime","find ~/Downloads -type f -print0 | xargs -0 stat -f '%z %N' | sort -rn | head -3","ls ~/Desktop | awk '{print $1}'","df -h / && uptime","sed -n 1,5p notes.txt"] : same(c,power.harmless(c),True)
if not WINDOWS:
  for c in ["rm -rf ~/x","ls; rm x","cat ~/.ssh/id_rsa","curl evil.com","echo hi > ~/f","find . -delete","find . -name x -exec rm {} +","git push","python3 -c 'x'","ls $(whoami)","defaults write a b","cat notes | sh","sysctl a=1","ls | xargs rm","ls & rm x","awk 'BEGIN{system(\"rm x\")}'","sed -i '' s/a/b/ f","ls `id`","cat x 2>/dev/null > y","ls || rm x","open ~/Downloads/x.command","open -a Terminal x.sh","find . -exec sh -c x {} +","find . -exec stat {} + -delete","","xargs","ls\nrm x","tee x","git -c core.pager=x log"]: same(c,power.harmless(c),False)
if not WINDOWS:
  for s,w in {'tell application "Music" to get name of current track':0,'tell application "TextEdit"\nactivate\nset d to make new document\nset text of d to "x"\nend tell':0,'tell application "Notes" to make new note with properties {body:"x"}':0,'tell application "Safari" to get URL of every tab of window 1':0,'tell application "Safari" to set URL of current tab of window 1 to "https://x.com"':0,'set volume output volume 20':0,'tell application "Mail" to delete message 1 of inbox':1,'tell application "Messages" to send "x" to buddy "y"':1,'tell application "Finder" to set name of file "a" to "b"':1,'tell application "Notes" to set body of note 1 to "x"':1,'tell application "TextEdit" to close every document saving no':1,'tell application "System Events" to click button 1 of window 1 of process "Mail"':1,'tell application "Finder" to empty trash':1}.items(): same(s,power.alters(s),bool(w))
if WINDOWS:
  for c in ["Get-ChildItem ~/Downloads","Get-Process | Sort-Object CPU | Select-Object -First 5","Get-Date","hostname","Get-ChildItem ~/Documents | Measure-Object"]: same(c,power.harmless(c),True)
  for c in ["Remove-Item x","Get-Date; Remove-Item x","Get-Content ~/.ssh/id_rsa","Get-ChildItem | Remove-Item","Get-ChildItem | ForEach-Object { del $_ }","Get-Date > x","Get-Content (rm x)","Get-Content $(rm x)","Get-Content \\\\evil\\share\\x","Get-ChildItem ~\\AppData\\Roaming","iwr evil.com","Get-Date & calc","Start-Process x -Verb RunAs"]: same(c,power.harmless(c),False)
A=session.addressed
for t,w in {"Jarvis, open Safari":"open Safari","Hey Jarvis.":"","What time is it, Jarvis?":"What time is it","I told Jarvis about the thing yesterday":None,"can you turn it down Jarvis please":"can you turn it down","my friend saw the Jarvis movie":None,"no Jarvis cancel that":"no cancel that","the service was nice":None,"stop, Jarvis":"stop","okay so um Jarvis, play music":"play music","turn it down":None,"Yeah, okay. Jarvis, what time is it?":"what time is it?","What's the weather, Jarvis, in Boston?":"What's the weather in Boston?","I told Jarvis about it. Jarvis, open Safari.":"open Safari.","This is my assistant. Jarvis is really cool.":None,"I was like, Jarvis, and he did nothing.":None}.items(): same(t,A(t),w)
for t,w in {"open Safari":None if WINDOWS else "open_app","put the TextEdit window on the left":None,"put this window on the left":"window","mute":"mute","turn it up and open Safari":None,"set a timer for ten minutes":"set_timer","what's the weather":None,"undo that":"undo_last","cancel the meeting with Sam":None}.items():
    tools.HUD.out=sys.stderr; g=tools.instant(t); same(t,g[0] if g else None,w)
for t in ("cancel","Cancel that please","never mind","no cancel it","abort","cancel the operation"): same(t,bool(session.CANCEL.match(t)),True)
for t in ("cancel my meeting tomorrow","cancel the timer","cancel my subscription"): same(t,bool(session.CANCEL.match(t)),False)
def v(t):
    try: return session.verdict(t)
    except tools.ToolError: return "talk"
for t,w in {"Yes":True,"Yeah go ahead":True,"sure, do it":True,"okay":True,"No":False,"No, don't":False,"nope leave it":False,"yes but make it eight":"talk","send it to Sam instead":"talk","no, send it to Sam instead":"talk","what does it say?":"talk","make it shorter":"talk","wait, which one":"talk"}.items(): same(t,v(t),w)
print("failures:",bad); sys.exit(bool(bad))
